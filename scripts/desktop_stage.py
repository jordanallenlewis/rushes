#!/usr/bin/env python3
"""Put into desktop/src-tauri what one build of the desktop app carries (stdlib only). Run it before `tauri build`.

  desktop_stage.py --wheel dist/rushes-0.4.0-py3-none-any.whl [--triple x86_64-unknown-linux-gnu]

  resources/engine/   the rushes wheel, requirements.txt (every package it needs, by version and hash, from uv.lock)
                      and engine.json, which says what they are (desktop/core/src/managed.rs reads it); get_ffmpeg.py
                      with ffmpeg.json and folders.py, which fetch FFmpeg on a computer without it
  binaries/           uv itself, the copy on this machine's PATH, as rushes-uv-<triple>
  icons/              the brand's app icon in every size (tauri icon); on a Mac icon.icns is the rounded one
  setup/              on Windows: rushes_setup.dll, the installer's own windows (desktop/setup), built here because the
                      MSI carries it as a file (windows/setup.wxs), and engine.wxs, the engine's files for the MSI

The wheel is the one the Python package is released from: a wheel of another version than the app, or one without the
studio, is refused, so an app never carries an engine or a studio from another commit's version.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "desktop" / "src-tauri"
FFMPEG = tuple(ROOT / name for name in ("desktop/engine/get_ffmpeg.py", "desktop/engine/ffmpeg.json", "src/rushes/folders.py"))
ICON = ROOT / "docs" / "assets" / "brand" / "icon-512-dark.png"
MAC_ICON = ICON.with_name("icon-mac.svg")  # a rounded tile with room around it: macOS draws the file as it is
PYTHON = "3.13"  # the version docs/how-to/install.md recommends: every extra has packages for it
EXTRAS = ("all", "serve", "lan", "discovery")
# Tools the engine works without, and that have no package for every system below: the app goes on when they fail.
OPTIONAL = ("auto-editor",)
# The oldest systems the app promises (docs/desktop.md) as uv names them, with the macOS version where it counts.
SUPPORTED = (
    ("x86_64-manylinux_2_35", None),
    ("x86_64-pc-windows-msvc", None),
    ("aarch64-apple-darwin", "15.0"),
)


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


def split_optional(requirements: str) -> tuple[str, str]:
    """An exported requirements file as (what the engine needs, the ``OPTIONAL`` tools); each keeps its hashes."""
    blocks = re.split(r"\n(?=\S)", requirements.rstrip("\n"))
    extra = [b for b in blocks if re.split(r"[=\s;\[]", b, maxsplit=1)[0] in OPTIONAL]
    return "\n".join(b for b in blocks if b not in extra) + "\n", "\n".join(extra) + "\n"


def check_platforms(requirements: Path) -> None:
    """Refuse when a system the app promises has no package for something the engine needs (asks PyPI)."""
    python = ["--python-version", PYTHON]
    cmd = ["uv", "pip", "install", "--dry-run", "--target", str(requirements.parent / "none"), *python, "--require-hashes"]
    for name, macos in SUPPORTED:
        env = os.environ | ({"MACOSX_DEPLOYMENT_TARGET": macos} if macos else {})
        args = [*cmd, "--only-binary", ":all:", "--python-platform", name, "-r", str(requirements)]
        r = subprocess.run(args, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode:
            raise Refused(f"the engine cannot be installed on {name} {macos or ''}: {r.stderr.strip()}")
        print(f"the engine's packages exist for {name} {macos or ''}".rstrip())


def meant_for(marker: str, system: str) -> bool:
    """Whether a marker of uv.lock is true for the desktop's Python on ``system``. (No library: a build may have none.)"""
    here = {
        "sys_platform": {"windows": "win32", "linux": "linux"}[system],
        "platform_machine": {"windows": "AMD64", "linux": "x86_64"}[system],
        "platform_python_implementation": "CPython",
        "python_version": PYTHON,
        "python_full_version": f"{PYTHON}.0",
    }

    def number(text: str) -> tuple[int, ...]:
        return tuple(int(n) for n in (text.removesuffix(".*").split(".") + ["0", "0"])[:3])

    def true(m: re.Match[str]) -> str:
        name, op, value = m.groups()
        if name not in here:
            raise Refused(f"uv.lock asks for {name}, which this script does not know")
        have, want = (number(here[name]), number(value)) if name.startswith("python_") else (here[name], value)
        if value.endswith(".*"):
            have, want = have[:2], want[:2]
        return str(
            {"==": have == want, "!=": have != want, "<": have < want, "<=": have <= want, ">": have > want, ">=": have >= want}[
                op
            ]
        )

    said = re.sub(r"(\w+) (==|!=|<=|>=|<|>) '([^']*)'", true, marker)
    if not re.fullmatch(r"(?:True|False|and|or|[() ])+", said):
        raise Refused(f"a marker of uv.lock that this script cannot read: {marker}")
    return bool(eval(said, {"__builtins__": {}}))  # noqa: S307 - nothing but True, False, and, or and brackets


