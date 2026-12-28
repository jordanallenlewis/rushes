"""The next step for a person whose computer, not whose edit, is in the way.

Two things a new user meets before any video is made: an error that comes from outside Rushes (a full disk, a missing
ffmpeg, no network, a folder that is not theirs), and a command that does not fit how they installed it. ``explain`` turns
the first into one plain sentence with a next step. ``fit`` rewrites the ``pip install`` in a message for pipx, uv, uvx,
a container or a virtual environment that is not active, where plain ``pip`` would install into another place.
"""

from __future__ import annotations

import contextlib
import errno
import importlib.metadata
import importlib.util
import re
import shutil
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .contract import RushesError

FFMPEG_MIN = 6
NODE = "Node.js 22.12 or newer"  # to build the studio's pages: hatch_build.py, NODE_MIN
INSTALL_PAGE = "https://github.com/jordanallenlewis/rushes/blob/main/docs/how-to/install.md"
ISSUES = "https://github.com/jordanallenlewis/rushes/issues"
REPORT = f"report it with the lines above: {ISSUES}"
_FULL = re.compile(r"No space left on device|not enough space on the disk|Disk quota exceeded", re.I)
# as a program ends a line with it: after a colon or a number, and with nothing behind it that goes on with the sentence. The
# list of a video's own title and tags has a space before the colon.
_FULL_SAID = re.compile(
    rf"(?:^|\S: |\] |-\d+ \()(?:There is )?(?:{_FULL.pattern})(?=\.?\s*(?:$|[:;,)\[]|\((?:os error )?\d+\)))", re.I | re.M
)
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
    encoders, working = ffmpeg.get("encoders") or [], ffmpeg.get("working_encoders") or {}
    if encoders and "libx264" not in encoders and not any(ok for name, ok in working.items() if name.startswith("h264")):
        out.append(f"this ffmpeg cannot write H.264 (it has no libx264): {INSTALL_PAGE}#fedora-unknown-encoder-libx264")
    return out


# -------------------------------------------------------------------------------------------- errors from outside Rushes
def _chain(e: BaseException, links: tuple[str, ...] = ("__cause__", "__context__", "reason")) -> list[BaseException]:
    """``e`` and the errors behind it, without what ``raise ... from None`` hides."""
    out: list[BaseException] = []
    todo: list[Any] = [e]
    while todo and len(out) < 12:
        x = todo.pop(0)
        if isinstance(x, BaseException) and x not in out:
            out.append(x)
            hidden = x.__suppress_context__
            todo += [getattr(x, link, None) for link in links if not (hidden and link == "__context__")]
    return out


def _is(e: BaseException, name: str) -> bool:
    return any(c.__name__ == name for c in type(e).__mro__)


def _from_an_engine(e: BaseException | None) -> bool:
    """An engine's error with the words for a full disk is behind ``e``, also one that is hidden: the words in ``e`` are the
    engine's then. One without them, as of a paired computer that was lost before the work went on here, says nothing."""
    for _ in range(12):
        if e is None or (_is(e, "EngineError") and _FULL.search(str(e))):
            return e is not None
        e = e.__cause__ or e.__context__
    return False


def disk_full(e: BaseException) -> bool:
    """The system said so, or a program that Rushes started here did. A text that only quotes the words is no proof, what an
    engine reports may be the disk of another computer, and an error that was handled is not why a later one came."""
    words = not _from_an_engine(e)
    for x in _chain(e, ("__cause__", "reason")):
        if "inotify" in str(x):
            continue
        if isinstance(x, OSError) and (x.errno in _FULL_CODES or getattr(x, "winerror", None) in _FULL_WINDOWS):
            return True
        said = [getattr(x, "stderr", None), getattr(x, "output", None)]
        if words and (type(x) is RuntimeError or _is(x, "StageFailed")):  # ffmpeg's last words, in our message
            said.append(str(x))
        if any(_said_full(s.decode(errors="replace") if isinstance(s, bytes) else str(s)) for s in said if s):
            return True
    return False


