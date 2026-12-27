"""Free the memory of a local model once a run has asked its last question (#462).

A local model server keeps its model in memory after the last answer, on a small machine memory that other steps would
work with. After the last step of a run that asks a model, the server is asked to let go of it. The server itself is never
stopped, and one on another computer is never asked, nor one behind a tunnel where that can be seen.

Other programs use such a server too. With ``llm.release = "auto"`` a model goes only when all of this is certain:

- Rushes loaded it: it was not in memory before the question, and nobody else asked it anything between two questions
  of Rushes, or since. What the server shows of its last request (`Look.stamp`) is kept on file for that, for every
  Rushes process of this user and for the run after one that was killed.
- Nobody is asking it something now, as far as the server shows (`Server.idle`).
- It comes back by itself when somebody asks.

When one of them is not certain the model stays, and the log says why, once. A server that none of this can be asked is
left alone, unless ``llm.release_url`` or ``llm.release_cmd`` is set: that is the permission to free its model whenever it
shows no open request.

``"always"`` is for a server that works for Rushes alone: it frees any model that is not seen to be busy, also in a server that others would have to wake. Between the
look and the request a few milliseconds pass; no server offers both in one.

What is asked depends on what answers: Ollama (``keep_alive: 0``), llama.cpp in router mode (``POST /models/unload``), vLLM
in sleep mode (``POST /sleep``), else ``llm.release_url`` or ``llm.release_cmd``.

Two of them do not take their model back by themselves: vLLM sleeps until ``/wake_up``, and a llama.cpp router started
with ``--no-models-autoload`` until ``/models/load``. Only ``"always"`` frees those. Rushes wakes them when the run is over,
stopped or paused, and before the next question of any Rushes process. That it is due is kept on file, so the studio
does it for a run that was killed, and the next question after any other crash.

Several Rushes processes can use one server. Each holds a lock file while it does, and only the last one frees the model.

When a model is in memory changes no result, so this module re-keys no stage (``rushes.cache``).

Invariants:
- A wake cannot change a question's release decision, even when it finishes late. Test: tests/test_llm_release.py::test_a_wake_cannot_override_a_question
- Each server woken across clips keeps its own settings. Test: tests/test_llm_release.py::test_switching_servers_keeps_each_wake_for_release
- A server's loopback addresses share one release decision. Test: tests/test_llm_release.py::test_release_follows_the_last_question_across_loopback_addresses
- When two names may mean the same model and the server cannot be identified, it stays. Test: tests/test_llm_release.py::test_uncertain_model_names_leave_the_model_alone
- The last clip to ask an Ollama model sets its release policy under all its names. Test: tests/test_llm_release.py::test_the_last_clip_to_ask_an_ollama_model_decides_whether_it_stays
- A clip that skips a model leaves its release settings alone. Test: tests/test_llm_release.py::test_a_clip_that_asks_nothing_cannot_change_another_clips_release
- A custom release address behind a detected tunnel is never asked. Test: tests/test_llm_release.py::test_a_custom_release_url_through_a_tunnel_is_left_alone
- The model goes after the last step that asks, before a step that waits for that one starts. Test: tests/test_llm_release.py::test_the_model_is_gone_before_the_next_step
- With only the plan asking, the matte, skin and blur steps have the memory. Test: tests/test_llm_release.py::test_in_the_real_order_the_frame_steps_have_the_memory_when_only_the_plan_asks
- A server on another computer is never asked. Test: tests/test_llm_release.py::test_another_computer_is_never_asked
- A model that another run still uses stays. Test: tests/test_llm_release.py::test_the_last_of_two_runs_frees_the_model
- A model that was there before the first question stays. Test: tests/test_llm_release.py::test_a_model_that_was_there_before_stays
- A model that another program is asking stays. Test: tests/test_llm_release.py::test_a_model_that_another_program_is_asking_stays
- "auto" never puts to sleep what others could not wake. Test: tests/test_llm_release.py::test_auto_never_puts_a_server_to_sleep_that_others_could_not_wake
- What was put to sleep is awake again after the run. Test: tests/test_llm_release.py::test_a_sleeping_engine_is_awake_after_the_run
- A server that hangs holds up no other step that ends meanwhile. Test: tests/test_llm_release.py::test_a_server_that_hangs_holds_up_no_other_step
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Generator, Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import lease
from .cache import _try_lock, _unlock
from .util import is_loopback, log, now

if TYPE_CHECKING:
    from .pipeline import Ctx, Stage
    from .wake import Model

ASK_S = 5.0  # for a server on this computer to say what it is
LOOK_S = 2.0  # for it to say, before and after a question, what is in memory
FREE_S = 10.0  # for all of it, from the first look until the memory is back: the next step may wait for that
STOP_S = 3.0  # the same when the run was stopped: the studio ends a run that takes longer than 5 s
LOAD_S = 120.0  # for a model to come back before a question
UNDO_S = 10.0  # the same at the end of a run: it goes on without us
GATE_S = 60.0  # to wait for another Rushes process that is freeing or waking the model
SETTLE_S = 5.0  # for the freed memory to show; no longer than it keeps growing
AGAIN_S = 60.0  # after one wait in vain, how long nobody in this process waits again for the same server
QUIET_S = 0.3  # between the two looks that find nobody asking
OWN_S = 0.15  # for a server to count a request of ours as over: what ends later is somebody else's
KNOWN_S = 60.0  # how long the kind of a server is not asked again
KEYS = ("release", "release_url", "release_cmd")  # profile keys of [llm]
HELP = "docs/models.md#give-the-memory-back"

STILL = "it is still in memory"
ABSENT = "it was not in memory"
ASLEEP = "it was asleep already"
BUSY = "another Rushes run uses it"
GONE = "the server does not answer"
LATE = "the server did not answer in time"
FAR = "the model is on another computer"
TUNNEL = "its address leads through a tunnel to another computer"
FOREIGN = "it may not be Rushes' own: it was there before the first question, or it was used or put to sleep since"
OPEN = "another program is asking it something"
UNSURE = "the server does not show whether another program uses it"
NO_WAKE = "other programs could not wake this server again (llm.release = always allows it)"
OVER = "the run is over"
QUIET = (BUSY, GONE, "llm.release = off", FAR, ABSENT, ASLEEP, OVER)


# ------------------------------------------------------------------------------------------------ the servers
def root_of(base_url: str) -> str:
    return base_url.rstrip("/").removesuffix("/v1")


def _server_id(base_url: str) -> str:
    """Use the same identity for release decisions and locks, including localhost, 127.0.0.1 and ::1."""
    where = urllib.parse.urlsplit(root_of(base_url).lower())
    host = "localhost" if is_loopback(base_url) else where.hostname
    return f"{host}:{where.port}{where.path}"


def _ask(
    base_url: str, path: str, body: dict | None = None, *, key: str | None = None, timeout: float = ASK_S, text: bool = False
) -> Any:
    """The JSON a server on this computer answers, {} for an answer that is none (``text``: the answer as it is).
    ``OSError`` without an answer or with an error (``HTTPError``). ``body``: sent with POST."""
    if not is_loopback(base_url):
        raise PermissionError("only a server on this computer is asked")
    from .llm import _DIRECT  # noqa: PLC0415

    if timeout <= 0:
        raise TimeoutError
    headers = {"content-type": "application/json", **({"authorization": f"Bearer {key}"} if key else {})}
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(root_of(base_url) + path, data=data, headers=headers)
    end = time.monotonic() + timeout
    with _DIRECT.open(request, timeout=timeout) as r:
        raw = _read(r, end)
    if text:
        return raw.decode(errors="replace")
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def _read(answer: Any, end: float) -> bytes:
    """The answer, when it is there by ``end``: the limit of a connection is for each part of it."""
    raw = b""
    while (part := answer.read1(1 << 16)) and len(raw) < 1 << 22:
        raw += part
        if time.monotonic() > end:
            raise TimeoutError
    return raw


def _until(done: Callable[[], bool], end: float, step: float = 0.1) -> bool:
    while not done():
        if time.monotonic() >= end:
            return False
        time.sleep(step)
    return True


def _ollama_name(name: object) -> str:
    """``SMOL``, ``library/smol`` and ``smol`` are ``smol:latest`` to the server."""
    short = str(name).lower().removeprefix("registry.ollama.ai/").removeprefix("library/")
    return short if ":" in short.rpartition("/")[2] else f"{short}:latest"


@dataclass(frozen=True)
class Look:
    """What a server shows of one model. ``None``: it does not say."""

    loaded: bool | None = None
    open: bool | None = None  # somebody is asking it something now
    stamp: str | None = None  # changes with every request, whoever sends it
    asleep: bool = False  # it is there, but gave its memory back by itself


Note = Callable[[dict], None]  # hears what is to be undone, before the request that makes it so
_KINDS: dict[str, tuple[float, str | None]] = {}  # server -> until when it is taken for this kind of server


class Server:
    """A model server on this computer, asked until ``end`` (of ``time.monotonic``)."""

    def __init__(self, base: str, key: str | None, seconds: float):
        self.base, self.key, self.end = base, key, time.monotonic() + seconds

    def ask(self, path: str, body: dict | None = None, *, text: bool = False) -> Any:
        left = self.end - time.monotonic()
        return _ask(self.base, path, body, key=self.key, timeout=left if body is not None else min(left, ASK_S), text=text)

    def doc(self, path: str, *, sure: bool = False) -> dict:
        """GET ``path``, {} when the server does not know it. ``sure``: a server that refuses us (a wrong key) is an error."""
        try:
            doc = self.ask(path)
        except urllib.error.HTTPError as e:
            if sure and e.code in (401, 403):
                raise
            return {}
        return doc if isinstance(doc, dict) else {}

    def kind(self) -> str | None:
        """``ollama``, ``llama.cpp`` (router mode) or ``vllm`` (sleep mode): the servers that can free a model. None for
        any other one, a llama.cpp server with a single model among them: it has no such request."""
        server = _server_id(self.base)
        until, known = _KINDS.get(server, (0.0, None))
        if time.monotonic() < until:
            return known
        kind = None
        if isinstance(self.doc("/api/version").get("version"), str) and "models" in self.doc("/api/ps"):
            kind = "ollama"
        elif self.doc("/props").get("role") == "router":
            kind = "llama.cpp"
        elif isinstance(self.doc("/is_sleeping").get("is_sleeping"), bool):
            kind = "vllm"
        _KINDS[server] = (time.monotonic() + (KNOWN_S if kind else 1.0), kind)  # none: it may only be starting
        return kind

    # ------------------------------------------------------------------------------------- what is in memory
    def look(self, model: str) -> Look:
        return {"ollama": self._look_ollama, "llama.cpp": self._look_router, "vllm": self._look_vllm}[self.kind() or ""](model)

    def _look_ollama(self, model: str) -> Look:
        rows = self.doc("/api/ps", sure=True).get("models")
        if not isinstance(rows, list):
            return Look()
        for row in rows:
            if isinstance(row, dict) and _ollama_name(row.get("name")) == _ollama_name(model):
                # moves when the last open request of the model ends; before the first one ends it is another every time
                ends = row.get("expires_at")
                return Look(True, None, f"{row.get('digest')} {row.get('context_length')} {ends}" if ends else None)
        return Look(False)

    def router_state(self, model: str) -> str | None:
        """What a llama.cpp router says of ``model``: loaded, loading, sleeping, unloaded; None when it has none such."""
        return self._router_row(model)[0]

    def _router_row(self, model: str) -> tuple[str | None, str]:
        for row in self.doc("/models", sure=True).get("data") or []:
            if isinstance(row, dict) and (row.get("id") == model or model in (row.get("aliases") or ())):
                status = row.get("status")
                status = status if isinstance(status, dict) else {}  # its arguments hold a new port after every load
                return str(status.get("value") or ""), json.dumps(status.get("args"))
        return None, ""

    def _look_router(self, model: str) -> Look:
        state, args = self._router_row(model)
        if state != "loaded":
            return Look(
                {"unloaded": False, "downloaded": False}.get(state or "", True if state else None), asleep=state == "sleeping"
            )
        # never the reason that a model is loaded: another program may have unloaded it this moment
        busy, last = self.requests(f"?model={urllib.parse.quote(model, safe='')}&autoload=false")
        return Look(True, busy, None if last is None else hashlib.sha256(f"{args} {last}".encode()).hexdigest()[:16])

    def _look_vllm(self, model: str) -> Look:
        sleeps = self.doc("/is_sleeping").get("is_sleeping")
        if not isinstance(sleeps, bool):
            return Look()
        return Look(False, asleep=True) if sleeps else Look(True, self.requests("")[0])

    def requests(self, query: str) -> tuple[bool | None, str | None]:
        """Whether a request is open, and what tells the last one from those before it: from llama.cpp's slots, else the
        counters for monitoring. None where the server shows neither."""
        with contextlib.suppress(urllib.error.HTTPError):
            slots = self.ask(f"/slots{query}")
            if isinstance(slots, list) and slots and all(isinstance(s, dict) and "is_processing" in s for s in slots):
                last = [s.get("id_task") for s in slots]
                known = any(isinstance(n, int) and n >= 0 for n in last)
                return any(s["is_processing"] for s in slots), f"slots {last}" if known else None
        with contextlib.suppress(urllib.error.HTTPError):
            text = self.ask(f"/metrics{query}", text=True)
            now_, ever = (_counters(text, names) for names in (_NOW, _EVER))
            if now_:
                return any(now_.values()), f"counters {sorted(ever.items())}" if ever else None
        return None, None

    def idle(self, model: str, seen: Look) -> bool | None:
        """Whether nobody asks ``model`` anything, looked at for a moment; None when the server does not show it."""
        if self.kind() == "ollama":  # it does not list its requests. An empty one of our own ends at once, and
            self.ask("/api/generate", {"model": model, "stream": False})  # moves the time only if it was the last open one

            def moved() -> bool:
                at = self.look(model)
                return bool(at.loaded) and at.stamp != seen.stamp and self.look(model).stamp == at.stamp

            return None if seen.stamp is None else _until(moved, min(self.end, time.monotonic() + OWN_S), 0.01)
        if seen.open is None:
            return None
        time.sleep(QUIET_S)
        again = self.look(model)
        return again.open is False and seen.open is False and again.stamp == seen.stamp

    # ----------------------------------------------------------------------------------------- free and wake
    def wakes_itself(self) -> bool:
        """Whether a model that was freed is there again for anybody who asks."""
        return self.kind() == "ollama" or (self.kind() == "llama.cpp" and self.doc("/props").get("models_autoload") is True)

    def free(self, model: str, note: Note) -> str:
        """Ask for ``model`` to go; why it did not, or ""."""
        kind = self.kind()
        if kind == "ollama":
            self.ask("/api/generate", {"model": model, "keep_alive": 0, "stream": False})
        elif kind == "llama.cpp":
            if not self.wakes_itself():
                note({"how": "llama.cpp", "model": model})
            self.ask("/models/unload", {"model": model})
        else:
            note({"how": "vllm"})
            self.ask("/sleep?level=1", {})

        def gone() -> bool:
            try:
                return self.look(model).loaded is False
            except (TimeoutError, urllib.error.URLError) as e:  # Ollama answers nothing until the card has its memory back
                if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
                    return False
                raise

        return "" if _until(gone, self.end) else STILL

    def wake(self, undo: dict) -> bool | None:
        """Undo what freeing the model did. True when nothing is left to undo, False when the server said no, None when
        it gave no answer."""
        try:
            if undo.get("how") == "vllm":
                self.ask("/wake_up", {})
            elif undo.get("how") == "llama.cpp":
                model = str(undo.get("model"))
                self.ask("/models/load", {"model": model})
                _until(lambda: self.router_state(model) != "loading", self.end)
        except urllib.error.HTTPError as e:
            # awake already, or another server by now. Not when the key is missing or the server has no time: tried again
            return e.code < 500 and e.code not in (401, 403, 408, 429)
        except Exception:  # noqa: BLE001 - whatever answers there: the question itself will tell
            return None
        return True


_NOW = ("requests_processing", "requests_deferred", "num_requests_running", "num_requests_waiting")
_EVER = ("prompt_tokens_total", "tokens_predicted_total")


def _counters(text: str, names: tuple[str, ...]) -> dict[str, float]:
    """The sums of the counters ``names`` in a page for monitoring (``llamacpp:requests_processing 0``)."""
    out: dict[str, float] = {}
    for name, value in re.findall(r"^\w+:(\w+)(?:\{.*\})?\s+([0-9.eE+-]+)\s*$", text, re.M):
        if name in names:
            with contextlib.suppress(ValueError):
                out[name] = out.get(name, 0.0) + float(value)
    return out


# ---------------------------------------------------------------------------------- a tunnel to another computer
TUNNELS = ("ssh", "sshd", "sshd-session", "autossh", "plink", "socat", "stunnel", "kubectl", "cloudflared", "tailscaled")


def tunnelled(base_url: str) -> bool:
    """Whether the program that listens at this local address passes everything on (``ssh -L``). Only where the system
    shows it: Linux and macOS, and only programs of this user."""
    try:
        parts = urllib.parse.urlsplit(base_url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        names = (
            _listeners(port) if sys.platform.startswith("linux") else _listeners_lsof(port) if sys.platform == "darwin" else []
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return any(n in TUNNELS for n in names)


def _listeners(port: int, proc: Path = Path("/proc")) -> list[str]:
    """The names of the programs that listen on ``port`` (Linux)."""
    sockets = set()
    for table in ("tcp", "tcp6"):
        with contextlib.suppress(OSError):
            for line in (proc / "net" / table).read_text(encoding="ascii", errors="replace").splitlines()[1:]:
                f = line.split()
                if len(f) > 9 and f[3] == "0A" and int(f[1].rpartition(":")[2], 16) == port:
                    sockets.add(f"socket:[{f[9]}]")
    names = []
    for p in proc.iterdir() if sockets else ():
        with contextlib.suppress(OSError):  # another user's, or it has just ended
            if p.name.isdigit() and any(os.readlink(fd) in sockets for fd in (p / "fd").iterdir()):
                names.append((p / "comm").read_text(encoding="utf-8", errors="replace").strip())
    return names


def _listeners_lsof(port: int) -> list[str]:
    said = subprocess.run(
        ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fc"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=ASK_S,
        check=False,
    )
    return [line[1:] for line in said.stdout.splitlines() if line.startswith("c")]


# ----------------------------------------------------------------------------------------------- free one model
def free(
    cfg: dict[str, Any],
    note: Note = lambda undo: None,
    *,
    mine: str | None = None,
    seconds: float | None = None,
    last: bool = False,
) -> dict[str, Any]:
    """Ask the server of ``cfg`` (openai-compatible: ``base_url``, ``model``) to let go of its model: ``{model, released,
    how, why}``. ``mine``: what the server showed after the last question of Rushes, when Rushes loaded the model. ``note``
    hears what has to be undone afterwards, when the server does not take the model back by itself, before it is asked.
    ``last``: the run is over, so nothing is put to sleep that would be woken at once. Never raises, never stops a server."""
    base, model = str(cfg.get("base_url") or ""), str(cfg.get("model") or "")
    row: dict[str, Any] = {"model": model, "released": False, "how": None, "why": ""}
    if not is_loopback(base):
        return row | {"why": FAR}
    if cfg.get("release", "auto") == "off":
        return row | {"why": "llm.release = off"}
    if tunnelled(base):
        return row | {"why": TUNNEL}
    try:
        server = Server(base, _key(cfg), FREE_S if seconds is None else seconds)
        if how := server.kind():
            row["how"] = how
            why = _free_known(server, model, note, mine, cfg.get("release") == "always", last)
        elif url := str(cfg.get("release_url") or ""):
            row["how"] = "url"
            why = "" if is_loopback(url) else "llm.release_url is not on this computer"
            if not why and tunnelled(url):
                why = TUNNEL
            why = why or (OPEN if server.requests("")[0] else "")
            if not why:
                _post(url, server.end - time.monotonic())
        elif cmd := [str(x) for x in cfg.get("release_cmd") or []]:
            row["how"] = "cmd"
            why = OPEN if server.requests("")[0] else _command(cmd, server.end - time.monotonic())
        else:
            server.doc("/props", sure=True)  # a server that refuses us does not say what it is
            why = "this server has no request for it"
    except urllib.error.HTTPError as e:
        why = f"the server did not do it (HTTP {e.code})"
    except TimeoutError:
        why = LATE
    except urllib.error.URLError as e:
        why = LATE if isinstance(e.reason, TimeoutError) else GONE
    except Exception as e:  # noqa: BLE001 - freeing memory never costs a run; the text could hold the command
        why = f"it did not work ({type(e).__name__})"
    return row | {"released": not why, "why": why}


def _free_known(server: Server, model: str, note: Note, mine: str | None, always: bool, last: bool) -> str:
    seen = server.look(model)
    if seen.asleep:
        return ASLEEP
    if seen.loaded is not True:
        return ABSENT if seen.loaded is False else "the server does not know this model"
    if not server.wakes_itself():
        if not always:
            return NO_WAKE
        if last:
            return OVER
    if seen.open:
        return OPEN
    ours = mine is not None and seen.stamp == mine
    if not ours and not always:
        return UNSURE if seen.stamp is None else FOREIGN
    # an empty request could load another program's model anew, with settings of its own: only our own is asked one
    idle = server.idle(model, seen) if ours or server.kind() != "ollama" else None
    if idle is False:
        return OPEN
    if idle is None and not always:
        return UNSURE
    return server.free(model, note)


def _command(cmd: list[str], timeout: float) -> str:
    quiet = subprocess.DEVNULL  # no pipe: a program it leaves in the background would keep that open
    code = subprocess.run(cmd, stdin=quiet, stdout=quiet, stderr=quiet, timeout=timeout, check=False).returncode
    return f"llm.release_cmd ended with {code}" if code else ""


def _post(url: str, timeout: float) -> None:
    from .llm import _DIRECT  # noqa: PLC0415

    end = time.monotonic() + timeout
    with _DIRECT.open(urllib.request.Request(url, data=b""), timeout=timeout) as r:
        _read(r, end)


# --------------------------------------------------------------------------------------- who uses which server
def _file(base_url: str, end: str) -> Path:
    name = hashlib.sha256(_server_id(base_url).encode()).hexdigest()[:16]
    return lease.lease_dir() / f"llm-{name}{end}"


@contextlib.contextmanager
def _gate(base_url: str, wait: float | None = None) -> Generator[int | None]:
    """One Rushes process at a time frees, wakes or begins to use the model of a server. Yields the open file, which
    holds what is to be undone and which models Rushes loaded; None when there can be none (then nothing is freed either)."""
    fd, path = None, _file(base_url, ".lock")
    try:
        lease._private_dir(lease.lease_dir())  # noqa: SLF001
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        wait = GATE_S if wait is None else wait
        wait = wait if time.monotonic() >= _AGAIN.get(str(path), 0.0) else min(wait, 1.0)
        locked = _until(lambda: _try_lock(fd), time.monotonic() + wait, 0.02)
        if not locked:  # held for very long, or a file system that knows no locks
            _AGAIN[str(path)] = time.monotonic() + AGAIN_S
    except OSError:
        locked = False
    try:
        yield fd if locked else None
    finally:
        if fd is not None:
            if locked:
                _unlock(fd)
            os.close(fd)


def _rows(fd: int) -> list[dict]:
    """``{how, ...}``: to be undone. ``{mine, stamp}``: a model that Rushes loaded, and what the server showed after the
    last question of Rushes."""
    os.lseek(fd, 1, 0)  # byte 0 is the Windows lock region
    return _parsed(os.read(fd, 1 << 16))


def _parsed(text: bytes) -> list[dict]:
    try:
        rows, _ = json.JSONDecoder().raw_decode(text.decode() or "[]")  # an old tail may follow: `_write` was cut off there
    except (ValueError, RecursionError):  # damaged: nobody knows any more what was due
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _unlocked(path: Path) -> list[dict]:
    """The same without the lock, for a look."""
    with contextlib.suppress(OSError):
        for _ in range(5):
            with open(path, "rb") as f:
                f.seek(1)
                text = f.read(1 << 16)
            if not text or (rows := _parsed(text)):
                return rows if text else []
            time.sleep(0.005)  # it is being written
    return []


def _write(fd: int, rows: list[dict]) -> None:
    text = json.dumps(rows).encode() if rows else b""
    os.lseek(fd, 1, 0)
    os.write(fd, text)
    os.ftruncate(fd, 1 + len(text))  # afterwards: who reads without the lock never finds it empty


def _one_name(base_url: str, model: str) -> str:
    """The name a model is noted by: two names of one model are one to Ollama."""
    return _ollama_name(model) if _KINDS.get(_server_id(base_url), (0.0, None))[1] == "ollama" else model


def _mine(fd: int, model: str) -> str | None:
    return next((str(r.get("stamp") or "") for r in _rows(fd) if r.get("mine") == model), None)


def _set_mine(fd: int, model: str, stamp: str | None) -> None:
    """``stamp`` None: the model is not Rushes' own (any more)."""
    old = _rows(fd)
    rows = [r for r in old if r.get("mine") != model]
    if stamp is not None:
        kept = [r for r in rows if "mine" in r][-15:]
        rows = [*(r for r in rows if "mine" not in r), *kept, {"mine": model, "stamp": stamp}]
    if rows != old:
        _write(fd, rows)


