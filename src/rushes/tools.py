"""Offline tool discovery and explicit installation through ``rushes tools install``.

DeepFilterNet comes from the pinned release in the component registry. ``install best`` offers a hardware-specific
plan before running the individual installers. Status checks and edits never install these programs.

HyperFrames is installed **pinned** from the committed lockfile (``rushes/data/node/hyperframes/package-lock.json``)
into ``<user cache>/node/hyperframes@<pin>`` (``RUSHES_HYPERFRAMES_DIR`` moves it) with ``npm ci --ignore-scripts``,
together with the headless browser it renders in (``chrome-headless-shell`` at the version HyperFrames 0.10.63
manages). The studio downloads the pinned ZIP on Windows x64 and Apple silicon and uses the locked
``@puppeteer/browsers`` installer on Linux. Installation is the only network use;
``rushes run`` never downloads: the browser path is fixed by ``HYPERFRAMES_BROWSER_PATH`` and every invocation runs
with telemetry, update checks and automatic installs turned off (`hyperframes_env`). Never ``npx <pkg>@latest``. A
render gets only the variables a renderer needs and no way to a network (`rushes.closed`); an installer gets those, the
proxy and certificate settings and what it reads itself (`rushes.closed.install_env`).

Node comes from ``RUSHES_NODE`` (a path to the ``node`` binary), else the node recorded at install time, else Rushes'
private Node, else ``node`` on ``PATH``; it must be at least 22.19. When none is (Debian 13 ships Node 20), ``rushes
tools install hyperframes`` offers to fetch the private Node: the build pinned in the component registry (``node``:
version, and a url and sha256 per platform from nodejs.org, ADR 0015), verified and unpacked atomically into
``<user data>/node/<version>`` (`fetch_node`). ``--yes`` fetches without asking. Managed Windows and Mac
installs always use this private Node and its npm.

Invariants:
- Each managed browser matches its system, ZIP and extracted files. Test: tests/test_node_fetch.py::test_managed_browser
- Only the verified private Node and its npm install the Windows and Mac plugins. Test: tests/test_node_fetch.py::test_private_npm
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from . import closed, procs
from .contract import RushesError
from .folders import move_folder
from .util import deep_filter_path, log, user_cache_dir, user_data_dir

HYPERFRAMES_PIN = "0.10.63"
CHROME_PIN = "158.0.8127.107"  # chrome-headless-shell HyperFrames 0.10.63 manages (its CHROME_VERSION)
# Clean installs, in bytes. Each total is Chrome for Testing + the private Node archive + npm ci.
# npm 10.9.9 fetched 80 and 81 locked tarballs respectively, including two copies of string-width 7.2.0.
_PRIVATE_NODE = "v22.23.5"
NODE_REPAIR = f"You can move node/{_PRIVATE_NODE} out of the Rushes data folder and try the installation again."
HYPERFRAMES_BUILDS: dict[str, dict[str, Any]] = {
    "win-x64": {
        "platform": "win64",
        "archive_sha256": "8d16d67cab7cd6a45a90af8cb56446c02afad7e5d6f2e3741f026054607b7de8",
        "browser_sha256": "35dc67c347e189859659dee776c0fe1850c1900b686d916b5809ce4b82bc6a57",
        "node_sha256": "247e9693d316da9857e44990e5e11709f596f18112251b8026ec6eed80bdf38a",
        "node_licence_sha256": "8cc9bb466b19fc7e7cc99d03e9df1132021fda8b01eea2624c58bb372dbef576",
        "npm_sha256": "348406e4aa29d1c5958631171d05b8b5aa02dc505f42816817c76f776c3fd2fb",
        "archive_bytes": 129_064_493,
        "node_download_bytes": 35_630_346,
        "node_installed_bytes": 99_162_991,
        "download_bytes": 129_064_493 + 35_630_346 + 34_870_517,
        "installed_estimate_bytes": 299_925_997 + 99_162_991 + 115_165_301,
    },
    "darwin-arm64": {
        "platform": "mac-arm64",
        "archive_sha256": "9ab7c86e4bee7ad5d0d6ae4eb7f23ebf82392cb404ed1e92664095bd152265e7",
        "browser_sha256": "e145db2eb7e5c8d7fb85b2dcc403fc3e297c637f04a8e5f19ce830a62702cd3a",
        "node_sha256": "ff9365ccf73e95b7ac69867418124973addde63043650c0db96bd6a722c53cd8",
        "node_licence_sha256": "c738ae413cf561f174e34f6961f8ca458aae2369a73640dda6234c629b98bcc4",
        "npm_sha256": "9edb3574a8e51413d33a30a69dcbe308a3c501882eb3796b96dc282f5d67cb0f",
        "archive_bytes": 105_065_585,
        "node_download_bytes": 25_919_840,
        "node_installed_bytes": 184_580_662,
        "download_bytes": 105_065_585 + 25_919_840 + 34_324_328,
        "installed_estimate_bytes": 215_264_180 + 184_580_662 + 112_710_378,
    },
}
# Folder digests of that build per platform, as HyperFrames 0.10.63 pins them (PINNED_SHELL_DIGESTS): sha256 over the
# sorted lines "<relative path>\0<sha256 of the file>\n" of the folder holding the executable.
CHROME_DIGESTS = frozenset(
    {
        "e145db2eb7e5c8d7fb85b2dcc403fc3e297c637f04a8e5f19ce830a62702cd3a",
        "457e8ac7106add4ecff4d4306c3348ce59663f1a8a57a84c30870849eb1e6ca5",
        "4eff4a51547d2fc519131b43c8d6b03f91ff3eef5ef98c843385feb6b07b6e42",
        "e106cb9bac55fec6b27917fc5841d59fcfdb9ee655e0e5006f0e0f23a4dbbdd2",
        "35dc67c347e189859659dee776c0fe1850c1900b686d916b5809ce4b82bc6a57",
    }
)
NODE_MIN = (22, 19, 0)
NODE_NEED = "22.19+"
INSTALL_CMD = "rushes tools install hyperframes"
INSTALL_YES_CMD = "rushes tools install hyperframes --yes"
LOCK_DIR = Path(__file__).resolve().parent / "data" / "node" / "hyperframes"
MANIFEST = "rushes-install.json"

# Every HyperFrames call: no telemetry, no update check or self-install, no optional downloads, no skills sync, and the
# page may not reach private addresses. `rushes.closed` closes the network as a whole.
QUIET_ENV = {
    "HYPERFRAMES_NO_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
    "HYPERFRAMES_NO_UPDATE_CHECK": "1",
    "HYPERFRAMES_NO_AUTO_INSTALL": "1",
    "HYPERFRAMES_NO_OPTIONAL_INSTALL": "1",
    "HYPERFRAMES_SKIP_SKILLS": "1",
    "HYPERFRAMES_NO_PREVIEW_DISCOVERY": "1",
    "PRODUCER_RESTRICT_PAGE_NETWORK": "true",
    "NPM_CONFIG_UPDATE_NOTIFIER": "false",
    "NPM_CONFIG_FUND": "false",
    "NPM_CONFIG_AUDIT": "false",
}
# Subcommands Rushes never runs (they upload, sign in or reach the vendor); the engine checks its own command line.
FORBIDDEN = frozenset(
    {"cloud", "auto", "share", "publish", "upload", "login", "auth", "feedback", "transcribe", "update", "upgrade"}
)


def install_dir() -> Path:
    """``RUSHES_HYPERFRAMES_DIR``, else ``<user cache>/node/hyperframes@<pin>``."""
    env = os.environ.get("RUSHES_HYPERFRAMES_DIR")
    return Path(env) if env else user_cache_dir() / "node" / f"hyperframes@{HYPERFRAMES_PIN}"


def _capture(cmd: list[str], **options: Any) -> subprocess.CompletedProcess:
    options.update(capture_output=True, encoding="utf-8", errors="replace")
    if sys.platform in ("win32", "darwin"):
        options.setdefault("timeout", 1200)
        return procs.run_group(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options)
    return subprocess.run(cmd, **options)


def _version(node: str) -> tuple[int, int, int] | None:
    try:
        probe = _capture([node, "--version"], env=closed.page_env(), timeout=20)
        out = probe.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)", out)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _manifest(d: Path) -> dict[str, Any]:
    try:
        return json.loads((d / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _private_candidate() -> str | None:
    try:
        exe = private_node_bin(node_pin()["version"], node_platform())
    except (RushesError, OSError, KeyError, ValueError):
        return None
    return str(exe) if exe.is_file() else None


def node_candidates(d: Path | None = None) -> list[tuple[str, tuple[int, int, int] | None]]:
    """Every node Rushes would consider, in order, with its version (None: not runnable): ``RUSHES_NODE``, the node
    recorded at install time, the private Node (`fetch_node`), ``node`` on ``PATH``."""
    cands = [os.environ.get("RUSHES_NODE"), _manifest(d or install_dir()).get("node"), _private_candidate(), shutil.which("node")]
    out: list[tuple[str, tuple[int, int, int] | None]] = []
    for c in dict.fromkeys(c for c in cands if c):
        out.append((c, _version(c)))
    return out


def find_node(d: Path | None = None) -> tuple[str | None, str]:
    """``(path to a node >= 22.19, "")`` or ``(None, why not)``."""
    seen = []
    for c, v in node_candidates(d):
        if v and v >= NODE_MIN:
            return c, ""
        seen.append(f"{c} ({'.'.join(map(str, v)) if v else 'not runnable'})")
    need = ".".join(map(str, NODE_MIN))
    return None, (f"Node >= {need} needed; found {', '.join(seen)}" if seen else f"Node >= {need} not found") + (
        f" (run: {INSTALL_CMD}, which can fetch a private Node; or set RUSHES_NODE to its path)"
    )


def node_problem(d: Path | None = None) -> str:
    """What is wrong with Node, in a few words ("Node 20 is too old (need 22.19+)"); "" when a good one is found."""
    cands = node_candidates(d)
    if any(v and v >= NODE_MIN for _, v in cands):
        return ""
    vs = [v for _, v in cands if v]
    if vs:
        return f"Node {max(vs)[0]} is too old (need {NODE_NEED})"
    return f"Node not found (need {NODE_NEED})" if not cands else f"Node is not runnable (need {NODE_NEED})"


def graphics_status(st: dict[str, Any] | None = None) -> dict[str, Any]:
    """``{on, reason, fix}``: whether motion graphics can render here (HyperFrames ready), and if not why, in the
    words doctor and the graphics stage use."""
    st = st if st is not None else hyperframes_status()
    if st["ok"]:
        return {"on": True, "reason": "", "fix": ""}
    reason = (node_problem() if st.get("node") is None else "") or st["reason"]
    return {"on": False, "reason": reason, "fix": INSTALL_CMD}


# ------------------------------------------------------------------------------------------------- private Node
_ARCH = {"x86_64": "x64", "amd64": "x64", "x64": "x64", "aarch64": "arm64", "arm64": "arm64"}
_OS = {"linux": "linux", "darwin": "darwin", "windows": "win"}


def node_pin(registry: list[dict] | None = None) -> dict[str, Any]:
    """The pinned Node from the component registry: ``{version, files: {platform: {url, sha256}}}``."""
    from . import deps  # noqa: PLC0415

    comps = deps.load() if registry is None else registry
    c = next((c for c in comps if c.get("id") == "node"), None)
    if c is None or not c.get("files"):
        raise RushesError("internal", "the component registry has no pinned Node (id: node)", fix="reinstall rushes")
    return {"version": str(c["pinned_version"]), "files": dict(c["files"])}


def deepfilternet_pin() -> dict[str, Any]:
    from . import deps  # noqa: PLC0415

    entry = next(c for c in deps.load() if c["id"] == "deepfilternet3")
    return {"version": entry["pinned_version"], "files": entry["files"]}


def deep_filter_build() -> dict:
    plat = _platform()
    build = deepfilternet_pin()["files"].get(plat)
    if not build:
        raise RushesError("missing_tool", f"no DeepFilterNet build for {plat}", fix="build deep-filter and put it on PATH")
    return build


def install_deepfilternet() -> Path:
    """Publish only a complete, verified executable. Leave any previous install intact on failure."""
    from .models import _check_url  # noqa: PLC0415

    f = deep_filter_build()
    exe = deep_filter_path()
    if exe.is_file() and _sha256(exe) == f["sha256"]:
        exe.chmod(0o700)
        return exe
    _check_url(f["url"])
    try:
        exe.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=exe.parent) as folder:
            part = Path(folder) / "download"
            req = urllib.request.Request(f["url"], headers={"User-Agent": "rushes-tools"})
            with urllib.request.urlopen(req, timeout=60) as response, part.open("wb") as out:  # noqa: S310
                while chunk := response.read(1 << 20):
                    out.write(chunk)
                    if out.tell() > f["size"]:
                        break
            if part.stat().st_size != f["size"] or _sha256(part) != f["sha256"]:
                raise RushesError("stage_failed", "DeepFilterNet size or sha256 mismatch", fix="check the release pin and retry")
            part.chmod(0o700)
            part.replace(exe)
    except OSError as e:
        raise RushesError("stage_failed", f"DeepFilterNet installation failed: {e}", fix="check network and disk space") from e
    return exe


def _platform(system: str | None = None, machine: str | None = None) -> str:
    sysname = (system or platform.system()).lower()
    mach = (machine or platform.machine()).lower()
    return f"{_OS.get(sysname, sysname)}-{_ARCH.get(mach, mach)}"


def node_platform(system: str | None = None, machine: str | None = None) -> str:
    """This machine as nodejs.org names its builds (``linux-x64``, ``darwin-arm64``, ``win-x64`` ...); a platform
    without a pinned build is ``missing_tool`` naming the way out."""
    plat = _platform(system, machine)
    if plat not in ("linux-x64", "linux-arm64", "darwin-x64", "darwin-arm64", "win-x64"):
        raise RushesError(
            "missing_tool",
            f"no pinned Node build for {system or platform.system()} {machine or platform.machine()}",
            fix=f"install Node {NODE_NEED} yourself (nodejs.org) and set RUSHES_NODE to its node binary",
        )
    return plat


def private_node_dir(version: str) -> Path:
    """Where the private Node of ``version`` lives: ``<user data>/node/<version>`` (`rushes.util.user_data_dir`)."""
    return user_data_dir() / "node" / version


def private_node_bin(version: str, plat: str) -> Path:
    d = private_node_dir(version)
    return d / "node.exe" if plat.startswith("win") else d / "bin" / "node"


def hyperframes_build(system: str) -> dict | None:
    """A version bump needs new download sizes and digests for each managed build."""
    build = HYPERFRAMES_BUILDS.get(system)
    if not build or CHROME_PIN != "158.0.8127.107" or HYPERFRAMES_PIN != "0.10.63":
        return None
    if build.get("platform") != {"win-x64": "win64", "darwin-arm64": "mac-arm64"}.get(system):
        return None
    sizes = ("archive_bytes", "node_download_bytes", "node_installed_bytes", "download_bytes", "installed_estimate_bytes")
    if not all(isinstance(build.get(key), int) and build[key] > 0 for key in sizes):
        return None
    pin = node_pin()
    node = pin["files"].get(system, {})
    ext = "zip" if system == "win-x64" else "tar.xz"
    if (
        pin["version"] != _PRIVATE_NODE
        or node.get("url") != f"https://nodejs.org/dist/{_PRIVATE_NODE}/node-{_PRIVATE_NODE}-{system}.{ext}"
    ):
        return None
    fields = ("archive_sha256", "browser_sha256", "node_sha256", "node_licence_sha256", "npm_sha256")
    hashes = [node.get("sha256"), *(build.get(key) for key in fields)]
    if not all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in hashes):
        return None
    if build["browser_sha256"] not in CHROME_DIGESTS:
        return None
    if _sha256(LOCK_DIR / "package-lock.json") != "b05d2ebbd8967bba2fb743bc6993e95e2ececa1ef068538888fd7550d771d2b3":
        return None
    return build


def _private_npm(system: str) -> Path:
    root = private_node_dir(_PRIVATE_NODE)
    return (root if system == "win-x64" else root / "lib") / "node_modules" / "npm"


def private_node_ready(system: str, *, installing: bool = False) -> bool:
    """Check the shared Node and its licence. Only installation needs the bundled npm files."""
    from .models import digest

    if not (build := hyperframes_build(system)):
        return False
    try:
        return (
            digest(private_node_bin(_PRIVATE_NODE, system)) == build["node_sha256"]
            and digest(private_node_dir(_PRIVATE_NODE) / "LICENSE") == build["node_licence_sha256"]
            and (not installing or shell_digest(_private_npm(system)) == build["npm_sha256"])
        )
    except OSError:
        return False


def _extract(archive: Path, dest: Path, zip_: bool) -> None:
    """Unpack ``archive`` into ``dest``; a member that would land outside it (or a link that points outside) fails."""
    if zip_:
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                pp = PurePosixPath(n.replace("\\", "/"))
                if pp.is_absolute() or ".." in pp.parts or re.match(r"^[A-Za-z]:", n):
                    raise RushesError("stage_failed", f"the Node archive has an unsafe member {n!r}; nothing stored")
            z.extractall(dest)
        return
    with tarfile.open(archive) as tf:
        if hasattr(tarfile, "data_filter"):
            try:
                tf.extractall(dest, filter="data")
            except tarfile.FilterError as e:
                raise RushesError("stage_failed", f"the Node archive has an unsafe member ({e}); nothing stored") from e
            return
        root = dest.resolve()
        for m in tf.getmembers():  # Python without extraction filters (3.11 before 3.11.4)
            target = (dest / m.name).resolve()
            # a symlink's target is relative to its folder; a hard link's names another member, from the archive root
            link = (target.parent / m.linkname).resolve() if m.issym() else (dest / m.linkname).resolve() if m.islnk() else root
            if not target.is_relative_to(root) or not link.is_relative_to(root) or m.isdev():
                raise RushesError("stage_failed", f"the Node archive has an unsafe member {m.name!r}; nothing stored")
        tf.extractall(dest)  # noqa: S202 - every member checked above


def _remove(p: Path) -> None:
    """Remove ``p`` whatever it is: a link or a file is unlinked (a link's target is never touched), a folder removed."""
    try:
        if p.is_symlink() or p.is_file():
            p.unlink()
        elif p.is_dir():
            shutil.rmtree(p)
    except OSError as e:
        log(f"node: could not remove {p} ({e}); remove it by hand")


def fetch_node(*, pin: dict[str, Any] | None = None, plat: str | None = None) -> Path:
    """Download the pinned Node for ``plat`` (default this machine), check its sha256, unpack it into a temp folder
    beside `private_node_dir` and rename it into place: a failure at any step stores nothing. A complete private Node
    is kept (no download). Returns the node binary. The only network use besides ``models fetch`` and the HyperFrames
    install itself."""
    from .models import _check_url  # noqa: PLC0415 - the same https rule as model downloads

    pin = pin or node_pin()
    plat = plat or node_platform()
    ver = pin["version"]
    exe = private_node_bin(ver, plat)
    if exe.is_file():
        return exe
    f = (pin.get("files") or {}).get(plat)
    if not f:
        raise RushesError("missing_tool", f"no pinned Node build for {plat}", fix=f"install Node {NODE_NEED}; set RUSHES_NODE")
    try:
        _check_url(f["url"])
    except RushesError as e:
        raise RushesError("usage", f"refusing to fetch Node over {f['url']}: https only", fix=e.fix) from e
    dest = private_node_dir(ver)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tag = uuid.uuid4().hex
    part = dest.parent / f".{ver}-{tag}.part"
    tmp = dest.parent / f".{ver}-{tag}.tmp"
    old = dest.parent / f".{ver}-{tag}.old"
    try:
        log(f"node {ver}: downloading {f['url']}")
        h = hashlib.sha256()
        req = urllib.request.Request(f["url"], headers={"User-Agent": "rushes-tools"})
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as out:  # noqa: S310 - checked above
            for chunk in iter(lambda: r.read(1 << 20), b""):
                h.update(chunk)
                out.write(chunk)
        if h.hexdigest() != f["sha256"]:
            raise RushesError(
                "stage_failed",
                f"node {ver} ({plat}): sha256 {h.hexdigest()[:16]}... is not the pinned {f['sha256'][:16]}...; nothing stored",
                fix="retry; if it persists, the download is not the pinned build (a proxy or a changed file)",
            )
        tmp.mkdir()
        try:
            _extract(part, tmp, zip_=f["url"].endswith(".zip"))
        except (tarfile.TarError, zipfile.BadZipFile, EOFError) as e:
            raise RushesError(
                "stage_failed",
                f"node {ver} ({plat}): the archive cannot be unpacked ({type(e).__name__}: {e}); nothing stored",
                fix="retry; if it persists, the download is not the pinned build",
            ) from e
        tops = [p for p in tmp.iterdir()]
        top = tops[0] if len(tops) == 1 and tops[0].is_dir() else tmp
        got = top / exe.relative_to(dest)
        if not got.is_file():
            raise RushesError("stage_failed", f"node {ver} ({plat}): the archive has no {exe.relative_to(dest)}; nothing stored")
        if (dest.exists() or dest.is_symlink()) and not exe.is_file():  # a leftover without the binary
            move_folder(dest, old)
        try:
            move_folder(top, dest)
        except OSError:
            if not exe.is_file():  # another process put it there first: keep theirs
                raise
    except OSError as e:
        raise RushesError(
            "stage_failed",
            f"node {ver}: download or unpack failed: {e}",
            fix=f"retry; if it keeps failing, remove {dest} and retry",
        ) from e
    finally:
        part.unlink(missing_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)
        _remove(old)
    log(f"node {ver}: ready in {dest}")
    return exe


def chrome_path(d: Path) -> Path | None:
    p = _manifest(d).get("chrome")
    return Path(p) if p and Path(p).is_file() else None


def hyperframes_bin(d: Path) -> Path:
    return d / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"


def bundled_runtime(root: Path) -> dict:
    """Self-contained signed releases carry their own copy of Node and Chrome."""
    suffix = ".exe" if os.name == "nt" else ""
    return {
        "node": str(root / "runtime" / ("node" + suffix)),
        "chrome": str(root / "runtime" / "browser" / ("chrome-headless-shell" + suffix)),
        "lock_sha256": _sha256(root / "package-lock.json"),
    }


def hyperframes_status(directory: Path | None = None, *, recorded_node: bool = False) -> dict[str, Any]:
    """``{ok, reason, dir, node, version, chrome}``: whether the pinned HyperFrames can render on this machine."""
    d = directory or install_dir()
    st: dict[str, Any] = {
        "ok": False,
        "reason": "",
        "dir": str(d),
        "node": None,
        "version": None,
        "chrome": None,
        "pin": HYPERFRAMES_PIN,
    }
    release = {}
    if recorded_node:
        from .versions import release_at

        release = release_at(d, "graphics/hyperframes")
        # A managed plugin can only use the Node tested at installation. No probe of PATH or personal installs.
        candidate = _manifest(d).get("node")
        node = candidate if candidate and Path(candidate).is_absolute() and Path(candidate).is_file() else None
        why = "The tested Node is missing. Install a verified copy of HyperFrames."
    else:
        if directory is None and hyperframes_bin(d).is_file():
            from .plugin_preferences import preference

            if preference("graphics/hyperframes")["disconnected"]:
                st["reason"] = "Your personal copy is disconnected. Reconnect it in Settings, Plugins."
                return st
        node, why = find_node(d)
    st["node"] = node
    try:
        st["version"] = json.loads((d / "node_modules" / "hyperframes" / "package.json").read_text(encoding="utf-8")).get(
            "version"
        )
    except (OSError, ValueError):
        pass
    ch = chrome_path(d)
    st["chrome"] = str(ch) if ch else None
    if node is None:
        st["reason"] = why
    elif st["version"] != release.get("version", HYPERFRAMES_PIN) or not hyperframes_bin(d).is_file():
        st["reason"] = f"HyperFrames {HYPERFRAMES_PIN} is not installed in {d}"
    elif ch is None:
        st["reason"] = f"the pinned headless browser (chrome-headless-shell {CHROME_PIN}) is not installed in {d}"
    elif _manifest(d).get("lock_sha256") != _sha256((d if release else LOCK_DIR) / "package-lock.json"):
        st["reason"] = f"the install in {d} was made from another lockfile: reinstall (rushes tools install hyperframes --force)"
    else:
        st["ok"] = True
    return st


def hyperframes_env(
    d: Path,
    base: dict[str, str] | None = None,
    *,
    runtime: Path | None = None,
    node: str | None = None,
) -> dict[str, str]:
    """The environment of every HyperFrames call: the variables a renderer needs (or ``base``), telemetry and updates
    off. Managed jobs get private settings and history in their scratch directory."""
    env = closed.page_env() if base is None else dict(base)
    env.update(QUIET_ENV)
    if runtime is not None:
        _quiet_config(runtime)
        for helper in ("ffmpeg", "ffprobe"):
            exe = shutil.which(helper)
            if not exe:
                raise RushesError("missing_tool", "Install FFmpeg and ffprobe first.")
            env[f"HYPERFRAMES_{helper.upper()}_PATH"] = str(Path(exe).absolute())
    folder = runtime or d
    env["HYPERFRAMES_CONFIG_DIR"] = str(folder / "config")
    env["HYPERFRAMES_CACHE_DIR"] = str(folder / "cache")
    env["HYPERFRAMES_HISTORY_ROOT"] = str(folder / "cache" / "history")
    ch = chrome_path(d)
    if ch:
        env["HYPERFRAMES_BROWSER_PATH"] = str(ch)
    if node is None:
        node, _ = find_node(d)
    if node:  # the pinned node first on PATH for any child process HyperFrames starts
        env["PATH"] = str(Path(node).parent) + os.pathsep + env.get("PATH", "")
    return env


def _quiet_config(d: Path) -> None:
    cfg = d / "config"
    cfg.mkdir(exist_ok=True, parents=True)
    (cfg / "config.json").write_text(
        json.dumps({"telemetryEnabled": False, "telemetryNoticeShown": True}) + "\n", encoding="utf-8"
    )


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def shell_digest(folder: Path) -> str:
    """HyperFrames' digest of a chrome-headless-shell folder (see CHROME_DIGESTS)."""
    names = sorted(
        p.relative_to(folder).as_posix()
        for p in folder.rglob("*")
        if p.is_file() and p.name not in ("debug.log", "chrome_debug.log")
    )
    lines = "".join(f"{n}\0{_sha256(folder / n)}\n" for n in names)
    return hashlib.sha256(lines.encode()).hexdigest()


def _run(cmd: list[str], cwd: Path, env: dict[str, str]) -> str:
    for a in cmd:
        if "@latest" in a or a in FORBIDDEN:
            raise RushesError("internal", f"refusing to run {' '.join(cmd)}: unpinned or uploading command")
    try:
        r = _capture(cmd, cwd=str(cwd), env=env)
    except subprocess.TimeoutExpired as exc:
        raise RushesError("stage_failed", "The installer took too long to finish.") from exc
    if r.returncode != 0:
        raise RushesError("stage_failed", f"{' '.join(cmd[:3])} failed: {(r.stderr or r.stdout).strip()[-800:]}")
    return r.stdout


def _managed_browser(d: Path, build: dict) -> Path:
    """Check the ZIP before unpacking. The caller also checks the digest of the browser folder."""
    from .models import _download

    platform = build["platform"]
    folder = f"chrome-headless-shell-{platform}"
    archive = d / f"{folder}.zip"
    url = f"https://storage.googleapis.com/chrome-for-testing-public/{CHROME_PIN}/{platform}/{archive.name}"
    pin = {"name": archive.name, "url": url, "sha256": build["archive_sha256"], "size": build["archive_bytes"]}
    _download(pin, archive, "chrome-headless-shell")
    try:
        _extract(archive, d / "chrome", zip_=True)
    finally:
        archive.unlink()
    browser = d / "chrome" / folder
    if platform == "win64":
        return browser / "chrome-headless-shell.exe"
    # zipfile does not restore the executable bits from the Mac archive.
    exe = browser / "chrome-headless-shell"
    for path in (exe, *browser.glob("*.dylib")):
        path.chmod(0o755)
    return exe


def _managed_npm(system: str) -> list[str]:
    """Invoke the private npm script through its Node, with no command interpreter or .cmd shim."""
    node = fetch_node(plat=system).absolute()
    npm = _private_npm(system).absolute()
    if not private_node_ready(system, installing=True):
        raise RushesError(
            "stage_failed",
            "The private Node or its npm files differ from the reviewed release.",
            fix=NODE_REPAIR,
        )
    return [str(node), str(npm / "bin" / "npm-cli.js")]


def install_hyperframes(force: bool = False, *, directory: Path | None = None) -> dict[str, Any]:
    """Install the pinned HyperFrames and its browser (the only network use). Idempotent: a complete install is kept."""
    d = directory or install_dir()
    system = _platform()
    build = None
    if directory and system != "linux-x64":
        build = hyperframes_build(system)
        if not build:
            raise RushesError("missing_tool", "HyperFrames has no reviewed build for this system.")
        npm_cmd = _managed_npm(system)
        node = npm_cmd[0]
        st = hyperframes_status(directory, recorded_node=True)
    else:
        node, why = find_node(d)
        if node is None:
            raise RushesError("missing_tool", why, fix="install Node 22.19 or newer (nodejs.org), or set RUSHES_NODE")
        npm = Path(node).parent / ("npm.cmd" if os.name == "nt" else "npm")
        npm_cmd = [str(npm)] if npm.exists() else [shutil.which("npm") or "npm"]
        st = hyperframes_status(directory) if directory else hyperframes_status()
    if st["ok"] and not force:
        log(f"hyperframes {HYPERFRAMES_PIN}: already installed in {d}")
        return st
    d.mkdir(parents=True, exist_ok=True)
    for f in ("package.json", "package-lock.json"):
        shutil.copyfile(LOCK_DIR / f, d / f)
    if build:
        env = hyperframes_env(d, closed.install_env("npm"), node=node)
    else:
        env = hyperframes_env(d, closed.install_env("npm"))
        env["PATH"] = str(Path(node).parent) + os.pathsep + env.get("PATH", "")
    log(f"hyperframes {HYPERFRAMES_PIN}: npm ci into {d}")
    args = ["ci", "--ignore-scripts", "--no-audit", "--no-fund", "--omit=dev"]
    if build:
        args.append("--no-bin-links")  # The studio calls the locked entry point directly.
    _run([*npm_cmd, *args], d, env)
    got = json.loads((d / "node_modules" / "hyperframes" / "package.json").read_text(encoding="utf-8")).get("version")
    if got != HYPERFRAMES_PIN:
        raise RushesError("stage_failed", f"installed hyperframes {got}, expected {HYPERFRAMES_PIN}", fix="re-run with --force")
    log(f"hyperframes {HYPERFRAMES_PIN}: chrome-headless-shell {CHROME_PIN} into {d / 'chrome'}")
    if build:
        exe = _managed_browser(d, build)
    else:
        browsers = d / "node_modules" / "@puppeteer" / "browsers" / "lib" / "main-cli.js"
        env = hyperframes_env(d, closed.install_env())  # the registry's sign-in was for npm alone
        out = _run([node, str(browsers), "install", f"chrome-headless-shell@{CHROME_PIN}", "--path", str(d / "chrome")], d, env)
        if system in HYPERFRAMES_BUILDS:
            # Personal installations still use Puppeteer. Everything after the build ID is one path.
            prefix = f"chrome-headless-shell@{CHROME_PIN} "
            paths = [line.removeprefix(prefix) for line in out.splitlines() if line.startswith(prefix)]
        else:
            paths = out.split()
        exe = next((Path(t) for t in paths if t.endswith(("chrome-headless-shell", "chrome-headless-shell.exe"))), None)
        if exe is None or not exe.is_file():
            raise RushesError("stage_failed", f"chrome-headless-shell {CHROME_PIN} did not install: {out.strip()[-400:]}")
    digest = shell_digest(exe.parent)
    if digest not in ({build["browser_sha256"]} if build else CHROME_DIGESTS):
        shutil.rmtree(d / "chrome", ignore_errors=True)
        raise RushesError(
            "stage_failed", f"chrome-headless-shell {CHROME_PIN}: folder digest {digest[:16]} is not a pinned build; removed"
        )
    _quiet_config(d)
    man = {
        "hyperframes": HYPERFRAMES_PIN,
        "lock_sha256": _sha256(LOCK_DIR / "package-lock.json"),
        "chrome": str(exe),
        "chrome_version": CHROME_PIN,
        "chrome_digest": digest,
        "node": node,
    }
    (d / MANIFEST).write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8")
    st = hyperframes_status(directory, recorded_node=bool(build)) if directory else hyperframes_status()
    if not st["ok"]:
        raise RushesError("stage_failed", f"hyperframes install incomplete: {st['reason']}")
    return st


def birefnet_model(accel: str = "auto", model: str = "auto", *, downloaded: bool = False) -> str:
    """Use the same memory thresholds as the matte engine, including General Lite on CPU. ``downloaded``: the one a run
    takes now, which may be a smaller one that is there."""
    from . import hardware  # noqa: PLC0415
    from .engines.matte_birefnet import MODELS, auto_model, downloaded_model  # noqa: PLC0415

    if accel == "auto":
        accel = next((b for b in ("cuda", "rocm") if hardware.gpu_vram_gb(b)), "cpu")
    return MODELS[model if model in MODELS else (downloaded_model if downloaded else auto_model)(accel)[0]]


def best_plan(profile=None) -> dict:  # noqa: ANN001
    """Offline inventory shared by setup and the CLI. Package and browser sizes are estimates."""
    from . import deps, hardware, model_decision, models, profiles, toolreport  # noqa: PLC0415
    from .generate.scene import MIN_GPU_GB, ram_reason  # noqa: PLC0415
    from .plugin_inventory import inventory

    plugins = inventory()
    base = profile or profiles.load("base", overrides=["audio.chain=simple", "matte.enabled=true"])
    effective = model_decision.apply(base)
    ready = toolreport.machine(effective.get, effective.section, effective.model_decisions)
    registry = {c["id"]: c for c in deps.load()}
    items = []
    guides = []

    def offer(key: str, name: str, size: str, licence: str) -> None:
        if not ready[name][0]:
            items.append({"id": key, "name": name, "size": size, "licence": licence})

    if not ready["DeepFilterNet"][0]:
        try:
            build = deep_filter_build()
        except RushesError as exc:
            guides.append(f"DeepFilterNet: {exc.fix}")
        else:
            offer("deepfilternet", "DeepFilterNet", f"{build['size'] / 1e6:.1f} MB", registry["deepfilternet3"]["licence"])
    git = shutil.which("git")
    for entry in plugins:
        key = entry["id"].split("/")[1]
        if entry["ready"] or ready[entry["name"]][0]:
            continue
        if entry["installable"] and entry["files"].get("reviewed", True):
            offer(key, entry["name"], f"~{entry['download_bytes'] / 1e6:g} MB", entry["licence"])
        else:
            guides.append(f"{entry['name']}: {entry['reason']}")
    if git:
        offer("earshot", "earshot", "~10 MB", registry["earshot"]["licence"])
    elif not ready["earshot"][0]:
        guides.append("For earshot, install Git from git-scm.com, restart Rushes and install first-choice tools again.")
    offer("ffmpeg-normalize", "ffmpeg-normalize", "~2 MB", registry["ffmpeg-normalize"]["licence"])
    matte = (effective.model_decisions or {}).get("matte", {})
    if (
        not matte.get("reason")
        and effective.get("matte.engine") in ("auto", "birefnet", "matte/birefnet")
        and matte.get("computer") in (None, "", "local")
    ):
        mid = birefnet_model(effective.get("hardware.accel"), effective.get("matte.params.model"))
        model = next(m for m in models.listing() if m["id"] == mid)
        offer(model["id"], "BiRefNet cut-out", f"{model['size'] / 1e6:.1f} MB + runtime", model["licence"])
    if any((hardware.gpu_vram_gb(b) or 0) >= MIN_GPU_GB for b in ("cuda", "rocm")):
        if short := ram_reason():
            guides.append(f"Pictures made on this machine: {short}.")
        else:
            offer("flux2-klein", "a local scene model", "~20 GB (FLUX.2 Klein)", registry["flux2-klein"]["licence"])
    if not ready["a video generator"][0]:
        guides.append("WanGP needs a running server. See docs/how-to/wangp.md")
    return {"items": items, "guides": guides, "plugins": plugins}


def plan_text(plan: dict) -> str:
    return "\n".join([f"{i['name']} ({i['size']}, {i['licence']})" for i in plan["items"]] + plan["guides"])


def _packages(*requirements: str) -> None:
    uv = os.environ.get("RUSHES_UV") or shutil.which("uv")
    cmd = [uv, "pip", "install", "--python", sys.executable] if uv else [sys.executable, "-P", "-m", "pip", "install"]
    with tempfile.TemporaryDirectory(prefix="rushes-install-") as empty:  # uv and pip read settings from where they start
        _run([*cmd, *requirements], Path(empty), closed.install_env("python"))


# Setup can request only these optional dependencies. The page supplies IDs, never requirements.
# Keep the MediaPipe upper bound in step with the non-reporting builds in pyproject.toml (INV-54).
SETUP_RUNTIMES = {
    "faster-whisper": ("faster-whisper>=1.2", "requests>=2.32"),
    "onnxruntime": ("onnxruntime>=1.18",),
    "mediapipe": ("mediapipe>=0.10.14,<0.10.34",),
}


def can_install_runtimes() -> bool:
    """Only change the current app engine or an isolated Python installation."""
    if os.getenv("RUSHES_DESKTOP") and os.getenv("RUSHES_MANAGED") != "1":
        return False
    isolated = sys.prefix != sys.base_prefix or os.getenv("RUSHES_MANAGED") == "1"
    return (
        isolated
        and os.access(sys.prefix, os.W_OK)
        and bool(os.getenv("RUSHES_UV") or shutil.which("uv") or importlib.util.find_spec("pip"))
    )


def setup_runtimes(ids: Any) -> list[str]:
    """Validate again in the installer process, independently of the studio's earlier check."""
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= len(SETUP_RUNTIMES)
        or not all(isinstance(key, str) and key in SETUP_RUNTIMES for key in ids)
        or len(ids) != len(set(ids))
    ):
        raise RushesError("usage", "Choose the missing tools shown in Setup.")
    if not can_install_runtimes():
        raise RushesError("usage", "Rushes cannot add tools to this installation.")
    return ids


