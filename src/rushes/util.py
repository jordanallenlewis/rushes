"""Small shared helpers: subprocess wrappers, JSON IO, hashing, logging."""

from __future__ import annotations

import errno
import hashlib
import importlib
import ipaddress
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
from contextlib import contextmanager
from functools import lru_cache
from http.client import IncompleteRead
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

QUIET = os.environ.get("RUSHES_QUIET") == "1"


DOWNLOAD_WAITS_S = (2.0, 8.0, 20.0)  # before each new try of a download that failed for a passing reason


def passing_network_error(e: BaseException | None) -> bool:
    """A failure that usually goes away by itself: an overloaded or restarting server, a timeout, a dropped connection.
    No network, a refused connection and a missing file are not."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code in (408, 429, 500, 502, 503, 504)
    if isinstance(e, urllib.error.URLError) and isinstance(e.reason, BaseException):
        e = e.reason
    return isinstance(e, (TimeoutError, ConnectionResetError, ConnectionAbortedError, IncompleteRead))


def retry_download(once: Callable[[], None], what: str) -> None:
    """Run ``once``, and again after each of ``DOWNLOAD_WAITS_S`` while its error comes from a passing network problem.
    ``once`` may raise its own error from the network one; the last error is raised unchanged."""
    for n, wait in enumerate(DOWNLOAD_WAITS_S, 1):
        try:
            return once()
        except Exception as e:  # noqa: BLE001 - anything that is not a passing network problem is raised again
            cause = e if passing_network_error(e) else e.__cause__ or e.__context__
            if not passing_network_error(cause):
                raise
            log(f"Rushes will try {what} again in {wait:.0f} seconds ({n} of {len(DOWNLOAD_WAITS_S)}).")
        time.sleep(wait)
    return once()


def user_cache_dir() -> Path:
    """Rushes' user cache folder (models, range cache, encoder probe): ``RUSHES_CACHE``, else
    ``$XDG_CACHE_HOME/rushes``, else the platform's user cache folder."""
    if os.environ.get("RUSHES_CACHE"):
        return Path(os.environ["RUSHES_CACHE"])
    if os.environ.get("XDG_CACHE_HOME"):
        return Path(os.environ["XDG_CACHE_HOME"]) / "rushes"
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "rushes" / "cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "rushes"
    return Path.home() / ".cache" / "rushes"


def user_data_dir() -> Path:
    """Rushes' user data folder (a private Node runtime): ``RUSHES_DATA``, else ``$XDG_DATA_HOME/rushes``, else the
    platform's user data folder (``~/.local/share/rushes`` on Linux)."""
    if os.environ.get("RUSHES_DATA"):
        return Path(os.environ["RUSHES_DATA"])
    if os.environ.get("XDG_DATA_HOME"):
        return Path(os.environ["XDG_DATA_HOME"]) / "rushes"
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "rushes" / "data"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "rushes"
    return Path.home() / ".local" / "share" / "rushes"


def deep_filter_path() -> Path:
    return user_data_dir() / "deepfilternet" / ("deep-filter.exe" if os.name == "nt" else "deep-filter")


def find_deep_filter() -> str | None:
    """Resolve the executable offline, including in a process started before installation."""
    # pipeline.cache_key records the selected version. Installer discovery is not a dependency
    # of every stage that uses a JSON or subprocess helper from this module.
    versions = importlib.import_module(".versions", __package__)
    if installed := versions.selected("tool/deepfilternet3"):
        return str(installed[0] / deep_filter_path().name)
    exe = deep_filter_path()
    if exe.is_file():
        tools = importlib.import_module(".tools", __package__)
        update_catalogue = importlib.import_module(".update_catalogue", __package__)
        if update_catalogue.withdrawal("tool/deepfilternet3", tools.deepfilternet_pin()["version"]):
            return None
    return str(exe) if exe.is_file() and os.access(exe, os.X_OK) else shutil.which("deep-filter")


def log(*a: Any) -> None:
    if not QUIET:
        print(f"[{time.strftime('%H:%M:%S')}]", *a, file=sys.stderr, flush=True)


def utf8_output() -> None:
    """Windows gives a program whose output goes to a file or another program the computer's old code page: a name or a
    caption outside it would end the command with an error. Write UTF-8 there, as everywhere else."""
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        if (getattr(stream, "encoding", None) or "utf-8").lower().replace("-", "") != "utf8" and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


COMMAND_LIMIT = 30_000  # characters; Windows refuses a command line of 32,768, Linux one argument of 128 KiB
_FILTER_FILES = {  # option: how FFmpeg 6 reads it from a file (FFmpeg 7 and later: "-/<option> <file>")
    "-filter_complex": "-filter_complex_script",
    "-vf": "-filter_script:v",
    "-af": "-filter_script:a",
}


