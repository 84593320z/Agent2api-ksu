"""Offline packaging/installer regressions. Only hash the real core; never run it."""

import importlib.util
import io
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verify_module", ROOT / "scripts/verify-module.py")
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
PINNED_CORE = "d45684ad30506ee80843ba7ae13b9d1bc240bd829ee480ed53877c17146b8154"
DB_HELPERS = ("libexec/db-snapshot.sh", "libexec/db-transaction.sh")


def reference_hash(core):
    """Independent host reference: use sha256sum's real record bytes and C sort."""
    def sha(name):
        return subprocess.check_output(["sha256sum", name], cwd=core).split(b" ", 1)[0]

    header = b"server %s\nversion %s\n" % (
        sha("agent2api-server"), sha("VERSION") if (core / "VERSION").is_file() else b"absent")
    ui = core / "ui"
    names = ["./" + p.relative_to(ui).as_posix() for p in ui.rglob("*") if p.is_file()]
    rows = subprocess.check_output(["sha256sum", *names], cwd=ui) if names else b""
    ordered = subprocess.check_output(["sort"], env={**os.environ, "LC_ALL": "C"}, input=rows)
    return subprocess.check_output(["sha256sum"], input=header + ordered).split()[0].decode("ascii")


def fixture(base):
    root = base / "mock module"
    for name in v.REQUIRED:
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"# fixture\n" if name != "skip_mount" else b"")
    (root / "module.prop").write_text("id=agent2api\nversion=2.0\nversionCode=9\n")
    (root / v.UPDATER_SCRIPT).write_text("#MAGISK\n")
    (root / "webroot/index.html").write_text("<script>throw Error('must not evaluate')</script>")
    (root / "core/VERSION").write_bytes(b"1.0.0\n")
    manifest = ("release=v1.0.0\nasset=agent2api-server-linux-arm64.tar.gz\n"
                f"asset_sha256={'a' * 64}\nserver_sha256={v.file_sha(root / v.SERVER)}\n")
    (root / "core/UPSTREAM-SHA256").write_text(manifest)
    (root / "core/UPSTREAM-NOTICE").write_text(manifest)
    for name in (".hidden", "same bytes", "同文"):
        (root / v.UI / name).write_bytes(b"other\0\xff")
    (root / v.SEAL).write_bytes((reference_hash(root / "core") + "\n").encode('ascii'))
    return root


class PinnedPayload(unittest.TestCase):
    def test_real_bundled_tree_and_seal(self):
        self.assertEqual((v.MODULE / v.SEAL).read_bytes(), (PINNED_CORE + "\n").encode())
        self.assertEqual(reference_hash(v.MODULE / "core"), PINNED_CORE)
        _, hashes = v.verify_source(v.MODULE)
        self.assertEqual(v.core_tree_sha(hashes), PINNED_CORE)


class FixtureTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = fixture(self.base)