def stage_graphics(out: Path) -> dict:
    """Select only the desktop Python ABI and architecture. The welcome size counts the same wheels uv installs."""
    packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    libs = next(p for p in packages if p["name"] == "rushes")["dev-dependencies"]["desktop-cuda"]
    abi = "cp" + PYTHON.replace(".", "")
    graphics = {}
    for system, tag in (("windows", "win_"), ("linux", "manylinux")):
        names = ["onnxruntime-gpu", *(lib["name"] for lib in libs if meant_for(lib["marker"], system))]
        lines = []
        size = 0
        for name in dict.fromkeys(names):  # a library with two versions is in the list twice
            # the lock may hold one version for Windows and another one for the rest
            package = next(
                p
                for p in packages
                if p["name"] == name and any(meant_for(m, system) for m in p.get("resolution-markers", ["sys_platform != ''"]))
            )
            wheels = [
                w
                for w in package["wheels"]
                if re.search(rf"-(?:{abi}-{abi}|py3-none)-{tag}[^/]*?(?:x86_64|amd64)\.whl$", w["url"])
            ]
            if len(wheels) != 1 or not wheels[0]["hash"].startswith("sha256:"):
                raise Refused(f"expected one locked {name} wheel for {system} {abi}")
            wheel = wheels[0]
            size += wheel["size"]
            lines.append(f"{name}=={package['version']} --hash={wheel['hash']}")
        file = f"cuda-{system}.txt"
        (out / file).write_text("\n".join(lines) + "\n", encoding="utf-8")
        graphics[system] = {"requirements": file, "mb": (size + 999_999) // 1_000_000}
    return graphics


def stage_engine(wheel: Path, out: Path, version: str) -> dict:
    """Wheel, requirements and engine.json into ``out``; returns engine.json's content."""
    check_wheel(wheel, version)
    fresh(out)
    shutil.copy2(wheel, out / wheel.name)
    for file in FFMPEG:
        shutil.copy2(file, out / file.name)
    extras = [x for e in EXTRAS for x in ("--extra", e)]
    export = ["uv", "export", "--quiet", "--frozen", "--no-dev", "--no-emit-project", "--no-header", "--no-annotate"]
    subprocess.run([*export, *extras, "--format", "requirements-txt", "-o", str(out / "requirements.txt")], cwd=ROOT, check=True)
    needed, optional = split_optional((out / "requirements.txt").read_text(encoding="utf-8"))
    (out / "requirements.txt").write_text(needed, encoding="utf-8")
    (out / "optional.txt").write_text(optional, encoding="utf-8")
    about = {
        "version": version,
        "python": PYTHON,
        "wheel": wheel.name,
        "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "requirements": "requirements.txt",
        "optional": "optional.txt",
        "graphics": stage_graphics(out),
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


def engine_wxs(names: list[str]) -> str:
    """The engine's files for the MSI. WiX makes each Guid="*" from the file's path, so a file that two versions have is the
    same component in both, and an update can remove the old version after the new one. Tauri's own list has new ones each time."""
    files = "\n".join(
        f"""      <Component Id="Engine{i}" Guid="*">
        <File Id="Engine{i}" Source="$(sys.SOURCEFILEDIR)..\\resources\\engine\\{name}" KeyPath="yes" />
      </Component>"""
        for i, name in enumerate(sorted(names))
    )
    return f"""<Wix xmlns="http://schemas.microsoft.com/wix/2006/wi">
  <Fragment>
    <DirectoryRef Id="INSTALLDIR">
      <Directory Id="EngineFolder" Name="engine" />
    </DirectoryRef>
    <ComponentGroup Id="Engine" Directory="EngineFolder">
{files}
    </ComponentGroup>
  </Fragment>
</Wix>
"""


def stage_setup(out: Path) -> Path:
    """The installer's windows, with Microsoft's C library inside: a new computer may not have that one yet."""
    target = ROOT / "desktop" / "target" / "setup"
    env = os.environ | {"RUSTFLAGS": "-C target-feature=+crt-static"}
    cmd = ["cargo", "rustc", "--release", "--locked", "-p", "rushes-setup", "--lib", "--crate-type", "cdylib"]
    subprocess.run([*cmd, "--target-dir", str(target)], cwd=ROOT / "desktop", env=env, check=True)
    names = [f.name for f in (APP / "resources" / "engine").iterdir()]
    fresh(out)
    (out / "engine.wxs").write_text(engine_wxs(names), encoding="utf-8")
    return Path(shutil.copy2(target / "release" / "rushes_setup.dll", out))


def stage_icons(out: Path, triple: str) -> None:
    cli = ROOT / "desktop" / "node_modules" / "@tauri-apps" / "cli" / "tauri.js"
    if not cli.is_file():
        raise Refused("the Tauri CLI is not installed: npm ci --prefix desktop")

    def draw(source: Path, to: Path) -> None:
        subprocess.run(["node", str(cli), "icon", str(source), "--output", str(to)], cwd=ROOT / "desktop", check=True)

    draw(ICON, fresh(out))
    if "apple" in triple:
        with tempfile.TemporaryDirectory() as tmp:
            draw(MAC_ICON, Path(tmp))
            shutil.copy2(Path(tmp) / "icon.icns", out / "icon.icns")
    for phone in ("android", "ios"):
        shutil.rmtree(out / phone, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wheel", type=Path, required=True, help="the rushes wheel of this commit (uv build --wheel)")
    ap.add_argument("--triple", help="the Rust target (default: this machine's)")
    ap.add_argument("--check-platforms", action="store_true", help="also check that every promised system has the packages")
    args = ap.parse_args(argv)
    try:
        about = stage_engine(args.wheel, APP / "resources" / "engine", app_version())
        if args.check_platforms:
            check_platforms(APP / "resources" / "engine" / "requirements.txt")
        triple = args.triple or host_triple()
        uv = stage_uv(APP / "binaries", triple)
        if "windows" in triple:
            stage_setup(APP / "setup")
        stage_icons(APP / "icons", triple)
    except (Refused, subprocess.CalledProcessError, OSError) as e:
        print(f"desktop_stage: {e}", file=sys.stderr)
        return 1
    print(f"staged engine {about['version']} (wheel sha256 {about['wheel_sha256']}), {uv.name} and the icons")
    return 0


if __name__ == "__main__":
    sys.exit(main())
