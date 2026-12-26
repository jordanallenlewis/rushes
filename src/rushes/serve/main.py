"""``rushes serve``: the local API and web UI (v0.3 D2). Needs the ``serve`` extra (``pip install 'rushes[serve]'``).

Binds 127.0.0.1 (or, opt-in, a private LAN address), requires a root-scoped session token on every request, checks Host
and Origin, confines every path under ``--root``, and makes no network call. See docs/reference/serve.md.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shlex
import shutil
import socket
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from .. import __version__
from ..contract import RushesError, emit, envelope
from ..util import user_data_dir
from . import spec
from .guard import TOKEN_BYTES, allowed_hosts, check_bind, is_lan
from .tokens import load_or_create

SUPERVISED_GRACE_S = 2  # how long a supervised server waits for open connections (event sockets) when it stops


def token_path(root: Path) -> Path:
    """Private token file for the canonical served root, named by its path digest rather than leaking the path."""
    canonical = os.path.normcase(os.path.realpath(root))
    root_id = hashlib.sha256(os.fsencode(canonical)).hexdigest()
    return user_data_dir() / "serve" / "tokens" / root_id


def server_token(root: Path, *, new: bool = False) -> str:
    """Load this root's stable server token, or atomically create/rotate it with mode 0600."""
    path = token_path(root)
    return load_or_create(path, new=new, generate=lambda: secrets.token_urlsafe(TOKEN_BYTES))


def ui_dir(given: str | None) -> Path | None:
    """The built web UI: --ui, else $RUSHES_UI_DIR, else the packaged rushes/data/ui, else a source checkout's
    ui/dist. None means the placeholder page."""
    here = Path(__file__).resolve()
    for c in (given, os.environ.get("RUSHES_UI_DIR"), here.parents[1] / "data" / "ui", here.parents[3] / "ui" / "dist"):
        if c and (Path(c) / "index.html").is_file():
            return Path(c).resolve()
    if given:
        raise RushesError("usage", f"--ui {given}: no index.html there", fix="build the UI (ui/: npm run build) and pass ui/dist")
    return None


def _need_extra() -> None:
    try:
        import starlette  # noqa: F401, PLC0415
        import uvicorn  # noqa: F401, PLC0415
    except ImportError:
        raise RushesError(
            "missing_tool", "rushes serve needs the serve extra", fix="pip install 'rushes[serve]' (or uv sync --extra serve)"
        ) from None


def _qr(url: str) -> None:
    try:
        import segno  # noqa: PLC0415 (BSD-3-Clause; optional)
    except ImportError:
        return
    segno.make(url, error="l").terminal(out=sys.stderr, compact=True)


def refuse_supervisor(api: int) -> dict | None:
    """The error envelope for a supervising program that speaks serve API ``api``; None when this server takes it.
    ``data.update`` names the old side: ``engine`` (this program) or ``app`` (the caller)."""
    if spec.API_MIN <= api <= spec.API:
        return None
    old = "engine" if api > spec.API else "app"
    takes = str(spec.API) if spec.API_MIN == spec.API else f"{spec.API_MIN} to {spec.API}"
    err = RushesError(
        "usage",
        f"the app speaks serve API {api}, and rushes {__version__} takes {takes}",
        fix="update Rushes (the engine)" if old == "engine" else "update the Rushes app",
    )
    return envelope("serve", False, {"update": old, "api": spec.API, "api_min": spec.API_MIN, "version": __version__}, err)


def take_stdin() -> int:
    """The supervisor's pipe on a descriptor of our own, with nothing left on standard input.

    ``stop_at_eof`` reads the pipe for the whole life of the server. Windows makes every other call on a pipe wait for
    such a read, and a library asks for the type of standard input when it is loaded: importing scipy then never
    returned, with the loader lock held, so no thread could start and the whole server stood still. Child processes that
    inherit standard input would wait in the same way."""
    fd = os.dup(sys.stdin.fileno())  # not inherited by child processes
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    if sys.platform == "win32":
        import ctypes  # noqa: PLC0415
        import msvcrt  # noqa: PLC0415

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.SetStdHandle.argtypes = [ctypes.c_ulong, ctypes.c_void_p]
        std_input_handle = 0xFFFFFFF6  # (DWORD)-10
        if not kernel32.SetStdHandle(std_input_handle, msvcrt.get_osfhandle(0)):
            raise ctypes.WinError(ctypes.get_last_error())
    return fd


