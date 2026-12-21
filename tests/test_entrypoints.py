"""Exercise module entry scripts with a fake controller and private data only."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


MODULE = Path(__file__).resolve().parents[1] / 'module'
BB = os.environ.get('A2A_TEST_BUSYBOX')
SHELL = [BB, 'sh'] if BB else ['/bin/sh']
STUBS = r'''
getprop() { echo 1; }
sleep() { :; }
tail() { [ "${FAIL_TRIM:-0}" = 0 ] && command tail "$@"; }
sh() {
  [ "$1" -ef ./agent2api-ctl ] || return 96
  shift
  echo "$*" >> calls
  case "$1" in
    get) echo "${AUTO-1}"; return "${GET_RC:-0}" ;;
    is-running) return "${CHECK_RC:-1}" ;;
    start|stop) [ "$1" != start ] || [ "${A2A_BOOT_START:-}" != 1 ] || echo marked > boot-mark
             [ ! -f verbose ] || cat verbose; echo "$1 called"; return "${OP_RC:-0}" ;;
    status|desc) return "${STATUS_RC:-0}" ;;
    *) return 97 ;;
  esac
}
'''


class EntryRunner(unittest.TestCase):
    def entry(self, name, calls, *, rc=0, prefix='', **settings):
        # Both entry and installer fixtures use a private data tree and a fake ctl.
        source = (MODULE / name).read_text(encoding='utf-8')
        source = source.replace('/data/adb/agent2api', '"$TEST_DATA"').replace('/system/bin/log', './logcat')
        trace = self.base / 'calls'
        trace.write_bytes(b'')
        env = dict(PATH=os.defpath, LC_ALL='C', ASH_STANDALONE='1', TEST_DATA=str(self.data), **settings)
        result = subprocess.run([*SHELL, '-c', STUBS + source, prefix + name], cwd=self.base,
                                env=env, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, rc, (result.stdout, result.stderr))
        self.assertEqual(trace.read_text().splitlines(), calls)
        return result


class Entries(EntryRunner):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='a2a-entry-')
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.data = self.base / 'private'
        self.data.mkdir()
        self.ctl = self.base / 'agent2api-ctl'
        self.ctl.write_bytes(b'exit 96\n')

    def test_action_distinguishes_stopped_from_failed_query_and_keeps_operation_rc(self):
        self.entry('action.sh', ['is-running', 'start', 'status'], OP_RC='75', rc=75)
        self.entry('action.sh', ['is-running', 'stop', 'status'], CHECK_RC='0', prefix='./')
        self.entry('action.sh', ['is-running'], CHECK_RC='127', rc=127)

    def test_boot_requires_explicit_autostart(self):
        query = ['get A2A_AUTOSTART']
        self.entry('service.sh', query + ['desc'], AUTO='0')
        self.entry('service.sh', query, GET_RC='23', rc=23)
        for value in ('', 'invalid', '0\n1'):
            with self.subTest(value=value):
                self.entry('service.sh', query, AUTO=value, rc=1)
        self.assertFalse((self.data / 'logs').exists())

    def test_boot_starts_once_and_preserves_rc_even_without_a_log(self):
        calls = ['get A2A_AUTOSTART', 'start']
        log = self.data / 'logs/boot.log'
        self.entry('service.sh', calls, OP_RC='75', rc=75)
        self.assertTrue((self.base / 'boot-mark').is_file())
        self.assertIn('start exit=75', log.read_text())
        log.unlink()
        log.mkdir()
        self.entry('service.sh', calls, OP_RC='7', rc=7, prefix='./')

    def test_boot_log_is_bounded_without_retrying_start(self):
        log = self.data / 'logs/boot.log'
        log.parent.mkdir()
        log.write_bytes(b'old-entry\n' * 10000)
        self.entry('service.sh', ['get A2A_AUTOSTART', 'start'], OP_RC='9', rc=9)
        self.assertLessEqual(log.stat().st_size, 65536)
        self.assertIn('start exit=9', log.read_text())
        (self.base / 'verbose').write_bytes(b'x' * 90000)
        self.entry('service.sh', ['get A2A_AUTOSTART', 'start'])
        self.assertLessEqual(log.stat().st_size, 65536)
        self.assertIn('start exit=0', log.read_text())
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)

    def test_trim_failure_after_start_does_not_retry_or_change_exit_code(self):
        log = self.data / 'logs/boot.log'
        log.parent.mkdir()
        log.write_bytes(b'x' * 65536)
        result = self.entry('service.sh', ['get A2A_AUTOSTART', 'start'], FAIL_TRIM='1', OP_RC='7', rc=7)
        self.assertIn('无法限制', result.stderr.decode())
        self.assertFalse(list(log.parent.glob('.boot.log.*')))

    def test_uninstall_requires_successful_stop_and_explicit_purge(self):
        saved = self.data / 'saved'
        saved.write_bytes(b'keep')
        self.entry('uninstall.sh', ['stop'])
        self.assertEqual(saved.read_bytes(), b'keep')
        (self.data / '.purge-on-uninstall').touch()
        self.entry('uninstall.sh', ['stop'], OP_RC='5', rc=5)
        self.ctl.unlink()
        self.entry('uninstall.sh', [], rc=127)
        self.ctl.touch()
        self.entry('uninstall.sh', [], rc=127)
        self.assertEqual(saved.read_bytes(), b'keep')
        self.ctl.write_bytes(b'exit 96\n')
        self.entry('uninstall.sh', ['stop'], prefix='./')
        self.assertFalse(self.data.exists())

    @unittest.skipUnless(os.name == 'posix', 'needs Unix symlinks')
    def test_redirected_log_directory_and_purge_marker_are_not_used(self):
        (self.data / 'logs').symlink_to(self.base)
        self.entry('service.sh', ['get A2A_AUTOSTART', 'start'])
        self.assertFalse((self.base / 'boot.log').exists())
        (self.data / '.purge-on-uninstall').symlink_to(self.ctl)
        self.entry('uninstall.sh', ['stop'])
        self.assertTrue(self.data.is_dir())


@unittest.skipUnless(os.name == 'posix', 'installer fixture uses POSIX utilities')
class InstallLifecycle(EntryRunner):
    def setUp(self):
        import test_packaging
        self.fixture = test_packaging.Installer()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.base = self.fixture.root
        self.data = self.fixture.data

    def test_zero_free_space_is_not_an_unknown_reading(self):
        fixture = self.fixture
        script = fixture.script
        # Use the same manager, permission and loader doubles as the packaging tests.
        script.write_text("df() { echo 'data 999999 999999 0'; }\n" + script.read_text())
        self.assertIn('空闲不足', fixture.install())
        self.assertFalse(fixture.loader_called.exists())
        self.assertFalse(fixture.data.exists())

    def test_reinstall_preserves_in_progress_stop_request(self):
        marker = self.fixture.data / 'run/stop'
        marker.parent.mkdir(parents=True)
        marker.touch()
        self.fixture.install(ok=True)
        self.assertTrue(marker.exists())

    def test_successful_reinstall_clears_old_purge_decision_but_failed_install_does_not(self):
        fixture = self.fixture
        fixture.install(ok=True)
        marker = fixture.data / '.purge-on-uninstall'
        marker.touch()
        for failure in ('perm', 'chmod-0600'):
            with self.subTest(failure=failure):
                fixture.install(failure)
                self.assertTrue(marker.exists())
        output = fixture.install(ok=True)
        self.assertFalse(marker.exists())
        self.assertIn('废止上一次安装遗留的卸载清除决定', output)

    def test_failed_uninstall_then_reinstall_requires_fresh_purge_consent(self):
        self.fixture.install(ok=True)
        marker = self.data / '.purge-on-uninstall'
        marker.touch()
        self.entry('uninstall.sh', ['stop'], OP_RC='5', rc=5)
        self.assertTrue(marker.exists())
        self.fixture.install(ok=True)
        saved = self.data / 'home/new-data'
        saved.write_bytes(b'new after reinstall')
        self.entry('uninstall.sh', ['stop'])
        self.assertEqual(saved.read_bytes(), b'new after reinstall')
        marker.touch()
        self.entry('uninstall.sh', ['stop'])
        self.assertFalse(self.data.exists())

    def test_ui_hash_batch_calls_manager_applet_when_available(self):
        bb = self.fixture.base / 'data/adb/ksu/bin/busybox'
        bb.parent.mkdir(parents=True)
        bb.write_text('''#!/bin/sh
case "$1" in
  --list) printf '%s\\n' sha256sum unshare chroot mount ;;
  sha256sum) : > "$LOADER_CALLED.batch"; exec "$@" ;;
  *) exit 99 ;;
esac
''')
        bb.chmod(0o700)
        self.assertIn('缺少： setsid', self.fixture.install(ok=True))
        self.assertTrue(Path(str(self.fixture.loader_called) + '.batch').exists())

    def test_installer_attests_only_existing_bare_pid_files(self):
        fixture = self.fixture
        run = fixture.data / 'run'
        run.mkdir(parents=True)
        proc_boot = fixture.base / 'proc/sys/kernel/random/boot_id'
        proc_boot.parent.mkdir(parents=True)
        boot = 'abcdef01-2345-6789-abcd-0123456789ab'
        proc_boot.write_text(boot + '\n')
        legacy = run / 'gateway.pid'
        legacy.write_text('4321\n')
        modern = run / 'supervisor.pid'
        modern.write_text('4322 123456 ' + boot + '\n')
        self.assertIn('✅ 安装完成', fixture.install(ok=True))
        mark = Path(str(legacy) + '.legacy-boot')
        self.assertEqual(mark.read_text().split()[:2], [boot, '4321'])
        stat = subprocess.run(['stat', '-c', '%i:%s:%Y:%Z', str(legacy)],
                              capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(mark.read_text().split()[2], stat)
        self.assertFalse(modern.with_name(modern.name + '.legacy-boot').exists())
        first_attestation = mark.read_text()
        proc_boot.write_text('12345678-1234-5678-abcd-123456789abc\n')
        self.assertIn('✅ 安装完成', fixture.install(ok=True))
        self.assertEqual(mark.read_text(), first_attestation)
        legacy_live = run / 'launch.conf'
        legacy_live.write_text('0.0.0.0|3065|3065\n')
        self.assertIn('✅ 安装完成', fixture.install(ok=True))
        live_mark = Path(str(legacy_live) + '.legacy-boot')
        first_live_mark = live_mark.read_text()
        self.assertEqual(first_live_mark.split()[0], '12345678-1234-5678-abcd-123456789abc')
        self.assertEqual(' '.join(first_live_mark.split()[2:]), '0.0.0.0|3065|3065')
        self.assertIn('✅ 安装完成', fixture.install(ok=True))
        self.assertEqual(live_mark.read_text(), first_live_mark)
        legacy_live.write_text('127.0.0.1|3070|3071\n')
        self.assertIn('✅ 安装完成', fixture.install(ok=True))
        self.assertEqual(live_mark.read_text().split()[0], '12345678-1234-5678-abcd-123456789abc')
        self.assertEqual(' '.join(live_mark.read_text().split()[2:]), '127.0.0.1|3070|3071')
        # A later reinstall after reboot must preserve the pre-reboot
        # attestation; re-stamping it now would erase the only evidence that
        # this launch.conf was observed before the reboot.
        preserved = live_mark.read_text()
        proc_boot.write_text('abcdef01-2345-6789-abcd-0123456789ab\n')
        self.assertIn('✅ 安装完成', fixture.install(ok=True))
        self.assertEqual(live_mark.read_text(), preserved)

    def run_controller(self, body):
        from test_lifecycle import FUNCTIONS, MOD, PRE
        base = self.fixture.base
        script = FUNCTIONS.replace('$D/mock-data/', '$D/data/') + '\n' + PRE + body
        result = subprocess.run(SHELL, input=script, text=True, capture_output=True, timeout=15,
                                env=dict(PATH=os.defpath, LC_ALL='C', ASH_STANDALONE='1', D=str(base),
                                         P=str(base / 'proc'), MODDIR=str(MOD)), cwd=base)
        trace = (base / 'trace').read_text()
        self.assertEqual(result.returncode, 0, (trace, result.stderr))
        self.assertNotRegex(trace, r'(?m)^(ASSERT|FORBIDDEN|signal)')

    def test_upgrade_from_stopped_17_with_reused_ticker_and_leftover_listener(self):
        # v1.7 on_term removes supervisor/gateway PIDs but leaves launch.conf.
        fixture = self.fixture
        run = fixture.data / 'run'
        run.mkdir(parents=True)
        boot = fixture.base / 'proc/sys/kernel/random/boot_id'
        boot.parent.mkdir(parents=True)
        boot.write_text('abcdef01-2345-6789-abcd-0123456789ab\n')
        (run / 'state').write_text('stopped\n')
        (run / 'stop').touch()
        (run / 'ticker.pid').write_text('9554\n')
        (run / 'launch.conf').write_text('0.0.0.0|3065|3065\n')
        fixture.install(ok=True)
        self.run_controller(r'''
        proc 9554 765 101 101 S ThreadPoolForeg
        echo sentinel > "$DBF"; echo wal > "$DBF-wal"
        status_observe; must test "$_state" = unknown; must_not cmd_start
        must test -f "$STOPF"; must_not test -e "$SUPF"
        echo fedcba98-7654-3210-fedc-ba9876543210 > "$P/sys/kernel/random/boot_id"
        status_observe; must test "$_state" = stopped
        must test -f "$STOPF"; must test "$(cat "$LIVEF")" = '0.0.0.0|3065|3065'
        live_config_load ''; must test "$A2A_LIVE_KNOWN" = false
        ln -s "$DBF-wal" "$P/9554/fd/8"; must_not cmd_start; must test -f "$STOPF"
        rm "$P/9554/fd/8"
        start_detached() {
          must test -d "$D/held-lifecycle"; must_not test -d "$D/held-core"
          must_not test -e "$STOPF"; must admit_supervisor
        }
        wait_healthy() { must test "$(owned_ref "$SUPF")" = "$$ 20"; }
        must cmd_start; must test -s "$SUPF"; must_not test -e "$PIDF"
        must test "$(cat "$DBF")/$(cat "$DBF-wal")" = sentinel/wal
        ''')

    def test_reinstall_can_attest_v17_listener_after_marker_failure_then_reboot(self):
        fixture = self.fixture
        run = fixture.data / 'run'
        run.mkdir(parents=True)
        boot = fixture.base / 'proc/sys/kernel/random/boot_id'
        boot.parent.mkdir(parents=True)
        boot.write_text('abcdef01-2345-6789-abcd-0123456789ab\n')
        (run / 'state').write_text('stopped\n')
        live = run / 'launch.conf'
        live.write_text('0.0.0.0|3065|3066\n')

        failed = fixture.install(fail='legacy-launch-stat', ok=True)
        self.assertIn('未能登记跨重启核验线索', failed)
        mark = Path(str(live) + '.legacy-boot')
        self.assertFalse(mark.exists())
        self.run_controller(r'''
        status_observe; must test "$_state:$_state_reason" = unknown:legacy_listener
        must_not cmd_start
        echo fedcba98-7654-3210-fedc-ba9876543210 > "$P/sys/kernel/random/boot_id"
        status_observe; must test "$_state:$_state_reason" = unknown:legacy_listener
        must_not cmd_start
        ''')

        repair = fixture.install(ok=True)
        self.assertIn('已为现存监听记录登记跨重启核验线索', repair)
        self.assertTrue(mark.is_file())
        self.assertEqual(mark.read_text().split()[0], 'fedcba98-7654-3210-fedc-ba9876543210')
        self.run_controller(r'''
        echo fedcba98-7654-3210-fedc-ba9876543210 > "$P/sys/kernel/random/boot_id"
        status_observe; must test "$_state:$_state_reason" = unknown:legacy_listener
        echo 12345678-1234-5678-abcd-0123456789ab > "$P/sys/kernel/random/boot_id"
        status_observe; must test "$_state:$_state_reason" = stopped:
        must test "$(cat "$LIVEF")" = '0.0.0.0|3065|3066'
        must_not grep -q '^signal' "$D/trace"
        ''')

    def test_installed_records_with_reused_pids_and_open_wal(self):
        fixture = self.fixture
        run = fixture.data / 'run'
        run.mkdir(parents=True)
        boot = fixture.base / 'proc/sys/kernel/random/boot_id'
        boot.parent.mkdir(parents=True)
        boot.write_text('abcdef01-2345-6789-abcd-0123456789ab\n')
        for pid, role in enumerate(('supervisor', 'gateway', 'ticker'), 401):
            (run / (role + '.pid')).write_text(f'{pid}\n')
        fixture.install(ok=True)
        # Use the very same files and inodes, with simulated procfs and no real signals.
        self.run_controller(r'''
        for p in 401 402 403; do proc "$p" 777 "$p" "$p"; done
        must_not quiescent
        echo fedcba98-7654-3210-fedc-ba9876543210 > "$P/sys/kernel/random/boot_id"
        for f in "$SUPF" "$PIDF" "$TICKF"; do
          must read_pid_record "$f"; must test "$_rec_boot" = "$B"; must_not owned_ref "$f"
        done
        must quiescent
        : > "$DBF-wal"; ln -s "$DBF-wal" "$P/402/fd/8"; must_not quiescent
        rm "$P/402/fd/8"; must quiescent
        mv "$PIDF" "$D/old-pid"; echo 402 > "$PIDF"; must_not quiescent
        must_not grep -q '^signal' "$D/trace"
        ''')


if __name__ == '__main__':
    unittest.main()