_AGAIN: dict[str, float] = {}  # a file of `_file` -> until when nobody waits for it again


def reset() -> None:
    """Forget what this process knows of the servers (tests)."""
    _KINDS.clear()
    _AGAIN.clear()
    _FAR.clear()


def _awake(fd: int, base_url: str, key: str | None, timeout: float, of: Callable[[dict], bool] = lambda row: True) -> None:
    """Undo what is due (``of``: only these rows). One that hangs is waited for once: the questions behind the first one
    go on without it."""
    me = str(_file(base_url, ""))
    if time.monotonic() >= _AGAIN.get(me, 0.0) and (due := [r for r in _rows(fd) if "how" in r and of(r)]):
        said = [Server(base_url, key, timeout).wake(r) for r in due]
        done = [r for r, s in zip(due, said, strict=True) if s]
        _write(fd, [r for r in _rows(fd) if r not in done])
        if None in said:
            _AGAIN[me] = time.monotonic() + AGAIN_S


def _lock_file(path: Path) -> int | None:
    with contextlib.suppress(OSError):
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        _try_lock(fd)
        return fd
    return None


def _drop_file(fd: int | None, path: Path) -> None:
    if fd is not None:
        _unlock(fd)
        os.close(fd)
        with contextlib.suppress(OSError):
            path.unlink()


