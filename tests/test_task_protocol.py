"""Exercise the production shell protocol in temp dirs, never source/run the ctl entry point."""
from pathlib import Path
import os
import subprocess
import tempfile
import time
import unittest

from fixture_shell import fixture_shell

SOURCE = (Path(__file__).resolve().parents[1] / 'module/agent2api-ctl').read_text()
BEGIN = SOURCE.index('UIOP=$RUND/uiop\n')
PROTOCOL = SOURCE[BEGIN:SOURCE.index('\ncase "$1" in\n  start)', BEGIN)]


def helper(name):
    start = SOURCE.index('\n' + name + '() {')
    first = SOURCE.index('\n', start + 1)
    end = first if SOURCE[start:first].rstrip().endswith('}') else SOURCE.index('\n}', first) + 2
    return SOURCE[start:end] + '\n'


MOCKS = '''
RUND=$BOX/run; SELF=$BOX/fake-action; A2A_BB=
mkdirs() { mkdir -p "$RUND"; }
now() { cat "$BOX/clock"; }
die() { echo "$*" >&2; exit 1; }
lock_take() { mkdir "$RUND/$1.mock-lock" 2>/dev/null; }
lock_drop() { rmdir "$RUND/$1.mock-lock"; }
lock_busy() { [ -d "$RUND/$1.mock-lock" ]; }
leave_app_cgroup() { : > "$BOX/escaped"; [ ! -e "$BOX/contained" ]; }
group_alive() { [ -e "$BOX/live-child" ]; }
is_ours() {
  if [ -f "$BOX/late-rc" ]; then command mv "$BOX/late-rc" "$UIOP/rc"; fi
  return 1
}
mv() {
  # Simulate termination exactly between archiving old and publishing new.
  if [ "$2" = "$UIOP" ] && [ -e "$BOX/crash" ]; then exit 91; fi
  if [ "$3" = "$UIOP.generation" ] && [ -e "$BOX/crash-at-commit" ]; then exit 92; fi
  command mv "$@"
}
tail() {
  if [ -e "$BOX/pause-poll" ]; then
    : > "$BOX/inside-tail"
    while [ -e "$BOX/pause-poll" ]; do sleep 0.01; done
  fi
  command tail "$@"
}
'''
DISPATCH = '''
uiop_launch() { printf '%s\\n' "$*" >> "$BOX/launches"; }
case "$1" in worker) shift; cmd_uiop_run "$@" ;; *) cmd_uiop "$@" ;; esac
'''
A, B, C = ('a' * 32, 'b' * 32, 'c' * 32)


