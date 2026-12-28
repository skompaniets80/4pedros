import hashlib
import json
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import publish_release as publisher
import release


class FakeGitHub:
    """In-memory release service; never accesses GitHub or credentials."""
    def __init__(self):
        self.remote = None
        self.tagged = None
        self.calls = []
        self.data = None
        self.fail_upload = False

    def find(self, tag):
        return self.remote

    def tag_commit(self, tag):
        return self.tagged

    def cli(self, *args):
        self.calls.append(args[0])
        if args[0] == "create":
            self.remote = {
                "draft": True, "prerelease": True, "assets": [],
                "target_commitish": args[args.index("--target") + 1],
                "body": args[args.index("--notes-file") + 1].read_text(),
                "html_url": "https://github.com/skompaniets80/4pedros/releases/tag/v0.1.3"
            }
        elif args[0] == "upload":
            if self.fail_upload:
                raise RuntimeError("simulated upload failure")
            self.data = args[2].read_bytes()
            self.remote["assets"] = [{
                "name": args[2].name, "size": len(self.data),
                "digest": "sha256:" + hashlib.sha256(self.data).hexdigest()
            }]
        elif args[0] == "download":
            args[-1].write_bytes(self.data)
        elif args[0] == "edit":
            self.remote["draft"] = False
            self.tagged = self.remote["target_commitish"]
        else:
            raise AssertionError(args)


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.version = "0.1.3"
        self.commit = "a" * 40
        self.archive = self.root / "FourPedrosSmokeTest.zip"
        (self.root / "CHANGELOG.md").write_text(
            "# Changelog\n\n## 0.1.3 — 2026-12-28\n\n- Four directions\n\n"
            "## 0.1.2 — 2026-12-28\n\n- Tracing\n", encoding="utf-8")
        self.make_package()
        self.gh = FakeGitHub()

    def make_package(self, version=None, commit=None, extra=None):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("ModInfo.xml", f'<xml><Name value="{release.MOD}"/><Version value="{self.version}"/></xml>')
            archive.writestr(release.DLL, b"compiled mod")
            archive.writestr("BuildInfo.json", json.dumps({
                "version": version or self.version, "commit": commit or self.commit
            }))
            if extra:
                archive.writestr(extra, b"not allowed")

    def publish(self):
        publisher.publish(self.root, self.archive, self.commit, self.gh)

    def test_changelog_notes_are_version_specific_and_required(self):
        self.assertEqual(publisher.notes_for(self.root, "0.1.3"), "- Four directions")
        self.assertEqual(publisher.notes_for(self.root, "0.1.2"), "- Tracing")
        with self.assertRaisesRegex(ValueError, "Missing"):
            publisher.notes_for(self.root, "0.1.4")
        with (self.root / "CHANGELOG.md").open("a") as stream:
            stream.write("\n## 0.1.3 — 2026-12-28\n\n- Duplicate\n")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            publisher.notes_for(self.root, "0.1.3")

    def test_build_input_changes_require_a_new_version(self):
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.root), *args],
                                           stderr=subprocess.STDOUT).decode().strip()

        git("init", "-q")
        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.invalid")
        git("config", "commit.gpgsign", "false")
        git("config", "core.hooksPath", "/dev/null")
        mod = self.root / "mod" / "ModInfo.xml"
        mod.parent.mkdir()
        mod.write_text(f'<xml><Name value="{release.MOD}"/><Version value="0.1.3"/></xml>')
        source = self.root / "src"
        source.mkdir()
        code = source / "Test.cs"
        code.write_text("before")
        git("add", "mod", "src", "CHANGELOG.md")
        git("commit", "-qm", "base")
        base = git("rev-parse", "HEAD")
        (self.root / "README.md").write_text("docs")
        git("add", "README.md")
        git("commit", "-qm", "docs")
        publisher.check_version_bump(self.root, "0.1.3", base)
        code.write_text("after")
        git("add", "src")
        git("commit", "-qm", "code")
        with self.assertRaisesRegex(ValueError, "without a version bump"):
            publisher.check_version_bump(self.root, "0.1.3", base)
        mod.write_text(mod.read_text().replace("0.1.3", "0.1.4"))
        git("add", "mod")
        git("commit", "-qm", "version bump")
        publisher.check_version_bump(self.root, "0.1.4", base)

    def test_wrong_version_or_commit_rejected_before_publication(self):
        for version, commit in (("0.1.2", self.commit), (self.version, "b" * 40)):
            self.make_package(version=version, commit=commit)
            with self.assertRaisesRegex(ValueError, "BuildInfo"):
                self.publish()
        self.assertFalse(self.gh.calls)

    def test_game_dll_rejected_before_publication(self):
        self.make_package(extra="Assembly-CSharp.dll")
        with self.assertRaisesRegex(ValueError, "Game/runtime DLL"):
            self.publish()
        self.assertFalse(self.gh.calls)

    def test_draft_upload_verify_publish_and_idempotent(self):
        self.publish()
        self.assertEqual(self.gh.calls, ["create", "upload", "edit"])
        self.assertEqual(self.gh.data, self.archive.read_bytes())
        self.assertFalse(self.gh.remote["draft"])
        self.assertTrue(self.gh.remote["prerelease"])
        self.assertIn("Four directions", self.gh.remote["body"])
        self.assertNotIn("- Tracing", self.gh.remote["body"])
        self.assertIn(self.commit, self.gh.remote["body"])
        self.publish()
        self.assertEqual(self.gh.calls, ["create", "upload", "edit"])

    def test_resumes_draft_after_upload_failure(self):
        self.gh.fail_upload = True
        with self.assertRaisesRegex(RuntimeError, "simulated"):
            self.publish()
        self.assertTrue(self.gh.remote["draft"])
        self.gh.fail_upload = False
        self.publish()
        self.assertEqual(self.gh.calls, ["create", "upload", "upload", "edit"])

    def test_existing_tag_for_different_commit_is_not_modified(self):
        self.gh.tagged = "b" * 40
        with self.assertRaisesRegex(ValueError, "different commit"):
            self.publish()
        self.assertFalse(self.gh.calls)

    def test_conflicting_asset_never_overwritten(self):
        self.publish()
        self.gh.remote["assets"][0]["digest"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(ValueError, "different checksum"):
            self.publish()
        self.assertEqual(self.gh.calls, ["create", "upload", "edit"])

    def test_missing_digest_falls_back_to_download(self):
        self.publish()
        del self.gh.remote["assets"][0]["digest"]
        self.publish()
        self.assertEqual(self.gh.calls, ["create", "upload", "edit", "download"])

    def test_lookup_failure_does_not_create_release(self):
        with patch.object(self.gh, "find", side_effect=RuntimeError("unauthorized")):
            with self.assertRaisesRegex(RuntimeError, "unauthorized"):
                self.publish()
        self.assertFalse(self.gh.calls)


if __name__ == "__main__":
    unittest.main()