def _said_full(text: str) -> bool:
    """A program's own words, not those after the name of another computer."""
    return _FULL_SAID.search(re.split(r"\bremote worker: ", text, maxsplit=1)[0]) is not None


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


def _http(e: BaseException) -> bool:
    """An answer that broke off or made no sense, by the name of its module: nothing here opens a connection."""
    return type(e).__module__ == "http.client"


def _cause(chain: list[BaseException]) -> str:
    """The system's own words for what went wrong, without its numbers: "Connection refused"."""
    for x in reversed(chain):  # the innermost error knows most
        if isinstance(x, urllib.error.URLError) and isinstance(x.reason, BaseException):
            continue
        if isinstance(x, OSError) or _http(x):
            said = " ".join(str(getattr(x, "strerror", None) or x).split()) or type(x).__name__
            return re.sub(r" \(_ssl\.c:\d+\)|^\[(?:Errno|WinError) -?\d+\] ", "", said).rstrip(".")
    return ""


def _proxy(url: str) -> str:
    """The proxy that stands between this computer and ``url``, without the password that may be in it."""
    import urllib.request  # noqa: PLC0415

    u = urllib.parse.urlsplit(url)
    with contextlib.suppress(ValueError, OSError):
        by = urllib.request.getproxies().get(u.scheme)
        if by and u.hostname and not urllib.request.proxy_bypass(u.hostname):
            at = urllib.parse.urlsplit(by if "://" in by else f"//{by}")
            return f"{at.hostname}:{at.port}" if at.port else str(at.hostname or "")
    return ""


def _certificate(e: ssl.SSLCertVerificationError, host: str) -> RushesError:
    code, said = getattr(e, "verify_code", 0), getattr(e, "verify_message", "") or ""
    if code in (9, 10):  # X509_V_ERR_CERT_NOT_YET_VALID, _HAS_EXPIRED: of the server, or of the clock here
        what = "is not valid yet" if code == 9 else "has expired"
        fix = "check the date and the time of this computer; if they are right, the server has to repair it: try again later"
        return RushesError("stage_failed", f"The certificate of {host} {what}.", fix=fix)
    if code in (62, 64):  # X509_V_ERR_HOSTNAME_MISMATCH, _IP_ADDRESS_MISMATCH
        fix = "something in this network answers in its place: sign in to the network in a browser, or try another network"
        return RushesError("stage_failed", f"The certificate that came is not the one of {host}.", fix=fix)
    fix = "behind a company network, set SSL_CERT_FILE to its certificate file and try again"
    if sys.platform == "darwin":
        fix = "with Python from python.org, run 'Install Certificates.command' in its Applications folder; " + fix
    more = f" ({said})" if said else ""
    return RushesError("stage_failed", f"This computer does not trust the certificate of {host}{more}.", fix=fix)


def network_error(e: BaseException, url: str = "") -> RushesError | None:
    """No connection, one that broke, a certificate that is not right, or a server that said no: each with the cause as
    the system words it. None for anything else."""
    chain = _chain(e)
    host = urllib.parse.urlsplit(url).hostname or "the server"
    if bad := next((x for x in chain if isinstance(x, ssl.SSLCertVerificationError)), None):
        return _certificate(bad, host)
    http = next((x for x in chain if isinstance(x, urllib.error.HTTPError)), None)
    if http is not None:
        if http.code == 429:
            fix = "wait five minutes, then run the same command again"
        elif http.code in (401, 403, 407):
            fix = "a proxy or a firewall may block it: try another network, or ask who runs this one"
        else:
            fix = "try again later"
        return RushesError("stage_failed", f"{host} refused the download (HTTP {http.code}).", fix=fix)
    never = (urllib.error.URLError, socket.gaierror, ConnectionRefusedError)
    if not any(isinstance(x, (*never, ConnectionError, TimeoutError)) or _http(x) for x in chain):
        return None
    cause, by = _cause(chain), _proxy(url)
    way = f" through the proxy {by}" if by else ""
    if any(isinstance(x, never) for x in chain):
        said = f"{host} could not be reached{way}"
        look = f"check the internet connection and the proxy {by} (HTTPS_PROXY)" if by else "check the internet connection"
    else:
        said, look = f"The connection to {host}{way} broke", "check the internet connection"
    message = f"{said}: {cause}." if cause else f"{said}."
    return RushesError("stage_failed", message, fix=f"{look}, then run the same command again")


