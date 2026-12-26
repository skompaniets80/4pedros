#!/usr/bin/python3
"""Build a mod package or install one using an isolated, validated directory swap."""
import argparse
import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile

MOD = "FourPedrosSmokeTest"
DLL = "FourPedros.SmokeTest.dll"
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_CONTENT = 128 * 1024 * 1024
SERVER = Path("/opt/7dtd/server")
SERVICE = "7dtd.service"
SYSTEMCTL = "/usr/bin/systemctl"
ROOT = Path(__file__).resolve().parents[1]


def run(*args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, **kwargs)


def mod_version(xml):
    root = ET.fromstring(xml)
    name = root.find("Name")
    version = root.find("Version")
    if root.tag != "xml" or name is None or name.get("value") != MOD:
        raise ValueError(f"ModInfo.xml must identify {MOD}")
    if version is None or not version.get("value"):
        raise ValueError("Missing version in ModInfo.xml")
    return version.get("value")


def verify_source(root):
    version = mod_version((root / "mod" / "ModInfo.xml").read_bytes())
    project = ET.parse(root / "src/FourPedros.Game/FourPedros.Game.csproj")
    values = {tag: project.findtext(f".//{tag}") for tag in
              ("TargetFramework", "LangVersion", "PlatformTarget", "AssemblyName", "Version")}
    expected = {"TargetFramework": "net48", "LangVersion": "9.0",
                "PlatformTarget": "AnyCPU", "AssemblyName": "FourPedros.SmokeTest",
                "Version": version}
    if values != expected:
        raise ValueError(f"Project settings differ from target configuration: {values}")
    return version


def valid_name(name):
    parts = name.split("/")
    return (len(name) <= 240 and all(p not in ("", ".", "..") for p in parts)
            and not any(c in name for c in ("\\", ":", "\x00"))
            and not name.startswith("/"))


def read_package(data):
    if not data or len(data) > MAX_ARCHIVE:
        raise ValueError("Missing or oversized ZIP")
    contents = {}
    seen = set()
    total = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            name = info.filename
            mode = (info.external_attr >> 16) & 0xFFFF
            kind = stat.S_IFMT(mode)
            if (not valid_name(name) or info.is_dir() or
                    kind not in (0, stat.S_IFREG) or name.casefold() in seen):
                raise ValueError(f"Unsafe or duplicate ZIP entry: {name}")
            seen.add(name.casefold())
            total += info.file_size
            if len(seen) > 5000 or total > MAX_CONTENT:
                raise ValueError("Package exceeds content limits")
            # Game binaries must never be published or installed as mod dependencies.
            basename = Path(name).name
            if (basename == "0Harmony.dll" or basename == "Assembly-CSharp.dll"
                    or basename.startswith("UnityEngine.") or basename == "mscorlib.dll"
                    or basename == "netstandard.dll"):
                raise ValueError(f"Game/runtime DLL in package: {name}")
            contents[name] = archive.read(info)
    if "ModInfo.xml" not in contents or not contents.get(DLL):
        raise ValueError("Package must contain ModInfo.xml and the mod DLL")
    mod_version(contents["ModInfo.xml"])
    return contents


