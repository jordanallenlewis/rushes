"""The next step for a person whose computer, not whose edit, is in the way.

Two things a new user meets before any video is made: an error that comes from outside Rushes (a full disk, a missing
ffmpeg, no network, a folder that is not theirs), and a command that does not fit how they installed it. ``explain`` turns
the first into one plain sentence with a next step. ``fit`` rewrites the ``pip install`` in a message for pipx, uv, uvx,
a container or a virtual environment that is not active, where plain ``pip`` would install into another place.
"""

from __future__ import annotations

import errno
import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .contract import RushesError

FFMPEG_MIN = 6
INSTALL_PAGE = "https://github.com/jordanallenlewis/rushes/blob/main/docs/how-to/install.md"
ISSUES = "https://github.com/jordanallenlewis/rushes/issues"
REPORT = f"report it with the lines above: {ISSUES}"
_FULL = re.compile(r"No space left on device|not enough space on the disk|Disk quota exceeded", re.I)
_FULL_CODES = (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))
_FULL_WINDOWS = (39, 112)  # ERROR_HANDLE_DISK_FULL, ERROR_DISK_FULL
_IN_USE_WINDOWS = (32, 33)  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION


# ------------------------------------------------------------------------------------------------------------- ffmpeg
def ffmpeg_step() -> str:
    """How to get an ffmpeg that Rushes can use on this system."""
    if sys.platform == "win32":
        return "winget install Gyan.FFmpeg, then open a new terminal and try again"
    if sys.platform == "darwin":
        return (
            "brew install ffmpeg-full, then: echo 'export PATH=\"$(brew --prefix ffmpeg-full)/bin:$PATH\"' >> ~/.zprofile"
            " and open a new terminal"
        )
    if shutil.which("apt"):
        return "sudo apt install ffmpeg"
    if shutil.which("dnf"):
        return "sudo dnf install ffmpeg (from RPM Fusion; Fedora's own ffmpeg-free cannot write H.264)"
    if shutil.which("pacman"):
        return "sudo pacman -S ffmpeg"
    return f"install ffmpeg {FFMPEG_MIN} or newer with your package manager"


def missing_ffmpeg(name: str = "ffmpeg") -> RushesError:
    return RushesError("missing_tool", f"{name} not found: Rushes needs FFmpeg to read and write video.", fix=ffmpeg_step())


def need_ffmpeg() -> None:
    """Before a command that makes a video: both programs are there."""
    for name in ("ffmpeg", "ffprobe"):
        if shutil.which(name) is None:
            raise missing_ffmpeg(name)


def ffmpeg_can(name: str) -> bool:
    """Whether ffmpeg has the filter ``name``. True when it does not say."""
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-h", f"filter={name}"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return True
    return b"Unknown filter" not in r.stdout + r.stderr


def no_captions() -> RushesError:
    """This ffmpeg was built without libass."""
    fix = ffmpeg_step()
    if sys.platform not in ("darwin", "win32"):  # a build of one's own comes before the good one of the system
        fix = f"use the ffmpeg of your system instead of {shutil.which('ffmpeg') or 'this one'} ({ffmpeg_step()})"
    fix += "; or run without them: --set captions.mode=off"
    return RushesError("missing_tool", "This ffmpeg cannot draw captions (it has no libass).", fix=fix)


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
        out.append(f"this ffmpeg cannot draw captions (it has no libass): {no_captions().fix}")
    return out


# -------------------------------------------------------------------------------------------- errors from outside Rushes
def _chain(e: BaseException) -> list[BaseException]:
    out: list[BaseException] = []
    todo: list[Any] = [e]
    while todo and len(out) < 12:
        x = todo.pop(0)
        if isinstance(x, BaseException) and x not in out:
            out.append(x)
            todo += [x.__cause__, x.__context__, getattr(x, "reason", None)]
    return out


def disk_full(e: BaseException) -> bool:
    """The system said so, or a program that Rushes started did. A text that only quotes the words is no proof, and what
    an engine reports may be the disk of another computer."""
    for x in _chain(e):
        if "inotify" in str(x):
            continue
        if isinstance(x, OSError) and (x.errno in _FULL_CODES or getattr(x, "winerror", None) in _FULL_WINDOWS):
            return True
        said = [getattr(x, "stderr", None), getattr(x, "output", None)]
        if type(x) is RuntimeError or type(x).__name__ == "StageFailed":  # ffmpeg's last words, in our message
            said.append(str(x))
        if any(_FULL.search(s.decode(errors="replace") if isinstance(s, bytes) else str(s)) for s in said if s):
            return True
    return False


