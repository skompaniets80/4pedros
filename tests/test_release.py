import io
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import release


def package(entries, symlink=None):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, value in entries.items():
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = ((stat.S_IFLNK if name == symlink
                                    else stat.S_IFREG) | 0o644) << 16
            archive.writestr(entry, value)
    return data.getvalue()


def sample():
    return {"ModInfo.xml": (release.ROOT / "mod" / "ModInfo.xml").read_bytes(),
            release.DLL: b"test assembly", "Config/items.xml": b"<configs/>"}


class ReleaseTests(unittest.TestCase):
    def test_source_configuration(self):
        self.assertEqual(release.verify_source(release.ROOT),
                         release.mod_version(sample()["ModInfo.xml"]))

    def test_build_packages_only_mod_files(self):
        import shutil
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repo"
            root.mkdir()
            shutil.copytree(release.ROOT / "src", root / "src")
            shutil.copytree(release.ROOT / "mod", root / "mod")
            sdk = Path(directory) / "sdk"
            for name in ("Managed/Assembly-CSharp.dll",
                         "Managed/UnityEngine.CoreModule.dll", "Harmony/0Harmony.dll"):
                path = sdk / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"game reference")
            dll = root / "src/FourPedros.Game/bin/Release/net48" / release.DLL
            def mock_build(*args, **kwargs):
                dll.parent.mkdir(parents=True, exist_ok=True)
                dll.write_bytes(b"compiled mod")
            output = Path(directory) / "release.zip"
            with patch.object(release, "run", side_effect=mock_build) as run:
                release.build(root, sdk, "/dotnet", output, "test-commit")
                self.assertIn(f"-p:GameManagedDir={sdk / 'Managed'}", run.call_args.args)
            files = release.read_package(output.read_bytes())
            self.assertEqual(set(files), {release.DLL, "ModInfo.xml", "BuildInfo.json"})
            self.assertIn(b"test-commit", files["BuildInfo.json"])

    def test_valid_package(self):
        self.assertEqual(release.read_package(package(sample())), sample())

    def test_bad_path(self):
        for name in ("../escape", "/etc/passwd", "Config/../escape", "Config\\escape"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.read_package(package({**sample(), name: b"bad"}))

    def test_symlink(self):
        with self.assertRaises(ValueError):
            release.read_package(package({**sample(), "link": b"../other"}, symlink="link"))

    def test_case_collision_and_game_dll(self):
        for name in ("MODINFO.XML", "0Harmony.dll", "Assembly-CSharp.dll"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.read_package(package({**sample(), name: b"bad"}))

    def test_missing_mod_dll(self):
        with self.assertRaises(ValueError):
            release.read_package(package({"ModInfo.xml": sample()["ModInfo.xml"]}))

    def test_install_and_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            mods = base / "Mods"
            storage = base / "backups"
            other = mods / "OtherMod"
            other.mkdir(parents=True)
            (other / "keep").write_text("intact")
            calls = []
            self.assertTrue(release.install(sample(), mods, storage,
                                            before=lambda: calls.append("stop"),
                                            after=lambda: calls.append("start")))
            self.assertFalse(release.install(sample(), mods, storage,
                                             before=lambda: calls.append("unexpected")))
            self.assertEqual(calls, ["stop", "start"])
            self.assertTrue(release.matches(mods / release.MOD, sample()))
            self.assertEqual((other / "keep").read_text(), "intact")

    def test_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            mods = base / "Mods"
            storage = base / "backups"
            release.install(sample(), mods, storage)
            new = {**sample(), release.DLL: b"new"}
            calls = []
            def failed():
                calls.append("start")
                raise RuntimeError("loader timeout")
            with self.assertRaises(RuntimeError):
                release.install(new, mods, storage,
                                before=lambda: calls.append("stop"),
                                after=failed,
                                stop_failed=lambda: calls.append("stop failed release"),
                                start_previous=lambda: calls.append("restart previous"))
            self.assertTrue(release.matches(mods / release.MOD, sample()))
            self.assertEqual(calls, ["stop", "start", "stop failed release", "restart previous"])

    def test_old_log_does_not_confirm_new_deployment(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(release, "SERVER", Path(directory)):
            log = Path(directory) / "output_log__old.txt"
            line = f"Initialized code in mod '{release.MOD}'\n"
            log.write_text(line)
            snapshot = release.server_logs()
            self.assertFalse(release.initialized_since(snapshot))
            with log.open("a") as stream:
                stream.write(line)
            self.assertTrue(release.initialized_since(snapshot))


if __name__ == "__main__":
    unittest.main()
