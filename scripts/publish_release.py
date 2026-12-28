#!/usr/bin/env python3
"""Publish a previously built and deployed mod ZIP as a versioned test prerelease."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

import release

REPOSITORY = "skompaniets80/4pedros"
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
COMMIT = re.compile(r"[a-f0-9]{40}")
HEADING = re.compile(r"^## (\d+\.\d+\.\d+) — (\d{4}-\d{2}-\d{2})\s*$", re.MULTILINE)


def notes_for(root, version):
    if not VERSION.fullmatch(version):
        raise ValueError(f"Invalid release version: {version}")
    text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    headings = list(HEADING.finditer(text))
    versions = [m.group(1) for m in headings]
    if len(versions) != len(set(versions)):
        raise ValueError("Duplicate versions in CHANGELOG.md")
    if version not in versions:
        raise ValueError(f"Missing CHANGELOG.md section for {version}")
    i = versions.index(version)
    end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
    notes = text[headings[i].end():end].strip()
    if not notes:
        raise ValueError(f"Empty release notes for {version}")
    return notes


def check_version_bump(root, version, base):
    """Package-input changes require a new version, not a mutable release."""
    if not base or base == "0" * 40:
        return
    if not COMMIT.fullmatch(base):
        raise ValueError("Invalid base commit SHA")
    args = ["git", "-C", str(root)]
    result = subprocess.run([*args, "diff", "--quiet", base, "HEAD", "--",
                             "src", "mod", "scripts/release.py"])
    if result.returncode == 0:
        return
    if result.returncode != 1:
        result.check_returncode()
    previous = release.mod_version(subprocess.check_output(
        [*args, "show", f"{base}:mod/ModInfo.xml"]))
    if not VERSION.fullmatch(previous):
        raise ValueError(f"Invalid previous version: {previous}")
    if tuple(map(int, version.split("."))) <= tuple(map(int, previous.split("."))):
        raise ValueError(f"Build inputs changed without a version bump (was {previous}, now {version})")


def package_info(archive, expected_commit):
    if not COMMIT.fullmatch(expected_commit):
        raise ValueError("Expected a full lowercase Git commit SHA")
    if archive.stat().st_size > release.MAX_ARCHIVE:
        raise ValueError("Oversized ZIP")
    data = archive.read_bytes()
    contents = release.read_package(data)
    version = release.mod_version(contents["ModInfo.xml"])
    if not VERSION.fullmatch(version):
        raise ValueError(f"Invalid package version: {version}")
    build = json.loads(contents["BuildInfo.json"])
    if build.get("version") != version or build.get("commit") != expected_commit:
        raise ValueError("BuildInfo.json does not match package version and deployed commit")
    return version, data, hashlib.sha256(data).hexdigest()


def release_body(root, version, commit, asset, digest):
    return f"""## Changes

{notes_for(root, version)}

## Installation

- Game version: **7 Days to Die V3.5.0 Stable (b16)**; EAC must be disabled.
- Download `{asset}` from Assets (not the automatic source-code archives).
- Stop the game/server. Back up or remove any previous `FourPedrosSmokeTest` mod folder.
- Create `Mods/FourPedrosSmokeTest/` in the game's Mods directory and extract the ZIP contents directly into it. Confirm `ModInfo.xml` and `FourPedros.SmokeTest.dll` are inside that folder, not a second nested folder.
- Use this same release on the dedicated server and all clients. On Linux and macOS, use the same ZIP; it contains the managed mod, not game DLLs.
- Restart with EAC disabled and inspect the game log for the mod initialization message. Back up worlds before testing.

Experimental prerelease. Successful deployment does not establish that all game mechanics have been playtested.

Build commit: `{commit}`