_FULL_RAW = re.compile(rf"\[(?:Errno|WinError) \d+\] (?:There is )?(?:{_FULL.pattern})\.?(?:: '[^']*')?", re.I)


def in_log(text: str) -> str:
    """A line of the log as a person reads it: the system's words for a full disk in plain ones, and `fit`."""
    return fit(_FULL_RAW.sub("the disk is full", text) if "[Errno " in text or "[WinError " in text else text)


def why(e: BaseException) -> str:
    """One error in a line of the log: the plain sentence when there is one."""
    plain = explain(e)
    return plain.message if plain else f"{type(e).__name__}: {e}"


def full_disk_error(where: Any = None) -> RushesError:
    return RushesError(
        "stage_failed",
        "The disk is full" + (f": there is no room left to write {where}." if where else "."),
        fix="free some space (rushes cache gc --max-gb 1 empties most of Rushes' own cache), then run the same command again",
    )


def network_error(e: BaseException, url: str = "") -> RushesError | None:
    """No connection, a certificate this computer does not trust, or a server that said no. None for anything else."""
    import socket  # noqa: PLC0415 - a command that works never loads these
    import ssl  # noqa: PLC0415
    import urllib.error  # noqa: PLC0415
    import urllib.parse  # noqa: PLC0415

    chain = _chain(e)
    host = urllib.parse.urlparse(url).hostname or "the server"
    if any(isinstance(x, ssl.SSLCertVerificationError) for x in chain):
        fix = "behind a company network, set SSL_CERT_FILE to its certificate file and try again"
        if sys.platform == "darwin":
            fix = "with Python from python.org, run 'Install Certificates.command' in its Applications folder; " + fix
        return RushesError("stage_failed", f"This computer does not trust the certificate of {host}.", fix=fix)
    http = next((x for x in chain if isinstance(x, urllib.error.HTTPError)), None)
    if http is not None:
        if http.code == 429:
            fix = "wait five minutes, then run the same command again"
        elif http.code in (401, 403, 407):
            fix = "a proxy or a firewall may block it: try another network, or ask who runs this one"
        else:
            fix = "try again later"
        return RushesError("stage_failed", f"{host} refused the download (HTTP {http.code}).", fix=fix)
    if any(isinstance(x, (socket.gaierror, ConnectionError, TimeoutError, urllib.error.URLError)) for x in chain):
        fix = "check the internet connection (and HTTPS_PROXY, if you use a proxy), then run the same command again"
        return RushesError("stage_failed", f"{host} could not be reached.", fix=fix)
    return None


def explain(e: BaseException) -> RushesError | None:
    """The plain sentence and the next step for an error that is not Rushes' own fault, or None."""
    if disk_full(e):
        return full_disk_error(getattr(e, "filename", None))
    if isinstance(e, FileNotFoundError):
        named = Path(str(e.filename)).name.lower().removesuffix(".exe") if e.filename else ""
        if named in ("ffmpeg", "ffprobe") and shutil.which(str(e.filename)) is None:
            return missing_ffmpeg(named)
        if not named and getattr(e, "winerror", None) == 2:  # Windows does not say which program it did not find
            for name in ("ffmpeg", "ffprobe"):
                if shutil.which(name) is None:
                    return missing_ffmpeg(name)
        return None
    if isinstance(e, PermissionError) or (isinstance(e, OSError) and e.errno == errno.EROFS):
        if getattr(e, "winerror", None) in _IN_USE_WINDOWS:
            what = f"{e.filename} is" if e.filename else "a file is"
            return RushesError(
                "stage_failed", f"{what} open in another program.", fix="close that program, then run the same command again"
            )
        if e.filename:
            return RushesError(
                "stage_failed",
                f"Rushes has no permission to use {e.filename}.",
                fix='add --user "$(id -u):$(id -g)" after docker run, so that it works as you'
                if method() == "docker"
                else "use a folder of your own, or give your user the right to write there",
            )
        return None
    if type(e).__module__ == "urllib.error":  # URLError, HTTPError
        return network_error(e, str(getattr(e, "url", "") or ""))
    return None


# ---------------------------------------------------------------------------------- commands for this very installation
# Not matched: a command that names its own python or environment already (``fit`` ran before), and one for another computer.
_PIP = re.compile(
    r"(?<![\w/\\.\"-])(?<!-m )(?:uv |python3? -m )?pip install (?!--python )(?![^)\n]* on the worker)(?P<up>-U |--upgrade )?"
    r"(?P<what>[\"']?rushes(?:\[(?P<extras>[\w, -]+)\])?[\"']?)?"
)
_IN_IMAGE = re.compile(rf"(?:Run )?{_PIP.pattern}(?: in the Rushes environment and restart Rushes\.)?")
_PLAYWRIGHT = re.compile(r"(?<!-m )\bplaywright install\b")