@contextmanager
def fitting_command(cmd: Iterable[Any]) -> Iterator[list[str]]:
    """``cmd`` as strings, short enough to start: when the whole line is over ``COMMAND_LIMIT``, ffmpeg's filter
    arguments (which grow with the number of cuts) go through files, removed when the block ends. ffmpeg reads the same
    text either way. Every helper that starts ffmpeg uses this; so must a new one."""
    args = [str(c) for c in cmd]
    if not args or Path(args[0]).stem.lower() != "ffmpeg" or len(subprocess.list2cmdline(args)) <= COMMAND_LIMIT:
        yield args
        return
    by_script = filter_script_flag() == "-filter_complex_script"
    with tempfile.TemporaryDirectory(prefix="rushes-filters-", ignore_cleanup_errors=True) as d:
        for i in range(1, len(args) - 1):
            option = args[i]
            if option in _FILTER_FILES and len(args[i + 1]) > 500:
                file = Path(d) / f"{i}.filter"
                file.write_text(args[i + 1], encoding="utf-8", newline="\n")
                args[i : i + 2] = [_FILTER_FILES[option] if by_script else f"-/{option[1:]}", str(file)]
        yield args


def any_of(conditions: list[str]) -> str:
    """An ffmpeg expression that is true where one of ``conditions`` is: their sum, in halves once it is long, because
    ffmpeg refuses a sum of more than 100 terms (a long video has more camera moves than that)."""
    if len(conditions) <= 64:
        return "+".join(conditions)
    mid = len(conditions) // 2
    return f"({any_of(conditions[:mid])})+({any_of(conditions[mid:])})"


def run(cmd: Iterable[Any], **k: Any) -> subprocess.CompletedProcess:
    k.setdefault("check", True)
    with fitting_command(cmd) as args:
        if args and args[0] == "ffprobe" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            k.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
        return subprocess.run(args, **k)


def out(cmd: Iterable[Any], **k: Any) -> str:
    return run(cmd, capture_output=True, encoding="utf-8", errors="replace", **k).stdout


def stderr_of(cmd: Iterable[Any]) -> str:
    return run(cmd, capture_output=True, encoding="utf-8", errors="replace", check=False).stderr


def ffmpeg_major(version_line: str) -> int | None:
    """Major version from the first line of ``ffmpeg -version``; None for git snapshots and unknown builds."""
    m = re.match(r"\s*ffmpeg version n?(\d{1,4})\.", version_line)
    return int(m.group(1)) if m else None


def ffmpeg_version() -> str:
    """The first line of ``ffmpeg -version``; empty when it does not run."""
    try:
        said = subprocess.run(
            ["ffmpeg", "-version"], capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace"
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return said.splitlines()[0] if said else ""


@lru_cache(maxsize=1)
def _before_ffmpeg_7() -> bool:
    """Whether the installed ffmpeg is 6.x (Ubuntu 24.04). Git snapshots and unparsable versions are new builds."""
    major = ffmpeg_major(ffmpeg_version())
    return major is not None and major < 7


def filter_script_flag() -> str:
    """The ffmpeg option that reads a ``-filter_complex`` graph from a file.

    FFmpeg 7 added ``-/filter_complex <file>`` and FFmpeg 8 removed ``-filter_complex_script``; 6.x only has the old one.
    """
    return "-filter_complex_script" if _before_ffmpeg_7() else "-/filter_complex"


def input_time_base() -> list[str]:
    """Keep the times of the recording as they are. FFmpeg 9.1 takes the word only, 6.0 the number only."""
    return ["-enc_time_base", "-1" if _before_ffmpeg_7() else "demux"]


def which(name: str) -> str | None:
    return shutil.which(name)


def jload(p: str | Path) -> Any:
    """Parse the JSON file ``p``; safe against a concurrent atomic replace (``cache.read_text_shared``)."""
    from .cache import read_text_shared  # noqa: PLC0415

    return json.loads(read_text_shared(p))


def jsonable(v: Any) -> Any:
    """``v`` with numpy scalars and arrays (and tuples) as plain Python bool/int/float/list, recursively: what a JSON
    file and a JSON Schema check expect. numpy is never imported here; its values are known by their methods."""
    if isinstance(v, dict):
        return {k if isinstance(k, str) else str(jsonable(k)): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if type(v).__module__ == "numpy":
        if hasattr(v, "tolist"):  # ndarray and numpy scalars (np.int64, np.float32, np.bool_ ...)
            return jsonable(v.tolist())
    return v


def _json_default(o: Any) -> Any:
    """``json.dumps`` default: a numpy value written as its Python value; anything else is still an error."""
    if type(o).__module__ == "numpy" and hasattr(o, "tolist"):
        return o.tolist()
    raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")


def jsave(p: str | Path, d: Any) -> None:
    p = Path(p)
    from .cache import atomic_write  # noqa: PLC0415

    with atomic_write(p) as tmp:
        tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False, default=_json_default), encoding="utf-8")


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def norm_words(t: str) -> list[str]:
    return re.findall(r"(?:[^\W_]|')+", t.lower())  # Unicode letters/digits, so accented words stay whole


