"""Reply cache and replay for the model calls in the decision path (``ask_json``, ``ask_tiers``); see docs/models.md.

Every run records each validated reply under ``work/reply-cache/<key[:2]>/<key>.json``; ``rushes run --replay``
answers from it (a miss asks the model and is recorded; ``--replay=strict`` fails). The key is the SHA-256 of the
canonical request plus a model fingerprint: ``gguf-sha256:<hex>`` for a local llama.cpp model file (``GET /props``),
``gguf:<name>`` for one on another machine, the endpoint's last fingerprint when it is down, else
``<provider>:<model id>@<snapshot date>``. Writes are atomic (temporary file + rename); a cached reply is re-validated
before use."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import tempfile
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

import jsonschema

from .cache import read_text_shared, replace_shared
from .contract import RushesError
from .util import log

SCHEMA = "rushes.reply-cache/1"
MODES = ("record", "replay", "strict")
# where the model runs and how long to wait for it: not part of what it answers
_NOT_REQUEST = frozenset(
    {"provider", "model", "local_model", "base_url", "local_urls", "detect", "detect_timeout", "timeout", "api_key_env"}
    | {"release", "release_url", "release_cmd"}
)
_NOT_TIERS = {"detect_timeout", "release", "release_url", "release_cmd"}  # nor which services there are
_DATE = re.compile(r"(20\d\d-?[01]\d-?[0-3]\d)")


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def request_key(kind: str, fingerprint: str, request: dict) -> str:
    """SHA-256 of the canonical request: stable under dict order, different for any change of request or model."""
    return hashlib.sha256(canonical({"schema": SCHEMA, "kind": kind, "fingerprint": fingerprint, "request": request})).hexdigest()


def request_params(cfg: dict[str, Any], *, tiered: bool = False) -> dict[str, Any]:
    skip = _NOT_REQUEST if cfg.get("routing") else _NOT_REQUEST | {"routing", "frames", "pins", "services"}
    params = {k: cfg[k] for k in sorted(cfg) if k not in skip}
    if cfg.get("job") and cfg.get("provider") != "none":
        from .skill_guides import fingerprint  # noqa: PLC0415

        params["guidance"] = fingerprint(cfg["job"], None if tiered else cfg)
    if "images" in params:
        params["images"] = hashlib.sha256(canonical(params["images"])).hexdigest()
    return params


class ReplyStore:
    """The cache of one run's work folder. ``mode``: record (always ask, record), replay or strict."""

    def __init__(self, root: Path, mode: str = "record"):
        if mode not in MODES:
            raise ValueError(f"unknown reply cache mode {mode!r}")
        self.root = Path(root)
        self.mode = mode
        self.hits = 0
        self.misses: list[dict] = []
        self.recorded = 0
        self._lock = threading.Lock()
        self._memo: dict[str, Any] | None = None

    def path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> dict | None:
        try:
            entry = json.loads(read_text_shared(self.path(key), encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(entry, dict) or entry.get("schema") != SCHEMA or entry.get("key") != key:
            return None
        reply = entry.get("reply")
        return reply if isinstance(reply, dict) else None

    def put(self, key: str, kind: str, fingerprint: str, request: dict, reply: dict) -> None:
        doc = {"schema": SCHEMA, "key": key, "kind": kind, "fingerprint": fingerprint, "request": request, "reply": reply}
        # key order kept (not canonical): a replayed answer serialises byte for byte like the recorded one
        _write_atomic(self.path(key), json.dumps(doc, ensure_ascii=False).encode())
        with self._lock:
            self.recorded += 1

    def hit(self) -> None:
        with self._lock:
            self.hits += 1

    def miss(self, kind: str, key: str, label: str) -> None:
        with self._lock:
            self.misses.append({"kind": kind, "key": key, "label": label})
        if self.mode == "strict":
            raise RushesError(
                "stage_failed",
                f"{label}: no recorded model reply for this request (reply cache key {key[:12]}) and --replay=strict",
                fix="run once without --replay=strict to record it, or use --replay to fall back to the model",
            )
        log(f"{label}: replay miss (key {key[:12]}): asking the model and recording the reply")

    def summary(self) -> dict:
        with self._lock:
            return {"mode": self.mode, "hits": self.hits, "misses": len(self.misses), "recorded": self.recorded}

    # ------------------------------------------------------------------------------------ fingerprint memo
    def memo(self, name: str, default: Any = None) -> Any:
        with self._lock:
            if self._memo is None:
                try:
                    self._memo = json.loads((self.root / "memo.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    self._memo = {}
            return self._memo.get(name, default)

    def remember(self, name: str, value: Any) -> None:
        if self.memo(name) == value:
            return
        with self._lock:
            assert self._memo is not None
            self._memo[name] = value
            data = canonical(self._memo)
        _write_atomic(self.root / "memo.json", data)


def _write_atomic(dst: Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dst.parent, prefix=f".{dst.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        replace_shared(Path(tmp), dst)
    finally:
        Path(tmp).unlink(missing_ok=True)


# ---------------------------------------------------------------------------------- the active store
_LOCAL = threading.local()  # .store: the calling thread's store (set around each stage by the pipeline)


@contextmanager
def using(store: ReplyStore | None) -> Iterator[None]:
    prev = getattr(_LOCAL, "store", None)
    _LOCAL.store = store
    try:
        yield
    finally:
        _LOCAL.store = prev


def active() -> ReplyStore | None:
    return getattr(_LOCAL, "store", None)


# ---------------------------------------------------------------------------------------- fingerprints
def file_sha256(path: Path, store: ReplyStore) -> str:
    st = path.stat()
    name = f"file:{path}"
    hit = store.memo(name)
    if isinstance(hit, list) and hit[:2] == [st.st_size, st.st_mtime_ns]:
        return hit[2]
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    store.remember(name, [st.st_size, st.st_mtime_ns, h.hexdigest()])
    return h.hexdigest()


def _props(base_url: str, timeout: float) -> dict | None:
    """llama.cpp ``GET /props`` of an OpenAI-compatible base URL (``.../v1``), or None when it does not answer."""
    from .llm import _DIRECT, is_loopback  # noqa: PLC0415

    root = base_url.rstrip("/").removesuffix("/v1")
    opener = _DIRECT if is_loopback(root) else urllib.request.build_opener()
    try:
        with opener.open(urllib.request.Request(f"{root}/props"), timeout=timeout) as r:
            doc = json.loads(r.read(1 << 20))
    except (urllib.error.HTTPError, ValueError):
        return {}  # up, but not llama.cpp (Ollama, vLLM): no model file to hash
    except Exception:  # noqa: BLE001 - refused, timed out: down
        return None
    return doc if isinstance(doc, dict) else {}


def fingerprint(cfg: dict[str, Any], store: ReplyStore) -> str | None:
    """The model fingerprint of one provider's settings; None when no model would answer."""
    from .llm import detect_local, detect_timeout, forget_down, is_loopback, local_cfg  # noqa: PLC0415

    p = cfg.get("provider", "none")
    if p == "none":
        return None
    if p == "auto":
        url, model, _ = detect_local(cfg)
        if url is None:
            return None
        cfg, p = local_cfg(cfg, url, model), "openai-compatible"
    model = str(cfg.get("model") or "local")
    if p != "openai-compatible":
        m = _DATE.search(model)
        return f"{p}:{model}@{m.group(1).replace('-', '') if m else 'undated'}"
    base = (cfg.get("base_url") or "").rstrip("/")
    name = f"endpoint:{base}|{model}"
    props = _props(base, detect_timeout(cfg))
    if props is not None:
        forget_down(base)  # it answers now: the question and its key both go by that
    if props is None:  # down: the model it served when it last answered
        fp = store.memo(name)
        return fp if isinstance(fp, str) else f"openai-compatible:{model}@undated"
    path = props.get("model_path")
    if isinstance(path, str) and path:
        f = Path(path)
        fp = f"gguf-sha256:{file_sha256(f, store)}" if is_loopback(base) and f.is_file() else f"gguf:{f.name}"
    else:
        fp = f"openai-compatible:{model}@undated"
    store.remember(name, fp)
    return fp


def _guidance_key(cfg: dict, prompt: tuple[str, str, dict]) -> str:
    from .llm import NoRoom  # noqa: PLC0415
    from .skill_guides import select  # noqa: PLC0415

    try:
        return hashlib.sha256(canonical(select(cfg, *prompt, anew=False))).hexdigest()
    except NoRoom:
        return "no room"  # this tier is passed over: nothing is sent to it


def tiers_fingerprint(cfg: dict[str, Any], store: ReplyStore, prompt: tuple[str, str, dict] | None = None) -> list[list[str]]:
    """[[tier, fingerprint], ...] of the tiers ``ask_tiers`` asks; a detected server that is down replays as recorded."""
    from .llm import tiers  # noqa: PLC0415

    ts, _ = tiers(cfg)
    live = [[t.name, fingerprint(t.provider.cfg, store) or "none", _constraint(t.provider.cfg)] for t in ts]
    name = "tiers:" + hashlib.sha256(canonical({k: v for k, v in cfg.items() if k not in _NOT_TIERS})).hexdigest()
    if cfg.get("job") and prompt:
        # The last known tiers include the exact guidance sent for this request.
        name += ":" + hashlib.sha256(canonical(prompt)).hexdigest()
        for row, tier in zip(live, ts, strict=True):
            row.append(_guidance_key(tier.provider.cfg, prompt))
    if cfg.get("provider") == "auto" and not any(t[0] == "local" for t in live) and store.mode != "record":
        memo = store.memo(name)
        if isinstance(memo, list) and memo:
            return memo
    if live and store.mode != "strict":
        store.remember(name, live)
    return live


def _constraint(cfg: dict[str, Any]) -> str:
    """The output constraint a structured call sends with ``cfg`` (``llm.structured_mode``): a different constraint is a
    different request."""
    from .llm import structured_mode  # noqa: PLC0415

    p = cfg.get("provider")
    if p == "auto":
        from .llm import detect_local, local_cfg  # noqa: PLC0415

        url, model, _ = detect_local(cfg)
        cfg = local_cfg(cfg, url, model) if url else cfg
    return structured_mode(cfg)[0]


# -------------------------------------------------------------------------------------------- wrappers
def _valid(data: Any, schema: dict, check: Callable[[Any], list[str]] | None) -> bool:
    try:
        jsonschema.validate(data, schema)
        return not (check(data) if check else [])
    except (jsonschema.ValidationError, ValueError, TypeError, KeyError):
        return False


def cached_ask_json(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap ``llm.ask_json`` with the active store (no store, or no model: the call goes through unchanged)."""

    @functools.wraps(fn)
    def ask_json(provider: Any, system: str, user: str, schema: dict, check: Any = None, retries: int = 1, **kw: Any) -> Any:
        store = active()
        from .llm import TEXT_PROGRAMS, NoRoom  # noqa: PLC0415

        cfg = getattr(provider, "cfg", {})
        if cfg.get("routing") or cfg.get("provider") in TEXT_PROGRAMS:
            # The inner ask_tiers owns replay and fingerprints only eligible endpoints.
            return fn(provider, system, user, schema, check, retries=retries, **kw)
        fp = fingerprint(provider.cfg, store) if store else None
        if store is None or fp is None:
            return fn(provider, system, user, schema, check, retries=retries, **kw)
        req = {
            "system": system,
            "user": user,
            "schema": schema,
            "retries": retries,
            "params": request_params(provider.cfg),
            "constraint": _constraint(provider.cfg),
        }
        if provider.cfg.get("job"):
            from .llm import detect_local, local_cfg  # noqa: PLC0415

            cfg = provider.cfg
            if cfg.get("provider") == "auto":
                url, model, _ = detect_local(cfg)
                if url:
                    cfg = local_cfg(cfg, url, model)
            req["guidance"] = _guidance_key(cfg, (system, user, schema))
        key = request_key("ask_json", fp, req)
        if store.mode != "record":
            hit = store.get(key)
            if hit and hit.get("split") and kw.get("splits"):
                store.hit()
                raise NoRoom(hit["split"])
            if hit is not None and "data" in hit and _valid(hit["data"], schema, check):
                store.hit()
                if provider.cfg.get("job"):
                    from .roles import record  # noqa: PLC0415

                    provider.skills = hit["skills"]
                    provider.system = hit["system"]
                    record(provider.cfg, provider.cfg["provider"], "replayed", skills=provider.skills)
                return hit["data"]
            store.miss("ask_json", key, "llm")
        try:
            data = fn(provider, system, user, schema, check, retries=retries, **kw)
        except NoRoom as e:
            if kw.get("splits"):
                store.put(key, "ask_json", fp, req, {"split": str(e)})
            raise
        store.put(
            key,
            "ask_json",
            fp,
            req,
            {"data": data, **({"skills": provider.skills, "system": provider.system} if provider.cfg.get("job") else {})},
        )
        return data

    return ask_json


def cached_ask_tiers(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap ``llm.ask_tiers``: the recorded answer (data, tier, why, attempts, url, model) comes back unchanged."""

    @functools.wraps(fn)
    def ask_tiers(cfg: dict, system: str, user: str, schema: dict, check: Any = None, **kw: Any) -> Any:
        from .llm import TierAnswer  # noqa: PLC0415

        store = active()
        fps = tiers_fingerprint(cfg, store, (system, user, schema)) if store else []
        if store is None or not fps:
            return fn(cfg, system, user, schema, check, **kw)
        req = {
            "system": system,
            "user": user,
            "schema": schema,
            "retries": kw.get("retries", 1),
            "prefer_hosted": bool(kw.get("prefer_hosted", False)),
            "params": request_params(cfg, tiered=True),
        }
        fp = json.dumps(fps, separators=(",", ":"))
        key = request_key("ask_tiers", fp, req)
        if store.mode != "record":
            hit = store.get(key)
            if hit and hit.get("split") and kw.get("splits"):
                store.hit()
                return TierAnswer(None, None, hit["split"], no_room=True)
            if hit is not None and hit.get("data") is not None and _valid(hit["data"], schema, check):
                store.hit()
                from .roles import record  # noqa: PLC0415

                service = "local" if hit["tier"] == "local" else hit["provider"]
                record(cfg, service, "replayed", skills=hit.get("skills"), model=hit.get("model"))
                return TierAnswer(**hit)
            store.miss("ask_tiers", key, kw.get("label", "llm"))
        with using(None):  # this answer is recorded here, not once more per inner ask_json
            ans = fn(cfg, system, user, schema, check, **kw)
        if ans.no_room and kw.get("splits"):
            store.put(key, "ask_tiers", fp, req, {"split": ans.why})
        if ans.data is not None:
            reply = {"data": ans.data, "tier": ans.tier, "why": ans.why, "attempts": ans.attempts, "url": ans.url}
            reply |= {"model": ans.model, "provider": ans.provider, "seed": ans.seed, "prompt": ans.prompt}
            if ans.skills:
                reply["skills"] = ans.skills
            if ans.provider_version:
                reply["provider_version"] = ans.provider_version
            store.put(key, "ask_tiers", fp, req, reply)
        return ans

    return ask_tiers
