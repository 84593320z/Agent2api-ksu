#!/usr/bin/env python3
"""Check module/, optionally build a deterministic ZIP or check one against the tree.

Requires Python 3.9+, sh and Node; no downloads. The core is opaque: hash bytes,
never execute it, its loader, or its UI. --verify-zip also requires the .sha256
sidecar next to the ZIP. Neither the source tree nor its seal is ever rewritten.
"""

import argparse
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile


MODULE = Path(__file__).resolve().parents[1] / "module"
UPDATE = "META-INF/com/google/android/update-binary"
UPDATER_SCRIPT = "META-INF/com/google/android/updater-script"
SERVER = "core/agent2api-server"
SEAL = "core/.core-sha256"
UI = "core/ui/"
UI_OVERRIDES = {UI + name for name in ("app.js", "index.html", "sidebar-layout.js", "sw.js", "m/mobile.css")}
# Same bounded version components as agent2api-ctl:release_tag_valid.
CORE_VERSION = re.compile(r"[0-7](?:\.(?:0|[1-9][0-9]?)){2}(?:-beta\.[1-9][0-9]?(?:\.[1-7])?)?")
LOADER = "runtime/lib/ld-linux-aarch64.so.1"
REQUIRED = {
    "module.prop", "skip_mount", "customize.sh", "service.sh", "action.sh",
    "uninstall.sh", "agent2api-ctl", "defaults/agent2api.env", "libexec/launch.sh",
    "libexec/db-snapshot.sh", "libexec/db-transaction.sh", "libexec/release-json.awk",
    "webroot/index.html", UPDATE,
    UPDATER_SCRIPT, SERVER, SEAL, UI + "index.html",
    "core/VERSION", "core/UPSTREAM-NOTICE", "core/UPSTREAM-SHA256", LOADER,
    "licenses/Agent2API-LICENSE-AGPL-3.0.txt", "licenses/gcc-copyright.txt", "licenses/glibc-copyright.txt",
    *("runtime/lib/" + lib for lib in (
        "libc.so.6", "libdl.so.2", "libgcc_s.so.1", "libm.so.6", "libnss_dns.so.2",
        "libnss_files.so.2", "libpthread.so.0", "libresolv.so.2", "librt.so.1")),
}
CHUNK = 1024 * 1024
RELEASE_PROVENANCE = "release-provenance.json"
GIT_OID = re.compile(r"[0-9a-f]{40}")  # GitHub repositories currently expose SHA-1 object IDs.


def safe_name(name):
    # Use one unambiguous, relative POSIX spelling, including on Windows unzip.
    if (any(part in {"", ".", ".."} for part in name.split("/"))
            or ":" in name or "\\" in name or any(ord(c) < 32 or ord(c) == 127 for c in name)):
        raise ValueError(f"unsafe package path: {name!r}")
    name.encode("utf-8")  # reject undecodable filesystem names


def tree_files(root):
    files = {}

    def visit(directory):
        for path in directory.iterdir():
            name = path.relative_to(root).as_posix()
            safe_name(name)
            if (path.name in {".DS_Store", "__pycache__", "Thumbs.db", ".a2a-version", ".staging",
                              ".db-restore-for", ".db-keep-for", ".db-keep-approved", ".rollback-block"}
                    or name in {"disable", "remove", "update", "pending-db", "pending-core", "agent2api.env"}
                    or path.name.startswith((".a2a-version.", ".rollback-core-"))
                    or path.name.endswith("~") or ".tmp." in path.name
                    or path.suffix.lower() in {".zip", ".sha256", ".pyc", ".tmp", ".bak", ".orig", ".log", ".swp"}):
                raise ValueError(f"local build artifact in module: {name}")
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                visit(path)
            elif stat.S_ISREG(mode):
                files[name] = path
            else:
                raise ValueError(f"links and special files are not allowed: {name}")

    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError(f"not a real module directory: {root}")
    visit(root)
    return files


def digest(stream):
    total = hashlib.sha256()
    for block in iter(lambda: stream.read(CHUNK), b""):
        total.update(block)
    return total.hexdigest()


def file_sha(path):
    with path.open("rb") as src:
        return digest(src)


