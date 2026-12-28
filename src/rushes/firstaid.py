"""Installation help for missing tools."""

from __future__ import annotations

import shutil
import subprocess
import sys
import traceback

from .contract import RushesError
from .util import ffmpeg_major

INSTALL_PAGE = "https://github.com/jordanallenlewis/rushes/blob/main/docs/how-to/install.md"


def ffmpeg_step() -> str:
    """How to get an ffmpeg that Rushes can use on this system."""
    if sys.platform == "win32":
        return "winget install Gyan.FFmpeg"
    if sys.platform == "darwin":
        return "brew install ffmpeg-full"
    if shutil.which("apt"):
        return "sudo apt install ffmpeg"
    if shutil.which("dnf"):
        return "sudo dnf install ffmpeg"
    if shutil.which("pacman"):
        return "sudo pacman -S ffmpeg"
    return "Install ffmpeg 6 or newer with your package manager."


def missing_ffmpeg(name: str = "ffmpeg") -> RushesError:
    step = ffmpeg_step()
    message = f"{name} not found on PATH."
    if sys.platform == "darwin":
        message += f" After installation, add ffmpeg-full to PATH. See {INSTALL_PAGE}#ffmpeg-not-found"
    elif sys.platform == "win32":
        message += " Open a new terminal after installation."
    elif step.startswith("sudo dnf"):
        message += " Enable RPM Fusion first."
    return RushesError("missing_tool", message, fix=step)


def missing_program(exc: BaseException) -> RushesError | None:
    """Translate only missing media programs, when a command or stage actually starts one."""
    if not isinstance(exc, FileNotFoundError):
        return None
    name = exc.filename
    if (
        name is None and sys.platform == "win32"
    ):  # Windows CreateProcess can omit the filename. Popen still has the original argv.
        for frame, _ in traceback.walk_tb(exc.__traceback__):
            proc = frame.f_locals.get("self")
            if isinstance(proc, subprocess.Popen) and isinstance(proc.args, (list, tuple)) and proc.args:
                name = proc.args[0]
                break
    # A file of that name that is not there is something else: the program is missing only when PATH has none.
    return missing_ffmpeg(name) if name in ("ffmpeg", "ffprobe") and not shutil.which(name) else None


def check_ffmpeg(caps: dict, encoder_ok: bool) -> RushesError | None:
    for name in ("ffmpeg", "ffprobe"):
        if not caps["tools"].get(name):
            return missing_ffmpeg(name)
    ff = caps["ffmpeg"]
    major = ffmpeg_major(ff.get("version", ""))
    if major is not None and major < 6:
        return RushesError(
            "missing_tool", f"FFmpeg {major} is too old.", fix=f"Install FFmpeg 6 or newer. See {INSTALL_PAGE}#ffmpeg-is-too-old"
        )
    if ff.get("filters", {}).get("ass") is False:
        return RushesError("missing_tool", "FFmpeg cannot draw captions.", fix="Install FFmpeg with libass.")
    if not encoder_ok:
        return RushesError(
            "missing_tool", "The selected H.264 encoder is unavailable.", fix="Install FFmpeg with a working libx264 encoder."
        )
    return None
