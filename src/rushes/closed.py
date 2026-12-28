"""Page renderers run closed: without the user's secrets and without a way out to a network.

A drawn card or a shader backdrop is an HTML page in a headless browser, so everything that renders one is started
here (HyperFrames, the LUMEN page) or takes its environment from here (the source-card browser):

- `page_env`: the few variables a browser, Node, Python and ffmpeg need. A name that is not on the list never arrives,
  whatever it holds. `install_env` adds what a download needs (proxies, certificates, the package manager's settings).
- `closed_proxy`: a loopback port that is taken but never answers. The browser and ffmpeg are pointed at it on every
  system, and `NODE_GUARD` refuses every connection and name lookup of Node itself that is not to this computer, and on
  Windows every path to one (``\\\\server\\share``), also in the Node programs and threads that Node starts.
- `closed_command`: on Linux the program also starts in a network namespace that holds nothing but its own loopback, so
  no setting has to be trusted. Where the system does not allow that (some containers, some distributions), and on
  Windows and macOS, the settings above close it alone; `Closed.network` says which it was, for the run's record.

This file is also run by path as the small launcher that enters the namespace (standard library only).

Invariants:
- A variable that is not listed never reaches a page renderer. Test: tests/test_closed.py::test_an_unlisted_variable_never_reaches_a_child
- A page reaches no address outside its own render server, with and without the namespace. Test: tests/test_closed.py::test_a_page_reaches_nothing
- The settings alone close a page on every system. Test: tests/test_closed.py::test_the_settings_alone_close_a_page_on_every_system
- A path to another computer does not exist for the renderer on Windows. Test: tests/test_closed.py::test_a_path_to_another_computer_does_not_exist
- A missing namespace is reported, never silent. Test: tests/test_closed.py::test_without_a_namespace_the_program_still_runs_and_says_so
"""

from __future__ import annotations

import contextlib
import os
import re
import socket
import sys
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

NODE_GUARD = Path(__file__).resolve().parent / "data" / "node" / "loopback-only.cjs"
NAMESPACE = "namespace"
SETTINGS = "settings"
_CLONE_NEWUSER = 0x10000000
_CLONE_NEWNET = 0x40000000