class Packaging(FixtureTest):
    def test_release_check_requires_clean_matching_tag_and_increasing_code(self):
        root = self.base / 'module'
        root.mkdir()
        prop = root / 'module.prop'
        prop.write_text('id=agent2api\nversion=2.0\nversionCode=9\n')
        hashes = {'module.prop': v.file_sha(prop)}
        commit, tag_object = b'a' * 40, b'b' * 40
        responses = {
            ('rev-parse', '--is-shallow-repository'): b'false\n',
            ('rev-parse', 'HEAD'): commit + b'\n',
            ('rev-parse', 'refs/tags/v2.0'): tag_object + b'\n',
            ('rev-parse', 'refs/tags/v2.0^{commit}'): commit + b'\n',
            ('status', '--porcelain', '--untracked-files=all'): b'',
            ('ls-tree', '-rz', '--name-only', commit.decode() + ':module'): b'module.prop\0',
            ('tag', '--list', 'v[0-9]*'): b'v1.0\nv2.0\n',
            ('show', 'refs/tags/v1.0:module/module.prop'): b'id=agent2api\nversion=1.0\nversionCode=8\n',
        }

        def fake_git(argv, *, cwd):
            self.assertEqual((argv[0], cwd), ('git', root.resolve().parent))
            return responses[tuple(argv[1:])]

        with patch.object(v.subprocess, 'check_output', fake_git):
            self.assertEqual(v.check_release(root, 'v2.0', hashes),
                             {'tag': 'v2.0', 'commit': commit.decode(), 'tag_object': tag_object.decode()})
            for key, value, message in [
                (('rev-parse', '--is-shallow-repository'), b'true\n', 'history'),
                (('rev-parse', 'HEAD'), b'xyz\n', 'clean checkout'),
                (('status', '--porcelain', '--untracked-files=all'), b' M module/module.prop\n', 'clean checkout'),
                (('ls-tree', '-rz', '--name-only', commit.decode() + ':module'), b'other\0', 'file list'),
                (('show', 'refs/tags/v1.0:module/module.prop'), prop.read_bytes(), 'versionCode'),
            ]:
                with self.subTest(key=key), patch.dict(responses, {key: value}), self.assertRaisesRegex(ValueError, message):
                    v.check_release(root, 'v2.0', hashes)

    def test_failed_archive_validation_publishes_neither_output(self):
        version, hashes = v.verify_source(self.root)
        out = self.base / 'new-output'
        with self.assertRaisesRegex(ValueError, 'content mismatch'):
            v.build(self.root, out, version, {**hashes, 'module.prop': '0' * 64})
        self.assertFalse(out.exists())

    def test_release_versions_match_the_controller_domain(self):
        for good in ('0.0.0', '3.6.9', '3.6.9-beta.1', '7.99.99-beta.99.7'):
            self.assertIsNotNone(v.CORE_VERSION.fullmatch(good), good)
        files = v.tree_files(self.root)
        for bad in ('03.6.9', '3.06.9', '8.0.0', '3.100.0', '3.6.9-beta.0', '3.6.9-beta.2.8',
                    '3.6.9-beta.01', '3.6.9-rc.1', '3.6.9\r', '3.6.9\n'):
            files['core/VERSION'].write_bytes((bad + '\n').encode('ascii'))
            with self.subTest(version=bad), self.assertRaisesRegex(ValueError, 'invalid core/VERSION'):
                v.check_provenance(files, {})

    def test_unsupported_compression_and_noncanonical_seal(self):
        path = self.base / 'unsupported.zip'
        prop = self.root / 'module.prop'
        for kind in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            with zipfile.ZipFile(path, 'w') as archive:
                archive.write(prop, 'module.prop', compress_type=kind)
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'unsupported ZIP compression'):
                v.verify_zip(path, self.root, {'module.prop': v.file_sha(prop)})
        seal = self.root / v.SEAL
        seal.write_bytes(seal.read_bytes() + b'\n')
        with self.assertRaisesRegex(ValueError, 'core-sha256 mismatch'):
            v.verify_source(self.root)

    def test_ignored_local_artifacts_and_missing_runtime_notices(self):
        for name in ('old.zip', 'webroot/.DS_Store', 'tmp.sha256', 'webroot/__pycache__', 'Thumbs.db',
                     'disable', 'remove', 'update', 'core/.a2a-version', 'core/.a2a-version.tmp.13',
                     'module.prop.tmp.22', 'agent2api-ctl.bak', 'boot.log', 'core/.db-keep-for', '.staging'):
            path = self.root / name
            path.write_bytes(b'local only')
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'local build artifact'):
                v.verify_source(self.root)
            path.unlink()
        for name in ('licenses/glibc-copyright.txt', 'licenses/gcc-copyright.txt'):
            path = self.root / name
            path.write_bytes(b'')
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                v.verify_source(self.root)
            path.write_bytes(b'restored mock')

    def test_archive_must_have_identical_server_and_only_documented_ui_changes(self):
        path = self.base / 'official.tar.gz'
        files = {'agent2api-server': b'elf', 'ui/m.html': b'home', 'install.sh': b'unused'}
        for key in v.UI_OVERRIDES:
            files[key.removeprefix('core/')] = b'upstream'
        with tarfile.open(path, 'w:gz') as archive:
            for name, data in files.items():
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
        values = {'release': 'v1.0.0', 'asset_sha256': v.file_sha(path)}
        hashes = {'core/' + name: v.digest(io.BytesIO(data))
                  for name, data in files.items() if name != 'install.sh'}
        hashes.update(dict.fromkeys(v.UI_OVERRIDES, v.digest(io.BytesIO(b'patched'))))
        v.check_upstream(path, values, hashes)
        for key, reason in [(v.SERVER, 'server differs'), ('core/ui/m.html', 'UI changes'),
                            ('core/ui/extra.css', 'file list')]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, reason):
                v.check_upstream(path, values, {**hashes, key: 'a' * 64})
        with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
            v.check_upstream(path, {**values, 'asset_sha256': '0' * 64}, hashes)

    def test_stale_or_duplicated_release_metadata(self):
        path = self.root / "core/UPSTREAM-SHA256"
        original = path.read_text()
        for data in (original + 'release=v1.0.0\n', original.replace('v1.0.0', 'v1.0.1'),
                     original.replace('arm64', 'amd64'), original.replace('server_sha256=', 'server_sha256=0'),
                     original.replace('a' * 64, 'b' * 64)):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, 'UPSTREAM-'):
                path.write_text(data)
                v.verify_source(self.root)

    def test_core_record_format_and_missing_version(self):
        for version in (True, False):
            with self.subTest(version=version):
                if not version:
                    (self.root / "core/VERSION").unlink()
                hashes = {n: v.file_sha(p) for n, p in v.tree_files(self.root).items()}
                self.assertEqual(v.core_tree_sha(hashes), reference_hash(self.root / "core"))

    def test_tag_entrypoints_and_seal_fail_closed(self):
        self.assertEqual(v.verify_source(self.root, "v2.0")[0], "2.0")
        for tag in ("2.0", "v2.00", "v2.0-rc", "v2.0/extra"):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, "release tag"):
                v.verify_source(self.root, tag)
        entry = self.root / v.UPDATE
        entry.unlink()
        with self.assertRaisesRegex(ValueError, "required file"):
            v.verify_source(self.root)
        entry.write_text("# restored mock\n")
        (self.root / v.UI / ".hidden").write_bytes(b"changed")
        seal = (self.root / v.SEAL).read_bytes()
        with self.assertRaisesRegex(ValueError, "core-sha256 mismatch"):
            v.verify_source(self.root)
        self.assertEqual((self.root / v.SEAL).read_bytes(), seal)

    def test_shell_and_multiple_inline_scripts_parse_without_execution(self):
        for name in (v.UPDATE, "libexec/future.sh", "agent2api-ctl"):
            with self.subTest(name=name):
                p = self.root / name
                p.write_text("if\n")
                with self.assertRaisesRegex(ValueError, "invalid shell syntax"):
                    v.check_syntax({name: p})
        page = self.root / "webroot/index.html"
        page.write_text('''<script type="application/json">not JavaScript</script>
            <script>throw Error("do not execute")</script><SCRIPT type="module">export {};</SCRIPT>''')
        v.check_syntax({"webroot/index.html": page})
        with page.open("a") as dst:
            dst.write("<script>let = ;</script>")
        with self.assertRaisesRegex(ValueError, "invalid inline JS"):
            v.check_syntax({"webroot/index.html": page})

    def test_source_link_and_unsafe_zip_names(self):
        for name in ("/abs", "../out", "a/../b", "C:/out", "a\\b", "./a", "a//b", "a\x00b"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "unsafe package path"):
                v.safe_name(name)
        for target in ((self.root / "core").absolute(), Path("core")):
            link = self.root / "link"
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "links and special files"):
                v.verify_source(self.root)
            link.unlink()

    def test_reproducible_zip_sidecar_and_independent_readback(self):
        version, hashes = v.verify_source(self.root)
        a, b = self.base / "a", self.base / "b"
        v.build(self.root, a, version, hashes)
        prop = self.root / "module.prop"
        prop.chmod(0o600)
        os.utime(prop, (1, 1))
        v.build(self.root, b, version, hashes)
        zip_a = a / "agent2api-ksu-v2.0.zip"
        self.assertEqual(zip_a.read_bytes(), (b / zip_a.name).read_bytes())
        sidecar = a / (zip_a.name + ".sha256")
        self.assertEqual(sidecar.read_bytes(), (b / sidecar.name).read_bytes())
        sidecar.write_text("stale checksum\n")
        with self.assertRaisesRegex(ValueError, "directory must be new"):
            v.build(self.root, a, version, hashes)
        self.assertEqual(sidecar.read_text(), "stale checksum\n")
        with self.assertRaisesRegex(ValueError, "sidecar mismatch"):
            v.verify_zip(zip_a, self.root, hashes)
        # Negative cases use fresh synthetic ZIPs, never the real payload or seal.
        for name, mode, content, error in (
            ("../outside", stat.S_IFREG | 0o644, b"x", "unsafe package path"),
            ("module.prop", stat.S_IFLNK | 0o777, b"/bad-link", "unsafe ZIP entry"),
            ("module.prop", v.zip_mode("module.prop"), b"x" * prop.stat().st_size, "content mismatch"),
        ):
            with self.subTest(name=name, error=error):
                bad = b / "bad.zip"
                with zipfile.ZipFile(bad, "w") as z:
                    entry = zipfile.ZipInfo(name)
                    entry.create_system = 3
                    entry.external_attr = mode << 16
                    z.writestr(entry, content)
                with self.assertRaisesRegex(ValueError, error):
                    v.verify_zip(bad, self.root, hashes)