SHA-256: `{digest}`
"""


class GitHub:
    def __init__(self, gh):
        self.gh = gh

    def run(self, *args):
        env = os.environ.copy()
        env.update(GH_PROMPT_DISABLED="1", GH_HOST="github.com", GH_NO_UPDATE_NOTIFIER="1")
        return subprocess.run([str(self.gh), *map(str, args)], check=True,
                              stdout=subprocess.PIPE, text=True, env=env, timeout=90).stdout

    def api(self, endpoint, *args):
        return self.run("api", "--hostname", "github.com", f"repos/{REPOSITORY}/{endpoint}", *args)

    def cli(self, *args):
        return self.run("release", *args, "--repo", f"github.com/{REPOSITORY}")

    def find(self, tag):
        # A failed lookup must not be interpreted as a missing release.
        # This paginated authenticated query includes drafts and fails on API errors.
        out = self.api("releases?per_page=100", "--paginate",
                       "--jq", f'.[] | select(.tag_name == "{tag}")')
        return json.loads(out) if out.strip() else None

    def tag_commit(self, tag):
        refs = json.loads(self.api(f"git/matching-refs/tags/{tag}"))
        if not any(r["ref"] == f"refs/tags/{tag}" for r in refs):
            return None
        return json.loads(self.api(f"commits/{tag}"))["sha"]


def verify_asset(gh, tag, remote, name, data, digest, scratch):
    if remote.get("size") != len(data):
        raise ValueError(f"Existing release asset {name} has a different size; refusing to overwrite")
    if remote.get("digest"):
        if remote["digest"] != f"sha256:{digest}":
            raise ValueError(f"Existing release asset {name} has a different checksum")
        return
    downloaded = scratch / "verify.zip"
    gh.cli("download", tag, "--pattern", name, "--output", downloaded)
    if hashlib.sha256(downloaded.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Existing release asset {name} has a different checksum")


def publish(root, archive, commit, gh):
    version, data, digest = package_info(archive, commit)
    tag = f"v{version}"
    name = f"4PedrosToDie-{version}.zip"
    body = release_body(root, version, commit, name, digest)
    with tempfile.TemporaryDirectory(prefix="4pedros-release-") as directory:
        scratch = Path(directory)
        asset = scratch / name
        asset.write_bytes(data)
        notes = scratch / "notes.md"
        notes.write_text(body, encoding="utf-8")
        remote = gh.find(tag)
        tagged = gh.tag_commit(tag)
        if tagged is not None and tagged != commit:
            raise ValueError(f"Tag {tag} already refers to a different commit; bump the mod version")
        if remote is None:
            args = ["create", tag, "--title", f"4 Pedros To Die {version}",
                    "--target", commit, "--notes-file", notes, "--draft", "--prerelease"]
            if tagged is not None:
                args.append("--verify-tag")
            gh.cli(*args)
            remote = gh.find(tag)
            if remote is None:
                raise RuntimeError(f"Draft release {tag} not found after creation")
        if not remote["prerelease"]:
            raise ValueError(f"Release {tag} is not a test prerelease; refusing to modify it")
        if remote["draft"]:
            if remote["target_commitish"] != commit and tagged != commit:
                raise ValueError(f"Draft {tag} targets a different commit")
            if remote["body"].strip() != body.strip():
                raise ValueError(f"Draft {tag} has different release notes; review it manually")
        elif tagged != commit:
            raise ValueError(f"Published release {tag} does not match the deployed commit")

        assets = [a for a in remote["assets"] if a["name"] == name]
        if len(assets) > 1:
            raise ValueError(f"Duplicate assets in {tag}")
        if not assets:
            if not remote["draft"]:
                raise ValueError(f"Published release {tag} lacks the expected asset; refusing to modify it")
            gh.cli("upload", tag, asset)
            remote = gh.find(tag)
            assets = [a for a in remote["assets"] if a["name"] == name]
        if len(assets) != 1:
            raise RuntimeError(f"Expected exactly one {name} asset in {tag}")
        verify_asset(gh, tag, assets[0], name, data, digest, scratch)
        if remote["draft"]:
            # Do not publish a manually modified draft containing unknown assets.
            if len(remote["assets"]) != 1:
                raise ValueError(f"Draft {tag} contains additional assets; review it manually")
            gh.cli("edit", tag, "--draft=false", "--prerelease")
            remote = gh.find(tag)
            if remote is None or remote["draft"] or gh.tag_commit(tag) != commit:
                raise RuntimeError(f"Could not verify published release {tag}")
        print(f"Published {tag}: {remote['html_url']} (SHA-256 {digest})", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    check = subs.add_parser("check-notes")
    check.add_argument("--base", help="Base Git commit for checking version bumps on build changes")
    cmd = subs.add_parser("publish")
    cmd.add_argument("--archive", required=True, type=Path)
    cmd.add_argument("--commit", required=True)
    cmd.add_argument("--gh", default="gh")
    args = parser.parse_args()
    if args.command == "check-notes":
        version = release.verify_source(release.ROOT)
        notes_for(release.ROOT, version)
        check_version_bump(release.ROOT, version, args.base)
        print(f"Release notes OK: {version}")
    else:
        publish(release.ROOT, args.archive, args.commit, GitHub(args.gh))


if __name__ == "__main__":
    main()
