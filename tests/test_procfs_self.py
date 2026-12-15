"""Exercise only our own Linux fd table, with an otherwise synthetic proc tree."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


CTL = (Path(__file__).resolve().parents[1] / 'module/agent2api-ctl').read_text(encoding='utf-8')
DEFS = (CTL[CTL.index('lock_read_stat() {'):CTL.index('valid_pid() {')] +
        CTL[CTL.index('writers_quiet() {'):CTL.index('# Keep a *non-signallable*')])
DEFS = DEFS.replace('/proc/', '$P/')
CHECK = r'''
set -e
umask 077
check() {
  P=$PWD/fixture-$1; DBF=$PWD/db-$1
  mkdir -p "$P/1/fd"; ln -s /proc/self "$P/self"
  echo '1 (init) S 0 1 1 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 1' > "$P/1/stat"
  lock_read_stat self; self=$_lock_pid
  ln -s "/proc/$self" "$P/$self"
  writers_quiet ''
  : > "$DBF"; writers_quiet ''
  for file in "$DBF" "$DBF-wal" "$DBF-shm" "$DBF-journal"; do
    : > "$file"; exec 7<"$file"
    rc=0; writers_quiet '' || rc=$?
    [ "$rc" = 1 ] || exit 71
    exec 7<&-; writers_quiet ''
  done
  # An unreadable/non-symlink entry in another process is still unknown.
  : > "$P/1/fd/3"; rc=0; writers_quiet '' || rc=$?; [ "$rc" = 3 ]
}
check main
(check child)
'''


@unittest.skipUnless(sys.platform == 'linux' and Path('/proc/self/fd').is_dir(), 'Linux procfs required')
class ProcfsSelf(unittest.TestCase):
    def test_directory_scan_does_not_hide_real_database_descriptors(self):
        for command in (['dash'], ['busybox', 'ash']):
            with self.subTest(shell=command), tempfile.TemporaryDirectory() as tmp:
                if not shutil.which(command[0]):
                    self.skipTest(command[0] + ' not installed')
                result = subprocess.run(command, cwd=tmp, input=DEFS + CHECK, text=True,
                                        env={'PATH': os.defpath, 'LC_ALL': 'C'},
                                        capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
