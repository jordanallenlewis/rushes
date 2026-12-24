#!/usr/bin/env python3
"""The Mac disk image: the window people drag Rushes out of. Runs on a Mac, except `draw`.

  desktop_dmg.py draw DIR                draw desktop/dmg/background.svg as background.png and background@2x.png
  desktop_dmg.py build APP DMG           put Rushes.app into a disk image with that window
  desktop_dmg.py check DMG               fail unless the window, the link and the app's signature are in it
  desktop_dmg.py pictures DMG DIR        open it in Finder and take a picture, in light and in dark
  desktop_dmg.py refused DMG DIR         install it as a download and record what the Mac says when it is opened

Tauri's own disk image asks Finder to arrange the window and skips that whenever CI is set, so a release would get a bare
one. dmgbuild writes Finder's file (.DS_Store) itself. It and the other tools are pinned in desktop/dmg/requirements.txt.
"""

from __future__ import annotations

import argparse
import contextlib
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKGROUND = ROOT / "desktop" / "dmg" / "background.svg"
FONTS = ROOT / "src" / "rushes" / "data" / "fonts" / "inter"
VOLUME = "Rushes"
APP = "Rushes.app"
LINK = "Applications"
# In points, from the top left of the window's content. background.svg is drawn around these.
WINDOW = (660, 428)  # with Finder's title bar, 28 points or a few more
ICON = 128
TEXT = 13
PLACES = {APP: (164, 184), LINK: (496, 184)}
HIDDEN = {".DS_Store", ".VolumeIcon.icns", ".background.tiff"}
SYSTEM = {".fseventsd", ".Trashes", ".Spotlight-V100", ".TemporaryItems", ".HFS+ Private Directory Data\r"}  # macOS's own


class Refused(Exception):
    """The disk image is not one to give to people; the message says why."""


def run(*cmd: str | Path, check: bool = True, timeout: float = 300) -> subprocess.CompletedProcess[str]:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace", timeout=timeout)
    if check and r.returncode:
        raise Refused(f"{Path(str(cmd[0])).name} failed: {(r.stderr or r.stdout).strip()}")
    return r


def draw(out: Path) -> Path:
    import resvg_py  # noqa: PLC0415 (only here, from desktop/dmg/requirements.txt)

    out.mkdir(parents=True, exist_ok=True)
    fonts = [str(f) for f in sorted(FONTS.glob("*.ttf"))]
    for name, zoom in (("background.png", 1), ("background@2x.png", 2)):
        png = resvg_py.svg_to_bytes(svg_path=str(BACKGROUND), zoom=zoom, font_files=fonts, skip_system_fonts=True)
        (out / name).write_bytes(bytes(png))
    return out / "background.png"


def build(app: Path, dmg: Path) -> None:
    import dmgbuild  # noqa: PLC0415

    dmg.parent.mkdir(parents=True, exist_ok=True)
    dmg.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        settings = {
            "files": [(str(app), APP)],
            "symlinks": {LINK: "/Applications"},
            "icon": str(app / "Contents" / "Resources" / "icon.icns"),
            "background": str(draw(Path(tmp))),  # dmgbuild finds the @2x beside it and makes one TIFF of both
            "window_rect": ((200, 160), WINDOW),
            "icon_size": ICON,
            "text_size": TEXT,
            "icon_locations": PLACES,
            "format": "ULFO",
        }
        dmgbuild.build_dmg(str(dmg), VOLUME, settings=settings)


@contextlib.contextmanager
def mounted(dmg: Path, *options: str) -> Iterator[Path]:
    answer = subprocess.run(
        ["hdiutil", "attach", "-readonly", "-plist", *options, str(dmg)], check=True, capture_output=True, timeout=300
    )
    entities = plistlib.loads(answer.stdout)["system-entities"]
    at = Path(next(e["mount-point"] for e in entities if e.get("mount-point")))
    try:
        yield at
    finally:
        for _ in range(10):
            if run("hdiutil", "detach", at, check=False).returncode == 0:
                break
            time.sleep(2)  # Finder or Spotlight still reads it
        else:
            run("hdiutil", "detach", "-force", at, check=False)


