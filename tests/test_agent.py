import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import macos_agent as agent


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        (self.state / "repo").mkdir()
        (self.state / "config.json").write_text(json.dumps({
            "sdk_dir": "/sdk", "dotnet": "/dotnet", "ssh_key": "/key",
            "vps": "admin@host", "client_mods": "/client/Mods"}))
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
            agent.sync(self.state)
            run.assert_not_called()
        self.assertFalse((self.state / "status.json").exists())

    def test_server_then_client_and_skip_success(self):
        self.archive.write_bytes(b"already built")
        with patch.object(agent, "git", self.git), patch.object(agent, "game_running", return_value=False), patch.object(agent, "run") as run:
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 2)
            self.assertEqual(run.call_args_list[0].args[0], "/usr/bin/ssh")
            self.assertIn("deploy-client", run.call_args_list[1].args)
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 2)
        status = json.loads((self.state / "status.json").read_text())
        self.assertEqual(status["deployed"], self.sha)

    def test_failed_server_prevents_client_update(self):
        self.archive.write_bytes(b"already built")
        failure = subprocess.CalledProcessError(1, ["/usr/bin/ssh"])
        with patch.object(agent, "git", self.git), patch.object(agent, "game_running", return_value=False), patch.object(agent, "run", side_effect=failure) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                agent.sync(self.state)
            agent.sync(self.state)
            self.assertEqual(len(run.call_args_list), 1)
        self.assertEqual(json.loads((self.state / "status.json").read_text())["failed"], self.sha)


if __name__ == "__main__":
    unittest.main()