class Hold:
    """While it lasts, no other Rushes process frees the model of this server. Taking it wakes a model that Rushes put
    to sleep."""

    def __init__(self, base_url: str, key: str | None = None):
        self.fd: int | None = None
        self.path = _file(base_url, f".{os.getpid()}-{secrets.token_hex(4)}.use")
        # a wake-up is worth a long wait. Freeing never takes longer than its limit, unless that run was paused meanwhile
        due = any("how" in r for r in _unlocked(_file(base_url, ".lock")))
        with _gate(base_url, None if due else min(GATE_S, FREE_S + 2.0)) as gate:
            if gate is None:
                return
            self.fd = _lock_file(self.path)
            with contextlib.suppress(OSError):  # a full disk: it stays due, and the question is asked all the same
                _awake(gate, base_url, key, LOAD_S)

    def drop(self) -> None:
        fd, self.fd = self.fd, None
        _drop_file(fd, self.path)


def _others(base_url: str, kind: str = ".*.use", but: Path | None = None) -> bool:
    """Whether a Rushes process uses this server now. Called behind the gate, where nobody can begin to."""
    for p in lease.lease_dir().glob(_file(base_url, kind).name):
        if p == but:
            continue
        try:
            fd = os.open(p, os.O_RDWR)
        except OSError:
            continue
        try:
            if not _try_lock(fd):
                return True
            _unlock(fd)
        finally:
            os.close(fd)
        with contextlib.suppress(OSError):  # its process ended without a word
            p.unlink()
    return False