def restarts(w: list[str], b: list[str], min_shared: int = 3) -> bool:
    """Does sentence ``b`` restart sentence ``w`` (normalised words): >= min_shared identical opening words, covering
    half of ``w`` or with ``b`` at least as long. ``w`` is then the dropped take of the same line."""
    k = 0
    while k < min(len(w), len(b)) and w[k] == b[k]:
        k += 1
    return k >= min_shared and (k >= 0.5 * len(w) or len(w) <= len(b))


def fhash(paths: Iterable[str | Path]) -> str:
    """Cheap content key: path + size + first/last 1 MB of each file (takes can be many GB)."""
    h = hashlib.sha256()
    for p in paths:
        p = Path(p)
        h.update(p.name.encode())
        if not p.exists():
            h.update(b"missing")
            continue
        if p.is_dir():
            for c in sorted(p.rglob("*")):
                if c.is_file():
                    h.update(c.name.encode() + str(c.stat().st_size).encode())
            continue
        st = p.stat()
        h.update(str(st.st_size).encode())
        with open(p, "rb") as f:
            h.update(f.read(1 << 20))
            if st.st_size > 2 << 20:
                f.seek(-(1 << 20), 2)
                h.update(f.read())
    return short_hash(h.hexdigest())


def vhash(obj: Any) -> str:
    return short_hash(hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest())


def short_hash(digest: str) -> str:
    """The first 16 characters in a row of a hex digest that hold a letter: nearly always simply the first 16. One in two
    thousand has only digits there, and one in ten of those passes the check of a card number: an answer that names such
    a key was withheld from an agent (rushes.agent.gate), rightly, because nothing tells it from a real card number."""
    return next((s for i in range(len(digest) - 15) if not (s := digest[i : i + 16]).isdigit()), digest[:16])


def cut_mark(edl: Any) -> str:
    """Which cut this is (``edl.json``): the same one wherever the project lies, so the folder of the recording is no part."""
    if isinstance(edl, dict) and isinstance(edl.get("source"), str):
        edl = {**edl, "source": re.split(r"[\\/]", edl["source"])[-1]}
    return vhash(edl)


def extract_json(txt: str) -> Any:
    """First JSON object/array in a model reply (tolerates ```json fences and prose)."""
    m = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", txt, re.S)
    if m:
        s = m.group(1)
    else:
        starts = [i for i in (txt.find("{"), txt.find("[")) if i >= 0]
        s = txt[min(starts) :] if starts else txt
    return json.JSONDecoder().raw_decode(s.strip())[0]


