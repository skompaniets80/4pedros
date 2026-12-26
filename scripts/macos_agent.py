#!/usr/bin/env python3
"""Periodically fetch trusted main, build locally, then deploy one ZIP to both hosts."""
import argparse
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import time

REPOSITORY = "https://github.com/skompaniets80/4pedros.git"
LABEL = "com.4pedros.ci"
DEFAULT_STATE = Path.home() / "Library/Application Support/4pedros-ci"
BUILD_PATHS = ("src", "mod", "scripts/release.py", "tests")


def log(message):
    print(time.strftime("%Y-%m-%d %H:%M:%S") + " " + message, flush=True)


def run(*args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, **kwargs)


def git(repo, *args, **kwargs):
    return run("/usr/bin/git", "-C", repo, *args, **kwargs)


def atomic_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2) + "\n")
    tmp.replace(path)


def game_running():
    # The Steam macOS game binary uses this process name.
    return subprocess.run(["/usr/bin/pgrep", "-x", "7DaysToDie(_EAC)?"],
                          stdout=subprocess.DEVNULL).returncode == 0


def sync(state_dir, retry=False):
    config = json.loads((state_dir / "config.json").read_text())
    repo = state_dir / "repo"
    if not repo.exists():
        run("/usr/bin/git", "clone", "--single-branch", "--branch", "main",
            REPOSITORY, repo)
    origin = git(repo, "remote", "get-url", "origin", capture_output=True,
                 text=True).stdout.strip()
    if origin != REPOSITORY:
        raise ValueError(f"Unexpected origin: {origin}")
    git(repo, "fetch", "--no-tags", "origin",
        "refs/heads/main:refs/remotes/origin/main")
    sha = git(repo, "rev-parse", "refs/remotes/origin/main", capture_output=True,
              text=True).stdout.strip()
    status_path = state_dir / "status.json"
    status = json.loads(status_path.read_text()) if status_path.exists() else {}
    if retry:
        status.pop("failed", None)
        atomic_json(status_path, status)
    if status.get("failed") == sha:
        log(f"{sha[:12]} failed previously; waiting for a new commit or --retry")
        return
    if status.get("processed") == sha or status.get("deployed") == sha:
        return
    if status.get("deployed"):
        previous = status["deployed"]
        result = subprocess.run(["/usr/bin/git", "-C", str(repo), "diff", "--quiet",
                                 previous, sha, "--", *BUILD_PATHS])
        if result.returncode == 0:
            status.update(processed=sha)
            atomic_json(status_path, status)
            log(f"{sha[:12]} no build inputs changed; skipping redeployment")
            return
    git(repo, "checkout", "--detach", sha)
    archive = state_dir / "releases" / sha / "FourPedrosSmokeTest.zip"
    release = repo / "scripts/release.py"
    try:
        if not archive.is_file():
            log(f"{sha[:12]} running checks and build")
            run(sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v",
                cwd=repo)
            run(sys.executable, release, "build", "--sdk-dir", config["sdk_dir"],
                "--dotnet", config["dotnet"], "--output", archive, "--commit", sha)
        if game_running():
            log(f"{sha[:12]} built; waiting for the local client to close")
            return
        log(f"{sha[:12]} deploying server")
        with archive.open("rb") as stream:
            run("/usr/bin/ssh", "-T", "-i", config["ssh_key"],
                "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10",
                config["vps"],
                "sudo -n -u 7days /usr/local/sbin/4pedros-release deploy-server",
                stdin=stream, timeout=360)
        if game_running():
            log(f"{sha[:12]} server ready; waiting for the local client to close")
            return
        log(f"{sha[:12]} deploying local client")
        run(sys.executable, release, "deploy-client", "--archive", archive,
            "--mods", config["client_mods"])
        status.update(deployed=sha, processed=sha, last_package=str(archive))
        status.pop("failed", None)
        atomic_json(status_path, status)
        log(f"{sha[:12]} deployed to both server and client")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        # SSH transport failure can be temporary; the server receiver serializes
        # installs and skips identical packages, so retry on the next interval.
        if (isinstance(exc.cmd, (list, tuple)) and exc.cmd and
                str(exc.cmd[0]) == "/usr/bin/ssh" and
                (isinstance(exc, subprocess.TimeoutExpired) or exc.returncode == 255)):
            log(f"{sha[:12]} SSH transport unavailable; retrying next interval")
            return
        status.update(failed=sha)
        atomic_json(status_path, status)
        raise
    except Exception:
        status.update(failed=sha)
        atomic_json(status_path, status)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--retry", action="store_true")
    args = parser.parse_args()
    state = args.state_dir.expanduser()
    state.mkdir(parents=True, exist_ok=True)
    with (state / "agent.lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("Another pipeline run is active")
            return
        sync(state, args.retry)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"ERROR: {exc}")
        sys.exit(1)