# ------------------------------------------------------------------------------------------------- the environment
# Whole names, not prefixes: a driver prefix would also let through a key that happens to start the same way
# (NVIDIA_API_KEY). LC_* is the one exception.
_SYSTEM = frozenset(
    """
    PATH HOME USER LOGNAME TMPDIR TMP TEMP LANG LANGUAGE TZ TZDIR LOCALE_ARCHIVE
    XDG_RUNTIME_DIR XDG_CACHE_HOME XDG_CONFIG_HOME XDG_DATA_HOME XDG_DATA_DIRS XDG_CONFIG_DIRS
    FONTCONFIG_FILE FONTCONFIG_PATH FONTCONFIG_SYSROOT
    LD_LIBRARY_PATH DYLD_LIBRARY_PATH DYLD_FALLBACK_LIBRARY_PATH NIX_LD NIX_LD_LIBRARY_PATH __CF_USER_TEXT_ENCODING
    """.split()
)
_WINDOWS = frozenset(
    """
    SYSTEMROOT WINDIR SYSTEMDRIVE PROGRAMFILES PROGRAMFILES(X86) PROGRAMW6432 COMMONPROGRAMFILES COMMONPROGRAMFILES(X86)
    COMMONPROGRAMW6432 PROGRAMDATA ALLUSERSPROFILE PUBLIC APPDATA LOCALAPPDATA USERPROFILE USERNAME USERDOMAIN HOMEDRIVE
    HOMEPATH COMPUTERNAME COMSPEC PATHEXT OS PROCESSOR_ARCHITECTURE NUMBER_OF_PROCESSORS
    NODEFAULTCURRENTDIRECTORYINEXEPATH
    """.split()
)
_GRAPHICS_DRIVERS = frozenset(
    """
    VK_ICD_FILENAMES VK_DRIVER_FILES VK_ADD_DRIVER_FILES VK_LAYER_PATH LIBGL_ALWAYS_SOFTWARE LIBGL_DRIVERS_PATH
    MESA_LOADER_DRIVER_OVERRIDE MESA_D3D12_DEFAULT_ADAPTER_NAME GALLIUM_DRIVER DRI_PRIME EGL_PLATFORM
    __EGL_VENDOR_LIBRARY_FILENAMES __EGL_VENDOR_LIBRARY_DIRS __GLX_VENDOR_LIBRARY_NAME __NV_PRIME_RENDER_OFFLOAD
    LIBVA_DRIVER_NAME LIBVA_DRIVERS_PATH CUDA_VISIBLE_DEVICES NVIDIA_VISIBLE_DEVICES
    """.split()
)
_RUNTIMES = frozenset(
    """
    PYTHONPATH PYTHONHOME PYTHONUTF8 PYTHONIOENCODING VIRTUAL_ENV
    VOLTA_HOME ASDF_DIR ASDF_DATA_DIR ASDF_NODEJS_VERSION MISE_DATA_DIR MISE_CONFIG_DIR NODENV_ROOT NODENV_VERSION
    PLAYWRIGHT_BROWSERS_PATH PLAYWRIGHT_NODEJS_PATH PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS
    HYPERFRAMES_FFMPEG_PATH HYPERFRAMES_FFPROBE_PATH HYPERFRAMES_CHROME_SANDBOX CHROME_DEVEL_SANDBOX
    AWS_LAMBDA_FUNCTION_NAME AWS_EXECUTION_ENV K_SERVICE CLOUD_RUN_JOB KUBERNETES_SERVICE_HOST
    """.split()  # the last line: how the renderer notices a host where the browser's own sandbox cannot start
)
PAGE_ENV = _SYSTEM | _WINDOWS | _GRAPHICS_DRIVERS | _RUNTIMES

_PROXY = "HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY NPM_CONFIG_PROXY NPM_CONFIG_HTTP_PROXY NPM_CONFIG_HTTPS_PROXY"
_PROXY += " NPM_CONFIG_NOPROXY NPM_CONFIG_NO_PROXY NPM_CONFIG_CAFILE"
_CERTS = "SSL_CERT_FILE SSL_CERT_DIR NODE_EXTRA_CA_CERTS NODE_USE_ENV_PROXY NODE_USE_SYSTEM_CA NODE_OPTIONS"
_CERTS += " REQUESTS_CA_BUNDLE CURL_CA_BUNDLE"
_DOWNLOAD = frozenset(f"{_PROXY} {_CERTS}".split())
_BUILD = frozenset(
    """
    CC CXX CFLAGS CXXFLAGS CPPFLAGS LDFLAGS PKG_CONFIG_PATH INCLUDE LIB LIBPATH SDKROOT MACOSX_DEPLOYMENT_TARGET
    CUDA_HOME CUDA_PATH CONDA_PREFIX NETRC DBUS_SESSION_BUS_ADDRESS SSH_AUTH_SOCK RUSHES_UV
    """.split()
)
# What each installer reads itself, sign-ins included: (whole names, prefixes). Only that installer gets them.
_INSTALLERS: dict[str, tuple[frozenset[str], tuple[str, ...]]] = {
    "npm": (frozenset(), ("NPM_CONFIG_",)),
    "python": (_BUILD, ("PIP_", "UV_", "GIT_CONFIG", "GIT_SSH", "GIT_SSL_", "GIT_PROXY_")),
    "git": (_BUILD, ("GIT_CONFIG", "GIT_SSH", "GIT_SSL_", "GIT_PROXY_")),
    "huggingface": (frozenset({"HUGGING_FACE_HUB_TOKEN"}), ("HF_",)),
}


def _pick(base: Mapping[str, str] | None, names: Iterable[str], prefixes: tuple[str, ...], fold: bool) -> dict[str, str]:
    """``fold``: also match other spellings of the case (proxies and npm settings are read in both)."""
    source = os.environ if base is None else base
    wanted = frozenset(names)
    windows = os.name == "nt"  # names have no case there
    out = {}
    for name, value in source.items():
        key = name.upper() if windows or fold else name
        if key in wanted or key.startswith(prefixes):
            out[name.upper() if windows else name] = value
    return out