def srt_time(x: float) -> str:
    ms = int(round(max(0.0, x) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def mmss(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def open_shared(path: Path) -> int:
    """A descriptor for reading ``path`` that does not stop anyone from replacing or removing the file meanwhile.

    That is how every open file works outside Windows. There, Python opens a file so that it cannot be removed while
    it is read: a video standing still in a browser tab then made the next render of that video fail."""
    if sys.platform != "win32":
        return os.open(path, os.O_RDONLY)
    import ctypes  # noqa: PLC0415
    import msvcrt  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.restype = wintypes.HANDLE
    create.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE
    ]  # fmt: skip
    generic_read, share_all, open_existing, normal = 0x80000000, 0x7, 3, 0x80
    handle = create(str(path), generic_read, share_all, None, open_existing, normal, None)
    if handle == wintypes.HANDLE(-1).value:
        code = ctypes.get_last_error()
        raise OSError(None, ctypes.FormatError(code).strip(), str(path), code)
    return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)


_OLD_FILE = re.compile(r"^\.(.+)\.(\d+)-\d+\.old$")  # the file a new one is taking the place of, while that happens
_SWAPS = itertools.count(1)
_swapping = threading.Lock()  # one swap at a time in this program: `restore_replaced` never meets one half done
SWAP_S = 5.0  # longer than any swap takes, with all its waiting


def _swap_held(tmp: Path, dst: Path) -> None:
    """``dst`` moves to a second name beside it, ``tmp`` takes its place, and only then the old file is removed. If the
    second step fails, the old file goes back; if the program dies in between, `restore_replaced` puts it back."""
    old = dst.with_name(f".{dst.name}.{os.getpid()}-{next(_SWAPS)}.old")
    with _swapping:
        os.rename(dst, old)
        try:
            os.rename(tmp, dst)
        except BaseException:
            _put_back(old, dst)
            raise
        _remove(old)


def _put_back(old: Path, dst: Path, tries: int = 12) -> bool:
    """The old file under its own name again; a virus scanner that just opened it is waited for."""
    for i in range(tries):
        if os.path.lexists(dst):  # a newer file stands there
            return _remove(old)
        try:
            os.rename(old, dst)
            return True
        except OSError:
            if i < tries - 1:
                time.sleep(min(0.005 * 2**i, 0.4))
    log(f"WARNING: {dst.name} could not get its name back; it is kept as {old} and put back when the next run starts")
    return False


def _remove(p: Path) -> bool:
    """Whether ``p`` is gone. A program that still has it open can refuse that: the next run removes it."""
    try:
        os.chmod(p, 0o600)  # Windows does not remove a read-only file
        os.unlink(p)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def restore_replaced(folder: Path, *, below: bool = True) -> int:
    """What a program that ended in the middle of `put_in_place` left in ``folder`` (and ``below`` it): a file whose
    place is empty goes back there, one whose successor stands is removed. How many. Only Windows leaves any."""
    if sys.platform != "win32":
        return 0
    found = []
    for at, inside, names in os.walk(folder):
        found += [(Path(at) / n, Path(at) / m[1], int(m[2])) for n in names if (m := _OLD_FILE.match(n))]
        if not below:
            inside.clear()
    if any(pid != os.getpid() and _pid_alive(pid) for _, _, pid in found):
        time.sleep(SWAP_S)  # that program is in the middle of it, or only has the number of one that is gone
    settled = 0
    for old, dst, _ in sorted((f for f in found if f[0].exists()), key=lambda f: -f[0].stat().st_mtime_ns):
        with _swapping:
            empty = not os.path.lexists(dst)
            if _put_back(old, dst):
                settled += 1
                if empty:
                    log(f"{dst.name}: a run ended while it was being replaced; the earlier file is back")
    return settled


def put_in_place(tmp: Path, dst: Path, *, attempts: int = 12) -> None:
    """``os.replace`` for a finished file somebody may be watching: ``dst`` is ``tmp`` afterwards, or what it was.

    Windows refuses to replace a file that any program has open, but lets it be renamed when that program shares it
    (``open_shared``, the studio): see `_swap_held`. A reader that does not share it is waited for, about 2 seconds in
    all; then the error names the file. The old file is never removed before the new one stands."""
    delay = 0.005
    for i in range(attempts):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError as e:
            if sys.platform != "win32" or not os.path.isfile(tmp):
                raise
            refused = e
        if os.path.isfile(dst):
            try:
                _swap_held(tmp, dst)
                return
            except OSError:  # held by a reader that does not share it, or something still looks at the new file
                pass
        if i < attempts - 1:
            time.sleep(delay)
            delay = min(delay * 2, 0.4)
    said = "this file or its new version is open in another program; close it and try again (the file stays as it was)"
    raise PermissionError(errno.EACCES, said, str(dst)) from refused


def link_into_place(src: Path, dst: Path) -> None:
    """Hard-link (or copy) ``src`` to ``dst`` through a temporary name, leaving no temporary file on any path.

    ``rename(2)`` does nothing when both names are hard links to the same file, so a cache hit that links the entry
    ``dst`` already points at used to leave the temporary link behind on every run (issue 205)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        if os.path.samefile(src, dst):
            return
    except OSError:
        pass  # dst missing (or src unreadable: the link below raises the real error)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    try:
        try:
            os.link(src, tmp)
        except OSError:
            shutil.copy2(src, tmp)
        put_in_place(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _windows_pid_alive(pid: int) -> bool:
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    k = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    synchronize, access_denied, still_running = 0x00100000, 5, 0x102
    handle = k.OpenProcess(synchronize, False, pid)
    if not handle:
        return ctypes.get_last_error() == access_denied  # type: ignore[attr-defined] # exists, owned by someone else
    try:
        return k.WaitForSingleObject(handle, 0) == still_running
    finally:
        k.CloseHandle(handle)


_TEMP_PID = re.compile(r"^\..+\.(\d+)(?:\.tmp|\.repair\.mkv)$")


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":  # os.kill(pid, 0) is no question there: signal 0 is Ctrl-C, and it ends the process
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else
    return True


def remove_stale_temps(folder: Path) -> int:
    """Remove temporary files (``.<name>.<pid>.tmp``, ``.<stem>.<pid>.repair.mkv``) a crashed or killed earlier run
    left in ``folder``: those whose writer process is gone. A live writer's files are kept. Returns how many went."""
    removed = 0
    for p in folder.glob(".*"):
        m = _TEMP_PID.match(p.name)
        if not m or not p.is_file():
            continue
        pid = int(m.group(1))
        if pid == os.getpid() or not _pid_alive(pid):
            p.unlink(missing_ok=True)
            removed += 1
    return removed


def is_loopback(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