class TaskProtocol(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.box = Path(tmp.name)
        self.harness = self.box / 'harness'
        self.harness.write_text(MOCKS + helper('atomic_record') + helper('bounded_uint') +
                                helper('select_session_launcher') + helper('log_copy_range') +
                                helper('log_read') + PROTOCOL + DISPATCH)
        (self.box / 'fake-action').write_text('printf "%s\\n" "$*" >> "$BOX/actions"\necho "result: $*"\n')
        self.slot = self.box / 'run/uiop'
        self.env = dict(BOX=str(self.box), PATH=os.defpath, LC_ALL='C')
        self.shell = fixture_shell(self.env)
        self.clock(1000)

    def clock(self, n):
        (self.box / 'clock').write_text(str(n) + '\n')

    def call(self, *args, rc=0):
        r = subprocess.run([*self.shell, self.harness, *args], env=self.env, capture_output=True, text=True, timeout=5)
        self.assertEqual(r.returncode, rc, (args, r.stdout, r.stderr))
        return r.stdout.strip()

    def submit(self, rid, base, *args):
        self.assertEqual(self.call('submit', rid, base, *args), 'V2 STARTED ' + rid)

    def actions(self, name='actions'):
        p = self.box / name
        return p.read_text().splitlines() if p.exists() else []

    def test_worker_claim_is_single_use_and_binds_full_argv(self):
        self.submit(A, '-', 'lan', 'on')
        self.submit(A, '-', 'lan', 'on')  # duplicate delivery: receipt, not replay
        self.call('submit', A, '-', 'lan', 'off', rc=3)
        self.call('submit', B, A, 'lan', 'off', rc=3)
        self.call('worker', A, 'lan', 'off', rc=1)
        self.call('worker', B, 'lan', 'on', rc=1)
        self.call('worker', A, 'lan', 'on')
        self.call('worker', A, 'lan', 'on', rc=1)
        self.assertEqual(self.actions('launches'), [A + ' lan on'])
        self.assertEqual(self.actions(), ['lan on'])
        self.assertEqual(self.call('status', A).splitlines(), ['V2 DONE ' + A + ' 0', 'lan on', '0', 'result: lan on'])

    def test_worker_leaves_the_manager_cgroup_first_and_reports_containment(self):
        self.submit(A, '-', 'lan', 'on')
        self.call('worker', A, 'lan', 'on')
        self.assertTrue((self.box / 'escaped').exists())
        self.assertEqual(self.call('status', A).splitlines()[3:], ['result: lan on'])
        (self.box / 'escaped').unlink()
        (self.box / 'contained').touch()
        self.submit(B, A, 'lan', 'off')
        self.call('worker', B, 'lan', 'off')
        self.assertTrue((self.box / 'escaped').exists())
        receipt = self.call('status', B).splitlines()
        self.assertEqual(receipt[:3], ['V2 DONE ' + B + ' 0', 'lan off', '0'])
        self.assertIn('未能把后台任务移出管理器的进程分组', receipt[3])
        self.assertEqual(receipt[4:], ['result: lan off'])
        # A repeated delivery may move itself, but never runs the action again.
        self.call('worker', B, 'lan', 'off', rc=1)
        self.assertEqual(self.actions(), ['lan on', 'lan off'])

    def test_stale_reader_clear_and_submit_cannot_consume_or_replay(self):
        self.submit(A, '-', 'update', 'v1.2.3'); self.call('worker', A, 'update', 'v1.2.3')
        self.submit(B, A, 'update', 'v1.2.4'); self.call('worker', B, 'update', 'v1.2.4')
        for verb in ('status', 'clear-if'):
            self.assertEqual(self.call(verb, A), 'V2 STALE ' + A)
        self.call('clear'); self.call('clear', A)  # even an old client's delayed clear
        self.assertEqual(self.call('poll', '120'), 'NONE')
        self.call('start', 'doctor', rc=3)
        receipt = self.call('status', B).splitlines()
        self.assertEqual(receipt[1], 'update v1.2.4')  # public task identity stays stable
        self.assertEqual(receipt[-1], 'result: update v1.2.4 --ui')  # admitted executor only
        self.assertEqual(self.actions(), ['update v1.2.3 --ui', 'update v1.2.4 --ui'])
        self.assertEqual(self.call('clear-if', B), 'V2 CLEARED ' + B)
        self.assertEqual(self.call('status'), 'V2 NONE ' + B)
        self.assertIn('result: update v1.2.4', self.call('status', B))  # discarded page can still finish
        self.call('submit', A, '-', 'update', 'v1.2.3', rc=3)
        self.submit(B, A, 'update', 'v1.2.4')
        self.assertEqual(len(self.actions('launches')), 2)

    def test_interrupted_publication_keeps_last_committed_result(self):
        self.submit(A, '-', 'restart'); self.call('worker', A, 'restart')
        before = self.call('status', A)
        (self.box / 'crash').touch()
        self.call('submit', B, A, 'check-update', rc=91)
        (self.slot.parent / 'uiop.mock-lock').rmdir()  # stand-in for dead owner reaping
        self.assertFalse(self.slot.exists())
        self.assertEqual(self.call('status'), before)
        self.assertEqual(self.call('status', B), 'V2 STALE ' + B)
        self.assertEqual(self.actions('launches'), [A + ' restart'])
        (self.box / 'crash').unlink()
        self.submit(C, A, 'stop')  # explicit new action, not the abandoned check
        self.assertFalse(list(self.slot.parent.glob('.uiop.??????')))
        self.assertNotIn(B + ' check-update', self.actions('launches'))

    def test_renamed_but_not_committed_is_not_a_task(self):
        self.submit(A, '-', 'start'); self.call('worker', A, 'start')
        (self.box / 'crash-at-commit').touch()
        self.call('submit', B, A, 'stop', rc=92)
        (self.slot.parent / 'uiop.mock-lock').rmdir()
        self.assertEqual((self.slot / 'id').read_text().strip(), B)
        self.assertEqual(self.call('status', B), 'V2 STALE ' + B)
        self.assertIn('result: start', self.call('status', A))
        self.call('worker', B, 'stop', rc=1)
        (self.box / 'crash-at-commit').unlink()
        self.submit(C, A, 'doctor')
        self.assertEqual(self.actions('launches'), [A + ' start', C + ' doctor'])

    def test_disappeared_committed_metadata_is_not_an_empty_slot(self):
        self.submit(A, '-', 'restart')
        self.slot.rename(self.box / 'missing-dir')
        self.assertEqual(self.call('status', A), 'V2 UNKNOWN ' + A)
        self.call('submit', A, '-', 'restart', rc=3)
        self.call('submit', B, A, 'restart', rc=3)
        self.call('clear-if', A, rc=3)
        self.assertEqual(self.actions('launches'), [A + ' restart'])

    def test_published_without_worker_expires_but_never_auto_runs(self):
        self.submit(A, '-', 'restart')
        self.clock(1006)
        self.assertTrue(self.call('status', A).startswith('V2 LOST ' + A))
        self.call('clear-if', A, rc=3)
        self.call('worker', A, 'restart', rc=1)
        self.submit(B, A, 'restart')
        self.call('worker', A, 'restart', rc=1)
        self.assertEqual(self.actions(), [])

    def test_long_single_line_cannot_swamp_a_pinned_receipt(self):
        self.submit(A, '-', 'doctor'); self.call('worker', A, 'doctor')
        original = b'old-prefix:' + b'x' * (512 * 1024) + b':last-line\n'
        (self.slot / 'out').write_bytes(original)
        reply = self.call('status', A)
        self.assertEqual(reply.splitlines()[:3], [f'V2 DONE {A} 0', 'doctor', '0'])
        self.assertNotIn('old-prefix', reply)
        self.assertIn('截断', reply)
        self.assertTrue(reply.endswith(':last-line'))
        self.assertLessEqual(len(reply.encode()), 256 * 1024 + 256)  # protocol header + notice
        self.assertEqual((self.slot / 'out').read_bytes(), original)
        self.assertEqual(self.actions(), ['doctor'])

    def test_pinned_receipt_preserves_the_last_120_lines_and_the_source(self):
        self.submit(A, '-', 'doctor'); self.call('worker', A, 'doctor')
        for count in (120, 121):
            with self.subTest(count=count):
                lines = [f'entry-{i}' for i in range(count)]
                original = '\n'.join(lines) + '\n'
                (self.slot / 'out').write_text(original)
                reply = self.call('status', A).splitlines()
                self.assertEqual(reply[:3], [f'V2 DONE {A} 0', 'doctor', '0'])
                self.assertEqual(len(reply), 123 + (count > 120))
                self.assertEqual('截断' in reply[3], count > 120)
                self.assertEqual(reply[-120:], lines[-120:])
                self.assertEqual((self.slot / 'out').read_text(), original)

    def test_reader_holds_lock_through_output(self):
        self.submit(A, '-', 'doctor'); self.call('worker', A, 'doctor')
        pause = self.box / 'pause-poll'; pause.touch()
        with subprocess.Popen([*self.shell, self.harness, 'status', A], env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as reader:
            try:
                end = time.monotonic() + 3
                while not (self.box / 'inside-tail').exists() and time.monotonic() < end:
                    time.sleep(.01)
                self.assertTrue((self.box / 'inside-tail').exists())
                self.assertEqual(self.call('submit', B, A, 'restart', rc=3), 'V2 BUSY ' + B)
                self.call('clear-if', A, rc=3)
            finally:
                pause.unlink()
            out, err = reader.communicate(timeout=3)
        self.assertEqual((reader.returncode, err), (0, ''))
        self.assertEqual(out.splitlines(), ['V2 DONE ' + A + ' 0', 'doctor', '0', 'result: doctor'])
        self.submit(B, A, 'restart')

    def test_torn_metadata_late_rc_and_orphaned_child(self):
        self.submit(A, '-', 'restart')
        self.clock(1010)
        (self.slot / 'pid').write_text('123\n')
        (self.box / 'live-child').touch()
        self.call('submit', B, A, 'start', rc=3)
        (self.box / 'live-child').unlink()
        (self.box / 'late-rc').write_text('2\n')  # publish during liveness check
        self.assertTrue(self.call('status', A).startswith('V2 DONE ' + A + ' 2\n'))
        (self.slot / 'cmd').unlink()
        self.assertEqual(self.call('status', A), 'V2 UNKNOWN ' + A)
        self.call('clear-if', A, rc=3); self.call('submit', B, A, 'start', rc=3)
        self.assertEqual(self.actions('launches'), [A + ' restart'])

    def test_legacy_start_and_poll_and_read_only_default_clear(self):
        self.assertEqual(self.call('start', 'lan', 'off'), 'STARTED')
        legacy = (self.slot / 'id').read_text().strip()
        self.assertEqual(len(legacy), 6)
        self.call('worker', legacy, 'lan', 'off')
        before = self.call('poll', '120')
        self.assertEqual(before.splitlines(), ['DONE 0', 'lan off', '0', 'result: lan off'])
        self.call('clear')
        self.assertEqual(self.call('poll', '120'), before)
        self.submit(B, legacy, 'lan', 'on'); self.call('worker', B, 'lan', 'on')
        self.call('clear'); self.assertEqual(self.call('poll'), 'NONE')
        self.assertIn('result: lan on', self.call('status', B))

    def test_only_fixed_operations_and_ids_reach_launcher(self):
        for args in [('set', 'key', 'value'), ('rollback',), ('rollback', '--force'), ('lan', 'on off'),
                     ('doctor', 'anything'), ('update', 'v1.2.3;bad'), ('update', '--auto')]:
            self.call('submit', A, '-', *args, rc=1)
            self.call('start', *args, rc=1)
        for verb in ('status', 'clear-if', 'submit'):
            self.call(verb, '../bad', rc=1)
        self.assertEqual(self.actions('launches'), [])


if __name__ == '__main__':
    unittest.main()