def stop_at_eof(fd: int, stop: Callable[[], None]) -> threading.Thread:
    """Call ``stop`` once ``fd`` (a pipe) ends. The supervisor holds the other end: it closes it to stop the server, and
    the system closes it when the supervisor dies, so no server outlives its app on any platform."""

    def watch() -> None:
        try:
            while os.read(fd, 4096):
                pass
        except OSError:
            pass  # a broken pipe has ended too
        stop()

    t = threading.Thread(target=watch, name="supervisor", daemon=True)
    t.start()
    return t


def runner(command: str | None) -> list[str] | None:
    """``--runner`` as an argument list (never a shell), its program found now rather than at the first edit."""
    if command is None:
        return None
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=False)
        lex.whitespace_split, lex.commenters = True, ""
        if os.name == "nt":
            lex.escape = ""  # a backslash there is a part of the path
        words = list(lex)
    except ValueError as e:
        raise RushesError("usage", f"--runner {command!r}: {e}", fix="quote it as on a command line") from None
    if not words or shutil.which(words[0]) is None:
        raise RushesError("usage", f"--runner: there is no program {words[0] if words else ''!r}", fix="give its full path")
    return words


def listen(host: str, port: int) -> socket.socket:
    """The studio's own port (0: a free one), refused in words where another program has it."""
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    # named TCP: asyncio sends small answers at once (TCP_NODELAY) only then, else each one waits about 40 ms
    sock = socket.socket(fam, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    # Windows: SO_REUSEADDR would let two studios take one port, and a page would reach either of them
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError as e:
        raise RushesError("usage", f"cannot bind {host}:{port} ({e.strerror})", fix="pick another --port, or 0") from None
    sock.listen(64)
    return sock


def serve(args) -> int:  # noqa: ANN001
    host = check_bind(args.host)  # standard library only: a refused address is refused even without the extra
    supervised = args.supervised is not None
    if supervised and (refused := refuse_supervisor(args.supervised)):
        return emit(refused, compact=True)
    _need_extra()
    import uvicorn  # noqa: PLC0415

    from .app import Config, build_app  # noqa: PLC0415
    from .runs import Runs  # noqa: PLC0415

    run_with = runner(args.runner)
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise RushesError("usage", f"--root {root} is not a folder", fix="pass the folder that holds your take folders")
    if not 0 <= args.port <= 65535:
        raise RushesError("usage", f"--port {args.port}", fix="0 (a free port) or 1-65535")
    sock = listen(host, args.port)
    port = sock.getsockname()[1]
    # Supervised: a token for this launch only. It is never written down, and the root's saved token is left alone, so a
    # browser that is open on the same root keeps working.
    token = secrets.token_urlsafe(TOKEN_BYTES) if supervised else server_token(root, new=args.new_token)
    hp = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    url = f"http://{hp}/?t={token}"
    cfg = Config(
        root=root,
        token=token,
        token_file=None if supervised else token_path(root),
        hosts=allowed_hosts(host, port),
        port=port,
        ui_dir=ui_dir(args.ui),
        profile_paths=tuple(str(Path(p).resolve()) for p in args.profile_path),
        share_again=True,
        account=not args.no_account,
    )
    if run_with:
        cfg.runs = Runs(Path(os.path.realpath(root)))
        cfg.runs.prefix = run_with
    app = build_app(cfg)
    if supervised:
        from . import warm  # noqa: PLC0415

        app_pipe = take_stdin()  # before the first start's programs run: they inherit standard input
        warm.first_start()
    lan = is_lan(host)
    ready = {"url": url, "token": token, "port": port, "host": host, "root": str(root), "pid": os.getpid(), "lan": lan}
    ready |= {"api": spec.API, "api_min": spec.API_MIN, "version": __version__}
    sys.stdout.write(json.dumps(ready) + "\n")
    sys.stdout.flush()
    # A supervisor keeps stderr in a log file, so the token stays out of it.
    print(f"rushes serve: {url.partition('?')[0] if supervised else url}", file=sys.stderr)
    if lan:
        print(
            "WARNING: rushes serve is listening on your local network. It is for a trusted LAN only: never forward this\n"
            "port or expose it to the internet. Anyone with the URL (it holds the token) can run and read your takes.",
            file=sys.stderr,
        )
        _qr(url)
    if args.open:
        import webbrowser  # noqa: PLC0415

        webbrowser.open(url)
    grace = SUPERVISED_GRACE_S if supervised else None  # an open event socket must not hold up an app that is closing
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            log_level="warning",
            ws="websockets-sansio",
            lifespan="on",
            proxy_headers=False,
            timeout_graceful_shutdown=grace,
        )
    )
    if supervised:
        stop_at_eof(app_pipe, lambda: setattr(server, "should_exit", True))
    server.run(sockets=[sock])
    return 0