class Asking:
    """The questions of one asker to one model, from the first that is open to the last. Before it and after it the server
    is looked at: was the model there, and did anybody else ask it something since Rushes last did?"""

    def __init__(self, base_url: str, model: str, key: str | None):
        self.base, self.model, self.key = base_url, model, key
        self.fd: int | None = None
        self.before: str | None = None
        self.looked = False
        from .llm import is_down  # noqa: PLC0415

        with contextlib.suppress(Exception), _gate(base_url, ASK_S) as gate:  # the question itself will tell what is wrong
            if gate is None:
                return
            if is_down(base_url):  # nobody was there a moment ago. Should the question be answered, nobody saw what was there
                _set_mine(gate, _one_name(base_url, model), None)
                return
            server = Server(base_url, key, LOOK_S)
            if server.kind() not in ("ollama", "llama.cpp"):  # vLLM has its model from the start: never Rushes' own
                return
            self.model = model = _one_name(base_url, model)
            self.any = f"-{hashlib.sha256(model.encode()).hexdigest()[:8]}.*.ask"
            self.path = _file(base_url, self.any.replace("*", f"{os.getpid()}-{secrets.token_hex(4)}"))
            self.fd = _lock_file(self.path)
            seen = server.look(model)
            others = _others(base_url, self.any, self.path)  # their questions count as ours, and the last one looks
            if seen.loaded is False:
                _set_mine(gate, model, "")  # loaded by this question
            elif not others and (seen.open or seen.stamp is None or _mine(gate, model) != seen.stamp):
                _set_mine(gate, model, None)
            self.before, self.looked = seen.stamp, True

    def done(self) -> None:
        if self.fd is None:
            return
        with contextlib.suppress(Exception), _gate(self.base, ASK_S) as gate:
            if gate is not None:
                # of several that ask at once the last one looks, when the questions of all are over
                if not _others(self.base, self.any, self.path) and _mine(gate, self.model) is not None:
                    stamp = None
                    with contextlib.suppress(Exception):
                        stamp = self._stamp() if self.looked else None
                    _set_mine(gate, self.model, stamp)
                self._drop()  # behind the gate, so that one of them is the last
        self._drop()

    def _drop(self) -> None:
        fd, self.fd = self.fd, None
        _drop_file(fd, self.path)

    def _stamp(self) -> str | None:
        """What the server shows once our question is over; None when somebody else's is still open, or was a moment ago."""
        server = Server(self.base, self.key, LOOK_S)
        seen = Look()
        end = time.monotonic() + OWN_S  # a server ends a request a moment after its answer
        while True:
            began, last, seen = time.monotonic(), seen, server.look(self.model)
            if seen.loaded is False:
                return None
            over = seen.stamp not in (None, self.before) and not seen.open
            if over and seen.stamp == last.stamp:
                return seen.stamp
            if over and began < end:  # a slow server gets its second look all the same
                time.sleep(0.01)
                continue
            unknown = seen.stamp is None and seen.open is None  # it never shows it
            if unknown or time.monotonic() >= end:  # our question changed nothing (it was refused), or another one is still open
                return seen.stamp if seen.stamp == self.before and not seen.open else None
            time.sleep(0.01)


