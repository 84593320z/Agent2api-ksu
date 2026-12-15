"""Status-only contracts, using a synthetic proc tree, mocked clock and no sockets."""
import json
import unittest

import test_lifecycle as fixture


RUNNING = r'''
proc 401 9 401 401; rec "$SUPF" 401 9; proc 402 7 401 401; rec "$PIDF" 402 7
rec "$READYF" 402 7; echo running > "$STATEF"; echo chroot > "$MODEF"
echo "402 7 $B|0.0.0.0|3065|3066" > "$LIVEF"
health() { trace "health $*"; return "${HTTP_RC:-0}"; }
gateway_owns_port() { trace "listener $*"; return 0; }
ip() { trace "ip $*"; echo '1: wlan0 inet 192.0.2.8/24 scope global'; }
'''

CONFLICT = r'''
proc 401 9 401 401; rec "$SUPF" 401 9; echo port_conflict > "$STATEF"
proc 403 11 401 401 S sleep 401; echo legacy > "$MODEF"
echo "402 7 $B|0.0.0.0|3065|3066" > "$LIVEF"
ip() { nope ip; }; health() { nope health; }; gateway_owns_port() { nope listener; }
'''


class StatusBudget(unittest.TestCase):
    shell = fixture.Lifecycle.shell

    def status(self, setup):
        trace, output = self.shell(setup + '\ncmd_status_json\n')
        return trace, json.loads(output)

    def test_verified_port_conflict_keeps_supervisor_but_no_old_listener(self):
        trace, s = self.status(CONFLICT)
        self.assertEqual(('crashloop', 'port_conflict', 'inactive'), (s['state'], s['state_reason'], s['health_state']))
        self.assertTrue(s['running'])
        self.assertEqual(('401', '', '', '', ''), (s['supervisor_pid'], s['pid'], s['mode'], s['live_host'], s['lan_ip']))
        self.assertFalse(s['healthy'] or s['live_listener_known'])
        self.assertEqual(['+core', '-core'], trace)
        _, text = self.shell(CONFLICT + 'cmd_status')
        self.assertIn('端口冲突', text)
        self.assertNotIn('http://', text)

    def test_conflict_requires_a_fresh_generation_and_fresh_writer_scan(self):
        for fault in ('touch "$STOPF"', 'touch "$PIDF"', 'touch "$PENDF"', 'touch "$RUND/draining.sid"',
                      'mkdir "$D/held-core"', 'proc 404 21 404 404 S agent2api-serv',
                      'touch "$DBF-wal"; ln -s "$DBF-wal" "$P/403/fd/9"',
                      'writers_quiet() { proc 401 19 401 401; rec "$SUPF" 401 19; }',
                      'writers_quiet() { echo running > "$STATEF"; }'):
            with self.subTest(fault=fault):
                _, s = self.status(CONFLICT + fault)
                self.assertEqual(('unknown', 'unknown', '', ''), (s['state'], s['health_state'], s['supervisor_pid'], s['pid']))
                self.assertFalse(s['healthy'] or s['live_listener_known'])

    def test_public_health_is_four_valued_and_uses_a_single_deadline(self):
        for fault, state in (('', 'passed'), ('HTTP_RC=1', 'failed'), ('HTTP_RC=3', 'unknown'), ('rm "$READYF"', 'unknown')):
            with self.subTest(fault=fault):
                trace, s = self.status(RUNNING + 'echo 100 > "$D/clock"; ' + fault)
                self.assertEqual((state, state == 'passed'), (s['health_state'], s['healthy']))
                self.assertEqual(('0.0.0.0', '192.0.2.8', 'chroot'), (s['live_host'], s['lan_ip'], s['mode']))
                probes = [line for line in trace if line.startswith('health ')]
                self.assertEqual([] if 'READYF' in fault else ['health 2 6100 402 7'], probes)
                self.assertEqual(['listener 402 7 3065 0.0.0.0 6100', 'listener 402 7 3066 0.0.0.0 6100'],
                                 [line for line in trace if line.startswith('listener ')])

    def test_missing_panel_does_not_repeat_the_api_scan(self):
        trace, s = self.status(RUNNING + r'''
        gateway_owns_port() { trace "port $2"; if [ "$2" = 3066 ]; then return 3; fi; }
        ''')
        self.assertEqual(['port 3065', 'port 3066'], [x for x in trace if x.startswith('port ')])
        self.assertTrue(s['healthy'])
        self.assertFalse(s['live_listener_known'])
        self.assertEqual(('', ''), (s['live_host'], s['lan_ip']))

    def test_late_health_listener_or_metadata_revokes_entire_sample(self):
        for delay in ('health() { echo 6000 > "$D/clock"; }; gateway_owns_port() { nope late; }',
                      'gateway_owns_port() { must test "$2" = 3065; echo 6001 > "$D/clock"; }',
                      'core_version() { echo 6002 > "$D/clock"; echo 1.0.0; }',
                      'mono_ms() { return 1; }'):
            with self.subTest(delay=delay):
                _, s = self.status(RUNNING + r'''
                rollback_target() { nope rollback; }; status_backup_time() { nope backup; }
                status_plugins() { nope inventory; }; ip() { nope ip; }
                ''' + delay)
                self.assertEqual(('unknown', 'status_timeout', 'unknown'), (s['state'], s['state_reason'], s['health_state']))
                self.assertFalse(s['running'] or s['healthy'] or s['live_listener_known'])
                self.assertIsNone(s['plugins'])
                self.assertEqual(('', '', ''), (s['pid'], s['live_host'], s['lan_ip']))

    def test_timeout_after_candidate_selection_revokes_rollback_metadata(self):
        _, s = self.status(RUNNING + r'''
        rollback_target() { _rb_version=1.0.0; _rb_target=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; }
        status_backup_time() { echo 6001 > "$D/clock"; echo '2026-01-01 01:01:01'; }
        ''')
        self.assertEqual('status_timeout', s['state_reason'])
        self.assertEqual((False, '', '', ''), (s['has_previous'], s['previous_version'], s['rollback_target'], s['db_backup']))

    def test_stopped_scan_timeout_releases_lock_and_does_not_cache_a_quiet_result(self):
        trace, output = self.shell(r'''
        echo stopped > "$STATEF"; : > "$DBF"
        writer_fds_quiet() { echo 6001 > "$D/clock"; }
        cmd_status_json; must_not test -e "$D/held-core"
        writer_fds_quiet() { _quiet_reason=db_open; return 1; }
        must_not quiescent; must test "$_quiet_reason" = db_open
        ''')
        s = json.loads(output)
        self.assertEqual(('unknown', 'status_timeout'), (s['state'], s['state_reason']))
        self.assertEqual(['+core', '-core'], trace)
        self.assertEqual(6001, s['timing_ms']['observe'])

    def test_stopped_fast_path_and_json_escaping(self):
        trace, output = self.shell(r'''
        echo stopped > "$STATEF"; echo legacy > "$MODEF"
        ip() { nope ip; }; health() { nope health; }; gateway_owns_port() { nope listener; }
        tr() { trace "tr $*"; command tr "$@"; }
        cmd_status_json
        json_str 'a"b\c'; echo
        ''')
        s, escaped = map(json.loads, output.splitlines())
        self.assertEqual(('stopped', 'inactive', '', ''), (s['state'], s['health_state'], s['mode'], s['live_host']))
        self.assertEqual({'observe': 0, 'health': 0, 'listener': 0, 'total': 0, 'budget': 6000}, s['timing_ms'])
        self.assertEqual('a"b\\c', escaped)
        self.assertEqual(1, sum(row.startswith('tr -d ') for row in trace))

    def test_lan_ip_uses_only_the_confirmed_address_family(self):
        trace, output = self.shell(r'''
        ip() {
          trace "$1"
          echo '2: wlan0 inet6 fe80::1/64 scope link'
          echo '2: wlan0 inet6 2001:db8::2/64 scope global tentative'
          echo '2: wlan0 inet6 2001:db8::9/64 scope global'
          [ "$V4" != yes ] || echo '3: eth0 inet 192.0.2.8/24 scope global'
        }
        A2A_LIVE_KNOWN=true; A2A_LIVE_HOST=0.0.0.0; must test -z "$(lan_ip)"
        V4=yes; lan_ip; A2A_LIVE_HOST=::; lan_ip
        A2A_LIVE_HOST=192.0.2.17; lan_ip; A2A_LIVE_HOST=2001:db8::27; lan_ip
        A2A_LIVE_HOST=::1; must test -z "$(lan_ip)"
        A2A_LIVE_KNOWN=false; A2A_LIVE_HOST=0.0.0.0; must test -z "$(lan_ip)"
        ''')
        self.assertEqual(['-4', '-4', '-6'], trace)
        self.assertEqual(['192.0.2.8', '2001:db8::9', '192.0.2.17', '2001:db8::27'], output.splitlines())


if __name__ == '__main__':
    unittest.main()
