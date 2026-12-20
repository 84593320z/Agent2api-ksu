"""Offline regression tests. Import named sh functions, NEVER source either entry point.

All mutable paths and loader inputs are fixtures. No gateway/plugin execution,
mount, unshare, chroot, real DNS/HTTP, Android command, or root privilege needed.
Set A2A_TEST_BUSYBOX to a local BusyBox executable to test its standalone ash.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CTL = ROOT / 'module/agent2api-ctl'
LAUNCH = ROOT / 'module/libexec/launch.sh'
BB = os.environ.get('A2A_TEST_BUSYBOX')
SHELL = [BB, 'sh'] if BB else ['/bin/sh']


def functions(source, names):
    lines = source.read_text(encoding='utf-8').splitlines()
    found = []
    for name in names.split():
        start, = (i for i, line in enumerate(lines)
                  if re.match(rf'^{name}\(\)\s+\{{', line))
        end = start if lines[start].endswith('}') else lines.index('}', start + 1)
        found.extend(lines[start:end + 1])
    return '\n'.join(found) + '\n'


LOG_FUNCS = functions(CTL, 'alive is_ours lock_read_stat lock_owner_live lock_take lock_drop lock_busy '
                           'log_copy_range trim_log_tail trim_logs log_begin_launch log_launch_window log_failure_reason')
PROBE_FUNCS = functions(LAUNCH, 'probe_plugins probe_mount_count probe_diagnostics')
REPORT = functions(CTL, 'probe_report')
CAP = 256 * 1024  # smallest supported config
PORT = '网关启动失败：端口'
SCHEMA = '库 schema 版本'


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='a2a-diagnostics-')
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'HOME': tmp.name,
                    'D': tmp.name, 'RUND': str(self.d / 'run')}
        if BB:
            self.env['ASH_STANDALONE'] = '1'
        (self.d / 'run').mkdir()

    def sh(self, defs, body, *, rc=0, data='', **env):
        result = subprocess.run([*SHELL, '-c', defs + '\n' + body], cwd=self.d,
                                env={**self.env, **env}, input=data, encoding='utf-8',
                                capture_output=True, timeout=15)
        self.assertEqual(rc, result.returncode, (result.stdout, result.stderr))
        return result.stdout

    def file(self, name, contents, *, executable=False):
        p = self.d / name
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_bytes(contents if isinstance(contents, bytes) else contents.encode())
        if executable:
            p.chmod(0o700)
        return p


class Rotation(Fixture):
    def setUp(self):
        super().setUp()
        self.log = self.d / 'gateway.log'
        self.sup = self.d / 'supervisor.log'
        self.env.update(LOG=str(self.log), SUPLOG=str(self.sup), A2A_LOG_MAX_KB='256',
                        MARK='──── [fixture] 启动 Agent2API vfixture ────',
                        PORT=PORT, SCHEMA=SCHEMA)

    def test_live_append_descriptors_and_bounded_archives(self):
        for p in (self.log, self.sup):
            with p.open('wb') as f:
                f.seek(32 << 20)  # oversized sparse prefix, don't copy it
                f.write(p.name.encode())
        with self.log.open('ab', buffering=0) as gw, self.sup.open('ab', buffering=0) as sup:
            self.sh(LOG_FUNCS, 'gw_pid() { echo live; }; trim_logs')
            for p, stream in ((self.log, gw), (self.sup, sup)):
                self.assertEqual(p.stat().st_ino, os.fstat(stream.fileno()).st_ino)
                self.assertEqual(0, p.stat().st_size)
                archive = p.with_suffix('.log.1')
                self.assertEqual(CAP, archive.stat().st_size)
                self.assertEqual(p.name.encode().rjust(CAP, b'\0'), archive.read_bytes())
                stream.write(b'after\n')
                self.assertEqual(b'after\n', p.read_bytes())

    def test_old_archives_shrink_even_without_a_rotation(self):
        for p in (self.log, self.sup):
            self.file(p.name + '.1', b'old' + b'x' * CAP)
        self.file(self.log.name, b'q' * CAP)  # exactly the limit
        self.sh(LOG_FUNCS, 'trim_logs')
        self.assertEqual(b'q' * CAP, self.log.read_bytes())
        self.assertFalse(self.sup.exists())
        for p in (self.log, self.sup):
            self.assertEqual(b'x' * CAP, p.with_suffix('.log.1').read_bytes())

    def test_growth_during_copy_does_not_starve_rotation(self):
        self.file(self.log.name, b'a' * (CAP + 1))
        # Deterministically append AFTER every real snapshot and before re-stat.
        self.sh(LOG_FUNCS.replace('log_copy_range() {', 'copy_snapshot() {'), '''
log_copy_range() { copy_snapshot "$@" || return; printf x >> "$1"; echo pass >> "$D/passes"; }
trim_logs
''')
        self.assertEqual(2, len((self.d / 'passes').read_text().splitlines()))
        self.assertEqual(b'a' * (CAP - 1) + b'x', (self.d / 'gateway.log.1').read_bytes())
        self.assertEqual(0, self.log.stat().st_size)

    def test_replacement_at_publish_is_not_truncated(self):
        self.file(self.log.name, b'a' * (CAP + 1))
        self.sh(LOG_FUNCS, '''
mv() {
  if [ "$3" = "$LOG.1" ]; then
    command mv "$LOG" "$D/old-inode" && printf replacement > "$LOG" || return 1
  fi
  command mv "$@"
}
trim_logs
''')
        self.assertEqual(b'replacement', self.log.read_bytes())
        self.assertEqual(CAP, (self.d / 'gateway.log.1').stat().st_size)

    def test_short_copy_or_publish_error_preserves_both_logs(self):
        self.file(self.log.name, b'x' * (CAP + 1))
        self.file('gateway.log.1', 'previous')
        for fault in ('dd() { printf short; return 1; }', 'dd() { command dd "$@"; return 1; }',
                      'mv() { [ "$3" != "$LOG.1" ] && command mv "$@"; }'):
            with self.subTest(fault=fault):
                self.sh(LOG_FUNCS, fault + '\ntrim_logs', rc=1)
                self.assertEqual(CAP + 1, self.log.stat().st_size)
                self.assertEqual(b'previous', (self.d / 'gateway.log.1').read_bytes())
                self.assertFalse(list(self.d.glob('*.1.*')))
                self.assertFalse(list((self.d / 'run').iterdir()))

    def ticker(self, setup='', rc=0):
        # Keep locking, ownership checks and record publication real. Model two
        # session leaders instead of spawning them; the shell's $$ is just a label.
        admission = functions(CTL, 'valid_pid valid_boot_id read_pid_record owned_ref '
                                   'pid_identity_live record_quiet atomic_record cmd_ticker')
        return self.sh(LOG_FUNCS + admission, r'''
SUPF="$RUND/sup"; TICKF="$RUND/tick"; STOPF="$RUND/stop"; MODDIR="$D/module"; A2A_BB=
boot=00000000-0000-4000-8000-000000000001; sup=$(( $$ + 1 )); ref="$sup 101"
tick_record="$$ 202 $boot"; ticks=0
boot_id() { echo "$boot"; }
lock_read_stat() {
  case "$1" in
    "$sup")    _lock_pid=$sup; _lock_start=101; _lock_sid=$sup ;;
    self|"$$") _lock_pid=$$; _lock_start=202; _lock_sid=${ticker_sid:-$$} ;;
    *) return 1 ;;
  esac
  _lock_pg=$_lock_pid
}
sleep() {
  [ "$1" = 60 ] && [ "$(cat "$TICKF")" = "$tick_record" ] || exit 80
  [ "$ticks" -lt 10 ] || return 1
  ticks=$((ticks + 1))
}
load_env() { :; }; auto_update_tick() { exit 81; }; cmd_stop() { exit 82; }
sh() { exit 83; }; kill() { exit 84; }; sup_log() { exit 85; }
atomic_record "$SUPF" "$ref $boot" || exit 86
''' + setup + r'''
cmd_ticker "$ref" || exit $?
[ "$ticks" = 10 ] || exit 87
printf '%s\n' "$tick_record"
''', rc=rc)

    def test_no_busybox_ticker_only_rotates_logs(self):
        self.file(self.log.name, b'x' * (CAP + 1))
        expected = self.ticker()
        self.assertEqual(expected, (self.d / 'run/tick').read_text())  # retained for the next observer
        self.assertFalse((self.d / 'run/stop').exists())
        self.assertEqual(0, self.log.stat().st_size)
        self.assertEqual(b'x' * CAP, (self.d / 'gateway.log.1').read_bytes())

    def test_ticker_refuses_bad_registration_without_rotating(self):
        contents = b'x' * (CAP + 1)
        self.file(self.log.name, contents)
        for reason, setup in (
            ('missing supervisor', 'rm "$SUPF"'),
            ('wrong caller reference', 'ref="$sup 100"'),
            ('stale supervisor generation', 'ref="$sup 100"; atomic_record "$SUPF" "$ref $boot" || exit 86'),
            ('ticker not a session leader', 'ticker_sid=$sup'),
        ):
            with self.subTest(reason=reason):
                self.ticker(setup, rc=1)
                self.assertFalse((self.d / 'run/tick').exists())
                self.assertFalse((self.d / 'gateway.log.1').exists())
                self.assertEqual(contents, self.log.read_bytes())

    def test_exact_range_at_unaligned_edges(self):
        sample = bytes(range(251)) * 80
        self.file('sample', sample)
        for off, length in ((0, 0), (0, 8192), (4095, 4098), (1234, 12), (4096, 8195)):
            with self.subTest(off=off, length=length):
                self.sh(LOG_FUNCS, f'log_copy_range "$D/sample" {off} {length} > "$D/part"')
                self.assertEqual(sample[off:off + length], (self.d / 'part').read_bytes())

    def test_unmarked_truncate_or_reader_error_never_uses_an_old_archive(self):
        self.file('gateway.log.1', SCHEMA + '\n')
        self.file(self.log.name, 'old records\n' * 20)
        out = self.sh(LOG_FUNCS, '''set -e
id=$(log_begin_launch "$MARK")
printf 'short' > "$LOG"  # same inode but the launch boundary was lost
if log_failure_reason "$MARK" "$id"; then exit 20; fi
id=$(log_begin_launch "$MARK")
printf '%s\\n' "$PORT" >> "$LOG"
dd() { command dd "$@"; return 7; }  # even a full-length failed read is not evidence
if log_failure_reason "$MARK" "$id"; then exit 21; fi
''')
        self.assertEqual('', out)

    def test_failure_window_has_byte_limit_even_for_one_enormous_line(self):
        self.file('huge-line', SCHEMA.encode() + b'x' * (2 << 20) + PORT.encode())
        out = self.sh(LOG_FUNCS, '''set -e
id=$(log_begin_launch "$MARK")
cat "$D/huge-line" >> "$LOG"
log_launch_window "$id" "$D/window"
log_failure_reason "$MARK" "$id"
''')
        self.assertEqual(CAP, (self.d / 'window').stat().st_size)
        self.assertEqual('port\n', out)

    def test_only_published_archive_can_supply_a_reason(self):
        self.file('pad', b'x' * (CAP + 1))
        self.file('other', SCHEMA + '\n')
        out = self.sh(LOG_FUNCS, '''set -e
id=$(log_begin_launch "$MARK")
cat "$D/pad" >> "$LOG"; printf '%s\\n' "$PORT" >> "$LOG"; trim_logs
log_failure_reason "$MARK" "$id"
mv "$D/other" "$LOG.1"
if log_failure_reason "$MARK" "$id"; then exit 22; fi
''')
        self.assertEqual('port\n', out)

    def test_busy_trim_does_not_race_lock_owner(self):
        self.file(self.log.name, b'x' * (CAP + 1))
        self.sh(LOG_FUNCS, '''set -e
lock_take logs 0
(trim_logs)
[ "$(stat -c %s "$LOG")" = 262145 ]
lock_drop logs
trim_logs
''')
        self.assertEqual(0, self.log.stat().st_size)

    def test_launch_boundary_before_and_after_live_rotation(self):
        self.file('gateway.log.1', SCHEMA + '\n')
        # Old unterminated output close to the limit. The archive will contain
        # both launches; the active log after truncation is below the old offset.
        self.file(self.log.name, b'x' * (CAP - 70) + SCHEMA.encode())
        out = self.sh(LOG_FUNCS, '''set -e
id=$(log_begin_launch "$MARK")
printf '<%s>\n' "$(log_failure_reason "$MARK" "$id")"
printf '%s\n' "$PORT" >> "$LOG"
trim_logs
[ ! -s "$LOG" ]
log_failure_reason "$MARK" "$id"
printf '%s\n' "$SCHEMA" >> "$LOG"
log_failure_reason "$MARK" "$id"
id=$(log_begin_launch "$MARK")
printf '<%s>\n' "$(log_failure_reason "$MARK" "$id")"
''')
        self.assertEqual(['<>', 'port', 'schema', '<>'], out.splitlines())

    def test_repeated_rotations_marker_eviction_and_split_line(self):
        self.file('padding', b'x' * (CAP + 1) + b'\n')
        self.file('gateway.log.1', SCHEMA + '\n')
        out = self.sh(LOG_FUNCS, '''set -e
id=$(log_begin_launch "$MARK")
cat "$D/padding" >> "$LOG"; printf '网关启动失败：' >> "$LOG"
trim_logs
printf '端口\\n' >> "$LOG"
log_failure_reason "$MARK" "$id"
cat "$D/padding" >> "$LOG"; printf '%s\n' "$SCHEMA" >> "$LOG"
trim_logs
log_failure_reason "$MARK" "$id"
''')
        self.assertEqual(['port', 'schema'], out.splitlines())

    def test_clipped_live_tail_cannot_include_old_partial_archive(self):
        self.file('gateway.log.1', SCHEMA)  # no trailing newline
        self.file('many', 'line\n' * 350)
        out = self.sh(LOG_FUNCS, '''set -e
id=$(log_begin_launch "$MARK")
cat "$D/many" >> "$LOG"; printf '%s\n' "$PORT" >> "$LOG"
log_failure_reason "$MARK" "$id"
''')
        self.assertEqual('port\n', out)

    def test_missing_checkpoint_or_replaced_log_never_classifies_stale_errors(self):
        self.file('gateway.log.1', SCHEMA)
        out = self.sh(LOG_FUNCS, '''set -e
id=$(log_begin_launch "$MARK")
mv "$LOG" "$D/moved"; printf '%s\n' "$SCHEMA" > "$LOG"
if log_failure_reason "$MARK" "$id"; then exit 20; fi
if log_failure_reason "$MARK" ''; then exit 21; fi
''')
        self.assertEqual('', out)


# This busybox double understands only inventory, dependency listing through
# the fixture loader, and a canned DNS result. No privileged applet can run.
FAKE_BB = '''
bb() {
  case "$1:$#" in
    --list:1) [ "$DNS" != skip ] && echo nslookup; echo true ;;
    chroot:5)
      [ "$2" = "$R" ] || return 99
      if [ "$3:$4" = /lib/ld-linux-aarch64.so.1:--list ]; then
        "$LD" --library-path "$LIB" --list "$5"
      elif [ "$3:$4:$5" = "$A2A_BB:nslookup:api.github.com" ]; then [ "$DNS" = ok ]
      else return 99; fi ;;
    *) return 99 ;;
  esac
}
'''


class Probes(Fixture):
    def setUp(self):
        super().setUp()
        self.home = self.d / 'home'
        self.home.mkdir()
        ld = self.file('fixture-ld', '''#!/bin/sh
[ "$#: $1: $2: $3" = "4: --library-path: $LIB: --list" ] || exit 99
case "$(cat "$4")" in
  good) echo 'libfixture => /lib/libfixture' ;;
  missing) echo 'libfixture => not found' ;;  # even with status 0
  bad) echo 'wrong architecture' >&2; exit 42 ;;  # no "not found"
  silent-error) exit 17 ;;
  silent) exit 0 ;;
  *) exit 99 ;;
esac
''', executable=True)
        self.env.update(A2A_HOME=str(self.home), HOMED=str(self.home), LD=str(ld),
                        LIB=str(self.d / 'lib'), A2A_BB='fixture-bb', R='/fixture/root', DNS='skip')
        self.self_info = self.file('self.mountinfo',
            '10 1 0:3 / /fixture/root rw - tmpfs a2a-root rw\n'
            '11 10 0:4 / /fixture/root/data rw - ext4 /dev/fixture rw\n'
            '12 10 0:4 / /fixture/root-other rw - ext4 /dev/fixture rw\n')
        self.init_info = self.file('init.mountinfo', '1 0 0:4 / / rw shared:9 - ext4 /dev/fixture rw\n')
        self.env.update(SELF_INFO=str(self.self_info), INIT_INFO=str(self.init_info), CORE_OUT='libfixture => ok')

    def plugin(self, rel, content='good', executable=True):
        return self.file('home/plugins/' + rel, content, executable=executable)

    def probe(self, rc=0, **env):
        return self.sh(PROBE_FUNCS + FAKE_BB,
                       'probe_diagnostics "$CORE_OUT" "$SELF_INFO" "$INIT_INFO"', rc=rc, **env)

    def test_installed_artifacts_checked_individually(self):
        for name in ('good', 'bad', 'missing', 'silent-error', 'silent'):
            self.plugin('provider/v1/bin/' + name, name)
        self.plugin('provider/current/bin/ignored', 'bad')
        self.plugin('provider/v1/bin/notes', 'not a binary', executable=False)
        self.plugin('wasm/v2/plugin.wasm', b'\0asm\1\0\0\0', executable=False)
        self.plugin('wasm/v1/empty.wasm', b'', executable=False)
        self.file('home/runtimes/bun/v1/arm64/bun', 'bad', executable=True)
        out = self.probe(rc=1)
        for name in ('bad', 'missing', 'silent-error'):
            self.assertIn('PROBE_PLUGIN_FAIL provider/v1/bin/' + name + ' ', out)
        self.assertIn('PROBE_PLUGIN_UNKNOWN provider/v1/bin/silent ', out)
        self.assertIn('PROBE_PLUGIN_OK provider/v1/bin/good\n', out)
        self.assertIn('PROBE_PLUGIN_SKIP provider/v1/bin/notes ', out)
        self.assertIn('PROBE_PLUGIN_SKIP wasm/v2/plugin.wasm ', out)
        self.assertIn('PROBE_PLUGIN_FAIL wasm/v1/empty.wasm ', out)
        self.assertIn('PROBE_PLUGIN_FAIL runtimes/bun/v1/arm64/bun ', out)
        self.assertNotIn('ignored', out)
        self.assertNotIn('PROBE_OK', out.splitlines())

    def test_no_optional_plugins_or_dns_required(self):
        for dns, expected in [('skip', 'PROBE_DNS_SKIP'), ('offline', 'PROBE_DNS_FAIL'), ('ok', 'PROBE_DNS_OK')]:
            with self.subTest(dns=dns):
                lines = self.probe(DNS=dns).splitlines()
                self.assertTrue(any(s.startswith('PROBE_PLUGIN_SKIP ') for s in lines))
                for record in (expected, 'PROBE_MOUNTS 2', 'PROBE_NOLEAK', 'PROBE_OK'):
                    self.assertIn(record, lines)

    def test_leak_and_unobservable_mounts(self):
        for content in (None, '', 'truncated mountinfo\n', '1 0 0:2 / / rw - tmpfs a2a-root rw\n',
                        '3 1 0:2 / /fixture/root/data rw - ext4 /dev/fixture rw\n'):
            with self.subTest(content=content):
                if content is None:
                    self.init_info.unlink()
                else:
                    self.init_info.write_text(content)
                lines = self.probe(rc=1).splitlines()
                self.assertIn('PROBE_LEAK' if content and ' rw - ' in content else 'PROBE_LEAK_UNKNOWN', lines)
                self.assertNotIn('PROBE_NOLEAK', lines)
                self.assertNotIn('PROBE_OK', lines)
        self.assertIn('PROBE_MOUNTS_UNKNOWN', self.probe(rc=1, SELF_INFO=str(self.d / 'absent')))

    def test_private_mount_gate_requires_positive_evidence(self):
        for options, count in (('', 0), ('shared:7', 1), ('master:3 propagate_from:3', 2)):
            self.init_info.write_text(f'1 0 0:4 / / rw {options} - ext4 /dev/fixture rw\n')
            out = self.sh(PROBE_FUNCS, 'probe_mount_count "$INIT_INFO" / private')
            self.assertEqual(f'{count}\n', out)
        for blob in ('', 'partial', '3 1 0:4 / /data rw - ext4 /dev/fixture rw\n'):
            self.init_info.write_text(blob)
            self.sh(PROBE_FUNCS, 'probe_mount_count "$INIT_INFO" / private', rc=1)
            self.assertIn('PROBE_LEAK_UNKNOWN', self.probe(rc=1))

    def test_report_requires_each_result_including_explicit_skips(self):
        lines = self.probe().splitlines(keepends=True)
        for prefix in ('PROBE_CORE_OK', 'PROBE_PLUGIN_SKIP', 'PROBE_DNS_SKIP',
                       'PROBE_MOUNTS ', 'PROBE_NOLEAK', 'PROBE_OK'):
            with self.subTest(missing=prefix):
                self.sh(REPORT, 'probe_report 0', rc=1,
                        data=''.join(s for s in lines if not s.startswith(prefix)))
        for bad in ('0', '-1', 'unknown', '2 extra'):
            self.sh(REPORT, 'probe_report 0', rc=1,
                    data=''.join(lines).replace('PROBE_MOUNTS 2', 'PROBE_MOUNTS ' + bad))
        self.sh(REPORT, 'probe_report 0', rc=1, data=''.join(lines) + 'PROBE_FAIL\n')

    def test_silent_core_loader_is_not_success(self):
        out = self.probe(rc=1, CORE_OUT='  ')
        self.assertIn('PROBE_CORE_UNKNOWN', out)
        self.assertNotIn('PROBE_CORE_OK', out)
        self.assertNotIn('PROBE_OK', out.splitlines())

    def test_exact_records_and_child_status(self):
        clean = self.probe()
        self.sh(REPORT, 'probe_report 0', data=clean)
        self.sh(REPORT, 'probe_report 37', rc=37, data=clean)
        for incomplete in (clean.replace('PROBE_OK\n', '[launch] PROBE_OK\n'),
                           clean.replace('PROBE_NOLEAK\n', 'PROBE_LEAK_UNKNOWN\n'),
                           clean + 'PROBE_PLUGIN_FAIL fixture\n'):
            self.sh(REPORT, 'probe_report 0', rc=1, data=incomplete)
        self.plugin('provider/v1/bin/weird\nPROBE_LEAK', 'good')
        clean = self.probe()
        self.assertNotIn('PROBE_LEAK', clean.splitlines())
        self.sh(REPORT, 'probe_report 0', data=clean)

    def doctor(self, rc=0, **env):
        # cmd_probe_root real entry/function, fake launcher that emits our fixture
        # records and status; no top-level setup or actual unshare/launch.sh.
        bb = self.file('fixture-unshare', '''#!/bin/sh
[ "$1:$2:$3:$4:$5" = "unshare:-m:$A2A_BB:sh:$MODDIR/libexec/launch.sh" ] &&
  [ "$A2A_PROBE" = 1 ] && [ "$A2A_MODEF" = /dev/null ] || exit 99
[ "$A2A_BIN" = "$D/$CHECK_SLOT/agent2api-server" ] || exit 98
case "$A2A_ROOT" in "$RUND"/.probe.*/root) ;; *) exit 99 ;; esac
[ "$A2A_ETC_SRC" = "${A2A_ROOT%/*}/etc" ] && [ -s "$A2A_ETC_SRC/resolv.conf" ] || exit 99
mkdir "$A2A_ROOT" || exit 99
[ "$HOLD_ROOT" != 1 ] || printf keep > "$A2A_ROOT/keep"
cat "$D/protocol"; exit "$CHILD_RC"
''', executable=True)
        if not (self.d / 'protocol').exists():
            self.file('protocol', self.probe())
        slot = env.setdefault('CHECK_SLOT', 'active')
        self.file(f'{slot}/agent2api-server', env.pop('core', 'good'), executable=True)
        defs = functions(CTL, 'cmd_doctor cmd_probe_root probe_report doctor_loader ld_check doctor_plugins doctor_proxy_status '
                              'format_host panel_port live_pending_restart live_lan_enabled bind_scope')
        # Redirect the handful of absolute, read-only platform info paths in
        # the doctor banner too; none of this test depends on a device's state.
        defs = defs.replace('/proc/self/cgroup', '"$D/cgroup"').replace('/data/adb/', '"$D"/absent/')
        self.file('cgroup', 'fixture')
        self.env.update(A2A_BB=str(bb), MODDIR=str(self.d / 'module'), ACTIVE=str(self.d / 'active'),
                        CORED=str(self.d / 'active'), DATA=str(self.d), LOGD=str(self.d),
                        LOG=str(self.d / 'gateway.log'), ETCD=str(self.d / 'etc'),
                        GOOD=str(self.d / 'good'), PREV=str(self.d / 'prev'), BUNDLED=str(self.d / 'bundled'),
                        BLOCKF=str(self.d / 'block'), DBB=str(self.d / 'backup'), MODEF=str(self.d / 'mode'),
                        FORCEL=str(self.d / 'legacy'), CHILD_RC='0', AGENT2API_HOST='127.0.0.1', AGENT2API_PROXY_PORT='12345')
        doubles = '''
load_env() { :; }; mkdirs() { :; }
write_etc() { mkdir -p "$ETCD" && echo fixture > "$ETCD/resolv.conf" && echo "$ETCD" >> "$D/probe-paths"; }
prep_launch_env() { export A2A_ETC_SRC="$ETCD" A2A_BIN="$ACTIVE/agent2api-server"; }
readlink() { echo fixture-ns; }; isolation_blocker() { printf '%s' "$BLOCKER"; }
getprop() { :; }; page_size() { echo 4096; }; tz_posix() { :; }; free_kb() { echo 1024; }
core_version() { echo fixture; }; bin_version() { echo fixture; }; chan_name() { :; }
gw_pid() { exit 94; }; port_listening() { exit 95; }; lan_ip() { :; }; health() { exit 96; }
dl_mode() { echo "${CLIENT:-none}"; }; has_applet() { return 1; }; rollback_target() { return 1; }
status_snapshot() {
  [ -z "$observed" ] || exit 97; observed=1
  _state=stopped; _health_state=inactive; _last_mode=$LAST_MODE; _mode=; A2A_LIVE_KNOWN=false
  [ -n "$FIXTURE_GW" ] || return 0
  _state=running; _mode=chroot; _health_state=${HEALTH:-unknown}
  if [ "$CLIENT" = curl ] && [ -z "$HEALTH" ]; then _health_state=failed; fi
  A2A_LIVE_KNOWN=true; A2A_LIVE_HOST=::1; A2A_LIVE_PORT=3065; A2A_LIVE_PANEL_PORT=3066
}
'''
        return self.sh(defs + doubles, env.pop('entry', 'cmd_doctor'), rc=rc, **env)

    def test_probe_owns_its_etc_and_never_recursively_cleans_the_root(self):
        live = self.file('etc/resolv.conf', 'do not change')
        self.doctor(entry='cmd_probe_root')
        self.doctor(entry='cmd_probe_root', CHILD_RC='37', rc=37)
        self.assertEqual([], list((self.d / 'run').iterdir()))
        out = self.doctor(entry='cmd_probe_root', HOLD_ROOT='1', rc=1)
        dirs = [Path(s).parent for s in (self.d / 'probe-paths').read_text().splitlines()]
        self.assertEqual(3, len(set(dirs)))
        self.assertIn('未能安全清理', out)
        self.assertEqual('keep', (dirs[-1] / 'root/keep').read_text())
        self.assertEqual('do not change', live.read_text())

    def test_doctor_propagates_probe_rc_not_tail_status(self):
        plain, detail, token = 'recent output from the fixture gateway', 'private port detail', 'fixture-bearer-canary'
        self.file('gateway.log', f'{plain}\n{PORT}: {detail}; Authorization: Bearer {token}\n')
        clean = self.probe()
        for child_rc, record, rc, summary in (
            (37, '', 37, '隔离根自检进程退出码：37'),
            (0, 'PROBE_PLUGIN_FAIL a/v1/bin/plugin\n', 1, '插件/运行时检查失败：a/v1/bin/plugin'),
            (0, '', 0, '隔离根内加载器已解析内核依赖'),
        ):
            with self.subTest(child_rc=child_rc, record=record):
                self.file('protocol', clean + record)
                out = self.doctor(entry='cmd_doctor 2>&1', CHILD_RC=str(child_rc), rc=rc)
                self.assertIn(summary, out)
                self.assertIn('网关日志可在本机单独查看', out)
                for marker in (plain, detail, token):
                    self.assertNotIn(marker, out)  # neither raw lines nor just their credentials

    def test_doctor_optional_checks_and_no_recent_log(self):
        out = self.doctor(BLOCKER='fixture: no namespaces')
        self.assertIn('跳过隔离根', out)
        self.assertIn('健康检查：跳过', out)
        self.assertIn('无可读的网关日志', out)
        self.doctor(entry='cmd_probe_root', BLOCKER='fixture: no namespaces', rc=2)
        self.assertIn('没有 HTTP 客户端', self.doctor(FIXTURE_GW='fixture'))
        self.assertIn('健康检查：❌', self.doctor(FIXTURE_GW='fixture', CLIENT='curl', rc=1))

    def test_doctor_first_install_uses_bundled_core_in_both_checks(self):
        out = self.doctor(CHECK_SLOT='bundled')
        self.assertIn('活动内核未释放', out)
        self.assertIn('✅ 内核运行库', out)
        self.assertIn('隔离根内加载器已解析内核依赖', out)
        self.assertFalse((self.d / 'active/agent2api-server').exists())

    def test_doctor_separates_history_settings_live_bind_and_unknown_health(self):
        out = self.doctor(LAST_MODE='legacy')
        self.assertIn('上次模式记录：legacy', out)
        self.assertIn('当前运行方式：未运行', out)
        self.assertNotIn('当前运行方式：兼容模式', out)
        out = self.doctor(FIXTURE_GW='fixture', CLIENT='curl', HEALTH='unknown')
        self.assertIn('已保存监听：127.0.0.1:12345', out)
        self.assertIn('实际监听：[::1]:3065（面板 :3066）', out)
        self.assertIn('待重启生效', out)
        self.assertIn('健康检查：无法核实', out)
        self.assertNotIn('健康检查：❌', out)
        self.assertIn('健康检查：✅', self.doctor(FIXTURE_GW='fixture', CLIENT='curl', HEALTH='passed'))

    def test_doctor_host_loader_and_plugins(self):
        for content in ('bad', 'missing', 'silent-error', 'silent'):
            with self.subTest(core=content):
                self.assertNotIn('✅ 内核运行库', self.doctor(rc=1, core=content))
        self.plugin('a/v1/bin/bad', 'bad')
        self.plugin('a/v1/bin/good', 'good')
        self.plugin('a/v1/empty.wasm', b'', executable=False)
        self.plugin('a/v2/test.wasm', b'\0asm\1\0\0\0', executable=False)
        self.file('home/runtimes/bun/v1/arm64/bun', 'silent', executable=True)
        out = self.doctor(rc=1, BLOCKER='fixture: no namespaces')
        for text in ('❌ a/v1/bin/bad', '✅ a/v1/bin/good', '❌ a/v1/empty.wasm',
                     'ℹ️ a/v2/test.wasm', '⚠️ runtimes/bun/v1/arm64/bun'):
            self.assertIn(text, out)


class LaunchEnvironment(Fixture):
    def test_direct_and_configured_proxy_never_inherit_fallbacks(self):
        defs = functions(CTL, 'prep_launch_env doctor_proxy_status') + '''
gateway_ui_dir() { echo fixture; }; tz_posix() { :; }; readlink() { echo fixture; }
'''
        keys = 'HTTP_PROXY HTTPS_PROXY ALL_PROXY FTP_PROXY NO_PROXY'.split()
        inherited = {k: 'ambient' for key in keys for k in (key, key.lower())}
        for proxy in ('', 'socks5://fixture-secret@fixture.invalid'):
            out = self.sh(defs, 'prep_launch_env fixture; /usr/bin/env', A2A_HTTP_PROXY=proxy, **inherited)
            environment = dict(line.split('=', 1) for line in out.splitlines())
            expected = {'http_proxy': proxy, 'https_proxy': proxy, 'no_proxy': '127.0.0.1,localhost,::1'} if proxy else {}
            for k in inherited:
                self.assertEqual(expected.get(k.lower()), environment.get(k), k)
            status = self.sh(defs, 'doctor_proxy_status', A2A_HTTP_PROXY=proxy, **inherited)
            self.assertNotIn('fixture-secret', status)
            self.assertNotIn('ambient', status)
            if not proxy:
                self.assertIn('直连', status)

    def test_scripts_parse(self):
        for script in (CTL, LAUNCH):
            subprocess.run([*SHELL, '-n', str(script)], cwd=self.d, env=self.env, check=True)


if __name__ == '__main__':
    unittest.main()