def core_tree_sha(hashes):
    # agent2api-ctl:core_tree_sha: sort the *whole sha256sum records*, NOT the
    # paths. Two spaces, './', raw UTF-8 bytes, C collation and final LFs matter.
    header = f"server {hashes[SERVER]}\nversion {hashes.get('core/VERSION', 'absent')}\n"
    lines = sorted(f"{sha}  ./{name[len(UI):]}\n".encode("utf-8")
                   for name, sha in hashes.items() if name.startswith(UI))
    return hashlib.sha256(header.encode("ascii") + b"".join(lines)).hexdigest()


def module_metadata(text):
    props = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key in {"version", "versionCode", "id"}:
            if key in props:
                raise ValueError(f"duplicate {key} in module.prop")
            props[key] = value
    if props.get("id") != "agent2api" or not re.fullmatch(r"[0-9]+", props.get("versionCode", "")):
        raise ValueError("invalid module id/versionCode in module.prop")
    version = props.get("version", "")
    if not re.fullmatch(r"[0-9][0-9A-Za-z.+_-]{0,95}", version):
        raise ValueError("invalid module version in module.prop")
    return version, int(props["versionCode"])


def module_version(path):
    return module_metadata(path.read_text(encoding="utf-8"))[0]


def check_release(root, tag, hashes):
    """Return the checked tag identity; never fetch or modify local Git state."""
    version, code = module_metadata((root / "module.prop").read_text(encoding="utf-8"))
    if tag != "v" + version or root.resolve().name != "module":
        raise ValueError("release check requires --tag matching module/module.prop")

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root.resolve().parent)

    ref = "refs/tags/" + tag
    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("release check requires complete Git history and tags")
    tag_object = git("rev-parse", ref)
    commit = git("rev-parse", ref + "^{commit}")
    if (git("rev-parse", "HEAD") != commit
            or git("status", "--porcelain", "--untracked-files=all")):
        raise ValueError("release requires a clean checkout of the exact tag")
    identity = {"tag": tag, "commit": commit.decode("ascii").removesuffix("\n"),
                "tag_object": tag_object.decode("ascii").removesuffix("\n")}
    if any(not GIT_OID.fullmatch(identity[key]) for key in ("commit", "tag_object")):
        raise ValueError("release requires canonical GitHub commit and tag object IDs")
    # Pin the tree lookup to the verified commit, not a tag that could move.
    tracked = git("ls-tree", "-rz", "--name-only", identity["commit"] + ":module").decode("utf-8").split("\0")[:-1]
    if set(tracked) != set(hashes):
        raise ValueError("package file list differs from the release tag")
    for old in git("tag", "--list", "v[0-9]*").decode("utf-8").splitlines():
        if old == tag:
            continue
        _, prior = module_metadata(git("show", f"refs/tags/{old}:module/module.prop").decode("utf-8"))
        if code <= prior:
            raise ValueError(f"versionCode {code} must exceed {old} ({prior})")
    if git("rev-parse", ref) != tag_object:
        raise ValueError("release tag changed during validation")
    return identity