def build(root, sdk_dir, dotnet, output, commit):
    version = verify_source(root)
    managed = sdk_dir / "Managed"
    harmony = sdk_dir / "Harmony"
    for path in (managed / "Assembly-CSharp.dll", managed / "UnityEngine.CoreModule.dll",
                 harmony / "0Harmony.dll"):
        if not path.is_file():
            raise FileNotFoundError(f"Missing game reference: {path}")
    project = root / "src/FourPedros.Game/FourPedros.Game.csproj"
    env = os.environ.copy()
    # The installer passes the real dotnet executable; avoid stale app-host overrides.
    env.pop("DOTNET_ROOT", None)
    env.pop("DOTNET_ROOT_ARM64", None)
    run(dotnet, "build", project, "-c", "Release", "-t:Rebuild",
        f"-p:GameManagedDir={managed}", f"-p:HarmonyDir={harmony}", env=env)
    dll = project.parent / "bin/Release/net48" / DLL
    files = {DLL: dll.read_bytes(),
             "BuildInfo.json": (json.dumps({"commit": commit, "version": version},
                                           sort_keys=True) + "\n").encode()}
    for path in sorted((root / "mod").rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Symlink in mod source: {path}")
        if path.is_file():
            name = path.relative_to(root / "mod").as_posix()
            if name in files:
                raise ValueError(f"Reserved package entry: {name}")
            files[name] = path.read_bytes()
    output.parent.mkdir(parents=True, exist_ok=True)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    data = stream.getvalue()
    read_package(data)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(output)
    print(f"Built {output} ({version}, {commit})", flush=True)


@contextlib.contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def matches(target, files):
    if not target.is_dir() or target.is_symlink():
        return False
    entries = list(target.rglob("*"))
    if any(p.is_symlink() for p in entries):
        return False
    names = {p.relative_to(target).as_posix() for p in entries if p.is_file()}
    return names == files.keys() and all((target / name).read_bytes() == data
                                         for name, data in files.items())


def install(files, mods, storage, before=lambda: None, after=lambda: None,
            stop_failed=lambda: None, start_previous=lambda: None):
    """Only modify the named mod. Keep backups outside the game's Mods directory."""
    mods.mkdir(parents=True, exist_ok=True)
    storage.mkdir(parents=True, exist_ok=True)
    target = mods / MOD
    with lock(storage / "deploy.lock"):
        if target.is_symlink() or (target.exists() and not target.is_dir()):
            raise ValueError(f"Unexpected mod path: {target}")
        if matches(target, files):
            print(f"Already installed: {target}", flush=True)
            return False
        stage = Path(tempfile.mkdtemp(prefix="stage-", dir=storage))
        stage.chmod(0o755)
        backup = storage / ("backup-" + uuid.uuid4().hex)
        stopped = swapped = saved = False
        try:
            for name, data in files.items():
                destination = stage / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
            before()
            stopped = True
            if target.exists():
                target.rename(backup)
                saved = True
            stage.rename(target)
            swapped = True
            after()
        except BaseException:
            if stopped:
                # The new process must be stopped before restoring files.
                try:
                    stop_failed()
                    if swapped:
                        target.rename(storage / ("failed-" + uuid.uuid4().hex))
                    if saved:
                        backup.rename(target)
                    start_previous()
                except Exception as rollback_error:
                    print(f"Rollback failed: {rollback_error}; backup: {backup}",
                          file=sys.stderr, flush=True)
            raise
        finally:
            if stage.exists():
                shutil.rmtree(stage)
        # Keep the three most recent previous installations.
        backups = sorted(storage.glob("backup-*"), key=lambda p: p.stat().st_mtime,
                         reverse=True)
        for previous in backups[3:]:
            if previous.is_dir() and not previous.is_symlink():
                shutil.rmtree(previous)
        print(f"Installed {target}", flush=True)
        return True


def server_logs():
    result = {}
    for path in SERVER.glob("output_log__*.txt"):
        try:
            info = path.stat()
            result[path] = (info.st_ino, info.st_size)
        except FileNotFoundError:
            pass
    return result


def initialized_since(snapshot):
    marker = f"Initialized code in mod '{MOD}'".encode()
    for path, (inode, size) in server_logs().items():
        prior_inode, prior_size = snapshot.get(path, (None, 0))
        offset = prior_size if inode == prior_inode and size >= prior_size else 0
        if size <= offset:
            continue
        try:
            with path.open("rb") as stream:
                stream.seek(offset)
                if marker in stream.read():
                    return True
        except FileNotFoundError:
            pass
    return False


def deploy_server():
    if len(sys.argv) != 2:
        raise ValueError("deploy-server takes no arguments")
    files = read_package(sys.stdin.buffer.read(MAX_ARCHIVE + 1))
    snapshot = {}
    def stop():
        run("sudo", "-n", SYSTEMCTL, "stop", SERVICE)
    def before():
        stop()
        snapshot.update(server_logs())
    def start():
        run("sudo", "-n", SYSTEMCTL, "start", SERVICE)
    def after():
        start()
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            active = subprocess.run([SYSTEMCTL, "is-active", "--quiet", SERVICE]).returncode == 0
            if active and initialized_since(snapshot):
                print("Server loaded the new mod.", flush=True)
                return
            time.sleep(2)
        raise RuntimeError("Server did not confirm ModAPI initialization within 180 seconds")
    install(files, SERVER / "Mods", SERVER / ".4pedros-deploy",
            before=before, after=after, stop_failed=stop, start_previous=start)
    # A previous attempt may already have installed these exact bytes.
    run(SYSTEMCTL, "is-active", "--quiet", SERVICE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser("check")
    build_parser = subs.add_parser("build")
    build_parser.add_argument("--sdk-dir", required=True, type=Path)
    build_parser.add_argument("--dotnet", default="dotnet")
    build_parser.add_argument("--output", required=True, type=Path)
    build_parser.add_argument("--commit", required=True)
    client = subs.add_parser("deploy-client")
    client.add_argument("--archive", required=True, type=Path)
    client.add_argument("--mods", required=True, type=Path)
    subs.add_parser("deploy-server")
    args = parser.parse_args()
    if args.command == "check":
        print(f"Source validation OK: {verify_source(ROOT)}")
    elif args.command == "build":
        build(ROOT, args.sdk_dir.expanduser().resolve(), args.dotnet,
              args.output.expanduser().resolve(), args.commit)
    elif args.command == "deploy-client":
        files = read_package(args.archive.read_bytes())
        mods = args.mods.expanduser().resolve()
        install(files, mods, mods.parent / ".4pedros-deploy")
    else:
        deploy_server()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
