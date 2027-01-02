#!/usr/bin/env python3
"""The files of a desktop release, and latest.json, which tells installed apps about it (stdlib only).

  desktop_manifest.py collect BUNDLE --triple T --out DIR   copy what `tauri build` made, under the names people download
  desktop_manifest.py make DIR --tag v0.4.0 [--percent N] [--before OLD]   write DIR/latest.json for the files in DIR
  desktop_manifest.py rollout latest.json --percent N       change who is offered the release (0 calls it back)
  desktop_manifest.py nightly DIR --version V   give the files in DIR this night's names and write DIR/latest.json for them

`make` wants every file of Linux and Windows, each update with the signature the app checks, made with the key whose public
half is in desktop/src-tauri/tauri.conf.json: a manifest that would leave some computers with a failing update is not
written. For a manual release without Mac the manifest leaves it out. With only some of its files nothing is
written. OLD is the latest.json on the release: for the same version its share of computers stays, also 0.
Who takes an update at N percent: desktop/core/src/updates.rs.
`nightly` wants all three systems and signatures of the nightly key, desktop/nightly.pub. Its names have the version, so a
night's files never take the place of files an app is downloading.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import re
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONF = ROOT / "desktop" / "src-tauri" / "tauri.conf.json"
NIGHTLY_KEY = ROOT / "desktop" / "nightly.pub"
DOWNLOADS = "https://github.com/jordanallenlewis/rushes/releases/download"

# triple: the name in our files, and the updater's name for it
PLATFORMS = {
    "x86_64-unknown-linux-gnu": ("linux-x86_64", "linux-x86_64"),
    "aarch64-apple-darwin": ("macos-arm64", "darwin-aarch64"),
    "x86_64-pc-windows-msvc": ("windows-x64", "windows-x86_64"),
}
# per system: where Tauri puts a file, the end of our name for it, and whether the updater downloads it
FILES = {
    "linux": [("appimage/*.AppImage", ".AppImage", True), ("deb/*.deb", ".deb", False)],
    "macos": [("dmg/*.dmg", ".dmg", False), ("macos/*.app.tar.gz", ".app.tar.gz", True)],
    "windows": [("msi/*.msi", ".msi", True)],
}
LATER = {"macos"}  # only when the steward chooses without_mac in desktop-release.yml


class Refused(Exception):
    """Nothing was written; the message says why."""


def asset(ours: str, end: str) -> str:
    """No version in the name: /releases/latest/download/<name> then always gives the newest app."""
    return f"Rushes-{ours}{end}"


def collect(bundle: Path, triple: str, out: Path) -> list[str]:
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
        name = asset(ours, end)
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


def summary(tag: str, changelog: str) -> str:
    """The line that opens this version's release notes, when it is one short plain paragraph. The app shows it beside the
    new version (rushes_desktop_core::updates::summary has the same limits); it shows nothing when there is none."""
    wanted = _pep440(tag.removeprefix("v"))
    for section in re.split(r"^## \[", changelog, flags=re.MULTILINE)[1:]:
        name, _, rest = section.partition("]")
        if _pep440(name) != wanted:
            continue
        paragraphs = re.split(r"\n\s*\n", rest.partition("\n")[2].strip(), maxsplit=1)
        line = " ".join(paragraphs[0].split())
        return "" if len(line) > 240 or re.search(r"[<>`\[\]*#|]|^[-+] |https?://", line) else line
    return ""


def _pep440(version: str) -> str:
    """0.4.0-beta.2, as a tag may say it, is 0.4.0b2 in the changelog."""
    return re.sub(r"-?(alpha|beta|rc)\.?(\d+)$", lambda m: {"alpha": "a", "beta": "b", "rc": "rc"}[m[1]] + m[2], version)


def app_version(tag: str) -> str:
    """The version as the apps compare it: they know three numbers, so v0.4.7.1 is 0.4.8-0.1 (scripts/app_version.py)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from app_version import semver  # noqa: PLC0415 (beside this file)

    version = tag.removeprefix("v")
    return semver(version) if version.count(".") == 3 and "-" not in version else version


