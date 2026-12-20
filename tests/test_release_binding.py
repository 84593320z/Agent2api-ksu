"""Offline release provenance tests: execute the actual workflow guard, not a copy."""

from contextlib import contextmanager, redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_verify_module", ROOT / "scripts/verify-module.py")
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
COMMIT, TAG_OBJECT, OTHER = "a" * 40, "b" * 40, "c" * 40
REF_ENDPOINT = "repos/owner/project/git/ref/tags/v2.0"


@contextmanager
def working_directory(path):
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def workflow_text():
    path = ROOT / ".github/workflows/release.yml"
    if not path.is_file():
        raise unittest.SkipTest("test harness did not include .github/workflows/release.yml")
    return path.read_text(encoding="utf-8")


def workflow_guard():
    source = workflow_text()
    prefix = "          python3 - <<'PY'\n"
    start = source.index(prefix) + len(prefix)
    end = source.index("          PY\n", start)
    return compile(textwrap.dedent(source[start:end]), "release.yml:provenance-guard", "exec")


def ref(sha=COMMIT, kind="commit", name="refs/tags/v2.0"):
    return {"ref": name, "object": {"sha": sha, "type": kind}}


def annotated(sha=TAG_OBJECT, target=COMMIT, kind="commit"):
    return {"sha": sha, "object": {"sha": target, "type": kind}}


