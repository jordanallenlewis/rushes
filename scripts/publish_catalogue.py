#!/usr/bin/env python3
"""Publish the first signed list and the reviewed Linux film from the repository root."""

import argparse
import json
from pathlib import Path
from subprocess import run

from rushes import newest, update_catalogue
from rushes.plugin_catalogue import digest, manifest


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


def publish(archive: Path, catalogue: Path) -> None:
    film = manifest("graphics/bloodshot")
    if archive.name != "bloodshot-scenes-linux-x64.zip" or catalogue.name != "catalog.json":
        raise SystemExit("Expected bloodshot-scenes-linux-x64.zip and catalog.json.")
    if archive.stat().st_size != film.download_bytes or digest(archive) != film.files["archive_sha256"]:
        raise SystemExit("The Bloodshot ZIP does not match the reviewed size and SHA-256.")
    if update_catalogue.verify(json.loads(catalogue.read_bytes())) != json.loads(Path("components/update-list.json").read_bytes()):
        raise SystemExit("The signed list does not match components/update-list.json.")
    upload(f"bloodshot-{film.version}", archive.absolute())
    upload("catalog-v1", catalogue.absolute())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("catalogue", type=Path)
    args = parser.parse_args()
    publish(args.archive, args.catalogue)
