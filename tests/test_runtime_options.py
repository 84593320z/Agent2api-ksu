"""Offline controller tests: isolated user settings, dispatch doubles and log files."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path


MOD = Path(__file__).resolve().parents[1] / 'module'
SOURCE = (MOD / 'agent2api-ctl').read_text(encoding='utf-8')
DEFS = SOURCE[SOURCE.index('\nDATA=/data/adb/agent2api'):SOURCE.index('\ncase "$1" in\n  start)')]
DEFS = re.sub(r'(?<![\w/])/(data|system)/', r'$BOX/\1/', DEFS)
SETUP = r'''
umask 077
MODDIR=$BOX/module; SELF=$BOX/fake-ctl; DEFENV=$BOX/defaults
A2A_BB=; SUP_REF='401 9'
lock_take() { mkdir "$RUND/$1.fixture"; }; lock_drop() { rmdir "$RUND/$1.fixture"; }
run_detached() { printf '%s\n' "$*" >> "$BOX/launches"; }
has_applet() { return 1; }; now() { echo 1000; }; core_version() { echo 1.0.0; }
refresh_latest() { exit 96; }; notify() { exit 97; }
'''


class RuntimeOptions(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory(prefix='a2a-options-')
        self.addCleanup(box.cleanup)
        self.box = Path(box.name)
        self.data = self.box / 'data/adb/agent2api'
        self.envf = self.data / 'agent2api.env'
        for child in ('run', 'logs', 'core'):
            (self.data / child).mkdir(parents=True)
        (self.box / 'defaults').write_text('A2A_DNS="192.0.2.9 2001:db8::1"\n')
        self.shell = ['/bin/sh']
        self.env = dict(PATH=os.defpath, MODDIR=str(MOD), BOX=box.name, HOME=box.name, LC_ALL='C')
        if os.environ.get('A2A_TEST_BUSYBOX'):
            self.shell = [os.environ['A2A_TEST_BUSYBOX'], 'sh']
            self.env['ASH_STANDALONE'] = '1'

    def sh(self, body, rc=0, **env):
        result = subprocess.run(self.shell, input=DEFS + SETUP + '\n' + body, text=True,
                                capture_output=True, cwd=self.box, env={**self.env, **env}, timeout=15)
        self.assertEqual(result.returncode, rc, (result.stderr, result.stdout[:150]))
        return result

    def test_reset_removes_all_private_forms_and_reloads_defaults(self):
        keep = "# A2A_DNS=old\n\tA2A_DNS_EXTRA=keep\nAGENT2API_VERBOSE=1 # keep\n\n"
        self.envf.write_text(keep + " A2A_DNS=192.0.2.23\n\texport  A2A_DNS='192.0.2.33' # note")
        result = self.sh(r'''set -e
        show() { load_env; printf '%s|%s|%s\n' "$A2A_DNS" "$_DNS_DEFAULT" "$(dns_override)"; }
        show; cmd_set A2A_DNS 192.0.2.74 >/dev/null; show
        cmd_unset A2A_DNS >/dev/null; show
        ''')
        default = '192.0.2.9 2001:db8::1'
        self.assertEqual(result.stdout.splitlines(), [f'192.0.2.33|{default}|true',
                         f'192.0.2.74|{default}|true', f'{default}|{default}|false'])
        self.assertEqual(self.envf.read_text(), keep)
        self.assertEqual(self.envf.stat().st_mode & 0o777, 0o600)

    def test_default_value_is_still_an_override_and_snapshot_is_consistent(self):
        self.envf.write_text('  export A2A_DNS="192.0.2.9 2001:db8::1" # same\r\n')
        out = self.sh('dns_override; load_env; cmd_unset A2A_DNS >/dev/null; dns_override; '
                      'load_env; dns_override; A2A_DNS=other; dns_override').stdout
        self.assertEqual(out.splitlines(), ['null', 'true', 'false', 'true'])
        self.envf.write_text('A2A_DNS=  # empty')
        self.assertEqual(self.sh('load_env; dns_override; echo "$A2A_DNS"').stdout,
                         'true\n192.0.2.9 2001:db8::1\n')

    def test_literal_cli_round_trip_and_unrelated_unterminated_line(self):
        self.envf.write_text('AGENT2API_VERBOSE=1')
        value = r'  $HOME `x` $(x) # ; = " \x  '
        result = self.sh('cmd_set WORKBUDDY_FIX "$VALUE" >/dev/null; cmd_get WORKBUDDY_FIX', VALUE=value)
        self.assertEqual(result.stdout, value + '\n')
        self.assertTrue(self.envf.read_text().startswith('AGENT2API_VERBOSE=1\n'))

    def test_bad_line_reports_only_number_and_never_overwrites(self):
        for line in ('A2A_DNS=x AGENT2API_TEST=private', 'A2A_DNS="private$HOME"',
                     'A2A_DNS=private; true', "A2A_DNS='private", 'export A2A_AUTO_SUP=private',
                     'A2A_AUTO_TICK=private', 'A2A_BB=private', 'private=1'):
            for action in ('load_env', 'cmd_unset A2A_DNS', 'cmd_set AGENT2API_VERBOSE 1'):
                with self.subTest(line=line, action=action):
                    raw = 'A2A_DNS=192.0.2.23\n# fixture\n' + line
                    self.envf.write_text(raw)
                    r = self.sh(action, rc=1)
                    self.assertIn('第 3 行', r.stderr)
                    self.assertIn('手动', r.stderr)
                    self.assertNotIn('private', r.stderr + r.stdout)
                    self.assertEqual(self.envf.read_text(), raw)
                    self.assertFalse(list(self.data.glob('agent2api.env.tmp.*')))

    def test_generation_survives_real_tick_reload_and_update_child(self):
        self.envf.write_text("A2A_AUTO_UPDATE='1'\n")
        (self.data / 'run/latest.v2').write_text('v2.0.0 0 stable official-feed 999\n')
        (self.box / 'fake-ctl').write_text('echo "$*|$A2A_AUTO_SUP|$A2A_AUTO_TICK" > "$BOX/child"\n')
        self.sh('''owned_ref() { if [ "$1" = "$SUPF" ]; then echo '401 9'; else echo '402 10'; fi; }
                   auto_install_window() { return 0; }; load_env; auto_update_tick''',
                A2A_AUTO_SUP='401 9', A2A_AUTO_TICK='402 10')
        self.assertEqual((self.box / 'child').read_text(), 'update v2.0.0 --auto|401 9|402 10\n')
        self.sh('load_env; [ -z "${A2A_AUTO_SUP+x}${A2A_AUTO_TICK+x}" ]')
        for key in ('A2A_AUTO_SUP', 'A2A_AUTO_TICK'):
            self.sh(f'cmd_set {key} invalid', rc=1)

    def executable(self, name, script):
        path = self.box / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/sh\n' + script + '\n')
        path.chmod(0o700)
        return path

    def test_second_busybox_provides_setsid_for_all_three_roles(self):
        first = self.executable('data/adb/ksu/bin/busybox', 'echo sh; exit 0')
        second = self.executable('data/adb/ap/bin/busybox', r'''
        case "$1" in --list) echo setsid ;; setsid)
          if [ "$4" != -c ]; then echo "$*" > "$BOX/ui-launch"; fi ;; *) exit 2 ;; esac''')
        self.sh(r'''set -e; A2A_BB=$BOX/data/adb/ksu/bin/busybox
        start_detached; start_ticker
        cmd_uiop submit aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa - doctor; wait''')
        prefix = f'{second} setsid {first} sh {self.box}/fake-ctl'
        self.assertEqual((self.box / 'launches').read_text().splitlines(),
                         [prefix + ' _supervise', prefix + ' _ticker 401 9'])
        self.assertEqual((self.box / 'ui-launch').read_text(),
                         f'setsid {first} sh {self.box}/fake-ctl _uiop_run ' + 'a' * 32 + ' doctor\n')

    def test_listed_but_failing_applet_uses_system_fallback(self):
        first = self.executable('bb', '[ "$1" = --list ] && { echo setsid; exit 0; }; exit 7')
        system = self.executable('system/bin/setsid', '[ "$3" = -c ]')
        self.sh('A2A_BB=$BOX/bb; start_ticker')
        self.assertEqual((self.box / 'launches').read_text(),
                         f'{system} {first} sh {self.box}/fake-ctl _ticker 401 9\n')

    def test_missing_capability_rejects_before_ui_publication(self):
        self.executable('bb', 'echo sh')
        self.executable('system/bin/setsid', 'exit 7')
        result = self.sh(r'''A2A_BB=$BOX/bb
        start_detached && exit 80; start_ticker && exit 81
        cmd_uiop submit aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa - doctor''', rc=1)
        self.assertIn('setsid', result.stderr)
        self.assertIn('V2 REJECTED', result.stdout)
        self.assertFalse((self.data / 'run/uiop.generation').exists())
        self.assertFalse((self.box / 'launches').exists())

    def test_giant_utf8_line_and_tail_line_count(self):
        p = self.data / 'logs/gateway.log'
        p.write_text('prefix' + '字' * 120000 + 'end')
        out = self.sh('log_read "$LOG" 300').stdout
        self.assertLessEqual(len(out.encode()), 256 * 1024)
        self.assertIn('截断', out); self.assertTrue(out.endswith('end')); self.assertNotIn('prefix', out)
        p.write_text('1\n2\n3')
        self.assertEqual(self.sh('log_read "$LOG" 3').stdout, '1\n2\n3')
        lines = self.sh('log_read "$LOG" 2').stdout.splitlines()
        self.assertIn('截断', lines[0]); self.assertEqual(lines[1:], ['2', '3'])
        for arg in ('-1', '0', '501', '+5', 'bad'):
            self.sh(f'log_read "$LOG" {arg}', rc=1)
        self.sh('log_copy_range() { echo incomplete; return 1; }; log_read "$LOG" 2', rc=1)
        self.assertFalse(list((self.data / 'run').glob('.log-read.*')))

    def test_boot_rotation_and_blocked_version_notice(self):
        boot = self.data / 'logs/boot.log'
        boot.write_bytes(b'x' + b'a' * (256 * 1024))
        self.sh('A2A_LOG_MAX_KB=256; trim_logs')
        self.assertEqual(boot.stat().st_size, 0)
        self.assertEqual(boot.with_suffix('.log.1').read_bytes(), b'a' * (256 * 1024))
        (self.data / 'run/latest.v2').write_text('v2.0.0 0 stable official-feed 999\n')
        for blocked in ('2.0.0', '1.5.0', 'invalid'):
            (self.data / 'core/blocked').write_text(blocked + '\n')
            note = self.sh('load_env; newer_note').stdout
            self.assertEqual('可更新到 v2.0.0' in note, blocked == '1.5.0')