def explain(e: BaseException, url: str = "") -> RushesError | None:
    """The plain sentence and the next step for an error that is not Rushes' own fault, or None. With the ``url`` of a
    download also a connection that broke, which elsewhere may be one between two parts of Rushes."""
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
    if isinstance(e, NotADirectoryError) and e.filename:
        return RushesError(
            "stage_failed",
            f"{e.filename} cannot be made: a part of that path is a file, not a folder.",
            fix="name another folder",
        )
    if isinstance(e, PermissionError) or (isinstance(e, OSError) and e.errno == errno.EROFS):
        if getattr(e, "winerror", None) in _IN_USE_WINDOWS:
            what = f"{e.filename} is" if e.filename else "a file is"
            return RushesError(
                "stage_failed", f"{what} open in another program.", fix="close that program, then run the same command again"
            )
        if e.filename:
            return RushesError(
                "bad_input",
                f"Rushes has no permission to use {e.filename}.",
                fix='add --user "$(id -u):$(id -g)" after docker run, so that it works as you'
                if method() == "docker"
                else "use a folder of your own, or give your user the right to write there",
            )
        return None
    if url or type(e).__module__ == "urllib.error":  # URLError, HTTPError
        return network_error(e, url or str(getattr(e, "url", "") or ""))
    return None


# ---------------------------------------------------------------------------------- commands for this very installation
# Only a command of Rushes: with a part of it in brackets, or one of the few other packages that Rushes itself tells people
# to install. Any other "pip install" is somebody's text (what is said in a recording, a file of theirs) and stays.
_PIP = re.compile(
    r"(?<![\w/\\.\"-])(?<!-m )(?:uv |python3? -m )?pip install (?P<up>-U |--upgrade )?"
    r"(?:(?P<what>[\"']?rushes\[(?P<extras>[\w, -]+)\][\"']?)|(?=\"nvidia-|--force-reinstall --no-deps |\"earshot @ ))"
)
_IN_IMAGE = re.compile(rf"(?:Run )?{_PIP.pattern}(?: in the Rushes environment and restart Rushes\.| && playwright install \w+)?")
_PLAYWRIGHT = re.compile(r" && playwright install\b")
_ELSEWHERE = re.compile(r"\b(?:On the other computer|On [^\n]{1,80}?, run|remote worker): ")  # the rest of the line is for it
_LINE_MAX = 30_000  # characters: the steps of every check in one line are 21,500; a longer one is somebody's text and stays
_COMMANDS_MAX = 50  # different ones in one text, for the same reason


def _word(path: str) -> str:
    """``path`` as one word of a command, for sh or for PowerShell. In "..." both would put a variable in for ``$``."""
    windows = sys.platform == "win32"
    if re.fullmatch(r"[\w:.\\/~+-]+" if windows else r"[\w:./+-]+", path):
        return path
    if not re.search(r"[$`\"“”„]" if windows else r"[$`\"\\!]", path):
        return f'"{path}"'
    return "'" + (re.sub(r"(['‘’‚‛])", r"\1\1", path) if windows else path.replace("'", "'\"'\"'")) + "'"


def _python() -> str:
    """This environment's python as a terminal starts it. PowerShell needs ``&`` before a program in quotes."""
    exe = _word(sys.executable)
    return f"& {exe}" if sys.platform == "win32" and exe != sys.executable else exe