def page_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment of a program that renders a page: `PAGE_ENV` and the locale, nothing else."""
    return _pick(base, PAGE_ENV, ("LC_",), fold=False)


def install_env(installer: str = "", base: Mapping[str, str] | None = None) -> dict[str, str]:
    """`page_env` plus what a download needs: proxies, certificates and what ``installer`` reads itself (``npm``,
    ``python``, ``git``, ``huggingface``; its private index or its sign-in must keep working)."""
    names, prefixes = _INSTALLERS.get(installer, (frozenset(), ()))
    env = page_env(base) | _pick(base, _DOWNLOAD | names, prefixes or ("\0",), fold=True)
    if installer == "npm":  # .npmrc may name a variable that holds the sign-in of a private registry
        source = os.environ if base is None else base
        env |= {n: source[n] for n in _npmrc_names(env) if n in source}
    return env


def _npmrc_names(env: Mapping[str, str]) -> set[str]:
    named = next((v for k, v in env.items() if k.upper() == "NPM_CONFIG_USERCONFIG"), "")
    try:
        text = (Path(named) if named else Path.home() / ".npmrc").read_text(encoding="utf-8", errors="replace")
    except (OSError, RuntimeError):
        return set()
    return set(re.findall(r"\$\{(\w+)[^}]*\}", text))


# ------------------------------------------------------------------------------------------------- the network
@contextlib.contextmanager
def closed_proxy() -> Iterator[int]:
    """A loopback port nothing answers on: bound for as long as it is used, so no other program can take it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: nobody may share it either
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind(("127.0.0.1", 0))
        yield s.getsockname()[1]


def browser_args(port: int) -> list[str]:
    """Chromium switches that leave it no way out: every request goes to the closed proxy on ``port`` (loopback
    addresses too), names do not resolve, no page is fetched ahead, and WebRTC and QUIC may not use UDP beside it."""
    return [
        "--disable-background-networking",
        "--disable-preconnect",
        "--disable-quic",
        "--disable-webrtc",
        "--dns-prefetch-disable",
        "--disable-blink-features=SpeculationRules,SpeculationRulesFetchFromHeader,SpeculationRulesPrefetchProxy,SpeculationRulesPrefetchWithSubresources",
        "--enforce-webrtc-ip-permission-check",
        "--host-resolver-rules=MAP * ~NOTFOUND",
        "--proxy-bypass-list=<-loopback>",
        f"--proxy-server=http://127.0.0.1:{port}",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--webrtc-ip-handling-policy=disable_non_proxied_udp",
    ]


def node_env(port: int) -> dict[str, str]:
    """HyperFrames' settings for the same: its browser proxy forwards to the closed port, Node itself connects only to
    this computer (`NODE_GUARD`), and ffmpeg takes the closed port as its proxy."""
    closed = f"http://127.0.0.1:{port}"
    guard = NODE_GUARD.as_posix().replace("\\", "\\\\").replace('"', '\\"')  # a folder may have spaces or quotes
    return {
        "PRODUCER_RESTRICT_PAGE_NETWORK": "true",
        "HYPERFRAMES_CAPTURE_PROXY": closed,
        "NODE_OPTIONS": f'--require "{guard}"',
        "http_proxy": closed,
        "https_proxy": closed,
        "no_proxy": "localhost,127.0.0.1,::1",
    }


@dataclass
class Closed:
    """How a program was closed. ``network`` is known once it has started: ``namespace``, or ``settings`` with ``why``
    there was no namespace."""

    command: list[str]
    report: Path | None

    @property
    def why(self) -> str:
        if self.report is None:
            return "this system has no network namespaces"
        try:
            said = self.report.read_text(encoding="utf-8").strip()
        except OSError:
            return "the launcher did not start"
        return "" if said == NAMESPACE else said

    @property
    def network(self) -> str:
        return SETTINGS if self.why else NAMESPACE


