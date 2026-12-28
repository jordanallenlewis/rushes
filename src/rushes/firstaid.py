"""Installation help for missing tools."""

from __future__ import annotations

import shutil
import sys
from typing import Any

from .contract import RushesError

FFMPEG_MIN = 6
NODE = "Node.js 22.12 or newer"  # to build the studio's pages: hatch_build.py, NODE_MIN
INSTALL_PAGE = "https://github.com/jordanallenlewis/rushes/blob/main/docs/how-to/install.md"
INSTALL_HELP = f"{INSTALL_PAGE}#add-a-part-update"
STUDIO_HELP = f"To build the studio pages with {NODE}, follow the guide at {INSTALL_PAGE}#from-git-without-node"
CARDS_HELP = f"Install the cards extra and Chromium using the guide at {INSTALL_HELP}"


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
    return f"install ffmpeg {FFMPEG_MIN} or newer with your package manager"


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


def need_ffmpeg() -> None:
    """Before a command that makes a video: both programs are there."""
    for name in ("ffmpeg", "ffprobe"):
        if shutil.which(name) is None:
            raise missing_ffmpeg(name)


def ffmpeg_warnings(ffmpeg: dict[str, Any]) -> list[str]:
    """What is wrong with the ffmpeg that ``hardware.detect`` found: too old, or without the caption filter."""
    from .util import ffmpeg_major  # noqa: PLC0415

    if not ffmpeg.get("present"):
        return []
    out = []
    major = ffmpeg_major(str(ffmpeg.get("version") or ""))
    if major is not None and major < FFMPEG_MIN:
        version = str(ffmpeg["version"]).split()[2]
        out.append(f"ffmpeg {version} is too old: install ffmpeg {FFMPEG_MIN} or newer ({INSTALL_PAGE}#ffmpeg-is-too-old)")
    if (ffmpeg.get("filters") or {}).get("ass") is False:
        out.append(f"this ffmpeg cannot draw captions (it has no libass): {INSTALL_PAGE}#ffmpeg-cannot-draw-captions")
    encoders, working = ffmpeg.get("encoders"), ffmpeg.get("working_encoders") or {}
    if (
        encoders is not None
        and "libx264" not in encoders
        and not any(ok for name, ok in working.items() if name.startswith("h264"))
    ):
        out.append(f"this ffmpeg cannot write H.264 (it has no libx264): {INSTALL_PAGE}#fedora-unknown-encoder-libx264")
    return out


def add_extra(name: str) -> str:
    return f"Add the {name} extra using the install guide at {INSTALL_HELP}"
