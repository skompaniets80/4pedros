#!/usr/bin/env python3
"""Periodically fetch trusted main, build locally, then deploy one ZIP to both hosts."""
import argparse
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

REPOSITORY = "https://github.com/skompaniets80/4pedros.git"
LABEL = "com.4pedros.ci"
DEFAULT_STATE = Path.home() / "Library/Application Support/4pedros-ci"
MOD = "FourPedrosSmokeTest"
BUILD_PATHS = ("src", "mod", "scripts/release.py")


def log(message):
    print(time.strftime("%Y-%m-%d %H:%M:%S") + " " + message, flush=True)


def run(*args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, **kwargs)


def run_logged(path, *args, **kwargs):
    """Keep subprocess detail out of the agent's progress stream."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        stream.write("\n" + time.strftime("%Y-%m-%d %H:%M:%S") +
                     " " + " ".join(str(x) for x in args) + "\n")
        stream.flush()
        return run(*args, stdout=stream, stderr=subprocess.STDOUT, **kwargs)


def git(repo, *args, **kwargs):
    return run("/usr/bin/git", "-C", repo, *args, **kwargs)


def atomic_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2) + "\n")
    tmp.replace(path)


def notice(status, path, key, message):
    if status.get("notice") != key:
        log(message)
        status["notice"] = key
        atomic_json(path, status)


def game_running():
    return subprocess.run(["/usr/bin/pgrep", "-x", "7DaysToDie(_EAC)?"],
                          stdout=subprocess.DEVNULL).returncode == 0


def retire_previous(config, config_path):
    """Move only our old mod outside Mods, preserving it as a migration backup."""
    current = Path(config["client_mods"]).resolve()
    for previous in config.get("previous_client_mods", []):
        old = Path(previous).resolve()
        if old == current:
            continue
        source = old / MOD
        if not source.exists() and not source.is_symlink():
            continue
        storage = old.parent / ".4pedros-deploy"
        storage.mkdir(parents=True, exist_ok=True)
        backup = storage / ("migrated-" + uuid.uuid4().hex)
        source.rename(backup)
        log(f"Previous client mod archived: {backup}")
    if config.get("previous_client_mods"):
        config["previous_client_mods"] = []
        atomic_json(config_path, config)


def client_install(repo, config, config_path, archive, detail):
    mods = Path(config["client_mods"])
    if not mods.parent.is_dir():
        raise FileNotFoundError(f"Game directory not found: {mods.parent}")
    run_logged(detail, sys.executable, repo / "scripts/release.py",
               "deploy-client", "--archive", archive, "--mods", mods)
    retire_previous(config, config_path)


def queue_current_release(config, status, status_path):
    """Remember deployed packages independently of the deployment result."""
    if not config.get("publish_releases"):
        return
    commit, archive = status.get("deployed"), status.get("last_package")
    if not commit or not archive or commit in status.get("published_releases", {}):
        return
    queue = status.setdefault("pending_releases", {})
    if commit not in queue:
        queue[commit] = {"archive": archive}
        atomic_json(status_path, status)


def publish_pending(repo, sha, config, status, status_path, retry=False):
    """Publishing is a separate, retryable stage; never roll back a deployment."""
    if not config.get("publish_releases"):
        return
    queue_current_release(config, status, status_path)
    queue = status.get("pending_releases", {})
    now = time.time()
    due = [(commit, entry) for commit, entry in queue.items()
           if retry or entry.get("retry_after", 0) <= now]
    if not due:
        return
    # The current trusted main contains the publisher and complete changelog,
    # even when the deployed archive was built from an earlier commit.
    git(repo, "checkout", "--quiet", "--detach", sha)
    for commit, entry in due:
        archive = Path(entry["archive"])
        detail = archive.parent / "publish.log"
        try:
            log(f"{commit[:12]} publishing GitHub release")
            run_logged(detail, sys.executable, repo / "scripts/publish_release.py", "publish",
                       "--archive", archive, "--commit", commit, "--gh", config["gh"],
                       timeout=360)
        except Exception as exc:
            entry.update(retry_after=time.time() + 300, error=str(exc))
            atomic_json(status_path, status)
            log(f"{commit[:12]} release upload failed; retrying in 5 minutes (details: {detail})")
        else:
            status.setdefault("published_releases", {})[commit] = str(archive)
            del queue[commit]
            atomic_json(status_path, status)
            log(f"{commit[:12]} GitHub release published")


def sync(state_dir, retry=False):
    config_path = state_dir / "config.json"
    config = json.loads(config_path.read_text())
    repo = state_dir / "repo"
    if not repo.exists():
        run("/usr/bin/git", "clone", "--quiet", "--single-branch", "--branch", "main",
            REPOSITORY, repo)
    origin = git(repo, "remote", "get-url", "origin", capture_output=True,
                 text=True).stdout.strip()
    if origin != REPOSITORY:
        raise ValueError(f"Unexpected origin: {origin}")
    git(repo, "fetch", "--quiet", "--no-tags", "origin",
        "refs/heads/main:refs/remotes/origin/main")
    sha = git(repo, "rev-parse", "refs/remotes/origin/main", capture_output=True,
              text=True).stdout.strip()
    short = sha[:12]
    status_path = state_dir / "status.json"
    status = json.loads(status_path.read_text()) if status_path.exists() else {}
    # Queue the previous deployment before a new one can replace last_package.
    queue_current_release(config, status, status_path)
    try:
        sync_deployment(repo, sha, short, config, config_path, status, status_path, state_dir, retry)
    finally:
        try:
            publish_pending(repo, sha, config, status, status_path, retry)
        except Exception as exc:
            # Release-stage failures must not hide a deployment result.
            log(f"GitHub release stage failed: {exc}")


def sync_deployment(repo, sha, short, config, config_path, status, status_path, state_dir, retry):
    if retry:
        status.pop("failed", None)
        status.pop("notice", None)
        atomic_json(status_path, status)
    if status.get("failed") == sha:
        notice(status, status_path, f"{sha}:failed",
               f"{short} waiting for a new commit or --retry after failure")
        return

    deployed = status.get("deployed")
    unchanged = bool(deployed and (deployed == sha or status.get("processed") == sha))
    if deployed and not unchanged:
        result = subprocess.run(["/usr/bin/git", "-C", str(repo), "diff", "--quiet",
                                 deployed, sha, "--", *BUILD_PATHS])
        unchanged = result.returncode == 0
    migrate = (status.get("client_mods") != config["client_mods"]
               or bool(config.get("previous_client_mods")))
    if unchanged and not migrate:
        if status.get("processed") != sha:
            status.update(processed=sha)
            atomic_json(status_path, status)
            log(f"{short} no build inputs changed; skipping redeployment")
        return

    git(repo, "checkout", "--quiet", "--detach", sha)

    # A config/path change can reuse the package already delivered to the VPS.
    # This avoids rebuilding and restarting the server for a client-only move.
    old_package = Path(status["last_package"]) if status.get("last_package") else None
    if unchanged and migrate and old_package and old_package.is_file():
        if game_running():
            notice(status, status_path, f"{sha}:migration-wait",
                   f"{short} client path changed; waiting for the game to close")
            return
        detail = old_package.parent / "deploy.log"
        try:
            log(f"{short} installing existing package in the configured client Mods directory")
            client_install(repo, config, config_path, old_package, detail)
            status.update(processed=sha, client_mods=config["client_mods"])
            status.pop("failed", None)
            status.pop("notice", None)
            atomic_json(status_path, status)
            log(f"{short} client migration complete; server unchanged")
        except Exception as exc:
            status.update(failed=sha)
            atomic_json(status_path, status)
            raise RuntimeError(f"Client migration failed; see {detail}: {exc}") from exc
        return

    archive = state_dir / "releases" / sha / "FourPedrosSmokeTest.zip"
    build_log = archive.parent / "build.log"
    deploy_log = archive.parent / "deploy.log"
    release = repo / "scripts/release.py"
    detail = build_log
    try:
        # Refuse to write into a guessed or removed Steam installation.
        if not Path(config["client_mods"]).parent.is_dir():
            raise FileNotFoundError(f"Game directory not found: {Path(config['client_mods']).parent}")
        if not archive.is_file():
            log(f"{short} running checks and build")
            run_logged(build_log, sys.executable, "-m", "unittest", "discover",
                       "-s", "tests", "-q", cwd=repo)
            run_logged(build_log, sys.executable, release, "build",
                       "--sdk-dir", config["sdk_dir"], "--dotnet", config["dotnet"],
                       "--output", archive, "--commit", sha)
            log(f"{short} tests and build passed")
        if game_running():
            notice(status, status_path, f"{sha}:game-open",
                   f"{short} built; waiting for the local client to close")
            return
        detail = deploy_log
        if status.get("notice") != f"{sha}:transport":
            log(f"{short} deploying server")
        with archive.open("rb") as stream:
            run_logged(deploy_log, "/usr/bin/ssh", "-T", "-i", config["ssh_key"],
                       "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                       "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10",
                       config["vps"],
                       "sudo -n -u 7days /usr/local/sbin/4pedros-release deploy-server",
                       stdin=stream, timeout=360)
        log(f"{short} server deployment succeeded")
        if game_running():
            notice(status, status_path, f"{sha}:client-open",
                   f"{short} server ready; waiting for the local client to close")
            return
        log(f"{short} deploying local client")
        client_install(repo, config, config_path, archive, deploy_log)
        status.update(deployed=sha, processed=sha, last_package=str(archive),
                      client_mods=config["client_mods"])
        status.pop("failed", None)
        status.pop("notice", None)
        atomic_json(status_path, status)
        log(f"{short} deployed to both server and client")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        # The receiver serializes installs and skips identical packages.
        if (isinstance(exc.cmd, (list, tuple)) and exc.cmd and
                str(exc.cmd[0]) == "/usr/bin/ssh" and
                (isinstance(exc, subprocess.TimeoutExpired) or exc.returncode == 255)):
            notice(status, status_path, f"{sha}:transport",
                   f"{short} SSH transport unavailable; retrying next interval (details: {deploy_log})")
            return
        status.update(failed=sha)
        atomic_json(status_path, status)
        raise RuntimeError(f"{short} pipeline failed; see {detail}: {exc}") from exc
    except Exception as exc:
        status.update(failed=sha)
        atomic_json(status_path, status)
        raise RuntimeError(f"{short} pipeline failed; see {detail}: {exc}") from exc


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
