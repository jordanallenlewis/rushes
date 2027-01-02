#!/usr/bin/env python3
"""Start the built desktop app the way a person's first start goes, and fail when the studio does not appear (stdlib only).

  desktop_smoke.py PROGRAM [--minutes 15]

PROGRAM is the installed app's program. It runs on a computer without the app's data folder. The app has to fetch its engine
by itself. Once the studio has drawn itself in the window (state.json gets "good", desktop/core/src/drawn.rs), it fetches
FFmpeg if needed. Then the app is closed, and its engine has to be gone too. Restarting that engine must give a passing
doctor check. The test needs a desktop session.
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
import urllib.error
import urllib.request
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


def runs(program: Path | str | None) -> bool:
    if program is None:
        return False
    try:
        return subprocess.run([program, "-version"], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def program_path() -> str:
    """Search the same extra folders as desktop/core/src/environment.rs on a fresh install."""
    folders = list(filter(None, os.get_exec_path()))
    if sys.platform == "darwin":
        full = ["/opt/homebrew/opt/ffmpeg-full/bin", "/usr/local/opt/ffmpeg-full/bin"]
        folders[:0] = [p for p in full if p not in folders]
        folders.extend(["/opt/homebrew/bin", "/usr/local/bin"])
    elif sys.platform == "win32":
        folders.append(str(Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WinGet/Links"))
    folders.append(str(Path.home() / ".local/bin"))
    if sys.platform == "linux":
        folders.append("/usr/local/bin")
    return os.pathsep.join(folders)


def has_ffmpeg(path: str) -> bool:
    names = ("ffmpeg.exe", "ffprobe.exe") if sys.platform == "win32" else ("ffmpeg", "ffprobe")
    return all(runs(shutil.which(name, path=path)) for name in names)


def check_ffmpeg(data: Path, seconds: float = 300) -> str | None:
    folder = data / "ffmpeg"
    if has_ffmpeg(program_path()):
        print("FFmpeg and ffprobe already work on this computer")
        return "the app downloaded FFmpeg despite a working copy" if any(folder.glob("*")) else None
    probe = folder / ("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
    print(f"waiting for {probe}")
    end = time.monotonic() + seconds
    while not probe.is_file():
        if time.monotonic() >= end:
            return f"no ffprobe after {seconds:g} s"
        time.sleep(1)
    return None if runs(probe) else "the installed ffprobe failed to run"


def engine_path(data: Path) -> str:
    """As in desktop/core/src/parts.rs, prefer the download only if a broken program would hide it."""
    path = program_path()
    folder = data / "ffmpeg"
    if not folder.is_dir():
        return path
    combined = os.pathsep.join((path, str(folder)))
    return combined if has_ffmpeg(combined) else os.pathsep.join((str(folder), path))


def engines(data: Path) -> list[str]:
    """The command lines of processes that run from the app's own engine."""
    if sys.platform == "win32":
        ask = "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"
        cmd = ["powershell", "-NoProfile", "-Command", ask]
    else:
        cmd = ["ps", "-axww", "-o", "args="]
    lines = subprocess.run(cmd, capture_output=True, text=True, errors="replace", encoding="utf-8").stdout.splitlines()
    return [line for line in lines if str(data / "engines") in line]


def doctor_problem(body: bytes) -> str | None:
    """The outer ok says the request succeeded. Only data.ok says the checks passed."""
    try:
        answer = json.loads(body)
    except ValueError:
        return "/api/doctor returned invalid JSON. Check the engine log."
    match answer:
        case {"ok": True, "data": {"ok": True}}:
            return None
        case {"ok": True, "data": {"ok": False, "error": {"message": str(message)} as error}}:
            return f"/api/doctor failed. {message} {error.get('fix', '')}".rstrip()
        case _:
            return "/api/doctor gave no valid result. Check the engine log."


def answers(data: Path, root: Path, seconds: float = 180) -> str | None:
    """What is wrong when the app's own engine, started the way the app starts it, does not answer the first questions of
    the studio. The page alone proves little: it is on screen before the engine has loaded its libraries, and an engine
    that stood still after that passed this test. /api/hardware and /api/doctor load them."""
    names = ("Scripts/python.exe",) if sys.platform == "win32" else ("bin/python",)
    found = [p for name in names for p in sorted((data / "engines").glob(f"*/{name}"))]
    if not found:
        return "the app left no engine behind"
    cmd = [str(found[-1]), "-P", "-m", "rushes", "serve", "--root", str(root), "--supervised", "1", "--json"]
    env = {**os.environ, "PATH": engine_path(data)}
    engine = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    end = time.monotonic() + seconds
    try:
        ready = json.loads(engine.stdout.readline() or b"{}")
        if "token" not in ready:
            return "the engine did not start"
        replies = {}
        for path in ("/api/hardware", "/api/doctor"):
            url = f"http://127.0.0.1:{ready['port']}{path}"
            ask = urllib.request.Request(url, headers={"Authorization": f"Bearer {ready['token']}"})
            try:
                with urllib.request.urlopen(ask, timeout=max(1, end - time.monotonic())) as reply:
                    replies[path] = reply.read()
            except urllib.error.HTTPError as e:
                return f"{path} answered {e.code}"
            except OSError as e:  # a timeout too
                return f"{path} did not answer in {seconds:g} s: the engine stands still ({e})"
        engine.stdin.close()  # as when the app ends
        engine.wait(30)
    except subprocess.TimeoutExpired:
        return "the engine outlived its supervisor"
    finally:
        engine.kill()
    return doctor_problem(replies["/api/doctor"])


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
            else:
                problem = check_ffmpeg(data)
        app.terminate()
        app.wait(30)
    if problem is None:
        end = time.monotonic() + 30
        while engines(data) and time.monotonic() < end:
            time.sleep(1)
        if left := engines(data):
            problem = f"the engine outlived the app: {left[0]}"
    if problem is None:
        problem = answers(data, scratch)
    if problem:
        show_logs(scratch / "app.out")
        print(f"desktop_smoke: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