def record(network: str, why: str) -> dict[str, str]:
    """The two for a work file; nothing for an engine that draws no page."""
    return {"network": network, **({"network_why": why} if why else {})} if network else {}


def warning(what: str, why: str) -> str:
    """What a run says when Linux, which can do better, gave no namespace; "" when there is nothing to say. Windows and
    macOS have none to give: the record and the documentation say so, a warning in every run would not help."""
    if not why or not sys.platform.startswith("linux"):
        return ""
    return f"{what}: {why}; only the renderer's own settings keep the page off the network"


WARNING_FIX = "allow unprivileged user namespaces, see docs/how-to/graphics.md (What a card can reach)"


@contextlib.contextmanager
def closed_command(command: list[str]) -> Iterator[Closed]:
    """``command`` behind the launcher that enters an empty network namespace (Linux), or as it is elsewhere."""
    if not sys.platform.startswith("linux"):
        yield Closed(list(command), None)
        return
    with tempfile.TemporaryDirectory(prefix="rushes-closed-") as folder:
        report = Path(folder) / "network"
        launcher = [sys.executable, "-I", "-S", str(Path(__file__).resolve()), str(report)]
        yield Closed([*launcher, *command], report)


# ------------------------------------------------------------------------------------------------- the launcher (Linux)
def unshare_network() -> None:
    """Enter a fresh network namespace, owned by a fresh user namespace. OSError where the system refuses."""
    flags = _CLONE_NEWUSER | _CLONE_NEWNET
    unshare = getattr(os, "unshare", None)
    if callable(unshare):
        unshare(flags)
        return
    import ctypes  # noqa: PLC0415 - Python 3.11
    import errno  # noqa: PLC0415

    libc = ctypes.CDLL(None, use_errno=True)
    try:
        call = libc.unshare
    except AttributeError:
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS)) from None
    call.argtypes, call.restype = [ctypes.c_int], ctypes.c_int
    if call(flags) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _enter() -> None:
    """The namespace with this user's own ids (the browser's sandbox needs them) and its loopback up."""
    import fcntl  # noqa: PLC0415 - POSIX only
    import struct  # noqa: PLC0415

    uid, gid = os.geteuid(), os.getegid()
    unshare_network()
    Path("/proc/self/setgroups").write_text("deny", encoding="utf-8")
    Path("/proc/self/uid_map").write_text(f"{uid} {uid} 1", encoding="utf-8")
    Path("/proc/self/gid_map").write_text(f"{gid} {gid} 1", encoding="utf-8")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        name = b"lo"
        flags = struct.unpack("16sh", fcntl.ioctl(s, 0x8913, struct.pack("16sh", name, 0)))[1]  # SIOCGIFFLAGS
        fcntl.ioctl(s, 0x8914, struct.pack("16sh", name, flags | 1))  # SIOCSIFFLAGS: IFF_UP


def _refused() -> str:
    """Why the namespace cannot be entered, "" when it can. Tried in a child: there is no way back out of a half-made
    one (a system may allow the namespace and then refuse its loopback)."""
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            _enter()
        except OSError as e:
            os.write(write, (e.strerror or str(e)).encode()[:200])
            os._exit(1)
        except BaseException:  # noqa: BLE001 - a forked child never returns into the caller
            os._exit(1)
        os._exit(0)
    os.close(write)
    said = os.read(read, 200).decode(errors="replace")
    os.close(read)
    _, status = os.waitpid(pid, 0)
    return "" if status == 0 else f"network namespace unavailable ({said or 'failed'})"


def main() -> None:
    report, command = Path(sys.argv[1]), sys.argv[2:]
    why = _refused()
    if not why:
        _enter()
    report.write_text(why or NAMESPACE, encoding="utf-8")
    try:
        os.execvp(command[0], command)
    except OSError as e:
        print(f"cannot start {command[0]}: {e.strerror}", file=sys.stderr)
        raise SystemExit(127) from None


if __name__ == "__main__":
    main()
