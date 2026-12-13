"""Offline ctl hash/tag compatibility. BUSYBOX=/path/to/busybox enables ash off PATH.

Only named function definitions run, in a private synthetic tree. Neither module
entry point, a bundled binary, the network, nor a real seal is used.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / 'module'
DASH = shutil.which('dash')
BUSYBOX = os.environ.get('BUSYBOX') or shutil.which('busybox')
spec = importlib.util.spec_from_file_location('verify_module', ROOT / 'scripts/verify-module.py')
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


def definition(source, name):
    """Extract one top-level shell function, with a brace or subshell body."""
    head = re.search(rf'^{name}\(\) ([{{(]).*$', source, re.MULTILINE)
    end = {'{': '}', '(': ')'}[head[1]]
    if head[0].endswith(end):  # one-line function
        return head[0]
    return source[head.start():source.index('\n' + end + '\n', head.end()) + 2]


ctl = (MODULE / 'agent2api-ctl').read_text()
DEFS = '\n'.join(definition(ctl, n) for n in ('sha_of', 'core_tree_sha', 'atomic_record', 'has_applet', 'bin_version',
                 'core_dir_valid', 'core_dir_seal', 'release_tag_valid', 'release_rows'))
DEFS += '\n' + definition((MODULE / 'customize.sh').read_text(), 'verify_bundled_core') + '\n'
GOOD = ('v3.6.1', 'v3.6.1-beta.1', 'v3.6.1-beta.12.2', 'v0.0.0', 'v7.99.99-beta.99.7')
BAD = ('', 'v', '3.6.1', 'V3.6.1', 'v8.0.0', 'v3.100.1', 'v3.6.100', 'v03.6.1',
       'v3.6.01', 'v3.6.1-beta', 'v3.6.1-beta.0', 'v3.6.1-beta.01', 'v3.6.1-beta.100',
       'v3.6.1-beta.1.0', 'v3.6.1-beta.1.8', 'v3.6.1-beta.1.1.1', 'v3.6.1-rc.1',
       'v3.6.1-alpha.1', 'v3.6.1+meta', 'v3.6.1/extra', 'v3.6.1 ', 'v3.6.1\nv3.6.2')

# A walk or applet may emit some or even *all* the right bytes and then fail.
# Never allow sort (or a retry with a weaker enumeration) to hide its status.
FAULTS = r'''
find() {
  phase=special
  for arg do
    case "$arg" in -print0) phase=paths ;; +|-quit) return 2 ;; esac
  done
  case "$FAULT:$phase" in
    special:special|no-print0:paths) return 2 ;;
    partial:paths) printf './index.html\0'; return 23 ;;
    empty:paths) return 0 ;;
  esac
  command find "$@" || return $?
  case "$FAULT:$phase" in
    full-then-error:paths) return 23 ;;
    vanished:paths) printf './vanished\0' ;;  # actual child sha256sum fails
  esac
}
xargs() {
  case "$FAULT" in no-xargs) return 2 ;; no-rows) return 0 ;; esac
  command xargs "$@"
}
sort() { command sort "$@" && [ "$FAULT" != sort ]; }
'''


class CompatChecks:
    bb = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='a2a-compat-')
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.module = self.base / 'mock module'
        self.core = self.module / 'core'
        self.seal = self.core / '.core-sha256'
        self.rundir = self.base / 'run'
        self.rundir.mkdir()
        ui = self.core / 'ui'
        (ui / '子 dir').mkdir(parents=True)
        for name, data in [('index.html', b'ui'), ('子 dir/"x\' y"', b'\0same'),
                           ('.hidden', b'\0same'), ('-n', b'\xff')]:
            (ui / name).write_bytes(data)
        (self.core / 'agent2api-server').write_bytes(b'inert\0\xff')
        (self.core / 'agent2api-server').chmod(0o700)  # only -x is tested
        (self.core / 'VERSION').write_bytes(b'3.6.1-beta.1\n')
        self.path = os.defpath
        if self.bb:
            # Test actual BusyBox applets even on builds without standalone ash.
            applets = self.base / 'applets'
            applets.mkdir()
            for applet in 'cat find grep head mktemp mv rm sed stat strings sha256sum sort tr wc xargs awk'.split():
                (applets / applet).symlink_to(Path(self.bb).resolve())
            self.path = str(applets)

    def shell(self, code, *args, rc=0, stdin='', **env):
        cmd = [self.bb, 'ash'] if self.bb else [DASH]
        settings = dict(PATH=self.path, LC_ALL='C', HOME=str(self.base), RUND=str(self.rundir),
                        MODPATH=str(self.module), CORE=str(self.core), A2A_BB=self.bb or '',
                        ASH_STANDALONE='1', MODDIR=str(MODULE), UPSTREAM='example/core', ASSET='fixture.tgz')
        r = subprocess.run([*cmd, '-c', DEFS + code, 'fixture', *args], cwd=self.base,
                           env={**settings, **env}, input=stdin, text=True, capture_output=True, timeout=10)
        self.assertEqual(r.returncode, rc, (code, r.stdout, r.stderr))
        self.assertEqual(list(self.rundir.iterdir()), [], 'left hash scratch behind')
        return r.stdout

    def expected(self):
        return verifier.core_tree_sha({n: verifier.file_sha(p) for n, p in verifier.tree_files(self.module).items()})

    def test_tags_match_existing_release_json_policy(self):
        tags = GOOD + BAD
        rows = self.shell('for tag do if release_tag_valid "$tag"; then echo yes; else echo no; fi; done', *tags)
        self.assertEqual(rows.splitlines(), ['yes'] * len(GOOD) + ['no'] * len(BAD))
        # Test the actual AWK filter on a local response, not a duplicate regex.
        releases = [dict(tag_name=t, draft=False, prerelease='-beta.' in t, assets=[dict(
            name='fixture.tgz', size=1, browser_download_url=f'https://github.com/example/core/releases/download/{t}/fixture.tgz'
        )]) for t in tags]
        rows = self.shell('release_rows github', stdin=json.dumps(releases))
        self.assertEqual(rows.splitlines(), [f"{t} {int('-beta.' in t)}" for t in GOOD])

    def test_bin_version_distinguishes_prefixes_and_replaced_files(self):
        binary = self.core / 'agent2api-server'
        cache = self.core / '.a2a-version'
        hint = self.core / 'VERSION'
        read = 'bin_version "$CORE/agent2api-server"'
        hint.write_text('3.6.1\n')
        binary.write_bytes(b'\0agent2api/3.6.10streamcommand\0')
        self.assertEqual(self.shell(read), '3.6.10\n')
        hint.unlink()
        swap = self.core / 'replacement'
        swap.write_bytes(b'\0agent2api/3.6.11streamcommand\0')
        os.utime(swap, (binary.stat().st_mtime,) * 2)
        swap.replace(binary)
        self.assertEqual(self.shell(read), '3.6.11\n')
        cache.write_text(cache.read_text().splitlines()[0] + '\n')
        self.assertEqual(self.shell(read), '3.6.11\n')
        hint.write_text('3.6.12\n')
        binary.write_bytes(b'\0agent2api/3.6.12-beta.2\0W/"3.6.12-beta.2-xyz\0')
        self.assertEqual(self.shell(read), '3.6.12-beta.2\n')
        self.assertEqual(self.shell('has_applet() { return 1; }; command() { return 1; }; ' + read), '3.6.12-beta.2\n')

    def test_download_verification_requires_an_embedded_version(self):
        read = 'bin_version "$CORE/agent2api-server"'
        binary = self.core / 'agent2api-server'
        self.assertEqual(self.shell(read), '3.6.1-beta.1\n')  # legacy display hint
        self.assertEqual(self.shell(read + ' verify'), 'unknown\n')
        binary.write_bytes(b'\0agent2api/3.6.1-beta.1\0')
        self.assertEqual(self.shell(read), '3.6.1-beta.1\n')
        stamp = binary.stat().st_mtime_ns
        binary.write_bytes(b'\0agent2api/3.6.1-beta.2\0')
        os.utime(binary, ns=(stamp, stamp))
        self.assertEqual(self.shell(read + ' verify'), '3.6.1-beta.2\n')

    def test_sha_of_never_publishes_failed_or_empty_digest(self):
        self.assertEqual(self.shell('sha_of "$CORE/missing"', rc=1), '')
        for stub in ('command sha256sum "$@"; return 23', ':', 'echo invalid'):
            with self.subTest(stub=stub):
                self.assertEqual(self.shell('sha256sum() { ' + stub + '; }; sha_of "$CORE/VERSION"', rc=1), '')
        # A successfully hashed *empty input file* is different from an empty digest.
        (self.core / 'empty').touch()
        self.assertEqual(self.shell('sha_of "$CORE/empty"'), hashlib.sha256(b'').hexdigest() + '\n')

    def test_exact_verifier_and_installer_manifest_with_and_without_version(self):
        pin = verifier.file_sha(self.core / 'agent2api-server')
        for version in (True, False):
            with self.subTest(version=version):
                if not version:
                    (self.core / 'VERSION').unlink()
                expected = self.expected() + '\n'
                self.assertEqual(self.shell(FAULTS + 'core_tree_sha "$CORE" "$1"', pin, FAULT=''), expected)
                self.assertEqual(self.shell('core_tree_sha "$CORE" "$1"', '0' * 64, rc=1), '')
                self.shell(FAULTS + 'core_dir_seal "$CORE" && core_dir_valid "$CORE" "$1" && verify_bundled_core',
                           pin, FAULT='')
                self.assertEqual(self.seal.read_text(), expected)
                self.seal.unlink()

    def test_incomplete_enumeration_hash_or_sort_cannot_seal(self):
        for fault in ('special', 'no-print0', 'partial', 'empty', 'full-then-error', 'vanished', 'no-xargs', 'no-rows', 'sort'):
            with self.subTest(fault=fault):
                self.assertEqual(self.shell(FAULTS + 'core_tree_sha "$CORE"', rc=1, FAULT=fault), '')
                self.shell(FAULTS + 'core_dir_seal "$CORE"', rc=1, FAULT=fault)
                self.assertFalse(self.seal.exists())
        # Fail the last hash, *after* the real SHA utility has produced its correct output.
        late = '''sha256sum() {
          row=$(command sha256sum "$@") || return 1; printf '%s\\n' "$row"; [ "${row%% *}" != "$BAD_SHA" ];
        }
        '''
        self.shell(late + 'core_dir_seal "$CORE"', rc=1, BAD_SHA=self.expected())
        self.assertFalse(self.seal.exists())

    def test_links_and_special_files_are_not_omitted_as_if_absent(self):
        version = self.core / 'VERSION'
        version.unlink()
        for path, kind in ((version, 'dangling'), (version, 'directory'),
                           (self.core / 'ui/link', 'link'), (self.core / 'ui/pipe', 'fifo')):
            with self.subTest(path=path, kind=kind):
                if kind == 'directory':
                    path.mkdir()
                elif kind == 'fifo':
                    os.mkfifo(path)
                else:
                    path.symlink_to('missing' if kind == 'dangling' else 'index.html')
                self.shell('core_dir_seal "$CORE"', rc=1)
                self.assertFalse(self.seal.exists())
                if kind == 'directory':
                    path.rmdir()
                else:
                    path.unlink()


@unittest.skipUnless(DASH, 'dash unavailable')
class Dash(CompatChecks, unittest.TestCase):
    def test_ui_hashes_are_batched(self):
        ui = self.core / 'ui'
        for i in range(100):
            (ui / f'file {i}').write_bytes(b'x')
        nfiles = sum(p.is_file() for p in ui.rglob('*'))
        tools = self.base / 'tools'
        tools.mkdir()
        shim = tools / 'sha256sum'
        shim.write_text('#!/bin/sh\ncase "${1:-}" in ./*) echo "$#" >> "$BATCHES" ;; esac\nexec "$SHA" "$@"\n')
        shim.chmod(0o700)
        batches = self.base / 'batches'
        self.assertEqual(self.shell(FAULTS + 'core_tree_sha "$CORE"', FAULT='', PATH=str(tools) + ':' + self.path,
                                    BATCHES=str(batches), SHA=shutil.which('sha256sum')), self.expected() + '\n')
        sizes = list(map(int, batches.read_text().splitlines()))
        self.assertEqual(sum(sizes), nfiles)
        self.assertLess(len(sizes), nfiles // 2, sizes)


@unittest.skipUnless(BUSYBOX, 'install busybox or set BUSYBOX=/path/to/busybox')
class BusyBox(CompatChecks, unittest.TestCase):
    bb = BUSYBOX

    def test_xargs_needs_no_separate_sha256sum_in_path(self):
        (Path(self.path) / 'sha256sum').unlink()
        # The shell can dispatch the applet; there is no executable of that name
        # for xargs (including on BusyBox builds that do not prefer applets).
        self.assertEqual(self.shell('sha256sum() { "$A2A_BB" sha256sum "$@"; }; core_tree_sha "$CORE"'),
                         self.expected() + '\n')


if __name__ == '__main__':
    unittest.main()
