#!/usr/bin/env python3
"""Install the per-user macOS launchd build agent. Run as the desktop user."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

LABEL = "com.4pedros.ci"
STATE = Path.home() / "Library/Application Support/4pedros-ci"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vps", required=True, help="SSH destination, e.g. harasser@host")
    parser.add_argument("--ssh-key", type=Path, default=Path.home() / ".ssh/4pedros-deploy")
    parser.add_argument("--sdk-dir", type=Path,
                        default=Path.home() / "7dtd-sdk/v3.5.0-b16/linux-server")
    parser.add_argument("--client-mods", type=Path,
                        default=Path.home() / "Library/Application Support/7DaysToDie/Mods")
    parser.add_argument("--dotnet", type=Path,
                        default=shutil.which("dotnet") or "/usr/local/share/dotnet/dotnet")
    parser.add_argument("--interval", type=int, default=60)
    args = parser.parse_args()
    if sys.platform != "darwin" or os.getuid() == 0:
        raise SystemExit("Run under your normal macOS user, without sudo.")
    if not args.vps or args.vps.startswith("-") or args.interval < 30:
        raise SystemExit("Invalid VPS destination or interval")
    sdk = args.sdk_dir.expanduser().resolve()
    for path in (sdk / "Managed/Assembly-CSharp.dll",
                 sdk / "Managed/UnityEngine.CoreModule.dll", sdk / "Harmony/0Harmony.dll",
                 args.ssh_key.expanduser(), args.dotnet.expanduser()):
        if not path.is_file():
            raise SystemExit(f"Missing dependency: {path}")
    STATE.mkdir(parents=True, exist_ok=True)
    STATE.chmod(0o700)
    agent = STATE / "macos_agent.py"
    shutil.copyfile(Path(__file__).with_name("macos_agent.py"), agent)
    config = {"vps": args.vps, "ssh_key": str(args.ssh_key.expanduser().resolve()),
              "sdk_dir": str(sdk), "dotnet": str(args.dotnet.expanduser().resolve()),
              "client_mods": str(args.client_mods.expanduser().resolve())}
    (STATE / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    launch_agents = Path.home() / "Library/LaunchAgents"
    launch_agents.mkdir(parents=True, exist_ok=True)
    plist = launch_agents / f"{LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{LABEL}"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with plist.open("wb") as stream:
        plistlib.dump({"Label": LABEL,
                       "ProgramArguments": [sys.executable, str(agent), "--state-dir", str(STATE)],
                       "RunAtLoad": True, "StartInterval": args.interval,
                       "StandardOutPath": str(STATE / "agent.log"),
                       "StandardErrorPath": str(STATE / "agent.err"),
                       "EnvironmentVariables": {
                           "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
                       }}, stream)
    subprocess.run(["/bin/launchctl", "enable", f"{domain}/{LABEL}"], check=True)
    subprocess.run(["/bin/launchctl", "bootstrap", domain, str(plist)], check=True)
    print(f"Installed {LABEL}; logs: {STATE / 'agent.log'}")


if __name__ == "__main__":
    main()