def layout_problems(at: Path) -> list[str]:
    """What is wrong with the window of the mounted image ``at``, as Finder will read it."""
    names = {p.name for p in at.iterdir()}
    problems = []
    if extra := names - {APP, LINK} - HIDDEN - SYSTEM:
        problems.append(f"files nobody expects: {sorted(extra)}")
    if missing := ({APP, LINK} | HIDDEN) - names:
        return [*problems, f"not there: {sorted(missing)}"]
    link = at / LINK
    if not link.is_symlink() or str(link.readlink()) != "/Applications":
        problems.append(f"{LINK} does not lead to /Applications")
    from ds_store import DSStore  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        copy = shutil.copyfile(at / ".DS_Store", Path(tmp) / "store")
        with DSStore.open(str(copy), "r+") as store:
            window, view = store["."]["bwsp"], store["."]["icvp"]
            places = {name: tuple(store[name]["Iloc"][:2]) for name in PLACES}
    if places != PLACES:
        problems.append(f"the icons are at {places}, not at {PLACES}")
    if not window["WindowBounds"].endswith(f"{{{WINDOW[0]}, {WINDOW[1]}}}}}"):
        problems.append(f"the window is {window['WindowBounds']}")
    shown = [k for k in ("ShowToolbar", "ShowSidebar", "ShowStatusBar", "ShowPathbar", "ShowTabView") if window.get(k)]
    if shown:
        problems.append(f"the window has more than its picture: {shown}")
    if (view["iconSize"], view["textSize"], view["arrangeBy"]) != (ICON, TEXT, "none"):
        problems.append(f"icons of {view['iconSize']}, names of {view['textSize']}, arranged by {view['arrangeBy']}")
    if view["backgroundType"] != 2 or b"background.tiff" not in bytes(view["backgroundImageAlias"]):
        problems.append("the window has no picture behind the icons")
    return problems


def tiff_sizes(info: str) -> list[int]:
    """The widths in what `tiffutil -info` says."""
    return sorted(int(w) for w in re.findall(r"Image Width: (\d+)", info))


def broken(answer: str) -> bool:
    """Whether Gatekeeper calls the app damaged. That offers no Open Anyway; an app that is only unknown is "rejected"."""
    return "rejected" not in answer or bool(re.search(r"sealed|invalid|modified|no resources|damaged|not signed", answer))


def signature_problems(app: Path) -> list[str]:
    problems = []
    seal = run("codesign", "--verify", "--deep", "--strict", "--verbose=2", app, check=False)
    print(seal.stderr.strip())
    if seal.returncode:
        problems.append(f"the app's signature does not hold: {seal.stderr.strip()}")
    asked = run("spctl", "--assess", "--type", "execute", "--verbose=4", app, check=False)
    answer = (asked.stdout + asked.stderr).strip()
    print(run("spctl", "--status", check=False).stdout.strip(), "|", answer)
    if asked.returncode and broken(answer):
        problems.append(f"macOS would call the app damaged, with no way to open it: {answer}")
    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    if info.get("LSFileQuarantineEnabled"):
        problems.append("LSFileQuarantineEnabled marks each update as a download, so each would be refused again")
    return problems


def check(dmg: Path) -> None:
    with mounted(dmg, "-nobrowse") as at:
        problems = layout_problems(at) + signature_problems(at / APP)
        if "C" not in run("GetFileInfo", "-a", at).stdout:
            problems.append("the volume does not show its icon")
        sizes = tiff_sizes(run("tiffutil", "-info", at / ".background.tiff").stdout)
        if sizes != [WINDOW[0], 2 * WINDOW[0]]:
            problems.append(f"the picture is {sizes} pixels wide, not one for each kind of screen")
    if problems:
        raise Refused("\n".join(problems))
    print(f"{dmg.name}: the window, the link and the signature are in order")


# ------------------------------------------------------------------------------------------------ on a Mac's own screen


def script(text: str, *, check: bool = True, language: str = "AppleScript") -> str:
    try:
        return run("osascript", "-l", language, "-e", text, check=check, timeout=90).stdout.strip()
    except subprocess.TimeoutExpired:
        if check:
            raise
        return "no answer"


