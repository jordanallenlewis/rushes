#!/usr/bin/env python3
"""Start the built desktop app the way a person's first start goes, and fail when the studio does not appear (stdlib only).

  desktop_smoke.py PROGRAM [--minutes 15]

PROGRAM is the installed app's program. It runs on a computer without the app's data folder: the app has to fetch FFmpeg
(when the computer has none) and its engine by itself. state.json gets "good" only when the studio's page has loaded in the
window (desktop/src-tauri/src/boot.rs). Then the app is closed, and its engine has to be gone too. It needs a desktop
session: a Windows service session and a Linux without a display have none.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

IDENTIFIER = "cloud.rushes.desktop"


def data_folder() -> Path:
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / IDENTIFIER
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / IDENTIFIER
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / IDENTIFIER


def log_folder() -> Path:
    return Path.home() / "Library" / "Logs" / IDENTIFIER if sys.platform == "darwin" else data_folder() / "logs"


def good(state: Path) -> bool:
    try:
        return bool(json.loads(state.read_text(encoding="utf-8")).get("good"))
    except (OSError, ValueError):  # the app is writing it
        return False


def engines(data: Path) -> list[str]:
    """The command lines of processes that run from the app's own engine."""
    if sys.platform == "win32":
        ask = "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"
        cmd = ["powershell", "-NoProfile", "-Command", ask]
    else:
        cmd = ["ps", "-axww", "-o", "args="]
    lines = subprocess.run(cmd, capture_output=True, text=True, errors="replace").stdout.splitlines()
    return [line for line in lines if str(data / "engines") in line]


def show_logs(program_says: Path) -> None:
    for log in [program_says, *sorted(log_folder().glob("*.log"))]:
        if log.is_file():
            print(f"--- {log.name}", *log.read_text(encoding="utf-8", errors="replace").splitlines()[-30:], sep="\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("program", type=Path)
    ap.add_argument("--minutes", type=float, default=15)
    args = ap.parse_args(argv)
    data = data_folder()
    if data.exists():
        print(f"{data} exists: this is for a computer without the app", file=sys.stderr)
        return 2
    had_ffmpeg = shutil.which("ffmpeg")
    scratch = Path(tempfile.mkdtemp(prefix="rushes-smoke-"))
    data.mkdir(parents=True)
    state = data / "state.json"
    # as after Continue on the welcome page
    state.write_text(json.dumps({"welcomed": True, "auto_update": False, "root": str(scratch)}), encoding="utf-8")
    problem, started = None, time.monotonic()
    with (scratch / "app.out").open("wb") as out:
        app = subprocess.Popen([str(args.program)], stdout=out, stderr=subprocess.STDOUT)
        while not good(state) and problem is None:
            if app.poll() is not None:
                problem = f"the app ended by itself with {app.returncode}"
            elif time.monotonic() - started > args.minutes * 60:
                problem = f"no studio after {args.minutes:g} minutes"
            time.sleep(2)
        if problem is None:
            print(f"the studio is on screen after {time.monotonic() - started:.0f} s")
            if not engines(data):
                problem = "the studio is shown, but no engine of the app's own runs"
        app.terminate()
        app.wait(30)
    if problem is None:
        end = time.monotonic() + 30
        while engines(data) and time.monotonic() < end:
            time.sleep(1)
        if left := engines(data):
            problem = f"the engine outlived the app: {left[0]}"
    fetched = sorted(p.name for p in (data / "ffmpeg").glob("*"))
    print(f"FFmpeg: {had_ffmpeg or 'none before, the app fetched ' + ', '.join(fetched)}")
    if problem is None and not had_ffmpeg and len(fetched) != 2:
        problem = "the app did not fetch FFmpeg"
    if problem:
        show_logs(scratch / "app.out")
        print(f"desktop_smoke: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