def install_runtimes(ids: list[str]) -> None:
    """Use the studio's package installer without pulling in optional plugins or image generators."""
    requirements = [requirement for key in setup_runtimes(ids) for requirement in SETUP_RUNTIMES[key]]
    _packages("--only-binary=:all:", *requirements)


def _install_best_item(key: str) -> None:
    from . import deps, models  # noqa: PLC0415
    from .plugin_catalogue import JOBS

    if key == "deepfilternet":
        install_deepfilternet()
    elif key in JOBS:
        from .plugin_install import install  # noqa: PLC0415

        install("graphics/" + key)
    elif key.startswith("birefnet-"):
        if importlib.util.find_spec("onnxruntime") is None:
            _packages("onnxruntime>=1.18")
        models.fetch(key)
    elif key == "earshot":
        _packages("earshot @ git+https://github.com/Leonxlnx/earshot@7a7f7c5c70d4a763a1eca4b3666af7c77e313f97")
    elif key == "ffmpeg-normalize":
        pin = next(c["pinned_version"] for c in deps.load() if c["id"] == key)
        _packages(f"ffmpeg-normalize=={pin}")
    elif key == "flux2-klein":
        from . import picture_models  # noqa: PLC0415

        _packages("diffusers>=0.43", "torch>=2.2", "transformers>=4.56", "accelerate>=1.10")
        try:
            with picture_models.verified(key):
                return
        except (OSError, RuntimeError):
            models.fetch(key, registry=[picture_models.entry(key)])
    else:
        raise ValueError(key)


def install_best(plan: dict) -> dict[str, str]:
    """Try all approved items independently, preserving failures for the studio and terminal."""
    failures = {}
    for item in plan["items"]:
        try:
            _install_best_item(item["id"])
        except Exception as exc:  # noqa: BLE001 - one optional installer must never block the next
            failures[item["name"]] = str(exc)
    return failures
