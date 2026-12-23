"""Cross-branch contracts in the assembled module, not Android end-to-end tests.

Import the controller's paths and definitions (including its real two source
statements), never its bootstrap/dispatcher. proc, clock, signals, HTTP, disk
capacity and sync are fixtures. The 'cores' are inert text; the DB family is
opaque test bytes, not a SQLite database. Never run a gateway or read device
config, logs, process identities or credentials.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from fixture_shell import fixture_shell

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / 'module'
SOURCE = (MOD / 'agent2api-ctl').read_text()
DEFS = SOURCE[SOURCE.index('DATA=/data/adb/agent2api'):SOURCE.rindex('\ncase "$1" in')]
DEFS = DEFS.replace('DATA=/data/adb/agent2api', 'DATA=$BOX/private', 1)
DEFS = re.sub(r'(?<![\w/])/(proc|sys|system|data)/', r'$BOX/\1/', DEFS)
BOOT = 'abcdef01-2345-6789-abcd-0123456789ab'
SETUP = r'''
set -e
umask 077
P=$BOX/proc; SELF=$BOX/ctl; BUNDLED=$BOX/v1; A2A_BB=; SUP_REF=
AGENT2API_HOST=0.0.0.0; AGENT2API_PROXY_PORT=3099; AGENT2API_PANEL_PORT=3100
A2A_LOG_MAX_KB=256; A2A_DB_BACKUP_MAX_MB=1024
mkdir -p "$RUND" "$HOMED" "$CORED" "$LOGD" "$TMPD" "$P/sys/kernel/random"
printf '%s\n' "$B" > "$P/sys/kernel/random/boot_id"
# In particular do not run the real sqlite tool, sync, network, action or launcher.
forbidden() { echo "unexpected operation: $1" > "$BOX/unexpected"; exit 95; }
sh() { forbidden sh; }; run_detached() { forbidden detach; }; registered_gateway() { forbidden gateway; }
launch_gateway() { forbidden launch; }; http_get() { forbidden download; }; db_sqlite() { return 1; }
kill() { echo "signal $*" >> "$BOX/trace"; }; wait() { forbidden wait; }; db_barrier() { :; }
load_env() { :; }; escape_cgroup() { :; }; wake_lock() { :; }; wake_unlock() { :; }; notify() { :; }
update_desc() { :; }; bin_version() { cat "${1%/*}/VERSION" 2>/dev/null || echo unknown; }
mono_ms() { cat "$BOX/clock"; }; now() { echo 1700000000; }; sleep() { echo 999999 > "$BOX/clock"; }
free_kb() { echo "${SPACE:-9000000}"; }; health() { [ "$HTTP" = yes ]; }; lan_ip() { echo 192.0.2.9; }
lock_take() { mkdir "$RUND/$1.held" 2>/dev/null; }; lock_drop() { rmdir "$RUND/$1.held"; }
lock_busy() { [ -d "$RUND/$1.held" ]; }
HTTP=yes; : > "$BOX/trace"; echo 0 > "$BOX/clock"
proc() { # pid birth session, optionally comm, ppid
  mkdir -p "$P/$1/fd"; printf '%s (%s) S %s %s %s 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 %s\n' \
    "$1" "${4:-fixture}" "${5:-1}" "$3" "$3" "$2" > "$P/$1/stat"; : > "$P/$1/cmdline"
}
proc 1 1 1 init 0; proc $$ 20 $$ sh; ln -s "$$" "$P/self"
rec() { printf '%s %s %s\n' "$2" "$3" "$B" > "$1"; }
# Verified supervisor and gateway from the same synthetic session.
online() {
  SUP_REF='401 9'; proc 401 9 401; rec "$SUPF" 401 9; proc 402 7 401; rec "$PIDF" 402 7
  printf '%s\n' "402 7 $B|127.0.0.2|3065|3066" > "$LIVEF"; echo running > "$STATEF"; rec "$READYF" 402 7
  mkdir -p "$P/402/net"
  printf '%s\n' '0: 0200007F:0BF9 00000000:0000 0A 0 0 0 0 0 37' '1: 0200007F:0BFA 00000000:0000 0A 0 0 0 0 0 38' > "$P/402/net/tcp"
  ln -sf 'socket:[37]' "$P/402/fd/7"; ln -sf 'socket:[38]' "$P/402/fd/8"
}
cores() {
  for v in 1 2; do
    d=$BOX/v$v; mkdir -p "$d/ui"; echo "fixture $v" > "$d/agent2api-server"; chmod 0700 "$d/agent2api-server"
    echo "v$v fixture" > "$d/ui/index.html"; echo "$v.0.0" > "$d/VERSION"; core_dir_seal "$d"
  done
  cp -R "$BOX/v1" "$GOOD"; cp -R "$GOOD" "$PREV"; cp -R "$GOOD" "$ACTIVE.old"; cp -R "$BOX/v2" "$ACTIVE"
  A=$(db_hash "$PREV/agent2api-server"); Z=$(db_hash "$ACTIVE/agent2api-server")
  printf prior > "$DBF"; backup_db_for "$A"; mv "$DBB.next" "$DBB"
  printf before > "$DBF"; backup_db_for "$Z"; printf displaced > "$DBF"
}
held() { test -d "$RUND/$1.held" || forbidden "outside-$1"; }
# Drain the entire reply before checking its header. A grep -q pipeline can
# close on the first line and kill the shell before it drops the fixture lock.
expect_status() {
  cmd_uiop status "$1" > "$BOX/status"
  [ ! -d "$RUND/uiop.held" ]
  IFS= read -r header < "$BOX/status"
  [ "$header" = "V2 $2 $1${3:+ $3}" ]
}
'''


class Integration(unittest.TestCase):
    def run_sh(self, body, real_env=False):
        with tempfile.TemporaryDirectory(prefix='a2a-join-') as td:
            env = dict(PATH=os.defpath, LC_ALL='C', MODDIR=str(MOD), BOX=td, B=BOOT, HOME=td, TMPDIR=td)
            setup = SETUP.replace('load_env() { :; }; ', '', 1) if real_env else SETUP
            # Invoke explicitly: no fall-through to a default command on the device.
            r = subprocess.run(fixture_shell(env), input=DEFS + '\n' + setup + '\n' + body,
                               text=True, capture_output=True, cwd=td, env=env, timeout=30)
            self.assertFalse((Path(td) / 'unexpected').exists(), r.stderr)
            self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
            return r.stdout

    def test_one_listener_observation_preserves_drift_and_previous_fields(self):
        s = json.loads(self.run_sh('online; cmd_status_json'))
        self.assertTrue(s['running'] and s['healthy'] and s['live_listener_known'])
        self.assertEqual((s['pid'], s['supervisor_pid'], s['live_url_host'], s['live_port'], s['live_panel_port']),
                         ('402', '401', '127.0.0.2', '3065', '3066'))
        self.assertTrue(s['lan'] and s['pending_restart'])
        self.assertFalse(s['live_lan'] or s['transaction_pending'])
        self.assertEqual((s['port'], s['panel_port']), ('3099', '3100'))

    def test_normal_newer_active_core_skips_initial_sync_but_unknown_version_falls_back(self):
        self.run_sh(r'''
        cores; lifecycle_core_take 0; _initial_sync=1
        sync_core() { forbidden unexpected-sync; }
        prepare_launch_core; test "$_initial_sync" = 0
        lifecycle_core_drop
        ''')
        out = self.run_sh(r'''
        cores; lifecycle_core_take 0; _initial_sync=1
        bin_version() { echo unknown; }
        supervisor_start_quiet() { echo fresh-writer-gate >> "$BOX/trace"; return 0; }
        sync_core() { echo sync-required >> "$BOX/trace"; return 0; }
        prepare_launch_core; grep -qx fresh-writer-gate "$BOX/trace"
        grep -qx sync-required "$BOX/trace"; lifecycle_core_drop
        ''')
        self.assertEqual(out, '')

    def test_startup_progress_requires_current_supervisor_marker_and_is_read_only(self):
        s = json.loads(self.run_sh(r'''
        proc 401 9 401; rec "$SUPF" 401 9; SUP_REF='401 9'; echo starting > "$STATEF"
        atomic_record "$STARTF" "$SUP_REF $B $(mono_ms)"; cmd_status_json
        '''))
        self.assertEqual((s['state'], s['state_reason'], s['startup_phase']),
                         ('unknown', 'supervisor_pending', 'preparing'))
        s = json.loads(self.run_sh(r'''
        proc 401 9 401; rec "$SUPF" 401 9; SUP_REF='401 9'; echo starting > "$STATEF"
        atomic_record "$STARTF" "999 8 $B $(mono_ms)"; cmd_status_json
        '''))
        self.assertEqual((s['state'], s['state_reason'], s['startup_phase']),
                         ('unknown', 'supervisor_pending', ''))
        s = json.loads(self.run_sh(r'''
        mkdir "$RUND/lifecycle.held"; cmd_status_json
        '''))
        self.assertEqual((s['state'], s['state_reason'], s['startup_phase']),
                         ('unknown', 'lifecycle_busy', 'handoff'))
        s = json.loads(self.run_sh(r'''
        online; rm -f "$READYF"; atomic_record "$STARTF" "$SUP_REF $B $(mono_ms)"
        health() { return 3; }; cmd_status_json
        '''))
        self.assertEqual((s['state'], s['running'], s['healthy'], s['health_state'], s['startup_phase']),
                         ('running', True, False, 'unknown', 'health'))

    def test_boot_request_reads_real_autostart_config_and_waits_for_bounded_config_lock(self):
        self.run_sh(r'''
        _boot_start=1; _before_stop=absent; CONFIG_BUSY=3
        lock_take() {
          local _waited=0
          if [ "$1" = config ]; then
            [ "$2" = 10 ] || forbidden wrong-config-lock-budget
            while [ "$CONFIG_BUSY" -gt 0 ] && [ "$_waited" -lt "$2" ]; do
              CONFIG_BUSY=$((CONFIG_BUSY-1)); _waited=$((_waited+1)); sleep 1
            done
            [ "$CONFIG_BUSY" = 0 ] || return 1
          fi
          case "$1" in lifecycle) [ ! -d "$RUND/core.held" ] || forbidden inverted ;; esac
          mkdir "$RUND/$1.held" 2>/dev/null || return 1; echo "+$1" >> "$BOX/trace"
        }
        boot_still_requested; test "$CONFIG_BUSY" = 0
        atomic_record "$ENVF" "A2A_AUTOSTART='0'"
        if boot_still_requested; then exit 80; fi
        test "$_boot_request_reason" = autostart_off
        atomic_record "$ENVF" "A2A_AUTOSTART='1'"
        boot_still_requested
        rm "$ENVF"; boot_still_requested
        test ! -d "$RUND/config.held"
        ''', real_env=True)

    def test_public_http_success_waits_for_the_supervisors_same_launch(self):
        for fault in ('rm "$READYF"', 'rec "$READYF" 402 8', 'rec "$READYF" 403 7',
                      'echo "402 7 00000000-0000-0000-0000-000000000001" > "$READYF"',
                      'echo torn >> "$READYF"', 'rm "$READYF"; ln -s "$PIDF" "$READYF"',
                      'health() { rm -f "$READYF"; return 0; }'):
            with self.subTest(fault=fault):
                s = json.loads(self.run_sh('online; ' + fault + '; cmd_status_json'))
                self.assertTrue(s['running'])
                self.assertFalse(s['healthy'])
        self.run_sh(r'''
        cores; online; rm "$READYF"; guard_first_launch "$Z"
        rc=0; wait_healthy 1 '' "$SUP_REF" || rc=$?; [ "$rc" = 75 ]; launch_unverified "$Z"
        echo 0 > "$BOX/clock"; mark_core_healthy "$Z"; rec "$READYF" 402 7
        wait_healthy 1 '' "$SUP_REF"; release_failed_launch "$Z" 1 23; core_was_healthy "$Z"
        ''')

    def test_listener_unknown_on_legacy_reuse_torn_or_replaced_evidence(self):
        for fault in ('rm "$LIVEF"', 'echo "0.0.0.0|3065|3066" > "$LIVEF"',
                      'echo "402 7 00000000-0000-0000-0000-000000000001|0.0.0.0|3065|3066" > "$LIVEF"',
                      'rec "$PIDF" 402 99; proc 402 99 401', 'proc 402 7 711', 'echo extra >> "$LIVEF"',
                      'echo "402 7 $B|0.0.0.0|3065|3066" > "$LIVEF"',
                      'echo "402 7 $B|0.0.0.0|65536|3066" > "$LIVEF"',
                      'echo "402 7 $B|:bad::1|3065|3066" > "$LIVEF"',
                      'mv "$LIVEF" "$BOX/record"; ln -s "$BOX/record" "$LIVEF"',
                      'health() { proc 402 99 401; rec "$PIDF" 402 99; return 0; }'):
            with self.subTest(fault=fault):
                s = json.loads(self.run_sh('online; ' + fault + '; cmd_status_json'))
                self.assertTrue(s['lan'])  # requested, not observed
                self.assertFalse(s['live_listener_known'] or s['live_lan'] or s['healthy'])

    def test_owned_http_api_does_not_attest_to_legacy_or_missing_panel(self):
        for change in ('rm "$P/402/fd/8"', 'rm "$LIVEF"; AGENT2API_HOST=127.0.0.2; AGENT2API_PROXY_PORT=3065'):
            with self.subTest(change=change):
                s = json.loads(self.run_sh('online; ' + change + '; cmd_status_json'))
                self.assertTrue(s['healthy'])
                self.assertFalse(s['live_listener_known'] or s['live_lan'])

    def test_wildcard_requires_real_wildcard_bind_and_ipv6_words_match(self):
        s = json.loads(self.run_sh(r'''
        online; echo "402 7 $B|::|3065|3065" > "$LIVEF"; : > "$P/402/net/tcp"
        echo '0: 00000000000000000000000000000000:0BF9 0:0000 0A 0 0 0 0 0 37' > "$P/402/net/tcp6"
        [ "$(bind_proc_addr 2001:db8::1)" = B80D0120000000000000000001000000 ]; AGENT2API_HOST=127.0.0.1
        cmd_status_json
        '''))
        self.assertTrue(s['live_listener_known'] and s['live_lan'] and s['pending_restart'])
        self.assertFalse(s['lan'])
        self.assertEqual(s['live_url_host'], '[::1]')

    def test_status_never_dumps_proxy_or_private_mirror_values(self):
        out = self.run_sh('online; A2A_HTTP_PROXY=https://fixture:private@fixture.invalid; '
                          'A2A_UPDATE_MIRROR=https://fixture.invalid/private/; cmd_status_json')
        s = json.loads(out)
        self.assertTrue(s['http_proxy_set'])
        self.assertNotIn('fixture.invalid', out)

    def test_orphan_writer_blocks_pid_publication_and_offline_status(self):
        s = json.loads(self.run_sh(r'''
        echo stale > "$DBF-wal"; proc 410 19 410; ln -s "$DBF-wal" "$P/410/fd/7"
        ! admit_supervisor || exit 80; [ ! -e "$SUPF" ]; ! cmd_start >/dev/null || exit 81
        cmd_status_json
        '''))
        self.assertFalse(s['running'])
        self.assertEqual((s['state'], s['state_reason']), ('unknown', 'db_open'))

    def test_unknown_status_has_reason_but_never_claims_live_listener(self):
        s = json.loads(self.run_sh(r'''
        online; echo transitional > "$STATEF"; cmd_status_json
        '''))
        self.assertEqual(s['state'], 'unknown')
        self.assertEqual(s['state_reason'], 'supervisor_pending')
        self.assertTrue(s['running'])
        self.assertFalse(s['healthy'] or s['live_listener_known'])
        self.assertEqual((s['live_url_host'], s['live_port'], s['live_panel_port']), ('', '', ''))
        self.assertEqual((s['port'], s['panel_port']), ('3099', '3100'))

    def test_text_status_does_not_reopen_a_listener_after_unknown(self):
        for change, reason in [('echo transitional > "$STATEF"', 'supervisor_pending'),
                               ('rm "$SUPF"', 'records')]:
            with self.subTest(reason=reason):
                text = self.run_sh('online; ' + change + '; health() { forbidden probe; }; cmd_status')
                self.assertIn('网关状态未知（' + reason + '）', text)
                self.assertNotIn('http://', text)
                self.assertNotIn('✅ 运行中', text)
        text = self.run_sh('online; cmd_status')
        self.assertIn('http://127.0.0.2:3065/v1', text)
        self.assertIn('http://127.0.0.2:3066/', text)

    def test_probe_cannot_keep_a_stale_running_state(self):
        for change in ('proc 402 99 401; rec "$PIDF" 402 99', 'rm "$SUPF"',
                       'echo transitional > "$STATEF"', 'touch "$STOPF"'):
            with self.subTest(change=change):
                setup = 'online; health() { ' + change + '; return 0; }; '
                s = json.loads(self.run_sh(setup + 'cmd_status_json'))
                self.assertEqual((s['state'], s['state_reason']), ('unknown', 'proc_changed'))
                self.assertFalse(s['running'] or s['healthy'] or s['live_listener_known'])
                self.assertEqual((s['supervisor_pid'], s['pid'], s['live_port'], s['live_url_host']), ('', '', '', ''))
                text = self.run_sh(setup + 'cmd_status')
                self.assertIn('网关状态未知（proc_changed）', text)
                self.assertNotIn('http://', text)

    def test_description_needs_a_confirmed_launch(self):
        self.assertIn('http://127.0.0.2:3065/v1', self.run_sh('online; desc_running'))
        for fault in ('echo transitional > "$STATEF"', 'rm "$READYF"', 'rm "$SUPF"',
                      'proc 402 7 711', 'touch "$STOPF"'):
            with self.subTest(fault=fault):
                desc = self.run_sh('online; ' + fault + '; desc_running')
                self.assertIn('未确认', desc)
                self.assertNotIn('http://', desc)
                self.assertNotIn('✅ 运行中', desc)

    def test_marker_only_cleanup_blocks_sync_backup_and_launch(self):
        # Neither old outer flag exists. An ambiguous legacy restore/failed DONE
        # cleanup must win over the incomplete-active fallback on EVERY boot.
        self.run_sh(r'''
        mkdir -p "$STAGE/core" "$HOMED/.db-restore"; echo bad > "$STAGE/core/.db-restore-for"
        sync_core() { forbidden sync_core; }; core_active_recover() { forbidden recover; }
        backup_db_for() { forbidden backup; }; start_ticker() { :; }; sup_nap() { touch "$STOPF"; }
        cmd_supervise; [ ! -e "$PIDF" ]; [ -f "$STAGE/core/.db-restore-for" ]; [ -d "$HOMED/.db-restore" ]
        ''')

    def test_supervisor_resumes_done_cleanup_without_replaying_restore(self):
        self.run_sh(r'''
        cores; mkdir "$STAGE"; cp -R "$PREV" "$STAGE/core"; db_begin_restore "$Z" "$STAGE/core"
        # Interrupt immediately AFTER durable DONE, before archiving the before-image.
        mv() { [ "$1" != "$HOMED/.db-restore" ] && command mv "$@"; }
        ! finish_pending_transaction || exit 80; grep -q '^db2 done ' "$PENDDB"; unset -f mv
        printf postcommit > "$DBF"; sync_core() { forbidden initial-sync; }; start_ticker() { :; }
        backup_db_for() { held core; ! pending_transaction_present || forbidden early-backup
          [ "$1" = "$A" ] && [ "$(cat "$DBF")" = postcommit ] || forbidden replay
          touch "$BOX/after-cleanup" "$STOPF"; return 1; }
        sup_nap() { touch "$STOPF"; }; cmd_supervise
        [ -f "$BOX/after-cleanup" ]; [ ! -e "$PENDDB" ]; [ ! -e "$PIDF" ]; [ "$(cat "$DBF")" = postcommit ]
        ''')

    def test_writer_appearing_after_admission_blocks_transaction_consumer(self):
        self.run_sh(r'''
        echo unresolved > "$PENDDB"; start_ticker() { :; }; sup_nap() { touch "$STOPF"; }
        escape_cgroup() { : > "$DBF"; proc 410 19 410; ln -s "$DBF" "$P/410/fd/4"; }
        finish_pending_transaction() { forbidden consume; }; sync_core() { forbidden sync_core; }
        ! cmd_supervise || exit 80; [ -s "$SUPF" ]; [ "$(cat "$PENDDB")" = unresolved ]; [ ! -e "$PIDF" ]
        ''')

    def test_writer_at_end_of_backup_blocks_pid_overwrite_and_launch(self):
        self.run_sh(r'''
        cores; sync_core() { held core; }; start_ticker() { :; }; sup_nap() { touch "$STOPF"; }
        A2A_KEEP_AWAKE=1; wake_lock() { echo acquire >> "$BOX/wake"; }; wake_unlock() { echo release >> "$BOX/wake"; }
        write_etc() { held core; proc 420 7 499; rec "$PIDF" 420 7; ln -s "$DBF" "$P/420/fd/5"; }
        log_begin_launch() { echo fixture; }; trim_logs() { :; }
        ! cmd_supervise || exit 80; [ "$(cat "$PIDF")" = "420 7 $B" ]; [ ! -e "$LIVEF" ]
        [ "$(cat "$BOX/wake")" = 'acquire
release' ]
        [ "$(cat "$DBB.next/agent2api.db")" = before ]
        ''')

    def test_automatic_restore_checks_writers_then_uses_db2_commit(self):
        self.run_sh(r'''
        cores; admit_supervisor; proc 409 8 $$; ! auto_rollback fixture || exit 80
        [ ! -e "$PENDDB" ]; [ ! -e "$BLOCKF" ]; [ "$(cat "$DBF")" = displaced ]; rm -rf "$P/409"
        mv() { case "${3:-}" in "$DBF"|"$PENDDB") held core;; esac; command mv "$@"; }
        auto_rollback fixture; [ "$(core_version)" = 1.0.0 ]; [ "$(cat "$DBF")" = before ]
        set -- "$HOMED"/.db-replaced.*; [ "$#" = 1 ]; [ "$(cat "$1/agent2api.db")" = displaced ]
        ! pending_transaction_present || exit 80; [ "$(cat "$DBB/agent2api.db")" = prior ]; [ -d "$DBB.next" ]
        ''')

    def test_manual_online_publishes_intent_not_local_restore_or_second_restart(self):
        self.run_sh(r'''
        cores; online; HTTP=no
        (cmd_rollback --with-db) && exit 80; [ "$?" = 75 ]; [ ! -e "$PENDF" ]; grep -q '^db2 intent stage ' "$PENDDB"
        [ "$(core_version)" = 2.0.0 ]; [ "$(cat "$DBF")" = displaced ]; [ ! -d "$HOMED/.db-restore" ]
        [ "$(cat "$BOX/trace")" = 'signal -TERM 402
signal -USR1 401' ]; for l in update lifecycle core; do [ ! -d "$RUND/$l.held" ]; done
        ''')

    def test_manual_offline_checks_restore_peak_before_switch_and_holds_both_locks(self):
        self.run_sh(r'''
        cores; SPACE=204802; (cmd_rollback --with-db) && exit 80; [ "$?" = 1 ]
        [ "$(core_version)" = 2.0.0 ]; [ ! -e "$PENDDB" ]; [ "$(cat "$DBF")" = displaced ]; unset SPACE
        mv() { case "${3:-}" in "$DBF"|"$PENDDB") held lifecycle; held core;; esac; command mv "$@"; }
        (cmd_rollback --with-db); [ "$(core_version)" = 1.0.0 ]; [ "$(cat "$DBF")" = before ]; ! pending_transaction_present
        ''')

    def test_backup_display_selects_active_candidate_without_exposing_data(self):
        s = json.loads(self.run_sh(r'''
        cores; echo '2025-01-01 00:00:00' > "$DBB/.time"; echo '2025-02-02 12:01:02' > "$DBB.next/.time"
        echo private > "$ENVF"; ln -s "$ENVF" "$BLOCKF"; cmd_status_json
        '''))
        self.assertEqual(s['db_backup'], '2025-02-02 12:01:02')
        self.assertEqual(s['blocked'], '')
        self.assertTrue(s['has_previous'])
        self.assertEqual((s['core_version'], s['previous_version']), ('2.0.0', '1.0.0'))
        self.assertRegex(s['rollback_target'], '^[0-9a-f]{64}$')

    def test_historical_health_foreign_http_and_reused_pid_cannot_retire_prior(self):
        self.run_sh(r'''
        cores; online; GWREF='402 7'; mkdir -p "$HEALTHD" "$P/402/net"; : > "$HEALTHD/$Z"
        # HTTP success from a foreign owner of the expected socket is not readiness.
        rm "$P/402/fd/7"; ln -s 'socket:[99]' "$P/402/fd/6"; snapshot_good "$Z" "$GWREF" || :; [ "$(cat "$DBB/agent2api.db")" = prior ]
        ln -s 'socket:[37]' "$P/402/fd/7"; HTTP=no; snapshot_good "$Z" "$GWREF" || :; [ -d "$DBB.next" ]
        HTTP=yes; echo pending > "$PENDDB"; ! snapshot_good "$Z" "$GWREF" || exit 80; rm "$PENDDB"
        health() { rec "$PIDF" 402 77; proc 402 77 401; return 0; }; snapshot_good "$Z" "$GWREF" || :
        [ "$(cat "$DBB/agent2api.db")" = prior ]; online; health() { held core; [ "$3" = "$GWREF" ]; }
        snapshot_good "$Z" "$GWREF"; [ ! -e "$DBB.next" ]; [ "$(cat "$DBB/agent2api.db")" = before ]
        ''')

    def test_generation_bound_executor_lease_even_after_wrapper_dies(self):
        self.run_sh(r'''
        id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; new=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
        mkdir "$UIOP"; echo "$id" > "$UIOP.generation"; echo "$id" > "$UIOP/id"
        echo restart > "$UIOP/cmd"; echo 1700000000 > "$UIOP/start"; : > "$UIOP/out"; : > "$UIOP/v2"; : > "$UIOP/guarded"
        echo 410 > "$UIOP/pid"; proc 410 99 410 unrelated; mkdir "$UIOP/action.held"
        uiop_launch() { forbidden replay; }; (cmd_uiop submit "$new" "$id" stop) && exit 80; [ "$?" = 3 ]
        expect_status "$id" RUNNING; rmdir "$UIOP/action.held"
        expect_status "$id" LOST; echo 75 > "$UIOP/rc"
        expect_status "$id" DONE 75; [ "$(cmd_uiop poll)" = NONE ]
        ''')

    def test_worker_lease_is_held_by_the_command_and_preserves_pending_75(self):
        self.run_sh(r'''
        id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; UIOP=$RUND/uiop; SELF=$BOX/inert-action
        cat > "$SELF" <<'ACTION'
[ -d "$PWD/action.held" ] && [ "$(cat id)" = aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa ] || exit 93
printf 'fixture pending\n'; exit 75
ACTION
        uiop_launch() { :; }; cmd_uiop submit "$id" - restart >/dev/null
        (cmd_uiop_run "$id" restart) || exit 81; expect_status "$id" DONE 75
        [ "$(cmd_uiop poll)" = NONE ]; [ "$(cat "$UIOP/out")" = 'fixture pending' ]
        ''')

    def test_app_cgroup_escape_reports_only_verified_containment(self):
        # Relocate every cgroup path, including the /acct and /dev/cpuset ones that
        # DEFS leaves alone, and replace SETUP's stub with the shipped wrapper.
        shipped = SOURCE[SOURCE.index('leave_app_cgroup() {'):SOURCE.index('\npreflight() {')]
        device = r'(?<![\w/])/(proc|sys|acct|dev/cpuset)/'
        shipped = re.sub(device, r'$BOX/\1/', shipped)
        self.assertIsNone(re.search(device, shipped))
        self.assertEqual(shipped.count('$BOX/'), 7)
        out = self.run_sh(shipped + r'''
        set +e
        mkdir -p "$BOX/sys/fs/cgroup" "$BOX/acct" "$BOX/dev/cpuset"
        : > "$BOX/sys/fs/cgroup/cgroup.procs"; : > "$BOX/acct/cgroup.procs"; : > "$BOX/dev/cpuset/cgroup.procs"
        echo '0::/' > "$P/$$/cgroup"; leave_app_cgroup; echo "root=$?"
        [ ! -s "$BOX/sys/fs/cgroup/cgroup.procs" ] && [ ! -s "$BOX/acct/cgroup.procs" ] || exit 81
        echo '0::/apps/uid_10388/pid_1' > "$P/$$/cgroup"
        echo /top-app > "$P/$$/cpuset"
        rc=0; leave_app_cgroup || rc=$?; echo "contained=$rc"
        for f in sys/fs/cgroup acct dev/cpuset; do [ "$(cat "$BOX/$f/cgroup.procs")" = "$$" ] || exit 82; done
        sup_log() { echo "log $*"; }; escape_cgroup; echo "escape=$?"
        rm "$P/$$/cgroup"; leave_app_cgroup; echo "unreadable=$?"
        exit 0
        ''')
        self.assertEqual([line for line in out.splitlines() if '=' in line or line.startswith('log ')],
                         ['root=0', 'contained=1', 'log ⚠️ 未能脱离 App 的 cgroup，关闭管理器可能连带停止网关',
                          'escape=0', 'unreadable=0'])

    def test_ui_update_policy_applied_only_by_the_admitted_worker(self):
        self.run_sh(r'''
        id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; SELF=$BOX/inert-action
        cat > "$SELF" <<'ACTION'
[ "$#" = 3 ] && [ "$*" = 'update v3.6.9 --ui' ] && [ "$(cat cmd)" = 'update v3.6.9' ] || exit 93
ACTION
        uiop_launch() { :; }; cmd_uiop submit "$id" - update v3.6.9 >/dev/null
        ! uiop_write_args update v3.6.9 --ui || exit 81
        (cmd_uiop_run "$id" update v3.6.9) || exit 82; expect_status "$id" DONE 0
        ''')

    def test_no_busybox_registered_ticker_rotates_without_install(self):
        self.run_sh(r'''
        online; MODDIR=$BOX/module; mkdir "$MODDIR"; ticks=0
        sleep() { ticks=$((ticks+1)); [ "$ticks" -le 10 ]; }; trim_logs() { echo rotate >> "$BOX/trace"; }
        auto_update_tick() { forbidden auto-update; }; cmd_stop() { forbidden stop; }
        cmd_ticker "$SUP_REF"; [ "$(cat "$BOX/trace")" = rotate ]; [ "$(cat "$TICKF")" = "$$ 20 $B" ]
        ''')

    def test_supervisor_connects_log_checkpoint_to_failure_after_reaping(self):
        # The two helpers have exhaustive byte/rotation tests. Check the seam:
        # production supervisor must pass THIS launch's returned checkpoint.
        loop = SOURCE[SOURCE.index('cmd_supervise() {'):SOURCE.index('auto_try_count() {')]
        parts = ['logcheckpoint=$(log_begin_launch "$logmarker")', 'guard_first_launch "$_cs"', 'registered_gateway "$_cs"',
                 'wait_candidate_health "$GW"', 'mark_core_healthy "$_cs"', 'atomic_record "$READYF"',
                 'snapshot_good "$_cs" "$GW $_gw_id"',
                 'if ! reap_gateway "$_cs" "$_ready_rc";', 'why=$(log_failure_reason "$logmarker" "$logcheckpoint")',
                 'if pending_transaction_present;']
        cursor = 0
        for part in parts:
            cursor = loop.index(part, cursor) + len(part)
        self.assertNotIn('logoff', loop)


if __name__ == '__main__':
    unittest.main()