class Installer(FixtureTest):
    def setUp(self):
        super().setUp()
        # The manager normally sources customize.sh. Redirect absolute device paths
        # in a private COPY; use only dummy payload, loader and permission helpers.
        installer = (v.MODULE / "customize.sh").read_text()
        for prefix in ("/data", "/system", "/proc"):
            installer = installer.replace(prefix + "/", shlex.quote(str(self.base) + prefix) + "/")
        self.script = self.base / "customize.sh"
        self.script.write_text(installer)
        self.data = self.base / "data/adb/agent2api"
        self.loader_called = self.base / "loader-called"
        loader = self.root / v.LOADER
        loader.write_text('#!/bin/sh\n: > "$LOADER_CALLED"\n')
        loader.chmod(0o755)
        self.entry_called = self.base / "unexpected-entry"
        self.failure_hit = self.base / "injected-failure-hit"
        for name in ("agent2api-ctl", "libexec/launch.sh", "defaults/agent2api.env", *DB_HELPERS):
            (self.root / name).write_text(': > "$ENTRY_CALLED"; exit 97\n')
        # xargs launches sha256sum as a separate program. A failing child still
        # emits the *correct* rows so a digest comparison alone cannot pass this test.
        self.tools = self.base / "tools"
        self.tools.mkdir()
        sha_tool = self.tools / "sha256sum"
        sha_tool.write_text('#!/bin/sh\n' + shlex.quote(shutil.which("sha256sum")) +
                            ' "$@" || exit $?\n[ "$FAIL" != ui-hash ] || [ "$#" = 0 ]\n')
        sha_tool.chmod(0o755)

    def install(self, fail="", ok=False):
        self.failure_hit.unlink(missing_ok=True)
        busybox = os.environ.get("A2A_TEST_BUSYBOX")
        shell = [busybox, "sh"] if busybox else ["sh"]
        env = {**os.environ, "ARCH": "arm64", "API": "24",
            "PATH": str(self.tools) + os.pathsep + os.defpath,
            "MODPATH": str(self.root), "FAIL": fail, "LOADER_CALLED": str(self.loader_called),
            "ENTRY_CALLED": str(self.entry_called), "FAIL_HIT": str(self.failure_hit)}
        if busybox:
            env["ASH_STANDALONE"] = "1"
        proc = subprocess.run([*shell, "-c", '''
            ui_print() { printf '%s\\n' "$1"; }
            abort() { printf 'ABORT: %s\\n' "$1"; exit 41; }
            df() { echo 'data 999999 0 999999'; }
            kill() { echo "unexpected kill $*" >> "$ENTRY_CALLED"; return 1; }
            find() {
                # Model a BusyBox build without -exec ... {} + or -quit. Never
                # silently hand either of those extensions to the GNU host find.
                for arg do
                    case "$arg" in +|-quit) return 2 ;; -print0) [ "$FAIL" != no-print0 ] || return 2 ;; esac
                done
                command find "$@" || return $?
                # All expected records were printed; traversal still failed.
                [ "$FAIL:$1" != 'enumerate:.' ]
            }
            xargs() { [ "$FAIL:$1" != 'no-nul-xargs:-0' ] || return 2; command xargs "$@"; }
            set_perm_recursive() { [ "$FAIL:$1" != "recursive:$MODPATH/runtime/lib" ]; }
            set_perm() {
                [ "$FAIL:$1" != "perm:$MODPATH/action.sh" ] || return 1
                [ "$FAIL" = noop-perm ] || command chmod "$4" "$1"
            }
            stat() {
                if [ "$FAIL" = legacy-launch-stat ] && [ "$1:$2" = "-c:%i:%s:%Y:%Z" ]; then
                    case "$3" in */run/launch.conf) : > "$FAIL_HIT"; return 1 ;; esac
                fi
                command stat "$@"
            }
            grep() {
                if [ "$FAIL" = legacy-launch-grep ]; then
                    # ash may pass -Eq as one option or -E -q separately; find
                    # the exact old-record pattern instead of assuming an arg index.
                    for arg do
                        case "$arg" in
                            '^[0-9a-fA-F:.]+[|][1-9][0-9]{0,4}[|][1-9][0-9]{0,4}$')
                                : > "$FAIL_HIT"
                                return 1
                                ;;
                        esac
                    done
                fi
                command grep "$@"
            }
            cmp() {
                if [ "$FAIL:$1:$3" = "legacy-launch-cmp:-s:$DATA/run/launch.conf" ]; then
                    : > "$FAIL_HIT"
                    return 1
                fi
                command cmp "$@"
            }
            mktemp() {
                case "$FAIL:$1" in
                    *legacy-launch-mktemp:*launch.conf.legacy-boot.XXXXXX) : > "$FAIL_HIT"; return 1 ;;
                esac
                command mktemp "$@"
            }
            mv() {
                case "$FAIL:$3" in
                    legacy-launch-mv:*launch.conf.legacy-boot) : > "$FAIL_HIT"; return 1 ;;
                    legacy-launch-mv2:*launch.conf.legacy-boot) : > "$FAIL_HIT"; return 2 ;;
                esac
                command mv "$@"
            }
            mkdir() { [ "$FAIL" != mkdir ] && command mkdir "$@"; }
            chmod() { [ "$FAIL" != "chmod-$1" ] && command chmod "$@"; }
            cat() { [ "$FAIL:$#" != write:0 ] && command cat "$@"; }
            ln() { [ "$FAIL" != publish ] && command ln "$@"; }
            . "$1"
        ''', "sh", self.script], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0 if ok else 41, proc.stdout + proc.stderr)
        self.assertEqual("✅ 安装完成" in proc.stdout, ok, proc.stdout)
        self.assertFalse(self.entry_called.exists())
        return proc.stdout

    def test_db_helpers_required_before_install_and_packaging(self):
        for name in DB_HELPERS:
            p = self.root / name
            good = p.read_bytes()
            for kind in ("missing", "empty", "symlink"):
                with self.subTest(helper=name, kind=kind):
                    p.unlink()
                    if kind == "empty":
                        p.touch()
                    elif kind == "symlink":
                        p.symlink_to("launch.sh")  # target exists and is nonempty
                    with self.assertRaisesRegex(ValueError, name):
                        v.verify_source(self.root)
                    self.install()
                    self.assertFalse(self.loader_called.exists())
                    self.assertFalse(self.data.exists())
                    p.unlink(missing_ok=True)
                    p.write_bytes(good)
        _, hashes = v.verify_source(self.root)
        self.install(ok=True)
        for name in DB_HELPERS:
            self.assertIn(name, hashes)
            self.assertEqual((self.root / name).stat().st_mode & 0o777, 0o755)

    def test_hash_errors_or_unsupported_options_abort_before_loader(self):
        # Use the installer-selected manager applet. A PATH shim alone is not
        # observed by ash once ASH_STANDALONE=1 resolves built-in applets.
        bb = self.base / "data/adb/ksu/bin/busybox"
        bb.parent.mkdir(parents=True, exist_ok=True)
        bb.write_text("#!/bin/sh\ncase \"$1\" in\n"
                      "  --list) printf '%s\\n' sha256sum unshare chroot mount setsid ;;\n"
                      "  sha256sum) shift; " + shlex.quote(shutil.which("sha256sum")) +
                      " \"$@\" || exit $?; [ \"$FAIL\" != ui-hash ] || [ \"$#\" = 0 ] ;;\n"
                      "  *) exit 99 ;;\nesac\n")
        bb.chmod(0o755)
        for fail in ("no-print0", "no-nul-xargs", "enumerate", "ui-hash"):
            with self.subTest(fail=fail):
                self.assertIn("内核内容校验失败", self.install(fail))
                self.assertFalse(self.loader_called.exists())
                self.assertFalse(self.data.exists())
                self.assertFalse(list(self.root.glob(".a2a-hash.*")))
        self.install(ok=True)  # ordinary install under the no-batch-exec find stub
        self.assertTrue(self.loader_called.exists())

    PID, START, BOOT = "4321", "1683912", "a1234bcd-5678-9012-abcd-123456789abc"
    NOTICE = "现有 Agent2API 守护进程（PID "

    def fake_supervisor(self, launcher="sh"):
        record = self.data / "run/supervisor.pid"
        record.parent.mkdir(parents=True, exist_ok=True)
        proc = self.base / "proc" / self.PID
        proc.mkdir(parents=True, exist_ok=True)
        boot = self.base / "proc/sys/kernel/random/boot_id"
        boot.parent.mkdir(parents=True, exist_ok=True)
        boot.write_text(self.BOOT + "\n")
        # Kernel stat field 22 follows state, ppid, pgrp, session and 15 fields;
        # ')' and spaces in comm are deliberate. All paths are under this fixture.
        (proc / "stat").write_text(f"{self.PID} (old ) sh) S 21 {self.PID} {self.PID} " +
                                   "0 " * 15 + self.START + "\n")
        ctl = self.base / "data/adb/modules/agent2api/agent2api-ctl"
        shell = self.base / ("data/adb/ksu/bin/busybox" if launcher == "bb" else "system/bin/sh")
        shell.parent.mkdir(parents=True, exist_ok=True)
        shell.write_text('#!/bin/sh\n[ "$1" = --list ] || { : > "$ENTRY_CALLED"; exit 98; }\n'
                         'printf "%s\\n" unshare chroot nsenter mount setsid\n')
        shell.chmod(0o755)
        (proc / "exe").unlink(missing_ok=True)
        (proc / "exe").symlink_to(shell)
        args = [str(shell), "sh"] if launcher == "bb" else ["sh" if launcher == "sh" else str(shell)]
        (proc / "cmdline").write_bytes(b"\0".join(os.fsencode(a) for a in [*args, ctl, "_supervise"]) + b"\0")
        return record, proc

    def test_info_only_recognizes_both_record_formats_and_exact_launchers(self):
        for launcher in ("sh", "absolute-sh", "bb"):
            record, _ = self.fake_supervisor(launcher)
            for line in (self.PID, f"{self.PID} {self.START} {self.BOOT}"):
                with self.subTest(launcher=launcher, record=line):
                    record.write_text(line + "\n")
                    output = self.install(ok=True)
                    self.assertIn(self.NOTICE + self.PID + "）", output)
                    self.assertNotIn("网关正在运行", output)  # supervisor is not gateway health
                    self.assertEqual(record.read_text(), line + "\n")

    def test_info_only_rejects_stale_malformed_and_symlink_records(self):
        record, _ = self.fake_supervisor()
        pid, start, boot = self.PID, self.START, self.BOOT
        for text in ("", "-1\n", "+" + pid + "\n", "0\n", "1\n", "0" + pid + "\n", pid + "x\n",
                     pid + "\nextra\n", pid + "\0\n", pid + " \n", pid, pid + "0" * 100 + "\n",
                     f"{pid} {start}\n", f"{pid} bad {boot}\n", f"{pid} {start} {boot} 1\n",
                     f"{pid} 1 {boot}\n", f"{pid} {start} {boot[:-1]}0\n", f"{pid} {start} {boot}"):
            with self.subTest(record=repr(text)):
                record.write_text(text)
                self.assertNotIn(self.NOTICE, self.install(ok=True))
                self.assertEqual(record.read_text(), text)
        record.unlink()
        target = self.base / "stale-record"
        target.write_text(pid + "\n")
        record.symlink_to(target)
        self.assertNotIn(self.NOTICE, self.install(ok=True))

    def test_info_only_stays_quiet_without_live_process_evidence(self):
        record, proc = self.fake_supervisor()
        stat_bytes = (proc / "stat").read_bytes()
        cmd = (proc / "cmdline").read_bytes()
        for line in (self.PID, f"{self.PID} {self.START} {self.BOOT}"):
            record.write_text(line + "\n")
            for name, bad in (("cmdline", b"sh\0-c\0" + cmd), ("cmdline", cmd + b"extra\0"),
                              ("stat", stat_bytes.replace(b") S ", b") Z ")),
                              ("stat", stat_bytes.replace(b" 21 4321 4321 ", b" 21 4321 3222 ")),
                              ("stat", None), ("cmdline", None)):
                with self.subTest(generation=line != self.PID, name=name, bad=bad):
                    p = proc / name
                    previous = p.read_bytes()
                    if bad is None:
                        p.unlink()
                    else:
                        p.write_bytes(bad)
                    self.assertNotIn(self.NOTICE, self.install(ok=True))
                    p.write_bytes(previous)
        # A generation must not be downgraded to a legacy observation when
        # the current boot cannot be read, even if argv and starttime match.
        (self.base / "proc/sys/kernel/random/boot_id").unlink()
        record.write_text(f"{self.PID} {self.START} {self.BOOT}\n")
        self.assertNotIn(self.NOTICE, self.install(ok=True))
        # A different executable with exactly the right argv is not enough either.
        (proc / "exe").unlink()
        (proc / "exe").touch()
        record.write_text(self.PID + "\n")
        self.assertNotIn(self.NOTICE, self.install(ok=True))

    def test_completion_does_not_assume_autostart_or_default_ports(self):
        self.data.mkdir(parents=True)
        cfg = self.data / "agent2api.env"
        settings = 'A2A_AUTOSTART=0\nAGENT2API_PROXY_PORT=8401\nAGENT2API_PANEL_PORT=8402\n: > "$ENTRY_CALLED"\n'
        cfg.write_text(settings)
        output = self.install(ok=True)
        self.assertIn("只有启用开机自启时", output)
        self.assertIn("手动启动", output)
        self.assertIn("模块 WebUI 查看面板和 API 地址", output)
        self.assertNotIn("重启后自动在后台运行", output)
        self.assertNotIn("127.0.0.1:3065", output)
        self.assertEqual(cfg.read_text(), settings)

    def test_tamper_aborts_before_loader_or_persistent_data(self):
        (self.root / v.SERVER).write_bytes(b"damaged dummy payload")
        self.install()
        self.assertFalse(self.loader_called.exists())
        self.assertFalse(self.data.exists())

    def test_legacy_launch_mark_failures_are_visible_and_preserve_record(self):
        run = self.data / "run"
        run.mkdir(parents=True)
        boot = self.base / "proc/sys/kernel/random/boot_id"
        boot.parent.mkdir(parents=True, exist_ok=True)
        boot.write_text(self.BOOT + "\n")
        live = run / "launch.conf"
        live.write_text("0.0.0.0|3065|3066\n")
        mark = run / "launch.conf.legacy-boot"
        success = self.install(ok=True)
        self.assertIn("已为现存监听记录登记跨重启核验线索", success)
        self.assertTrue(mark.is_file())
        self.assertEqual(live.read_text(), "0.0.0.0|3065|3066\n")
        for fail in ("legacy-launch-stat", "legacy-launch-grep",
                     "legacy-launch-cmp", "legacy-launch-mktemp", "legacy-launch-mv"):
            with self.subTest(fail=fail):
                mark.unlink(missing_ok=True)
                output = self.install(fail, ok=True)
                self.assertTrue(self.failure_hit.is_file(), f"fault injection was not reached: {fail}")
                self.assertIn("未能登记跨重启核验线索", output)
                self.assertNotIn("已为现存监听记录登记跨重启核验线索", output)
                self.assertEqual(live.read_text(), "0.0.0.0|3065|3066\n")
                self.assertFalse(mark.exists())
                self.assertFalse(list(run.glob("launch.conf.legacy-boot.*")))
        old_proof = "fedcba98-7654-3210-fedc-ba9876543210 1:2:3:4 0.0.0.0|3065|3066\n"
        mark.write_text(old_proof)
        output = self.install("legacy-launch-mv2", ok=True)
        self.assertTrue(self.failure_hit.is_file(), "mv status 2 fault injection was not reached")
        self.assertIn("未能登记跨重启核验线索", output)
        self.assertEqual(mark.read_text(), old_proof)
        self.assertFalse(list(run.glob("launch.conf.legacy-boot.*")))

    def test_modern_launch_record_needs_no_legacy_mark_or_notice(self):
        run = self.data / "run"
        run.mkdir(parents=True)
        boot = self.base / "proc/sys/kernel/random/boot_id"
        boot.parent.mkdir(parents=True, exist_ok=True)
        boot.write_text(self.BOOT + "\n")
        live = run / "launch.conf"
        record = f"4321 1683912 {self.BOOT}|0.0.0.0|3065|3066\n"
        live.write_text(record)
        output = self.install(ok=True)
        self.assertNotIn("登记跨重启核验线索", output)
        self.assertEqual(live.read_text(), record)
        self.assertFalse((run / "launch.conf.legacy-boot").exists())
        for malformed in (record.encode() + b"extra\n", record.encode() + b"\0tail"):
            with self.subTest(malformed=malformed):
                live.write_bytes(malformed)
                output = self.install(ok=True)
                self.assertIn("未能登记跨重启核验线索", output)
                self.assertNotIn("已为现存监听记录登记跨重启核验线索", output)
                self.assertEqual(live.read_bytes(), malformed)
                self.assertFalse((run / "launch.conf.legacy-boot").exists())
        oversized_modern = (f"4321 1683912 {self.BOOT}|" + "a" * 140 + "|3065|3066\n").encode()
        live.write_bytes(oversized_modern)
        output = self.install(ok=True)
        self.assertIn("未能登记跨重启核验线索", output)
        self.assertEqual(live.read_bytes(), oversized_modern)
        self.assertFalse((run / "launch.conf.legacy-boot").exists())
        oversized_legacy = ("a" * 60 + "|3065|3066\n").encode()
        live.write_bytes(oversized_legacy)
        output = self.install(ok=True)
        self.assertIn("未能登记跨重启核验线索", output)
        self.assertEqual(live.read_bytes(), oversized_legacy)
        self.assertFalse((run / "launch.conf.legacy-boot").exists())
        live.unlink()
        output = self.install(ok=True)
        self.assertNotIn("登记跨重启核验线索", output)

    def test_setup_failures_do_not_report_success_or_publish_partial_config(self):
        for fail in ("recursive", "noop-perm", "perm", "mkdir", "chmod-0700", "write", "chmod-0600", "publish"):
            with self.subTest(fail=fail):
                self.install(fail)
                self.assertFalse((self.data / "agent2api.env").exists())
                self.assertFalse(list(self.data.glob(".agent2api.env.*")))
                if self.data.exists():
                    shutil.rmtree(self.data)

    def test_install_reinstall_and_existing_config_errors(self):
        self.install(ok=True)
        self.assertTrue(self.loader_called.is_file())
        cfg = self.data / "agent2api.env"
        self.assertTrue(cfg.stat().st_size)
        self.assertEqual(cfg.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.data.stat().st_mode & 0o777, 0o700)
        cfg.write_text("user setting\n")
        self.install(ok=True)
        self.install("chmod-0600")
        self.assertEqual(cfg.read_text(), "user setting\n")
        cfg.unlink()
        cfg.symlink_to(self.base / "must-not-create")
        self.install()
        self.assertFalse(cfg.exists())


if __name__ == "__main__":
    unittest.main()