def _uv_receipt() -> list[dict[str, Any]]:
    """What ``uv tool install`` was asked for, Rushes first and then every ``--with``: ``{"name": "rushes", "extras":
    [...]}``, with a url for an own build."""
    import tomllib  # noqa: PLC0415

    try:
        with open(Path(sys.prefix) / "uv-receipt.toml", "rb") as f:
            wanted = tomllib.load(f)["tool"]["requirements"]
        return sorted((dict(r) for r in wanted), key=lambda r: r["name"] != "rushes")
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _uv_again(names: list[str]) -> str | None:
    """The ``uv tool install`` that adds the parts ``names`` and keeps what is there (it replaces the whole choice), or
    None where that takes more than names and versions: a build of one's own, a folder, a marker."""
    rows = _uv_receipt()
    if not rows or rows[0]["name"] != "rushes" or any(set(r) - {"name", "extras", "specifier"} for r in rows):
        return None
    rows[0]["extras"] = sorted({*(rows[0].get("extras") or []), *names})
    asked = [r["name"] + (f"[{','.join(e)}]" if (e := r.get("extras")) else "") + r.get("specifier", "") for r in rows]
    return " --with ".join(f'"{x}"' for x in asked)


def method() -> str:
    """How this copy was installed, as ``newest.method``, with ``uvx`` (a copy uv throws away again) on its own."""
    from . import newest  # noqa: PLC0415

    how = newest.method()
    if how == "pip" and re.search(r"[\\/](archive-v\d+|environments-v\d+)[\\/]", sys.prefix):
        return "uvx"
    return how