class InlineScripts(HTMLParser):
    """Collect classic/module scripts separately. Never evaluate them or fetch src."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.scripts = []
        self.current = None
        self.has_js = False

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            attrs = dict(attrs)
            kind = (attrs.get("type") or "").partition(";")[0].strip().lower()
            if kind in {"", "module", "text/javascript", "application/javascript",
                        "text/ecmascript", "application/ecmascript"}:
                if "src" in attrs:
                    self.has_js = True
                else:
                    self.current = (kind, self.getpos()[0], [])

    def handle_data(self, data):
        if self.current is not None:
            self.current[2].append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.current is not None:
            kind, line, parts = self.current
            code = "".join(parts)
            if code.strip():
                self.has_js = True
                self.scripts.append((kind, line, code))
            self.current = None


def is_shell(name):
    return name.endswith(".sh") or name in {"agent2api-ctl", UPDATE}


def parse_only(cmd, label, data=None):
    result = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        raise ValueError(f"{label}:\n{result.stdout.decode('utf-8', 'replace').rstrip()}")


def check_syntax(files):
    for name, path in sorted(files.items()):
        if is_shell(name):
            parse_only(["sh", "-n", path.absolute()], f"invalid shell syntax in {name}")
        if name.startswith("webroot/") and name.endswith(".html"):
            parser = InlineScripts()
            parser.feed(path.read_text(encoding="utf-8"))
            parser.close()
            if parser.current is not None or (name == "webroot/index.html" and not parser.has_js):
                raise ValueError(f"missing or unterminated WebUI script: {name}")
            for kind, line, code in parser.scripts:
                if kind == "module":
                    cmd = ["node", "--input-type=module", "--check"]
                else:
                    # vm.Script parses as a browser classic script (not a function body).
                    cmd = ["node", "-e", "new (require('node:vm').Script)(require('node:fs').readFileSync(0,'utf8'))"]
                parse_only(cmd, f"invalid inline JS in {name}, script starting at line {line}", code.encode())


def check_provenance(files, hashes):
    raw_version = files["core/VERSION"].read_bytes().decode("ascii")
    version = raw_version.rstrip("\n")
    if raw_version != version + "\n" or not CORE_VERSION.fullmatch(version):
        raise ValueError("invalid core/VERSION")
    rows = files["core/UPSTREAM-SHA256"].read_text(encoding="ascii").splitlines()
    values = {}
    for row in rows:
        key, sep, value = row.partition("=")
        if not sep or key in values:
            raise ValueError("malformed or duplicate field in core/UPSTREAM-SHA256")
        values[key] = value
    if (set(values) != {"release", "asset", "asset_sha256", "server_sha256"}
            or values["release"] != "v" + version
            or values["asset"] != "agent2api-server-linux-arm64.tar.gz"
            or not re.fullmatch("[0-9a-f]{64}", values["asset_sha256"])
            or values["server_sha256"] != hashes[SERVER]):
        raise ValueError("core/UPSTREAM-SHA256 disagrees with the ARM64 payload or release")
    notice = files["core/UPSTREAM-NOTICE"].read_text(encoding="utf-8")
    if not all(value in notice for value in values.values()):
        raise ValueError("core/UPSTREAM-NOTICE is out of sync with core/UPSTREAM-SHA256")
    return values


def check_upstream(path, values, hashes):
    """Read a locally supplied official release without extracting or running it."""
    if file_sha(path) != values["asset_sha256"]:
        raise ValueError("upstream archive SHA-256 mismatch")
    originals = {}
    with tarfile.open(path, "r|gz") as archive:
        for member in archive:
            name = member.name.removeprefix("./")
            if member.isdir() and name in {"", "."}:
                continue
            safe_name(name)
            if member.isdir():
                continue
            if not member.isfile():
                raise ValueError(f"unexpected upstream entry: {name}")
            if name in {"agent2api.env.example", "agent2api.service", "install.sh"}:
                continue  # Linux installer files are not part of the Android payload.
            key = "core/" + name
            if key in originals or (key != SERVER and not key.startswith(UI)):
                raise ValueError(f"unexpected or duplicate upstream file: {name}")
            with archive.extractfile(member) as src:
                originals[key] = digest(src)
    if originals.get(SERVER) != hashes[SERVER]:
        raise ValueError("bundled server differs from upstream archive")
    bundled = {n for n in hashes if n == SERVER or n.startswith(UI)}
    if bundled != originals.keys():
        raise ValueError(f"upstream file list differs: {sorted(bundled ^ originals.keys())}")
    changed = {key for key in originals if originals[key] != hashes[key]}
    if changed != UI_OVERRIDES:
        raise ValueError(f"unexpected UI changes: {sorted(changed ^ UI_OVERRIDES)}")
    print(f"Verified {values['release']} archive: identical server, {len(bundled)-1} UI files, "
          f"documented changes only in {', '.join(sorted(changed))}")


def verify_source(root, tag=None, upstream_archive=None):
    files = tree_files(root)
    for name in sorted(REQUIRED):
        if name not in files or (name != "skip_mount" and not files[name].stat().st_size):
            raise ValueError(f"missing or empty required file: {name}")
    if b"#MAGISK" not in files[UPDATER_SCRIPT].read_bytes().splitlines():
        raise ValueError(f"missing #MAGISK marker: {UPDATER_SCRIPT}")
    version = module_version(files["module.prop"])
    if tag is not None and tag != "v" + version:
        raise ValueError(f"release tag must be exactly v{version}, got {tag!r}")
    hashes = {name: file_sha(path) for name, path in files.items()}
    actual = core_tree_sha(hashes)
    if (actual + "\n").encode("ascii") != files[SEAL].read_bytes():
        raise ValueError(f"{SEAL} mismatch: computed {actual}")
    values = check_provenance(files, hashes)
    if upstream_archive is not None:
        check_upstream(upstream_archive, values, hashes)
    check_syntax(files)
    print(f"Module v{version}: {len(files)} regular files; verified core {actual}")
    return version, hashes


def zip_mode(name):
    executable = is_shell(name) or name == SERVER or name.startswith("runtime/lib/")
    return stat.S_IFREG | (0o755 if executable else 0o644)


def checksum_line(path):
    return f"{file_sha(path)}  {path.name}\n".encode("utf-8")


def verify_zip(path, root, hashes):
    # Check the closed ZIP, without extracting anything. Our format has file-only
    # entries at the module root, no links, and modes independent of the checkout.
    seen = set()
    with zipfile.ZipFile(path) as archive:
        for entry in archive.infolist():
            name = entry.orig_filename  # unlike .filename, not truncated at NUL
            safe_name(name)
            if entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                raise ValueError(f"unsupported ZIP compression: {name}")
            if (name in seen or name not in hashes or entry.create_system != 3 or entry.extra
                    or entry.external_attr != zip_mode(name) << 16):
                raise ValueError(f"duplicate, unexpected or unsafe ZIP entry: {name}")
            if entry.file_size != (root / name).stat().st_size:
                raise ValueError(f"ZIP size mismatch: {name}")
            with archive.open(entry) as src:
                if digest(src) != hashes[name]:  # also forces CRC check at EOF
                    raise ValueError(f"ZIP content mismatch: {name}")
            seen.add(name)
    if seen != hashes.keys():
        raise ValueError(f"ZIP missing files: {sorted(hashes.keys() - seen)}")
    line = checksum_line(path)
    if path.with_name(path.name + ".sha256").read_bytes() != line:
        raise ValueError("ZIP .sha256 sidecar mismatch")
    print(f"Verified ZIP and sidecar: {line.decode('utf-8').rstrip()}")


def build(root, output, version, hashes, release=None):
    if output.resolve().is_relative_to(root.resolve()):
        raise ValueError("build directory must be outside module/")
    # Publish the verified ZIP/sum and optional provenance with one same-filesystem
    # directory rename. Never overwrite a previous release or mispair its evidence.
    if output.exists() or output.is_symlink():
        raise ValueError("build directory must be new; keep existing outputs intact")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        path = Path(tmp) / f"agent2api-ksu-v{version}.zip"
        with zipfile.ZipFile(path, "x") as archive:
            for name in sorted(hashes):
                entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                entry.create_system = 3  # Unix
                entry.external_attr = zip_mode(name) << 16
                entry.compress_type = zipfile.ZIP_DEFLATED
                with (root / name).open("rb") as src, archive.open(entry, "w") as dst:
                    shutil.copyfileobj(src, dst, CHUNK)
        sidecar = path.with_name(path.name + ".sha256")
        sidecar.write_bytes(checksum_line(path))
        verify_zip(path, root, hashes)
        if release is not None:
            if (set(release) != {"tag", "commit", "tag_object"} or release["tag"] != "v" + version
                    or any(not isinstance(release[key], str) or not GIT_OID.fullmatch(release[key])
                           for key in ("commit", "tag_object"))):
                raise ValueError("invalid checked release identity")
            provenance = {"schema": 1, **release, "archive": path.name, "archive_sha256": file_sha(path)}
            (Path(tmp) / RELEASE_PROVENANCE).write_bytes(
                (json.dumps(provenance, sort_keys=True, indent=2) + "\n").encode("ascii"))
        Path(tmp).rename(output)
    verify_zip(output / path.name, root, hashes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", type=Path, default=MODULE)
    parser.add_argument("--tag", help="require exact v<module.prop version> for release")
    parser.add_argument("--release-check", action="store_true", help="require full local history, a clean tagged tree and increasing versionCode")
    parser.add_argument("--upstream-archive", type=Path, metavar="TAR.GZ",
                        help="compare the server and UI to a local official ARM64 release")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build", type=Path, metavar="DIR", help="build, re-read and verify ZIP + sha256")
    mode.add_argument("--verify-zip", type=Path, metavar="ZIP", help="check an existing build against module/")
    args = parser.parse_args()
    try:
        version, hashes = verify_source(args.module, args.tag, args.upstream_archive)
        release = check_release(args.module, args.tag, hashes) if args.release_check else None
        if args.build:
            build(args.module, args.build, version, hashes, release)
        elif args.verify_zip:
            verify_zip(args.verify_zip, args.module, hashes)
    except (ValueError, OSError, EOFError, RuntimeError, tarfile.TarError, zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"verification failed: {exc}\n")


if __name__ == "__main__":
    main()