def _python() -> str:
    """This environment's python as a terminal starts it. PowerShell needs ``&`` before a program in quotes."""
    exe = sys.executable
    if not re.search(r"[\s()&]", exe):
        return exe
    return f'& "{exe}"' if sys.platform == "win32" else f'"{exe}"'


def _uv_receipt() -> dict[str, Any]:
    """What ``uv tool install`` was asked for: ``{"name": "rushes", "extras": [...]}``, with a url for an own build."""
    import tomllib  # noqa: PLC0415

    try:
        with open(Path(sys.prefix) / "uv-receipt.toml", "rb") as f:
            wanted = tomllib.load(f)["tool"]["requirements"]
        return next(r for r in wanted if r.get("name") == "rushes")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
        return {}


def method() -> str:
    """How this copy was installed, as ``newest.method``, with ``uvx`` (a copy uv throws away again) on its own."""
    from . import newest  # noqa: PLC0415

    how = newest.method()
    if how == "pip" and re.search(r"[\\/](archive-v\d+|environments-v\d+)[\\/]", sys.prefix):
        return "uvx"
    return how


def _active() -> bool:
    """A plain ``pip`` typed here is the one of this environment."""
    pip = shutil.which("pip")
    return pip is not None and Path(pip).parent == Path(sys.executable).parent


def _install(m: re.Match[str], how: str) -> str:
    up, what, extras = m["up"], m["what"] or "", m["extras"]
    names = [x.strip() for x in (extras or "").split(",") if x.strip()]
    if up and what:  # an update, not a new part
        if how in ("pipx", "uv"):
            return {"pipx": "pipx upgrade rushes", "uv": "uv tool upgrade rushes"}[how]
        if how == "docker":
            return "docker pull ghcr.io/jordanallenlewis/rushes"
    if how == "docker":
        if not what:
            return m[0]  # not a part of Rushes: left as it is
        return f"this part is not in the container; install Rushes on the computer itself for it ({INSTALL_PAGE})"
    head = {"pipx": "pipx runpip rushes install "}.get(how)
    if how == "uvx" and names:
        return f'uvx --from "rushes[{",".join(names)}]" rushes'
    if how == "uv" and names:
        have = _uv_receipt()
        if have and not set(have) - {"name", "extras", "specifier"}:
            both = sorted({*(have.get("extras") or []), *names})
            return f'uv tool install "rushes[{",".join(both)}]{have.get("specifier", "")}"'
    if head is None:
        if importlib.util.find_spec("pip"):
            head = f"{_python()} -m pip install "
        else:
            head = f"uv pip install --python {_python().removeprefix('& ')} "
    return f"{head}{up or ''}{what}"


def fit(text: str) -> str:
    """``text`` with its ``pip install`` commands as they work for this installation."""
    if "pip install" not in text and "playwright install" not in text:
        return text
    how = method()
    if how not in ("pipx", "uv", "uvx", "docker", "pip") or (how == "pip" and _active()):
        return text  # a source checkout, the desktop app, or pip in its active environment: right as it is
    text = (_IN_IMAGE if how == "docker" else _PIP).sub(lambda m: _install(m, how), text)
    if how != "docker":
        text = _PLAYWRIGHT.sub(lambda m: f"{_python()} -m playwright install", text)
    if sys.platform == "win32":  # the PowerShell that Windows brings knows no &&
        text = text.replace(" && ", "; ")
    return text


def fit_all(value: Any) -> Any:
    """``fit`` for every text of a JSON document."""
    if isinstance(value, str):
        return fit(value)
    if isinstance(value, dict):
        return {k: fit_all(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [fit_all(v) for v in value]
    return value


def studio_step() -> str:
    """The command that installs this very version again, once Node.js is there to make the studio's pages."""
    from . import newest  # noqa: PLC0415

    how = method()
    if how == "source":
        return "npm --prefix ui ci; npm --prefix ui run build"
    if how == "uv":
        return "uv tool upgrade --reinstall --no-cache rushes"
    vcs, url = newest._direct().get("vcs_info") or {}, newest._direct().get("url")  # noqa: SLF001
    if how in ("pip", "pipx") and url and vcs.get("vcs") == "git":
        ref = vcs.get("requested_revision") or vcs.get("commit_id")
        # without the caches: they keep the wheel that was built without Node.js
        return fit(f'pip install --force-reinstall --no-deps --no-cache-dir "git+{url}@{ref}"')
    return "pipx reinstall rushes" if how == "pipx" else "install Rushes again the way you did"