def wake_left(group: int, wait: float = 2.0) -> None:
    """Wake what a run put to sleep, for the program that paused or ended it (``group``: its process group). A run that is
    killed or paused cannot do it, and other programs would find the server asleep. The request is out when this returns,
    or ``wait`` seconds are over; the server may take longer to load its model. Never raises."""
    due: dict[tuple[str, str], list[dict]] = {}
    with contextlib.suppress(OSError):
        for path in lease.lease_dir().glob("llm-*.lock"):
            for r in _unlocked(path):
                if "how" in r and r.get("group") == group:
                    due.setdefault((str(r.get("base")), str(r.get("key") or "")), []).append(r)

    def wake(base: str, env: str, rows: list[dict]) -> None:
        with contextlib.suppress(Exception):
            key = os.environ.get(env) if env else None
            with _gate(base, 1.0) as gate:
                if gate is not None:
                    _awake(gate, base, key, LOAD_S, lambda r: r.get("group") == group)
                else:  # paused while it held the gate: what is due stays on file, and waking twice does no harm
                    for r in rows:
                        Server(base, key, LOAD_S).wake(r)

    threads = [threading.Thread(target=wake, args=(*k, rows), name="rushes-llm-wake", daemon=True) for k, rows in due.items()]
    for t in threads:
        t.start()
    end = time.monotonic() + wait
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))


