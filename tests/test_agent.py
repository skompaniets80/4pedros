import contextlib
import io
import json
from pathlib import Path
import subprocess
import shutil
import zipfile
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import macos_agent as agent
import install_agent


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        (self.state / "repo").mkdir()
        self.client_mods = self.state / "Steam" / "Mods"
        self.client_mods.parent.mkdir()
        self.config = {"sdk_dir": "/sdk", "dotnet": "/dotnet", "ssh_key": "/key",
                       "vps": "admin@host", "client_mods": str(self.client_mods)}
        (self.state / "config.json").write_text(json.dumps(self.config))
        self.sha = "a" * 40
        self.archive = self.state / "releases" / self.sha / "FourPedrosSmokeTest.zip"
        self.archive.parent.mkdir(parents=True)
        self.calls = []

    def git(self, repo, *args, **kwargs):
        self.calls.append(args)
        result = agent.REPOSITORY if args[:2] == ("remote", "get-url") else self.sha
        return subprocess.CompletedProcess(args, 0, stdout=result)

    def test_defers_deployment_while_game_open(self):
        self.archive.write_bytes(b"already built")
        with patch.object(agent, "git", self.git), patch.object(agent, "game_running", return_value=True), patch.object(agent, "run") as run:
            with contextlib.redirect_stdout(io.StringIO()) as output:
                agent.sync(self.state)
                agent.sync(self.state)
            run.assert_not_called()
            self.assertEqual(output.getvalue().count("waiting for"), 1)
        self.assertNotIn("deployed", json.loads((self.state / "status.json").read_text()))

    def test_server_then_client_and_skip_success(self):
        self.archive.write_bytes(b"already built")
        with patch.object(agent, "git", self.git), patch.object(agent, "game_running", return_value=False), patch.object(agent, "run") as run:
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 2)
            self.assertEqual(run.call_args_list[0].args[0], "/usr/bin/ssh")
            self.assertIn("deploy-client", run.call_args_list[1].args)
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 2)
            self.assertEqual(run.call_args_list[0].kwargs["stderr"], subprocess.STDOUT)
        status = json.loads((self.state / "status.json").read_text())
        self.assertEqual(status["deployed"], self.sha)
        self.assertEqual(status["client_mods"], str(self.client_mods))

    def enable_publishing(self):
        self.config.update(publish_releases=True, gh="/gh")
        (self.state / "config.json").write_text(json.dumps(self.config))

    def test_publish_after_both_deployments_once(self):
        self.archive.write_bytes(b"already built")
        self.enable_publishing()
        with patch.object(agent, "git", self.git), patch.object(agent, "game_running", return_value=False), patch.object(agent, "run") as run:
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 3)
            self.assertEqual(run.call_args_list[0].args[0], "/usr/bin/ssh")
            self.assertIn("deploy-client", run.call_args_list[1].args)
            self.assertIn("publish", run.call_args_list[2].args)
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 3)
        status = json.loads((self.state / "status.json").read_text())
        self.assertIn(self.sha, status["published_releases"])
        self.assertFalse(status["pending_releases"])

    def test_backfills_current_deployed_archive_without_restart(self):
        self.archive.write_bytes(b"deployed package")
        self.enable_publishing()
        (self.state / "status.json").write_text(json.dumps({
            "deployed": self.sha, "processed": self.sha,
            "last_package": str(self.archive), "client_mods": str(self.client_mods)
        }))
        with patch.object(agent, "git", self.git), patch.object(agent, "run") as run:
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 1)
            self.assertIn("publish", run.call_args.args)
            self.assertIn(self.archive, run.call_args.args)

    def test_upload_failure_does_not_fail_deployment_and_retries(self):
        self.archive.write_bytes(b"already built")
        self.enable_publishing()
        fail = True

        def run(*args, **kwargs):
            if "publish" in args and fail:
                raise subprocess.CalledProcessError(1, args)

        with patch.object(agent, "git", self.git), patch.object(agent, "game_running", return_value=False), patch.object(agent, "run", side_effect=run) as mocked:
            agent.sync(self.state)
            status = json.loads((self.state / "status.json").read_text())
            self.assertEqual(status["deployed"], self.sha)
            self.assertNotIn("failed", status)
            self.assertIn(self.sha, status["pending_releases"])
            agent.sync(self.state)
            self.assertEqual(len(mocked.call_args_list), 3)  # Backoff avoids hammering GitHub.
            fail = False
            agent.sync(self.state, retry=True)
            self.assertEqual(len(mocked.call_args_list), 4)
            self.assertIn("publish", mocked.call_args.args)
        status = json.loads((self.state / "status.json").read_text())
        self.assertIn(self.sha, status["published_releases"])
        self.assertFalse(status["pending_releases"])

    def test_no_release_when_server_deployment_fails(self):
        self.archive.write_bytes(b"already built")
        self.enable_publishing()
        failure = subprocess.CalledProcessError(1, ["/usr/bin/ssh"])
        with patch.object(agent, "git", self.git), patch.object(agent, "game_running", return_value=False), patch.object(agent, "run", side_effect=failure) as run:
            with self.assertRaises(RuntimeError):
                agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 1)
        self.assertNotIn("pending_releases", json.loads((self.state / "status.json").read_text()))

    def test_failed_server_prevents_client_update(self):
        self.archive.write_bytes(b"already built")
        failure = subprocess.CalledProcessError(1, ["/usr/bin/ssh"])
        with patch.object(agent, "git", self.git), patch.object(agent, "game_running", return_value=False), patch.object(agent, "run", side_effect=failure) as run:
            with self.assertRaisesRegex(RuntimeError, "deploy.log"):
                agent.sync(self.state)
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 1)
        self.assertEqual(json.loads((self.state / "status.json").read_text())["failed"], self.sha)

    def test_migrates_existing_package_without_server_deployment(self):
        prev_sha = "b" * 40
        zip_path = self.state / "releases" / prev_sha / "FourPedrosSmokeTest.zip"
        zip_path.parent.mkdir(parents=True)
        zip_path.write_bytes(b"existing deployed package")
        previous_mods = self.state / "Legacy" / "Mods"
        previous = previous_mods / agent.MOD
        previous.mkdir(parents=True)
        (previous / "old").write_text("preserve")
        other = previous_mods / "OtherMod"
        other.mkdir()
        self.config["previous_client_mods"] = [str(previous_mods)]
        (self.state / "config.json").write_text(json.dumps(self.config))
        (self.state / "status.json").write_text(json.dumps({
            "deployed": prev_sha, "processed": prev_sha, "last_package": str(zip_path)
        }))
        with patch.object(agent, "git", self.git), patch.object(agent, "game_running", return_value=False), patch.object(agent, "run") as run, patch.object(agent.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)):
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 1)
            self.assertIn("deploy-client", run.call_args_list[0].args)
            self.assertIn(zip_path, run.call_args_list[0].args)
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 1)
        self.assertFalse(previous.exists())
        self.assertTrue(other.is_dir())
        backups = list((previous_mods.parent / ".4pedros-deploy").glob("migrated-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "old").read_text(), "preserve")
        status = json.loads((self.state / "status.json").read_text())
        self.assertEqual(status["deployed"], prev_sha)
        self.assertEqual(status["processed"], self.sha)
        self.assertEqual(status["client_mods"], str(self.client_mods))
        self.assertEqual(json.loads((self.state / "config.json").read_text())["previous_client_mods"], [])

    def test_client_migration_installs_real_zip_and_preserves_old_copy(self):
        repo_scripts = self.state / "repo" / "scripts"
        repo_scripts.mkdir()
        shutil.copyfile(Path(agent.__file__).with_name("release.py"), repo_scripts / "release.py")
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("ModInfo.xml", '<xml><Name value="FourPedrosSmokeTest"/><Version value="0.1.2"/></xml>')
            archive.writestr("FourPedros.SmokeTest.dll", b"mod DLL")
        legacy = self.state / "Legacy" / "Mods"
        previous = legacy / agent.MOD
        previous.mkdir(parents=True)
        (previous / "old").write_text("previous version")
        self.config["previous_client_mods"] = [str(legacy)]
        (self.state / "config.json").write_text(json.dumps(self.config))
        (self.state / "status.json").write_text(json.dumps({
            "deployed": self.sha, "processed": self.sha, "last_package": str(self.archive)
        }))
        with patch.object(agent, "git", self.git), patch.object(agent, "game_running", return_value=False):
            agent.sync(self.state)
        self.assertEqual((self.client_mods / agent.MOD / "FourPedros.SmokeTest.dll").read_bytes(),
                         b"mod DLL")
        self.assertFalse(previous.exists())
        self.assertIn("Installed", (self.archive.parent / "deploy.log").read_text())

    def test_subprocess_details_are_separated(self):
        log_path = self.state / "detail.log"
        with contextlib.redirect_stdout(io.StringIO()) as output:
            agent.run_logged(log_path, sys.executable, "-c",
                             "import sys; print('test output'); print('test error', file=sys.stderr)")
        self.assertEqual(output.getvalue(), "")
        self.assertIn("test output", log_path.read_text())
        self.assertIn("test error", log_path.read_text())

    def test_installer_defaults_migrate_legacy_and_preserve_custom(self):
        self.assertEqual(install_agent.default_client_mods({}), install_agent.STEAM_MODS)
        self.assertEqual(install_agent.default_client_mods({"client_mods": str(install_agent.LEGACY_MODS)}),
                         install_agent.STEAM_MODS)
        self.assertEqual(install_agent.default_client_mods({"client_mods": str(self.client_mods)}),
                         self.client_mods)


if __name__ == "__main__":
    unittest.main()