def share(before: dict | None, tag: str, percent: int) -> int:
    """The share this release is offered to by now, when it is out already; else ``percent``."""
    if not before or before.get("version") != app_version(tag):
        return percent  # nothing there, or the file of another version (which apps read until this one is written)
    kept = before["rollout"]["percent"]
    if type(kept) is not int or not 0 <= kept <= 100:
        raise Refused(f"the latest.json on the release offers it to {kept!r} percent")
    return kept


def make(files: Path, tag: str, percent: int, pubkey: str, now: datetime | None = None, news: str = "") -> dict:
    if not pubkey:
        raise Refused("tauri.conf.json has no updater public key (docs/desktop.md, Signing setup)")
    version = app_version(tag)
    platforms = {}
    for ours, theirs in PLATFORMS.values():
        system = ours.split("-")[0]
        wanted = [asset(ours, end) + sig for _, end, update in FILES[system] for sig in ("", ".sig") if update or not sig]
        missing = [name for name in wanted if not (files / name).is_file()]
        if system in LATER and missing == wanted:
            continue
        if missing:
            raise Refused(f"missing: {', '.join(missing)}")
        end = next(end for _, end, update in FILES[system] if update)
        name = asset(ours, end)
        text = (files / f"{name}.sig").read_text(encoding="utf-8").strip()
        if key_id(text) != key_id(pubkey):
            raise Refused(f"{name} is signed with another key than the one in tauri.conf.json: no app would take it")
        platforms[theirs] = {"signature": text, "url": f"{DOWNLOADS}/{tag}/{name}"}
    return {
        "version": version,
        **({"summary": news} if news else {}),
        "notes": f"https://github.com/jordanallenlewis/rushes/releases/tag/{tag}",
        "pub_date": (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rollout": {"percent": percent},
        "platforms": platforms,
    }


def nightly(files: Path, version: str, pubkey: str, now: datetime | None = None) -> dict:
    """The manifest of a night, and its files under names with the version."""
    missing = [asset(ours, end) for ours, _ in PLATFORMS.values() for _, end, _ in FILES[ours.split("-")[0]] if not (files / asset(ours, end)).is_file()]
    if missing:
        raise Refused(f"missing: {', '.join(missing)}")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from app_version import semver  # noqa: PLC0415 (beside this file)

    day = re.fullmatch(r".+\.dev(\d{4})(\d\d)(\d\d)", version)
    if not day:
        raise Refused(f"{version} is not a nightly")
    manifest = make(files, "nightly", 100, pubkey, now, f"Built from the newest code on {'-'.join(day.groups())}.")
    manifest["version"] = semver(version)
    for platform in manifest["platforms"].values():
        platform["url"] = platform["url"].replace("/Rushes-", f"/Rushes-{version}-")
    for file in sorted(files.glob("Rushes-*")):
        file.rename(file.with_name(file.name.replace("Rushes-", f"Rushes-{version}-", 1)))
    return manifest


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
    m.add_argument("--before", type=Path)
    r = sub.add_parser("rollout")
    r.add_argument("manifest", type=Path)
    r.add_argument("--percent", type=percentage, required=True)
    n = sub.add_parser("nightly")
    n.add_argument("files", type=Path)
    n.add_argument("--version", required=True)
    args = ap.parse_args(argv)
    try:
        if args.do == "collect":
            print("\n".join(collect(args.bundle, args.triple, args.out)))
        elif args.do == "nightly":
            write(args.files / "latest.json", nightly(args.files, args.version, NIGHTLY_KEY.read_text(encoding="utf-8")))
        elif args.do == "make":
            pubkey = json.loads(CONF.read_text(encoding="utf-8"))["plugins"]["updater"]["pubkey"]
            news = summary(args.tag, (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
            before = json.loads(args.before.read_text(encoding="utf-8")) if args.before else None
            percent = share(before, args.tag, args.percent)
            write(args.files / "latest.json", make(args.files, args.tag, percent, pubkey, news=news))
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
