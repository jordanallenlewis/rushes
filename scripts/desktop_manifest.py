#!/usr/bin/env python3
"""The files of a desktop release, and latest.json, which tells installed apps about it (stdlib only).

  desktop_manifest.py collect BUNDLE --triple T --out DIR   copy what `tauri build` made, under the names people download
  desktop_manifest.py make DIR --tag v0.4.0 [--percent N]   write DIR/latest.json for the files of every platform
  desktop_manifest.py rollout latest.json --percent N       change who is offered the release (0 calls it back)

`make` wants every platform, each with the signature the app checks, made with the key whose public half is in
desktop/src-tauri/tauri.conf.json: a manifest that would leave some computers with a failing update is not written.
Who takes an update at N percent: desktop/core/src/updates.rs.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONF = ROOT / "desktop" / "src-tauri" / "tauri.conf.json"
DOWNLOADS = "https://github.com/jordanallenlewis/rushes/releases/download"

# triple: the name in our files, and the updater's name for it
PLATFORMS = {
    "x86_64-unknown-linux-gnu": ("linux-x86_64", "linux-x86_64"),
    "aarch64-apple-darwin": ("macos-arm64", "darwin-aarch64"),
    "x86_64-apple-darwin": ("macos-x64", "darwin-x86_64"),
    "x86_64-pc-windows-msvc": ("windows-x64", "windows-x86_64"),
}
# per system: where Tauri puts a file, the end of our name for it, and whether the updater downloads it
FILES = {
    "linux": [("appimage/*.AppImage", ".AppImage", True), ("deb/*.deb", ".deb", False)],
    "macos": [("dmg/*.dmg", ".dmg", False), ("macos/*.app.tar.gz", ".app.tar.gz", True)],
    "windows": [("nsis/*-setup.exe", "-setup.exe", True)],
}


class Refused(Exception):
    """Nothing was written; the message says why."""


def asset(version: str, ours: str, end: str) -> str:
    return f"Rushes-{version}-{ours}{end}"


def collect(bundle: Path, triple: str, version: str, out: Path) -> list[str]:
    """Copy the installers (and the signatures, when there are some) of one platform; returns their names."""
    ours = PLATFORMS[triple][0]
    out.mkdir(parents=True, exist_ok=True)
    names = []
    for pattern, end, update in FILES[ours.split("-")[0]]:
        found = sorted(bundle.glob(pattern))
        if not found and end == ".app.tar.gz":
            continue  # only made for updates; the .dmg is the installer
        if len(found) != 1:
            raise Refused(f"{bundle / pattern}: {len(found)} files, expected one")
        name = asset(version, ours, end)
        shutil.copy2(found[0], out / name)
        names.append(name)
        signature = found[0].with_name(found[0].name + ".sig")
        if update and signature.is_file():
            shutil.copy2(signature, out / f"{name}.sig")
            names.append(f"{name}.sig")
    return names


def key_id(text: str) -> bytes:
    """The key a minisign signature or public key belongs to. Tauri writes both as base64 of minisign's own file."""
    try:
        lines = base64.b64decode(text.strip(), validate=True).decode().splitlines()
        return base64.b64decode(lines[1], validate=True)[2:10]
    except (binascii.Error, UnicodeDecodeError, IndexError) as e:
        raise Refused(f"not a minisign key or signature: {e}") from e


def percentage(text: str) -> int:
    n = int(text)
    if not 0 <= n <= 100:
        raise argparse.ArgumentTypeError("0 to 100")
    return n


def make(files: Path, tag: str, percent: int, pubkey: str, now: datetime | None = None) -> dict:
    if not pubkey:
        raise Refused("tauri.conf.json has no updater public key (docs/desktop.md, Signing setup)")
    version = tag.removeprefix("v")
    platforms = {}
    for ours, theirs in PLATFORMS.values():
        end = next(end for _, end, update in FILES[ours.split("-")[0]] if update)
        name = asset(version, ours, end)
        signature = files / f"{name}.sig"
        if not (files / name).is_file() or not signature.is_file():
            raise Refused(f"{name} or its signature is missing")
        text = signature.read_text(encoding="utf-8").strip()
        if key_id(text) != key_id(pubkey):
            raise Refused(f"{name} is signed with another key than the one in tauri.conf.json: no app would take it")
        platforms[theirs] = {"signature": text, "url": f"{DOWNLOADS}/{tag}/{name}"}
    return {
        "version": version,
        "notes": f"https://github.com/jordanallenlewis/rushes/releases/tag/{tag}",
        "pub_date": (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rollout": {"percent": percent},
        "platforms": platforms,
    }


def write(path: Path, manifest: dict) -> None:
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="do", required=True)
    c = sub.add_parser("collect")
    c.add_argument("bundle", type=Path)
    c.add_argument("--triple", choices=PLATFORMS, required=True)
    c.add_argument("--out", type=Path, required=True)
    m = sub.add_parser("make")
    m.add_argument("files", type=Path)
    m.add_argument("--tag", required=True)
    m.add_argument("--percent", type=percentage, default=100)
    r = sub.add_parser("rollout")
    r.add_argument("manifest", type=Path)
    r.add_argument("--percent", type=percentage, required=True)
    args = ap.parse_args(argv)
    try:
        if args.do == "collect":
            from app_version import read_cargo  # noqa: PLC0415 (beside this file)

            version = read_cargo((ROOT / "desktop" / "Cargo.toml").read_text(encoding="utf-8"))
            print("\n".join(collect(args.bundle, args.triple, version, args.out)))
        elif args.do == "make":
            pubkey = json.loads(CONF.read_text(encoding="utf-8"))["plugins"]["updater"]["pubkey"]
            write(args.files / "latest.json", make(args.files, args.tag, args.percent, pubkey))
        else:
            manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
            before = manifest.get("rollout", {}).get("percent", 100)
            manifest["rollout"] = {"percent": args.percent}
            write(args.manifest, manifest)
            print(f"{manifest['version']}: {before}% -> {args.percent}%")
    except (Refused, OSError, KeyError, ValueError) as e:
        print(f"desktop_manifest: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
