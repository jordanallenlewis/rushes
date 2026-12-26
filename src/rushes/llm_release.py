"""Free the memory of a local model once a run has asked its last question (#462).

A local model server keeps its model in memory after the last answer, on a small machine memory that other steps would
work with. After the last step of a run that asks a model, the server is asked to let go of it. The
server itself is never stopped, and one on another computer is never asked. What to ask is told by what the server
answers: Ollama (``keep_alive: 0``), llama.cpp in router mode (``POST /models/unload``), vLLM in sleep mode
(``POST /sleep``), else ``llm.release_url`` or ``llm.release_cmd``.

Two of them do not take their model back by themselves: vLLM sleeps until ``/wake_up``, and a llama.cpp router started
with ``--no-models-autoload`` until ``/models/load``. Rushes undoes that when the run is over, or before the next question
of any Rushes process. That it is due is kept in a file, so it also happens after a crash.

Several Rushes processes can use one server. Each holds a lock file while it does, and only the last one frees the model.

When a model is in memory changes no result, so this module re-keys no stage (``rushes.cache``).

Invariants:
- The model goes after the last step that asks, before a step that waits for that one starts. Test: tests/test_llm_release.py::test_the_model_is_gone_before_the_next_step
- With only the plan asking, the matte, skin and blur steps have the memory. Test: tests/test_llm_release.py::test_in_the_real_order_the_frame_steps_have_the_memory_when_only_the_plan_asks
- A server on another computer is never asked. Test: tests/test_llm_release.py::test_another_computer_is_never_asked
- A model that another run still uses stays. Test: tests/test_llm_release.py::test_the_last_of_two_runs_frees_the_model
- What was put to sleep is awake again after the run. Test: tests/test_llm_release.py::test_a_sleeping_engine_is_awake_after_the_run
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Generator, Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import lease
from .cache import _try_lock, _unlock
from .util import is_loopback, log, now

if TYPE_CHECKING:
    from .pipeline import Ctx, Stage

ASK_S = 5.0  # for a server on this computer to say what it is
FREE_S = 30.0  # for it to let go of a model
LOAD_S = 120.0  # for a model to come back before a question
UNDO_S = 10.0  # the same at the end of a run: it goes on without us
GATE_S = 60.0  # to wait for another Rushes process that is freeing or waking the model
SETTLE_S = 5.0  # for the freed memory to show; no longer than it keeps growing
AGAIN_S = 60.0  # after one wait in vain, how long nobody in this process waits again for the same server
KEYS = ("release", "release_url", "release_cmd")  # profile keys of [llm]
HELP = "docs/models.md#give-the-memory-back"


# ------------------------------------------------------------------------------------------------ the servers
def root_of(base_url: str) -> str:
    return base_url.rstrip("/").removesuffix("/v1")


def _ask(base_url: str, path: str, body: dict | None = None, *, key: str | None = None, timeout: float = ASK_S) -> Any:
    """The JSON a server on this computer answers, {} for an answer that is none. ``OSError`` without an answer or with an
    error (``HTTPError``). ``body``: sent with POST."""
    if not is_loopback(base_url):
        raise PermissionError("only a server on this computer is asked")
    from .llm import _DIRECT  # noqa: PLC0415

    headers = {"content-type": "application/json", **({"authorization": f"Bearer {key}"} if key else {})}
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(root_of(base_url) + path, data=data, headers=headers)
    with _DIRECT.open(request, timeout=timeout) as r:
        raw = r.read(1 << 22)
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def _doc(base_url: str, path: str, key: str | None) -> dict:
    """GET ``path``, {} when the server does not know it."""
    try:
        doc = _ask(base_url, path, key=key)
    except urllib.error.HTTPError:
        return {}
    return doc if isinstance(doc, dict) else {}


def kind_of(base_url: str, key: str | None = None) -> str | None:
    """``ollama``, ``llama.cpp`` (router mode) or ``vllm`` (sleep mode): the servers that can free a model. None for any
    other one, a llama.cpp server with a single model among them: it has no such request."""
    if isinstance(_doc(base_url, "/api/version", key).get("version"), str) and "models" in _doc(base_url, "/api/ps", key):
        return "ollama"
    if _doc(base_url, "/props", key).get("role") == "router":
        return "llama.cpp"
    if isinstance(_doc(base_url, "/is_sleeping", key).get("is_sleeping"), bool):
        return "vllm"
    return None


def _until(done: Callable[[], bool], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not done():
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
    return True


def _router_state(base_url: str, model: str, key: str | None) -> str | None:
    """What a llama.cpp router says of ``model``: loaded, loading, sleeping, unloaded; None when it has no such model."""
    for row in _doc(base_url, "/models", key).get("data") or []:
        if isinstance(row, dict) and (row.get("id") == model or model in (row.get("aliases") or ())):
            return str((row.get("status") or {}).get("value") or "")
    return None


Note = Callable[[dict], None]  # hears what is to be undone, before the request that makes it so


def _ollama_name(name: object) -> str:
    """``SMOL``, ``library/smol`` and ``smol`` are ``smol:latest`` to the server."""
    short = str(name).lower().removeprefix("registry.ollama.ai/").removeprefix("library/")
    return short if ":" in short.rpartition("/")[2] else f"{short}:latest"


def _free_ollama(base: str, model: str, key: str | None, note: Note) -> str:
    def there() -> bool:
        rows = _doc(base, "/api/ps", key).get("models") or []
        return _ollama_name(model) in [_ollama_name(m.get("name")) for m in rows]

    was = there()
    # also when it is not there: it may be loading just now
    _ask(base, "/api/generate", {"model": model, "keep_alive": 0, "stream": False}, key=key, timeout=FREE_S)
    if not _until(lambda: not there(), FREE_S):
        return STILL
    return "" if was else ABSENT


def _free_router(base: str, model: str, key: str | None, note: Note) -> str:
    if (state := _router_state(base, model, key)) in (None, "unloaded"):
        return ABSENT if state else "the server does not know this model"
    if _doc(base, "/props", key).get("models_autoload") is False:  # it does not load the model again when asked
        note({"how": "llama.cpp", "model": model})
    _ask(base, "/models/unload", {"model": model}, key=key, timeout=FREE_S)
    return "" if _until(lambda: _router_state(base, model, key) in (None, "unloaded"), FREE_S) else STILL


def _free_vllm(base: str, model: str, key: str | None, note: Note) -> str:
    if _doc(base, "/is_sleeping", key).get("is_sleeping"):
        return "it was asleep already"
    note({"how": "vllm"})
    _ask(base, "/sleep?level=1", {}, key=key, timeout=FREE_S)
    return "" if _until(lambda: _doc(base, "/is_sleeping", key).get("is_sleeping") is True, FREE_S) else STILL


FREE = {"ollama": _free_ollama, "llama.cpp": _free_router, "vllm": _free_vllm}


def _wake(base: str, undo: dict, key: str | None, timeout: float) -> bool | None:
    """Undo what freeing the model did. True when nothing is left to undo, False when the server said no, None when it
    gave no answer."""
    try:
        if undo.get("how") == "vllm":
            _ask(base, "/wake_up", {}, key=key, timeout=timeout)
        elif undo.get("how") == "llama.cpp":
            model = str(undo.get("model"))
            _ask(base, "/models/load", {"model": model}, key=key, timeout=ASK_S)
            _until(lambda: _router_state(base, model, key) != "loading", timeout)
    except urllib.error.HTTPError as e:
        # awake already, or another server by now. Not when the key is missing or the server has no time: tried again
        return e.code < 500 and e.code not in (401, 403, 408, 429)
    except Exception:  # noqa: BLE001 - whatever answers there: the question itself will tell
        return None
    return True


def free(cfg: dict[str, Any], note: Note = lambda undo: None) -> dict[str, Any]:
    """Ask the server of ``cfg`` (openai-compatible: ``base_url``, ``model``) to let go of its model: ``{model, released,
    how, why}``. ``note`` hears what has to be undone afterwards, when the server does not take the model back by
    itself, before it is asked. Never raises, never stops a server."""
    base, model = str(cfg.get("base_url") or ""), str(cfg.get("model") or "")
    row: dict[str, Any] = {"model": model, "released": False, "how": None, "why": ""}
    if not is_loopback(base):
        return row | {"why": "the model is on another computer"}
    if cfg.get("release", "auto") == "off":
        return row | {"why": "llm.release = off"}
    try:
        from .llm import api_key  # noqa: PLC0415

        key = api_key(cfg)
        if how := kind_of(base, key):
            row["how"] = how
            why = FREE[how](base, model, key, note)
        elif url := str(cfg.get("release_url") or ""):
            row["how"] = "url"
            why = "" if is_loopback(url) else "llm.release_url is not on this computer"
            if not why:
                _post(url)
        elif cmd := [str(x) for x in cfg.get("release_cmd") or []]:
            row["how"] = "cmd"
            quiet = subprocess.DEVNULL  # no pipe: a program it leaves in the background would keep that open
            code = subprocess.run(cmd, stdin=quiet, stdout=quiet, stderr=quiet, timeout=FREE_S, check=False).returncode
            why = f"llm.release_cmd ended with {code}" if code else ""
        else:
            why = "this server has no request for it"
    except urllib.error.HTTPError as e:
        why = f"the server did not do it (HTTP {e.code})"
    except urllib.error.URLError:
        why = GONE
    except Exception as e:  # noqa: BLE001 - freeing memory never costs a run; the text could hold the command
        why = f"it did not work ({type(e).__name__})"
    return row | {"released": not why, "why": why}


def _post(url: str) -> None:
    from .llm import _DIRECT  # noqa: PLC0415

    with _DIRECT.open(urllib.request.Request(url, data=b""), timeout=FREE_S) as r:
        r.read(1 << 16)


# --------------------------------------------------------------------------------------- who uses which server
def _file(base_url: str, end: str) -> Path:
    where = urllib.parse.urlsplit(root_of(base_url).lower())
    host = "localhost" if is_loopback(base_url) else where.hostname  # 127.0.0.1, ::1 and localhost are one server
    name = hashlib.sha256(f"{host}:{where.port}{where.path}".encode()).hexdigest()[:16]
    return lease.lease_dir() / f"llm-{name}{end}"


@contextlib.contextmanager
def _gate(base_url: str) -> Generator[int | None]:
    """One Rushes process at a time frees, wakes or begins to use the model of a server. Yields the open file, which
    holds what is to be undone; None when there can be none (then nothing is freed either)."""
    fd, path = None, _file(base_url, ".lock")
    try:
        lease._private_dir(lease.lease_dir())  # noqa: SLF001
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        locked = _until(lambda: _try_lock(fd), GATE_S if time.monotonic() >= _AGAIN.get(str(path), 0.0) else 1.0)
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


def _undo_read(fd: int) -> list[dict]:
    os.lseek(fd, 1, 0)  # byte 0 is the Windows lock region
    try:
        rows = json.loads(os.read(fd, 1 << 16) or b"[]")
    except ValueError:
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _undo_write(fd: int, rows: list[dict]) -> None:
    os.ftruncate(fd, 1)
    if rows:
        os.lseek(fd, 1, 0)
        os.write(fd, json.dumps(rows).encode())


_AGAIN: dict[str, float] = {}  # a file of `_file` -> until when nobody waits for it again


def _awake(fd: int, base_url: str, key: str | None, timeout: float, by: str | None = None) -> None:
    """Undo what is due (``by``: only what that run did). One that hangs is waited for once: the questions behind the
    first one go on without it."""
    me = str(_file(base_url, ""))
    if time.monotonic() >= _AGAIN.get(me, 0.0) and (rows := _undo_read(fd)):
        due = [r for r in rows if by is None or r.get("by") == by]
        said = [_wake(base_url, r, key, timeout) for r in due]
        if due:
            done = [r for r, s in zip(due, said, strict=True) if s]
            _undo_write(fd, [r for r in rows if r not in done])
        if None in said:
            _AGAIN[me] = time.monotonic() + AGAIN_S


class Hold:
    """While it lasts, no other Rushes process frees the model of this server. Taking it wakes a model that Rushes put
    to sleep."""

    def __init__(self, base_url: str, key: str | None = None):
        self.fd: int | None = None
        self.path = _file(base_url, f".{os.getpid()}-{secrets.token_hex(4)}.use")
        with _gate(base_url) as gate:
            if gate is None:
                return
            with contextlib.suppress(OSError):
                self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
                _try_lock(self.fd)
            with contextlib.suppress(OSError):  # a full disk: it stays due, and the question is asked all the same
                _awake(gate, base_url, key, LOAD_S)

    def drop(self) -> None:
        fd, self.fd = self.fd, None
        if fd is not None:
            _unlock(fd)
            os.close(fd)
            with contextlib.suppress(OSError):
                self.path.unlink()


def _others(base_url: str) -> bool:
    """Whether a Rushes process uses this server now. Called behind the gate, where nobody can begin to."""
    for p in lease.lease_dir().glob(_file(base_url, ".*.use").name):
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


def _settled() -> int | None:
    """The available memory once it no longer grows: a server answers before all of it is back."""
    best = available_mib()
    if best is None:
        return None
    end = time.monotonic() + SETTLE_S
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
        return woken_for(ctx, name)
    off = ctx.p("llm.provider", "auto") == "none" or name in (ctx.p("stages.skip") or [])
    return not off and stage_enabled(ctx, st) and bool(ctx.p(f"{name}.llm", True))


@contextlib.contextmanager
def _harmless() -> Generator[None]:
    """Whatever goes wrong here is said and costs the run nothing."""
    try:
        yield
    except Exception as e:  # noqa: BLE001
        log(f"llm: freeing the local model did not work ({type(e).__name__}); the run goes on")


class Run:
    """The model servers one run asks, and the steps that may still ask them."""

    def __init__(self, ctx: Ctx, waiting: Iterable[str]):
        self.ctx = ctx
        self.waiting = set(waiting)
        self.woken: Any = None  # the ``wake.Model`` this run woke: in memory, asked or not
        self.busy = 0
        self.said = False
        self.closed = False
        self.id = secrets.token_hex(8)
        self._lock = threading.RLock()
        self._taking = threading.Lock()  # one hold at a time; never taken inside ``_lock``
        self._used: dict[str, dict[str, Any]] = {}  # base URL and model -> its settings
        self._holds: dict[str, Hold] = {}
        self._undo: dict[str, dict[str, Any]] = {}  # base URL -> settings of a server to wake at the end

    @contextlib.contextmanager
    def using(self, cfg: dict[str, Any]) -> Generator[None]:
        """A question to the server of ``cfg`` is going on."""
        base = cfg["base_url"]
        with self._lock:
            self.busy += 1
            self._used[f"{base} {cfg.get('model')}"] = cfg
        try:
            self._take(base, cfg, lambda: True)
            yield
        finally:
            with self._lock:
                self.busy -= 1

    def hold(self, model: Any) -> None:
        """Keep other runs from freeing ``model`` (a ``wake.Model``) from the moment this run loads it."""
        self._take(model.base, model.cfg, lambda: self.woken is model)

    def _take(self, base: str, cfg: dict[str, Any], wanted: Callable[[], bool]) -> None:
        """Waking a model can take minutes: no step that ends, and no Ctrl-C, waits for ``_lock`` meanwhile."""
        if not is_loopback(base):
            return
        with self._taking:
            with self._lock:
                if base in self._holds or self.closed or not wanted():
                    return
            hold = Hold(base, _key(cfg))
            with self._lock:
                if hold.fd is not None and not self.closed and wanted():
                    self._holds[base] = hold
                    return
            hold.drop()

    def after(self, stage: str) -> None:
        """``stage`` is over. When no step that asks is left the models are freed, before the next step starts."""
        with self._lock, _harmless():
            self.waiting.discard(stage)
            if not self.waiting and not self.busy:
                self._free(stage)

    def end(self) -> None:
        """No step runs any more: a run that failed before its last question frees its model too."""
        with self._lock, _harmless():
            self.waiting.clear()
            self._free(None)

    def _targets(self) -> list[dict[str, Any]]:
        woken, self.woken = self.woken, None
        if woken is not None and woken.still_loading(self):
            pass  # it goes as soon as it is there (``late``)
        elif woken is not None and woken.state != "down" and woken.name:
            cfg = _settings(woken.cfg, woken.base, woken.name)
            self._used.setdefault(f"{woken.base} {woken.name}", cfg)
        mine = {k: self.ctx.p(f"llm.{k}") for k in KEYS}
        targets = [{**cfg, **{k: v for k, v in mine.items() if v is not None}} for cfg in self._used.values()]
        self._used.clear()
        return targets

    def late(self, model: Any) -> None:
        """``model`` finished loading, or did not, after the last question that could have used it."""
        with self._lock, _harmless():
            if self.busy or self.waiting:
                return
            if model.state != "ready":
                self._drop_holds()
            elif model.name:
                self._used[f"{model.base} {model.name}"] = _settings(model.cfg, model.base, model.name)
                self._free(None)
                if self.closed or self.ctx._shared.get("llm_release") is None:  # the last pass of the run is over
                    self._undo_mine()

    def _drop_holds(self) -> None:
        for hold in self._holds.values():
            hold.drop()
        self._holds.clear()

    def _free(self, stage: str | None) -> None:
        targets = self._targets()
        if not targets:
            return
        t0, before, rows = time.monotonic(), available_mib(), []
        for cfg in targets:
            rows.append(self._free_one(cfg))
        self._drop_holds()
        done = [r for r in rows if r["released"]]
        after = _settled() if done else before
        doc = {"at": now(), "after": stage, "released": bool(done), "secs": round(time.monotonic() - t0, 1), "models": rows}
        freed = None if before is None or after is None else after - before
        doc |= {"before_mib": before, "after_mib": after, "freed_mib": freed}
        if not self.closed:  # the run folder may belong to the next run by now
            _record(self.ctx, doc)
        for r in done:
            more = f", {freed / 1024:.1f} GB more memory is free" if freed and freed >= 100 and r is done[-1] else ""
            log(f"llm: the local model {r['model']} is out of memory after the last question ({r['how']}{more})")
        for r in rows:
            if not r["released"] and r["why"] not in QUIET and not self.said:
                self.said = True
                log(f"llm: the local model {r['model']} stays in memory: {r['why']} ({HELP})")

    def _free_one(self, cfg: dict[str, Any]) -> dict[str, Any]:
        from .llm import Provider  # noqa: PLC0415

        base = cfg["base_url"]
        provider = Provider(cfg)
        if not is_loopback(base) or cfg.get("release") == "off":
            return provider.release()  # says why not, and asks nobody
        with _gate(base) as gate:
            if hold := self._holds.pop(base, None):
                hold.drop()
            if gate is None or _others(base):
                why = BUSY if gate is not None else f"nothing can be locked in {lease.lease_dir()}"
                return {"model": cfg["model"], "released": False, "how": None, "why": why}

            def note(undo: dict) -> None:  # on file before the server is asked: this process may end any moment
                self._undo[base] = cfg
                _undo_write(gate, [*_undo_read(gate), {**undo, "by": self.id}])

            return provider.release(note)

    def close(self) -> None:
        """The run is over, also an interrupted one: a server that waits to be woken is woken, for whoever asks next."""
        with self._lock, _harmless():
            self.closed, self.woken = True, None
            self._drop_holds()
            self._undo_mine()

    def _undo_mine(self) -> None:
        """Only what this run did: another one that put the model to sleep since needs the memory now."""
        for base, cfg in self._undo.items():
            with _gate(base) as gate:
                if gate is not None:
                    _awake(gate, base, _key(cfg), UNDO_S, by=self.id)
        self._undo.clear()


STILL = "it is still in memory"
ABSENT = "it was not in memory"
BUSY = "another Rushes run uses it"
GONE = "the server does not answer"
QUIET = (BUSY, GONE, "llm.release = off", "the model is on another computer", ABSENT, "it was asleep already")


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
    before: Run | None = ctx._shared.get("llm_release")
    run = ctx._shared["llm_release"] = Run(ctx, waiting)
    if before is not None:
        # the second pass of a run (a QA repair): one holder, and what is to be woken is woken once, at its end
        run.id, run._lock, run._taking = before.id, before._lock, before._taking
        run._holds, run._undo = before._holds, before._undo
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
        yield
    finally:
        if hold is not None:
            hold.drop()