# ------------------------------------------------------------------------------------------------------ a run
def available_mib() -> int | None:
    """``MemAvailable`` of this computer in MiB, None where the system does not say."""
    from .hardware import PROC_MEMINFO  # noqa: PLC0415

    try:
        for line in Path(PROC_MEMINFO).read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def _settled(until: float) -> int | None:
    """The available memory once it no longer grows, at the latest ``until``: a server answers before all of it is back."""
    best = available_mib()
    if best is None:
        return None
    end = min(until, time.monotonic() + SETTLE_S)
    quiet = time.monotonic() + 0.5
    while time.monotonic() < min(end, quiet):
        time.sleep(0.1)
        mem = available_mib() or 0
        if mem > best + 16:
            best, quiet = mem, time.monotonic() + 0.5
    return available_mib()


def asks(ctx: Ctx, stages: dict[str, Stage], name: str) -> bool:
    """Whether the step ``name`` may ask a model: it reads the ``[llm]`` settings, and is on."""
    from .job_report import STAGE_JOBS  # noqa: PLC0415
    from .pipeline import stage_enabled  # noqa: PLC0415
    from .wake import asks as woken_for  # noqa: PLC0415

    st = stages[name]
    if not any(r == "llm" or r.startswith("llm.") for r in st.reads):
        return False
    if name in STAGE_JOBS:
        return woken_for(ctx, name) and any(local(ctx, job) for job in STAGE_JOBS[name])
    off = ctx.p("llm.provider", "auto") == "none" or name in (ctx.p("stages.skip") or [])
    return not off and stage_enabled(ctx, st) and bool(ctx.p(f"{name}.llm", True))


def local(ctx: Ctx, job: str) -> bool:
    """Whether the AI job ``job`` may ask a model on this computer: always, unless ``llm.routing`` leaves it to others."""
    from .roles import order  # noqa: PLC0415

    cfg = ctx.profile.section("llm")
    return not cfg.get("routing") or bool({"local", "openai-compatible"} & set(order({**cfg, "job": job})))


@contextlib.contextmanager
def _harmless() -> Generator[None]:
    """Whatever goes wrong here is said and costs the run nothing."""
    try:
        yield
    except Exception as e:  # noqa: BLE001
        log(f"llm: freeing the local model did not work ({type(e).__name__}); the run goes on")


class Row:
    """Runs one after the other, or a run with a question after its last step. While ``more`` is set another one is to
    come: a run that ends frees nothing, and the next one finds the model there."""

    def __init__(self, outer: Row | None):
        self.outer = outer
        self.last: Run | None = outer.last if outer else None
        self.wanted = True

    @property
    def more(self) -> bool:
        return self.wanted or (self.outer is not None and self.outer.more)

    @more.setter
    def more(self, on: bool) -> None:
        self.wanted = on


_ROW: ContextVar[Row | None] = ContextVar("rushes_llm_row", default=None)


@contextlib.contextmanager
def in_a_row() -> Generator[Row]:
    """Runs that follow each other: the model is freed once, after the last one (``Row.more``), however it ends."""
    row = Row(_ROW.get())
    token = _ROW.set(row)
    whole = False
    try:
        yield row
        whole = True
    finally:
        _ROW.reset(token)
        row.wanted = False
        if row.last is not None:
            if row.outer is not None and row.outer.more:
                row.outer.last = row.last
            else:
                if whole:
                    row.last.end()
                if row.last.ctx._shared.get("llm_release") is not row.last:  # its own end left everything to this one
                    row.last.close()


