#!/usr/bin/env python3
"""Put into desktop/src-tauri what one build of the desktop app carries (stdlib only). Run it before `tauri build`.

  desktop_stage.py --wheel dist/rushes-0.4.0-py3-none-any.whl [--triple x86_64-unknown-linux-gnu]

  resources/engine/   the rushes wheel, requirements.txt (every package it needs, by version and hash, from uv.lock)
                      and engine.json, which says what they are (desktop/core/src/managed.rs reads it)
  binaries/           uv itself, the copy on this machine's PATH, as rushes-uv-<triple>
  icons/              the brand's app icon in every size (tauri icon)

The wheel is the one the Python package is released from: a wheel of another version than the app, or one without the
studio, is refused, so an app never carries an engine or a studio from another commit's version.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "desktop" / "src-tauri"
ICON = ROOT / "docs" / "assets" / "brand" / "icon-512-dark.png"
PYTHON = "3.13"  # the version docs/how-to/install.md recommends: every extra has packages for it
EXTRAS = ("all", "serve")


class Refused(Exception):
    """This build must not go on; the message says why."""


def app_version(cargo: Path = ROOT / "desktop" / "Cargo.toml") -> str:
    """The app's version the Python way (0.4.0-rc.1 is 0.4.0rc1)."""
    from app_version import python_version, read_cargo  # noqa: PLC0415 (beside this file)

    return python_version(read_cargo(cargo.read_text(encoding="utf-8")))


def check_wheel(wheel: Path, version: str) -> None:
    m = re.fullmatch(r"rushes-([^-]+)-py3-none-any\.whl", wheel.name)
    if not m:
        raise Refused(f"{wheel.name} is not a rushes wheel")
    if m.group(1) != version:
        raise Refused(f"the wheel is rushes {m.group(1)} and the app is {version}: they must come from one commit")
    with zipfile.ZipFile(wheel) as z:
        if "rushes/data/ui/index.html" not in z.namelist():
            raise Refused(f"{wheel.name} has no studio (rushes/data/ui): build it with `uv build --wheel`")


def host_triple(system: str = platform.system(), machine: str = platform.machine()) -> str:
    cpu = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(machine.lower())
    tail = {"Linux": "unknown-linux-gnu", "Darwin": "apple-darwin", "Windows": "pc-windows-msvc"}.get(system)
    if not cpu or not tail:
        raise Refused(f"no desktop app for {system} on {machine}")
    return f"{cpu}-{tail}"


def fresh(folder: Path) -> Path:
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    return folder


def stage_engine(wheel: Path, out: Path, version: str) -> dict:
    """Wheel, requirements and engine.json into ``out``; returns engine.json's content."""
    check_wheel(wheel, version)
    fresh(out)
    shutil.copy2(wheel, out / wheel.name)
    extras = [x for e in EXTRAS for x in ("--extra", e)]
    export = ["uv", "export", "--quiet", "--frozen", "--no-dev", "--no-emit-project", "--no-header", "--no-annotate"]
    subprocess.run([*export, *extras, "--format", "requirements-txt", "-o", str(out / "requirements.txt")], cwd=ROOT, check=True)
    about = {
        "version": version,
        "python": PYTHON,
        "wheel": wheel.name,
        "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "requirements": "requirements.txt",
    }
    (out / "engine.json").write_text(json.dumps(about, indent=2) + "\n", encoding="utf-8")
    return about


def stage_uv(out: Path, triple: str) -> Path:
    uv = shutil.which("uv")
    if not uv:
        raise Refused("uv is not on the PATH: https://docs.astral.sh/uv/")
    end = ".exe" if "windows" in triple else ""
    to = fresh(out) / f"rushes-uv-{triple}{end}"
    shutil.copy2(Path(uv).resolve(), to)
    to.chmod(0o755)
    return to


def stage_icons(out: Path) -> None:
    cli = ROOT / "desktop" / "node_modules" / "@tauri-apps" / "cli" / "tauri.js"
    if not cli.is_file():
        raise Refused("the Tauri CLI is not installed: npm ci --prefix desktop")
    subprocess.run(["node", str(cli), "icon", str(ICON), "--output", str(fresh(out))], cwd=ROOT / "desktop", check=True)
    for phone in ("android", "ios"):
        shutil.rmtree(out / phone, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wheel", type=Path, required=True, help="the rushes wheel of this commit (uv build --wheel)")
    ap.add_argument("--triple", help="the Rust target (default: this machine's)")
    args = ap.parse_args(argv)
    try:
        about = stage_engine(args.wheel, APP / "resources" / "engine", app_version())
        uv = stage_uv(APP / "binaries", args.triple or host_triple())
        stage_icons(APP / "icons")
    except (Refused, subprocess.CalledProcessError, OSError) as e:
        print(f"desktop_stage: {e}", file=sys.stderr)
        return 1
    print(f"staged engine {about['version']} (wheel sha256 {about['wheel_sha256']}), {uv.name} and the icons")
    return 0


if __name__ == "__main__":
    sys.exit(main())