def _plain(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _requires(name: str) -> list[str] | None:
    """What an installed package asks for; None when it is not there."""
    try:
        return importlib.metadata.requires(name) or []
    except importlib.metadata.PackageNotFoundError:
        return None


def _from() -> str:
    """Where this copy came from when it was no index: the very commit of a git repository, a folder, a file. Without what
    may be a secret in its address: what is before the ``@`` of a web address, and what comes after ``?`` or ``#``."""
    from . import newest  # noqa: PLC0415

    direct = newest._direct()  # noqa: SLF001
    url, vcs = re.split(r"[?#]", str(direct.get("url") or ""))[0], direct.get("vcs_info") or {}
    if at := re.match(r"([a-z][\w+.-]*://)([^/]*)@", url, re.I):  # ssh needs the name, not the password
        url = at[1] + (at[2].partition(":")[0] + "@" if at[1].lower().endswith("ssh://") else "") + url[at.end() :]
    return f"{vcs.get('vcs')}+{url}@{vcs.get('commit_id')}" if url and vcs else url


def _parts() -> list[str]:
    """The parts of Rushes that are there, by the packages each one asks for. One that comes with the others anyway is left
    out, and so is a package that is missing but only wanted on some computers."""
    asked: dict[str, dict[str, bool]] = {}
    for row in _requires("rushes") or []:
        if m := re.fullmatch(r"([\w.-]+)[^;]*;(.*)extra == ['\"]([\w-]+)['\"]\s*", row):
            asked.setdefault(m[3], {})[_plain(m[1])] = not m[2].strip()  # asked for on every computer
    out, there = [], set[str]()
    for part, wants in sorted(asked.items(), key=lambda x: (-len(x[1]), x[0])):
        has = {name for name in wants if _requires(name) is not None}
        if has and has >= {name for name, always in wants.items() if always} and not has <= there:
            out.append(part)
            there |= has | {_plain(re.split(r"[^\w.-]", row)[0]) for name in has for row in _requires(name) or []}
    return sorted(out)


def _version_or(here: str) -> str:
    """``here``, or nothing for a wheel: one without the studio's pages has none the next time either."""
    return "" if here.endswith(".whl") else here


def _uvx(names: list[str], *, new: bool = False) -> str:
    """``uvx --from`` for this very copy with the parts ``names`` too: a bare name would start another version. A ``new``
    build, or a copy that is one (its folder is in a cache for this start only), leaves out what uv has kept."""
    here = _version_or(_from()) if new else _from()
    parts = ",".join(sorted({*_parts(), *names}))
    new = new or re.search(r"[\\/]\.tmp\w+[\\/]", sys.prefix) is not None
    return f'uvx {"--no-cache " if new else ""}--from "rushes[{parts}]{f" @ {here}" if here else f"=={__version__}"}"'


def _venv() -> str:
    """What pipx calls this installation: rushes, or a longer name with ``pipx install --suffix``."""
    name = Path(sys.prefix).name
    return name if name.startswith("rushes") else "rushes"


def _active() -> bool:
    """A plain ``pip`` typed here is the one of this environment."""
    pip = shutil.which("pip")
    return pip is not None and Path(pip).parent == Path(sys.executable).parent


def _install(m: re.Match[str], how: str) -> str:
    up, what, extras = m["up"], m["what"] or "", m["extras"]
    names = [x.strip() for x in (extras or "").split(",") if x.strip()]
    if up and what:  # an update, not a new part
        if how in ("pipx", "uv"):
            return {"pipx": f"pipx upgrade {_venv()}", "uv": "uv tool upgrade rushes"}[how]
        if how == "docker":
            return "docker pull ghcr.io/jordanallenlewis/rushes"
    if how == "docker":
        if not what:
            return m[0]  # not a part of Rushes: left as it is
        return f"this part is not in the container; install Rushes on the computer itself for it ({INSTALL_PAGE})"
    head = {"pipx": f"pipx runpip {_venv()} install "}.get(how)
    if how == "uvx" and names:
        return f"{_uvx(names)} rushes"
    if how == "uv" and names and (again := _uv_again(names)):
        return f"uv tool install {again}"
    if head is None:
        if importlib.util.find_spec("pip"):
            head = f"{_python()} -m pip install "
        else:
            head = f"uv pip install --python {_python().removeprefix('& ')} "
    return f"{head}{up or ''}{what}"


def fit(text: str) -> str:
    """``text`` with the ``pip install`` commands of Rushes in it as they work for this installation. The text may come from
    another computer: the time it takes grows only with its length."""
    if "pip install" not in text and "playwright install" not in text:
        return text
    how = method()
    if how not in ("pipx", "uv", "uvx", "docker", "pip") or (how == "pip" and _active()):
        return text  # a source checkout, the desktop app, or pip in its active environment: right as it is
    made: dict[str, str] = {}

    def line(said: str) -> str:
        if len(said) > _LINE_MAX or ("pip install" not in said and "playwright install" not in said):
            return said
        other = _ELSEWHERE.search(said)
        tail = len(said) - other.end() if other else 0  # at the end of the line, for another computer

        def once(command: Callable[[re.Match[str]], str]) -> Callable[[re.Match[str]], str]:
            def new(m: re.Match[str]) -> str:
                worker = m.string.find(" on the worker", m.start())
                if len(m.string) - m.start() <= tail or (worker >= 0 and ")" not in m.string[m.start() : worker]):
                    return m[0]
                if m[0] not in made and len(made) < _COMMANDS_MAX:
                    made[m[0]] = command(m)
                return made.get(m[0], m[0])

            return new

        said = (_IN_IMAGE if how == "docker" else _PIP).sub(once(lambda m: _install(m, how)), said)
        return said if how == "docker" else _PLAYWRIGHT.sub(once(lambda m: _then_playwright(how)), said)

    return "\n".join(map(line, text.split("\n")))


def _then_playwright(how: str) -> str:
    then = "; " if sys.platform == "win32" else " && "  # the PowerShell that Windows brings knows no &&
    if how == "uvx":  # `rushes` alone, which is before it, ends with an error, and && would stop there
        return f" --version{then}{_uvx(['cards'])} playwright install"
    return f"{then}{_python()} -m playwright install"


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
    """The command that installs this very version again, once Node.js is there to make the studio's pages. It changes
    nothing but Rushes: `uv tool upgrade` and `pipx reinstall` would remove the parts that were added since."""
    how, here = method(), _from()
    if how == "source":
        root = Path(__file__).resolve().parents[2]
        return f"cd {_word(str(root))}; npm --prefix ui ci; npm --prefix ui run build"
    # without the caches: they keep the wheel that was built without Node.js. uv never builds a commit again, not even with
    # --refresh-package or after `uv cache clean rushes`.
    if how == "uvx":
        return f"{_uvx(['serve'], new=True)} rushes serve --open"
    if how in ("pip", "pipx", "uv"):
        here = _version_or(here) or f"rushes=={__version__}"
        return fit(f'pip install --force-reinstall --no-deps --no-cache-dir "{here}"')
    return "install Rushes again the way you did"