class Run:
    """The model servers one run asks, and the steps that may still ask them."""

    def __init__(self, ctx: Ctx, waiting: Iterable[str]):
        self.ctx = ctx
        self.waiting = set(waiting)
        self._woken: dict[Model, dict[str, Any]] = {}
        self._decided: dict[str, set[str]] = {}  # model names already considered on each server
        self._recorded: list[dict[str, Any]] = []
        self.busy = 0
        self.said = False
        self.closed = False
        self.row: Row | None = None
        self.id = secrets.token_hex(8)
        self._lock = threading.RLock()  # never kept while a server is asked anything
        self._taking = threading.Lock()  # one hold at a time; never taken inside ``_lock``
        self._used: dict[tuple[str, str], dict[str, Any]] = {}
        self._holds: dict[str, Hold] = {}
        self._undo: dict[str, dict[str, Any]] = {}  # base URL -> settings of a server to wake at the end
        self._asking: dict[str, tuple[int, Asking]] = {}  # base URL and model -> its open questions

    @contextlib.contextmanager
    def using(self, cfg: dict[str, Any]) -> Generator[None]:
        """A question to the server of ``cfg`` is going on."""
        with self._lock:
            self.busy += 1
            key = (_server_id(cfg["base_url"]), str(cfg.get("model") or ""))
            self._used.pop(key, None)  # replacing an entry would keep its first position
            self._used[key] = self.own(cfg)
        try:
            self._take(cfg["base_url"], cfg, lambda: True)
            with self.question(cfg):
                yield
        finally:
            with self._lock:
                self.busy -= 1

    @contextlib.contextmanager
    def question(self, cfg: dict[str, Any]) -> Generator[None]:
        """The server is looked at before the first and after the last of the questions that are open at once."""
        base, model = cfg["base_url"], str(cfg.get("model") or "")
        if cfg.get("release", self.ctx.p("llm.release")) == "off" or not _here(base):
            yield
            return
        me = f"{_server_id(base)} {model}"
        with self._taking:
            n, asking = self._asking.get(me) or (0, Asking(base, model, _key(cfg)))
            self._asking[me] = (n + 1, asking)
        try:
            yield
        finally:
            with self._taking:
                n, asking = self._asking.pop(me)
                if n > 1:
                    self._asking[me] = (n - 1, asking)
                else:
                    asking.done()

    def waking(self, model: Model, cfg: dict[str, Any]) -> None:
        with self._lock, model.changed:
            self._woken.pop(model, None)
            self._woken[model] = self.own(cfg)
            model.unwanted = None

    def hold(self, model: Model) -> None:
        """Keep other runs from freeing ``model`` (a ``wake.Model``) from the moment this run loads it."""
        self._take(model.base, model.cfg, lambda: model in self._woken)

    def _take(self, base: str, cfg: dict[str, Any], wanted: Callable[[], bool]) -> None:
        """Waking a model can take minutes: no step that ends, and no Ctrl-C, waits for ``_lock`` meanwhile."""
        if not is_loopback(base):
            return
        server = _server_id(base)
        with self._taking:
            with self._lock:
                if server in self._holds or self.closed or not wanted():
                    return
            hold = Hold(base, _key(cfg))
            with self._lock:
                if hold.fd is not None and not self.closed and wanted():
                    self._holds[server] = hold
                    return
            hold.drop()

    @property
    def _more(self) -> bool:
        return self.row is not None and self.row.more

    def after(self, stage: str) -> None:
        """``stage`` is over. When no step that asks is left the models are freed, before a step that waits for this one
        starts. The other steps go on meanwhile."""
        with _harmless():
            with self._lock:
                self.waiting.discard(stage)
                targets = [] if self.waiting or self.busy or self._more else self._targets()
            self._free(stage, targets)

    def end(self) -> None:
        """No step runs any more: a run that failed before its last question frees its model too."""
        with _harmless():
            with self._lock:
                self.waiting.clear()
                targets = [] if self._more else self._targets()
            self._free(None, targets)

    def own(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """``cfg`` with what this run's profile says about freeing a model, as it is now."""
        mine = {k: self.ctx.p(f"llm.{k}") for k in KEYS}
        return cfg | {k: v for k, v in mine.items() if v is not None}

    def _targets(self) -> list[dict[str, Any]]:
        # Only after a question do we know whether the server uses Ollama names.
        targets = {}
        for cfg in self._used.values():
            base, name = cfg["base_url"], str(cfg.get("model") or "")
            targets[_server_id(base), _one_name(base, name)] = cfg
        self._used.clear()
        loading = {_server_id(m.base) for m in self._woken if m.still_loading(self)}
        # A wake counts only if no clip asked the model a question. The last such wake wins.
        for model in reversed(list(self._woken)):
            server = _server_id(model.base)
            if server in loading:
                continue
            owner = self._woken.pop(model)
            if model.state == "ready" and model.name:
                name = _one_name(model.base, model.name)
                if not any(_one_name(model.base, old) == name for old in self._decided.get(server, ())):
                    targets.setdefault((server, name), _settings(owner, model.base, model.name))
        ready = []
        for (server, _), cfg in targets.items():
            name = str(cfg.get("model") or "")
            if server in loading and cfg.get("release") != "off":
                self._used[server, name] = cfg  # freeing it now could let the wake load it again
            else:
                self._decided.setdefault(server, set()).add(name)
                ready.append(cfg)
        return ready

    def late(self, model: Model) -> None:
        """``model`` finished loading, or did not, after the last question that could have used it."""
        with _harmless():
            with self._lock:
                if self.busy or self.waiting or self._more or model not in self._woken:
                    return
                targets = self._targets()
                if not targets and not self._woken:
                    self._drop_holds()
            self._free(None, targets)
            if self.closed or self.ctx._shared.get("llm_release") is None:  # the last pass of the run is over
                self._undo_mine()

    def _drop_holds(self) -> None:
        for hold in self._holds.values():
            hold.drop()
        self._holds.clear()

    def _free(self, stage: str | None, targets: list[dict[str, Any]], seconds: float | None = None, last: bool = False) -> None:
        """Outside ``_lock``: a server that hangs is waited for by nobody but the step that is over, for ``seconds``."""
        if not targets:
            return
        t0, before = time.monotonic(), available_mib()
        end = t0 + (FREE_S if seconds is None else seconds)
        rows = [self._free_one(cfg, end, last) for cfg in targets]
        done = [r for r in rows if r["released"]]
        after = _settled(end) if done else before
        doc = {"at": now(), "after": stage, "secs": round(time.monotonic() - t0, 1)}
        freed = None if before is None or after is None else after - before
        doc |= {"before_mib": before, "after_mib": after, "freed_mib": freed}
        with self._lock:
            if not self.closed:  # the run folder may belong to the next run by now
                self._recorded.extend(rows)
                doc |= {"models": self._recorded.copy(), "released": any(r["released"] for r in self._recorded)}
                _record(self.ctx, doc)
        for r in done:
            more = f", {freed / 1024:.1f} GB more memory is free" if freed and freed >= 100 and r is done[-1] else ""
            log(f"llm: the local model {r['model']} is out of memory after the last question ({r['how']}{more})")
        for r in rows:
            if not r["released"] and r["why"] not in QUIET and not self.said:
                self.said = True
                log(f"llm: the local model {r['model']} stays in memory: {r['why']} ({HELP})")

    def _free_one(self, cfg: dict[str, Any], end: float, last: bool) -> dict[str, Any]:
        from .llm import Provider  # noqa: PLC0415

        base, model = cfg["base_url"], str(cfg.get("model") or "")
        provider = Provider(cfg)
        server = _server_id(base)
        with self._lock:
            hold = self._holds.pop(server, None)
            names = self._decided[server].copy()
        if not is_loopback(base) or cfg.get("release") == "off":
            if hold:
                hold.drop()
            return provider.release()  # says why not, and asks nobody
        with _gate(base, max(0.0, end - time.monotonic())) as gate:
            if hold:
                hold.drop()
            if gate is None or _others(base):
                why = BUSY if gate is not None else f"nothing can be locked in {lease.lease_dir()}"
                return {"model": model, "released": False, "how": None, "why": why}
            if _KINDS.get(server, (0.0, None))[1] is None and any(
                other != model and _ollama_name(other) == _ollama_name(model) for other in names
            ):
                why = "Rushes cannot tell whether these names refer to the same model"
                return {"model": model, "released": False, "how": None, "why": why}

            def note(undo: dict) -> None:  # on file before the server is asked: this process may end any moment
                with self._lock:
                    self._undo[base] = cfg
                due = {**undo, "by": self.id, "group": _group(), "base": base, "key": cfg.get("api_key_env")}
                _write(gate, [*_rows(gate), due])

            own = _one_name(base, model)
            row = provider.release(note, mine=_mine(gate, own), seconds=end - time.monotonic(), last=last)
            if row["released"]:
                _set_mine(gate, own, None)
            return row

    def stopping(self) -> None:
        """The run was stopped, and its steps may take a while to end. Whoever finds the server asleep is not to wait for
        that, and the studio may end this process first."""
        threading.Thread(target=self._undo_mine, name="rushes-llm-wake", daemon=True).start()

    def close(self) -> None:
        """The run is over, also an interrupted one: that one frees what it loaded, and a server that waits to be woken
        is woken, for whoever asks next."""
        with _harmless():
            if self._more:
                return
            with self._lock:
                targets = [] if self.busy or self.closed else self._targets()
            self._free(None, targets, STOP_S, last=True)
            with self._lock:
                self.closed = True
                self._drop_holds()
            self._undo_mine()

    def _undo_mine(self) -> None:
        """Only what this run did: another one that put the model to sleep since needs the memory now."""
        with _harmless():
            with self._lock:
                due = dict(self._undo)
            for base, cfg in due.items():  # twice at once when the run was stopped: the second one waits, and finds it done
                with _gate(base) as gate:
                    if gate is not None:
                        _awake(gate, base, _key(cfg), UNDO_S, lambda r: r.get("by") == self.id)
                with self._lock:
                    self._undo.pop(base, None)


def _group() -> int:
    """What the studio knows a run by: its process group, on Windows its process."""
    return os.getpgrp() if hasattr(os, "getpgrp") else os.getpid()


_FAR: dict[str, tuple[float, bool]] = {}  # base URL -> until when what `tunnelled` found is not looked at again


def _here(base_url: str) -> bool:
    if not is_loopback(base_url):
        return False
    until, far = _FAR.get(base_url, (0.0, False))
    if time.monotonic() >= until:
        far = tunnelled(base_url)
        _FAR[base_url] = (time.monotonic() + KNOWN_S, far)
    return not far


def _key(cfg: dict[str, Any]) -> str | None:
    from .llm import api_key  # noqa: PLC0415

    return api_key(cfg)


def _settings(cfg: dict[str, Any], base: str, model: str) -> dict[str, Any]:
    kept = {k: cfg[k] for k in ("api_key_env", *KEYS) if k in cfg}
    return {**kept, "provider": "openai-compatible", "base_url": base.rstrip("/"), "model": model}


def _record(ctx: Ctx, doc: dict[str, Any]) -> None:
    from . import pipeline  # noqa: PLC0415

    with pipeline.STATE_LOCK:
        state = pipeline.load_state(ctx)
        state["llm_release"] = doc
        pipeline.write_artifact(pipeline.state_path(ctx), "state", state)


def open_run(ctx: Ctx, waiting: Iterable[str]) -> Run:
    """The run's own view of its model servers. ``waiting``: the steps of it that may ask."""
    row = _ROW.get()
    before: Run | None = ctx._shared.get("llm_release") or (row.last if row is not None else None)
    run = ctx._shared["llm_release"] = Run(ctx, waiting)
    if before is not None and not before.closed:
        # the second pass of a run (a QA repair), or the next one in a row: one holder, and what is to be woken is woken
        # once, at the end
        run.id, run._lock, run._taking, run.said = before.id, before._lock, before._taking, before.said
        run._holds, run._undo, run._used, run._asking = before._holds, before._undo, before._used, before._asking
        run._woken = before._woken
    if row is not None:
        run.row, row.last = row, run
    ctx._shared.setdefault("cancel_hooks", set()).add(run.stopping)
    return run


def close_run(ctx: Ctx) -> None:
    run: Run | None = ctx._shared.pop("llm_release", None)
    if run is not None:
        run.close()


def rouse(cfg: dict[str, Any], base_url: str) -> None:
    """Wake the model at ``base_url`` if Rushes put it to sleep, before anything is asked of it."""
    if is_loopback(base_url):
        Hold(base_url, _key(cfg)).drop()


@contextlib.contextmanager
def question(cfg: dict[str, Any], base_url: str, model: str, run: Run | None) -> Generator[None]:
    """A question to ``model`` that ``run``, or nobody, frees again: what the server shows of it is noted."""
    if run is not None:
        with run.question(_settings(cfg, base_url, model)):
            yield
        return
    asking = Asking(base_url, model, _key(cfg)) if cfg.get("release") != "off" and _here(base_url) else None
    try:
        yield
    finally:
        if asking is not None:
            asking.done()


@contextlib.contextmanager
def using(cfg: dict[str, Any], base_url: str, model: str) -> Generator[None]:
    """A question to ``model`` at ``base_url`` is going on: by a step of a run, or by anything else in Rushes."""
    from .disclosure import current  # noqa: PLC0415

    ctx = current()
    run: Run | None = ctx._shared.get("llm_release") if ctx is not None else None
    if run is not None:
        with run.using(_settings(cfg, base_url, model)):
            yield
        return
    hold = Hold(base_url, _key(cfg)) if is_loopback(base_url) else None
    try:
        with question(cfg, base_url, model, None):
            yield
    finally:
        if hold is not None:
            hold.drop()