def dark(on: bool) -> None:
    script(f'tell application "System Events" to tell appearance preferences to set dark mode to {str(on).lower()}')
    time.sleep(3)


def screen(to: Path, *options: str) -> None:
    run("screencapture", "-x", *options, to, check=False)
    print(to.name if to.is_file() else f"no picture {to.name}")


def pictures(dmg: Path, out: Path) -> None:
    """The open window, alone and on the whole screen."""
    out.mkdir(parents=True, exist_ok=True)
    system = run("sw_vers", "-productVersion").stdout.split(".")[0]
    with mounted(dmg) as at:
        for look in ("light", "dark"):
            dark(look == "dark")
            script(f'tell application "Finder" to open (POSIX file "{at}" as alias)')
            script('tell application "Finder" to activate')
            time.sleep(4)
            window = script('tell application "Finder" to get id of front Finder window', check=False)
            bounds = script('tell application "Finder" to get bounds of front Finder window', check=False)
            print(f"macOS {system}, {look}: window {window} at {bounds}")
            if window:
                screen(out / f"macos{system}-{look}.png", "-o", f"-l{window}")
            screen(out / f"macos{system}-{look}-screen.png")
            script('tell application "Finder" to close every window', check=False)
        dark(False)


# The words of every window of a program, in the order they stand. Accessibility, because no picture says them exactly.
WORDS = """
function run() {
  const out = [];
  for (const p of Application("System Events").processes.whose({name: "%s"})()) {
    for (const w of p.windows()) {
      for (const e of w.entireContents()) {
        try {
          const role = e.role(), text = role === "AXButton" ? (e.title() || e.description()) : e.value();
          if (["AXStaticText", "AXButton"].includes(role) && text) out.push(role.slice(2) + ": " + text);
        } catch (_) {}
      }
    }
  }
  return out.join("\\n");
}
"""


def refused(dmg: Path, out: Path) -> None:
    """What somebody sees who opens Rushes for the first time. It only records: a system without its dialog here is no
    fault of the image, and `check` has the rule."""
    out.mkdir(parents=True, exist_ok=True)
    system = run("sw_vers", "-productVersion").stdout.split(".")[0]
    app = Path("/Applications") / APP
    print(run("spctl", "--status", check=False).stdout.strip())
    shutil.rmtree(app, ignore_errors=True)
    with mounted(dmg, "-nobrowse") as at:
        run("ditto", at / APP, app)
    mark = f"0083;{int(time.time()):x};Safari;{uuid.uuid4()}".upper()
    run("xattr", "-r", "-w", "com.apple.quarantine", mark, app)
    subprocess.Popen(["open", str(app)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # returns only after the dialog
    time.sleep(12)
    said = [f"running: {run('pgrep', '-lf', APP, check=False).stdout.strip()}"]
    screen(out / f"macos{system}-refused.png")
    said.append(script(WORDS % "CoreServicesUIAgent", check=False, language="JavaScript"))
    script(
        'tell application "System Events" to tell process "CoreServicesUIAgent" to click button "Done" of window 1',
        check=False,
    )
    time.sleep(2)
    run("open", "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Security", check=False)
    time.sleep(10)
    screen(out / f"macos{system}-settings.png")
    said.append(script(WORDS % "System Settings", check=False, language="JavaScript"))
    text = "\n\n".join(said)
    (out / f"macos{system}-words.txt").write_text(text + "\n", encoding="utf-8")
    print(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="do", required=True)
    for name, places in (
        ("draw", ["dir"]),
        ("build", ["app", "dmg"]),
        ("check", ["dmg"]),
        ("pictures", ["dmg", "dir"]),
        ("refused", ["dmg", "dir"]),
    ):
        one = sub.add_parser(name)
        for place in places:
            one.add_argument(place, type=Path)
    args = vars(ap.parse_args(argv))
    try:
        globals()[args.pop("do")](*args.values())
    except (Refused, OSError, KeyError, subprocess.SubprocessError) as e:
        print(f"desktop_dmg: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