class ReleaseBinding(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "module"
        self.root.mkdir()
        prop = self.root / "module.prop"
        prop.write_text("id=agent2api\nversion=2.0\nversionCode=9\n", encoding="utf-8")
        self.hashes = {"module.prop": v.file_sha(prop)}

    @staticmethod
    def identity(tag_object=TAG_OBJECT):
        return {"tag": "v2.0", "commit": COMMIT, "tag_object": tag_object}

    def git_responses(self):
        return {
            ("rev-parse", "--is-shallow-repository"): b"false\n",
            ("rev-parse", "HEAD"): (COMMIT + "\n").encode(),
            ("rev-parse", "refs/tags/v2.0"): (TAG_OBJECT + "\n").encode(),
            ("rev-parse", "refs/tags/v2.0^{commit}"): (COMMIT + "\n").encode(),
            ("status", "--porcelain", "--untracked-files=all"): b"",
            ("ls-tree", "-rz", "--name-only", COMMIT + ":module"): b"module.prop\0",
            ("tag", "--list", "v[0-9]*"): b"v1.0\nv2.0\n",
            ("show", "refs/tags/v1.0:module/module.prop"): b"id=agent2api\nversion=1.0\nversionCode=8\n",
        }

    def check_release(self, responses):
        def git(argv, *, cwd):
            self.assertEqual((argv[0], cwd), ("git", self.base.resolve()))
            value = responses[tuple(argv[1:])]
            return value.pop(0) if isinstance(value, list) else value

        with patch.object(v.subprocess, "check_output", git):
            return v.check_release(self.root, "v2.0", self.hashes)

    def build(self, release=None, name="dist"):
        output = self.base / name
        with redirect_stdout(io.StringIO()):
            v.build(self.root, output, "2.0", self.hashes, release)
        return output

    def publish(self, responses, *, identity=None, proof_changes=None, proof_raw=None, changed_archive=False,
                mutate_files=None):
        archive = self.base / "agent2api-ksu-v2.0.zip"
        archive.write_bytes(b"verified archive fixture")
        checked = {"schema": 1, **(identity or self.identity(COMMIT)),
                   "archive": archive.name, "archive_sha256": v.file_sha(archive)}
        checked.update(proof_changes or {})
        (self.base / v.RELEASE_PROVENANCE).write_bytes(
            json.dumps(checked).encode() if proof_raw is None else proof_raw)
        if changed_archive:
            archive.write_bytes(b"different archive with its own matching sidecar")
        if mutate_files:
            mutate_files()
        calls = []

        def gh(argv, *, timeout):
            self.assertEqual(argv[:4], ["gh", "api", "--method", "GET"])
            self.assertEqual(timeout, 60)
            endpoint = argv[4]
            calls.append(endpoint)
            self.assertIn(endpoint, responses, "unexpected API request")
            value = responses[endpoint]
            value = value.pop(0) if isinstance(value, list) else value
            if isinstance(value, Exception):
                raise value
            return value if isinstance(value, bytes) else json.dumps(value).encode()

        with working_directory(self.base), redirect_stdout(io.StringIO()), \
                patch.dict(os.environ, {"GITHUB_REF_NAME": "v2.0", "GITHUB_REPOSITORY": "owner/project"}), \
                patch.object(subprocess, "check_output", gh):
            exec(workflow_guard(), {"__name__": "__main__"})
        return calls

    def test_release_check_returns_checked_ref_and_peeled_commit(self):
        self.assertEqual(self.check_release(self.git_responses()), self.identity())

    def test_release_check_detects_local_tag_movement_during_validation(self):
        responses = self.git_responses()
        responses[("rev-parse", "refs/tags/v2.0")] = [
            (TAG_OBJECT + "\n").encode(), (OTHER + "\n").encode()]
        with self.assertRaisesRegex(ValueError, "tag changed"):
            self.check_release(responses)

    def test_release_check_rejects_noncanonical_git_identity(self):
        for bad in ("abc", "A" * 40, COMMIT + "\n", "a" * 64):
            responses = self.git_responses()
            responses[("rev-parse", "refs/tags/v2.0")] = (bad + "\n").encode()
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "canonical GitHub"):
                self.check_release(responses)

    def test_release_build_atomically_adds_archive_bound_provenance(self):
        output = self.build(self.check_release(self.git_responses()))
        archive = output / "agent2api-ksu-v2.0.zip"
        self.assertEqual(json.loads((output / v.RELEASE_PROVENANCE).read_bytes()), {
            "schema": 1, **self.identity(), "archive": archive.name, "archive_sha256": v.file_sha(archive)})
        self.assertEqual({p.name for p in output.iterdir()},
                         {archive.name, archive.name + ".sha256", v.RELEASE_PROVENANCE})

    def test_non_release_build_does_not_claim_checked_provenance(self):
        self.assertFalse((self.build() / v.RELEASE_PROVENANCE).exists())

    def test_invalid_release_identity_publishes_no_output(self):
        for index, changes in enumerate(({"tag": "v2.1"}, {"commit": "abc"}, {"extra": "value"})):
            output = self.base / f"invalid-{index}"
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "checked release identity"):
                with redirect_stdout(io.StringIO()):
                    v.build(self.root, output, "2.0", self.hashes, {**self.identity(), **changes})
            self.assertFalse(output.exists())

    def test_main_only_passes_identity_from_a_successful_release_check(self):
        for release_check in (False, True):
            args = ["verify-module.py", "--build", str(self.base / "cli-dist")]
            if release_check:
                args += ["--tag", "v2.0", "--release-check"]
            with self.subTest(release_check=release_check), patch.object(sys, "argv", args), \
                    patch.object(v, "verify_source", return_value=("2.0", self.hashes)), \
                    patch.object(v, "check_release", return_value=self.identity()) as check, \
                    patch.object(v, "build") as build:
                v.main()
                self.assertEqual(check.call_count, int(release_check))
                self.assertEqual(build.call_args.args[-1], self.identity() if release_check else None)
        with patch.object(sys, "argv", args), patch.object(v, "verify_source", return_value=("2.0", self.hashes)), \
                patch.object(v, "check_release", side_effect=ValueError("dirty checkout")), \
                patch.object(v, "build") as build, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                v.main()
            self.assertEqual(error.exception.code, 1)
            build.assert_not_called()

    def test_publish_checks_lightweight_tag_and_rechecks_ref(self):
        self.assertEqual(self.publish({REF_ENDPOINT: ref()}), [REF_ENDPOINT, REF_ENDPOINT])

    def test_publish_peels_annotated_and_nested_tags(self):
        for nested in (False, True):
            responses = {REF_ENDPOINT: ref(TAG_OBJECT, "tag"),
                         "repos/owner/project/git/tags/" + TAG_OBJECT:
                             annotated(target=OTHER if nested else COMMIT, kind="tag" if nested else "commit")}
            if nested:
                responses["repos/owner/project/git/tags/" + OTHER] = annotated(OTHER)
            with self.subTest(nested=nested):
                calls = self.publish(responses, identity=self.identity())
                self.assertEqual(calls[0], calls[-1])
                self.assertEqual(len(calls), 4 if nested else 3)

    def test_publish_rejects_moved_or_recreated_annotated_ref_even_at_same_commit(self):
        for response in (ref(OTHER), ref(OTHER, "tag")):
            with self.subTest(response=response), self.assertRaisesRegex(SystemExit, "remote tag changed"):
                self.publish({REF_ENDPOINT: response}, identity=self.identity())

    def test_publish_rejects_changed_peeled_commit(self):
        responses = {REF_ENDPOINT: ref(TAG_OBJECT, "tag"),
                     "repos/owner/project/git/tags/" + TAG_OBJECT: annotated(target=OTHER)}
        with self.assertRaisesRegex(SystemExit, "remote tag commit changed"):
            self.publish(responses, identity=self.identity())

    def test_publish_rejects_ref_change_or_deletion_during_peeling(self):
        for second in (ref(OTHER, "tag"), subprocess.CalledProcessError(1, ["gh", "api"])):
            responses = {REF_ENDPOINT: [ref(TAG_OBJECT, "tag"), second],
                         "repos/owner/project/git/tags/" + TAG_OBJECT: annotated()}
            with self.subTest(second=second), self.assertRaises(SystemExit):
                self.publish(responses, identity=self.identity())

    def test_publish_fails_closed_on_missing_tag_or_bad_api_response(self):
        bad_responses = (subprocess.CalledProcessError(1, ["gh", "api"]),
                         subprocess.TimeoutExpired(["gh", "api"], 60), OSError("gh unavailable"),
                         b"not json", b"null", b"[]",
                         {"message": "Not Found"}, ref(name="refs/tags/other"), ref("invalid"),
                         ref(COMMIT, "tree"), ref(COMMIT, []), b"x" * 65537,
                         b'{"ref":"refs/tags/v2.0","ref":"refs/tags/v2.0"}')
        for response in bad_responses:
            with self.subTest(response=repr(response)[:80]), self.assertRaises(SystemExit):
                self.publish({REF_ENDPOINT: response})

    def test_publish_rejects_missing_or_mismatched_annotated_object(self):
        for tag in ({"sha": OTHER, "object": {"type": "commit", "sha": COMMIT}},
                    {"sha": TAG_OBJECT}, subprocess.CalledProcessError(1, ["gh", "api"])):
            responses = {REF_ENDPOINT: ref(TAG_OBJECT, "tag"), "repos/owner/project/git/tags/" + TAG_OBJECT: tag}
            with self.subTest(tag=tag), self.assertRaises(SystemExit):
                self.publish(responses, identity=self.identity())

    def test_publish_rejects_cyclic_or_unbounded_annotation_chains(self):
        responses = {REF_ENDPOINT: ref(TAG_OBJECT, "tag"),
                     "repos/owner/project/git/tags/" + TAG_OBJECT: annotated(target=OTHER, kind="tag"),
                     "repos/owner/project/git/tags/" + OTHER: annotated(OTHER, TAG_OBJECT, "tag")}
        with self.assertRaisesRegex(SystemExit, "cyclic"):
            self.publish(responses, identity=self.identity())
        chain = [f"{number:040x}" for number in range(1, 18)]
        responses = {REF_ENDPOINT: ref(chain[0], "tag")}
        responses.update({"repos/owner/project/git/tags/" + sha: annotated(sha, next_sha, "tag")
                          for sha, next_sha in zip(chain, chain[1:])})
        with self.assertRaisesRegex(SystemExit, "too deep"):
            self.publish(responses, identity=self.identity(chain[0]))

    def test_publish_rejects_wrong_or_corrupt_provenance_before_api(self):
        for changes in ({"schema": True}, {"schema": 2}, {"tag": "v2.1"}, {"commit": "invalid"},
                        {"tag_object": "A" * 40}, {"archive": "other.zip"}, {"archive_sha256": "invalid"},
                        {"unexpected": "field"}):
            with self.subTest(changes=changes), self.assertRaises(SystemExit):
                self.publish({}, proof_changes=changes)
        for raw in (b"", b"null", b"{}", b'{"schema":1,"schema":1}', b"x" * 2049):
            with self.subTest(raw=raw[:30]), self.assertRaises(SystemExit):
                self.publish({}, proof_raw=raw)

    def test_publish_rejects_archive_from_another_build_before_api(self):
        with self.assertRaisesRegex(SystemExit, "archive differs"):
            self.publish({}, changed_archive=True)

    def test_publish_rejects_missing_or_non_file_provenance_and_missing_archive(self):
        for directory in (False, True):
            def remove_proof():
                proof = self.base / v.RELEASE_PROVENANCE
                proof.unlink()
                if directory:
                    proof.mkdir()
            with self.subTest(directory=directory), self.assertRaisesRegex(SystemExit, "missing or invalid"):
                self.publish({}, mutate_files=remove_proof)
        (self.base / v.RELEASE_PROVENANCE).rmdir()
        with self.assertRaisesRegex(SystemExit, "invalid checked release provenance"):
            self.publish({}, mutate_files=lambda: (self.base / "agent2api-ksu-v2.0.zip").unlink())

    def test_guard_runs_immediately_before_release_without_executing_artifact_code(self):
        workflow = workflow_text()
        guard_end = workflow.index("          PY\n") + len("          PY\n")
        self.assertTrue(workflow[guard_end:].startswith('          gh release create "$GITHUB_REF_NAME"'))
        self.assertIn('--verify-tag', workflow[guard_end:])
        self.assertIn("path: ${{ runner.temp }}/module-dist/", workflow)


if __name__ == "__main__":
    unittest.main()
