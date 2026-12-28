#!/usr/bin/env python3
"""Install or refresh the per-user macOS launchd build agent."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import time

LABEL = "com.4pedros.ci"
STATE = Path.home() / "Library/Application Support/4pedros-ci"
STEAM_MODS = Path.home() / "Library/Application Support/Steam/steamapps/common/7 Days To Die/Mods"
LEGACY_MODS = Path.home() / "Library/Application Support/7DaysToDie/Mods"


def previous_config():
    path = STATE / "config.json"
    return json.loads(path.read_text()) if path.exists() else {}


def default_client_mods(old):
    existing = Path(old["client_mods"]) if old.get("client_mods") else None
    if not existing or existing.resolve() == LEGACY_MODS.resolve():
        return STEAM_MODS
    return existing


def main():
    old = previous_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vps", default=old.get("vps"), help="SSH destination, e.g. harasser@host")
    parser.add_argument("--ssh-key", type=Path,
                        default=old.get("ssh_key", Path.home() / ".ssh/4pedros-deploy"))
    parser.add_argument("--sdk-dir", type=Path,
                        default=old.get("sdk_dir", Path.home() / "7dtd-sdk/v3.5.0-b16/linux-server"))
    parser.add_argument("--client-mods", type=Path, default=default_client_mods(old))
    parser.add_argument("--dotnet", type=Path,
                        default=old.get("dotnet", shutil.which("dotnet") or "/usr/local/share/dotnet/dotnet"))
    parser.add_argument("--interval", type=int, default=old.get("interval", 60))
    parser.add_argument("--publish-releases", action=argparse.BooleanOptionalAction,
                        default=old.get("publish_releases", False),
                        help="Publish successfully deployed ZIPs to GitHub Releases")
    parser.add_argument("--gh", type=Path,
                        default=old.get("gh") or shutil.which("gh") or "/opt/homebrew/bin/gh")
    args = parser.parse_args()
    if sys.platform != "darwin" or os.getuid() == 0:
        raise SystemExit("Run under your normal macOS user, without sudo.")
    if not args.vps or args.vps.startswith("-") or args.interval < 30:
        raise SystemExit("Specify --vps and an interval of at least 30 seconds.")
    sdk = args.sdk_dir.expanduser().resolve()
    client_mods = args.client_mods.expanduser().resolve()
    if not client_mods.parent.is_dir():
        raise SystemExit(f"Game directory not found: {client_mods.parent}; specify --client-mods.")
    for path in (sdk / "Managed/Assembly-CSharp.dll",
                 sdk / "Managed/UnityEngine.CoreModule.dll", sdk / "Harmony/0Harmony.dll",
                 args.ssh_key.expanduser(), args.dotnet.expanduser()):
        if not path.is_file():
            raise SystemExit(f"Missing dependency: {path}")
    gh = args.gh.expanduser().resolve()
    if args.publish_releases:
        if not gh.is_file():
            raise SystemExit("Install GitHub CLI (gh) or specify --gh PATH before enabling publishing.")
        subprocess.run([str(gh), "auth", "status", "--hostname", "github.com"], check=True)
    STATE.mkdir(parents=True, exist_ok=True)
    STATE.chmod(0o700)
    agent = STATE / "macos_agent.py"
    previous = {Path(p).resolve() for p in old.get("previous_client_mods", [])}
    if old.get("client_mods"):
        previous.add(Path(old["client_mods"]).resolve())
    # Earlier instructions used this directory; preserve the mod while removing
    # a duplicate from the game's search path.
    if (LEGACY_MODS / "FourPedrosSmokeTest").exists():
        previous.add(LEGACY_MODS.resolve())
    previous.discard(client_mods)
    config = {"vps": args.vps, "ssh_key": str(args.ssh_key.expanduser().resolve()),
              "sdk_dir": str(sdk), "dotnet": str(args.dotnet.expanduser().resolve()),
              "client_mods": str(client_mods), "interval": args.interval,
              "previous_client_mods": sorted(str(p) for p in previous),
              "publish_releases": args.publish_releases, "gh": str(gh)}
    launch_agents = Path.home() / "Library/LaunchAgents"
    launch_agents.mkdir(parents=True, exist_ok=True)
    plist = launch_agents / f"{LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    with (STATE / "agent.lock").open("a") as lockfile:
        try:
            fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A deployment is running. Re-run the installer once it finishes.")
        subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{LABEL}"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.copyfile(Path(__file__).with_name("macos_agent.py"), agent)
        (STATE / "config.json").write_text(json.dumps(config, indent=2) + "\n")
        # Previous logs contain mixed build/test output. Keep them separately.
        log_archive = STATE / "logs" / f"before-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns()}"
        for name in ("agent.log", "agent.err"):
            source = STATE / name
            if source.exists():
                log_archive.mkdir(parents=True, exist_ok=True)
                source.rename(log_archive / name)
        with plist.open("wb") as stream:
            plistlib.dump({"Label": LABEL,
                           "ProgramArguments": [sys.executable, str(agent), "--state-dir", str(STATE)],
                           "RunAtLoad": True, "StartInterval": args.interval,
                           "StandardOutPath": str(STATE / "agent.log"),
                           "StandardErrorPath": str(STATE / "agent.err"),
                           "EnvironmentVariables": {
                               "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
                           }}, stream)
        # Release the lock before bootstrap, which starts the first poll immediately.
    subprocess.run(["/bin/launchctl", "enable", f"{domain}/{LABEL}"], check=True)
    subprocess.run(["/bin/launchctl", "bootstrap", domain, str(plist)], check=True)
    print(f"Installed {LABEL}; client: {client_mods}; log: {STATE / 'agent.log'}")


if __name__ == "__main__":
    main()
