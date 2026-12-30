#!/usr/bin/env python3
"""Publish the first signed list and every reviewed Bloodshot ZIP from the repository root."""

import argparse
import json
from pathlib import Path
from subprocess import run

from rushes import newest, update_catalogue
from rushes.plugin_catalogue import bloodshot_packages, digest, manifest


def upload(tag: str, path: Path) -> None:
    repo = ["--repo", newest.PROJECT.removeprefix("https://github.com/")]
    view = run(["gh", "release", "view", tag, *repo, "--json", "isPrerelease,isDraft,assets"], capture_output=True)
    if view.returncode:
        run(["gh", "release", "create", tag, str(path), *repo, "--prerelease", "--latest=false", "--notes", path.name], check=True)
        return
    release = json.loads(view.stdout)
    if not release["isPrerelease"] or release["isDraft"]:
        raise SystemExit(f"{tag} must be a published pre-release.")
    for asset in release["assets"]:
        if asset["name"] == path.name:
            if asset.get("digest") == "sha256:" + digest(path):
                return
            raise SystemExit(f"Refusing to replace {tag}/{path.name}.")
    run(["gh", "release", "upload", tag, str(path), *repo], check=True)


def publish(packages: Path, catalogue: Path) -> None:
    reviewed = {p["name"]: p for p in bloodshot_packages().values() if p["reviewed"] is True}
    # The original command names the Linux ZIP. Its reviewed siblings must pass the same checks.
    if packages.name in reviewed:
        packages = packages.parent
    if not reviewed or not packages.is_dir() or catalogue.name != "catalog.json":
        raise SystemExit("Expected the folder of reviewed Bloodshot ZIPs and catalog.json.")
    for name, pin in reviewed.items():
        archive = packages / name
        if not archive.is_file() or archive.stat().st_size != pin["download_bytes"] or digest(archive) != pin["archive_sha256"]:
            raise SystemExit(f"{name} is missing or does not match the reviewed size and SHA-256.")
    if update_catalogue.verify(json.loads(catalogue.read_bytes())) != json.loads(Path("components/update-list.json").read_bytes()):
        raise SystemExit("The signed list does not match components/update-list.json.")
    film = manifest("graphics/bloodshot")
    for name in reviewed:
        upload(f"bloodshot-{film.version}", (packages / name).absolute())
    upload("catalog-v1", catalogue.absolute())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", type=Path)
    parser.add_argument("catalogue", type=Path)
    args = parser.parse_args()
    publish(args.packages, args.catalogue)
