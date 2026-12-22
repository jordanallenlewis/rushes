"""The workers this computer is paired with (docs/how-to/two-computers.md): their address, token, pinned certificate
and which of their devices Rushes may use.

One file next to the settings, ``workers.json`` (mode 0600: it holds the tokens). A profile never holds a token.
``RUSHES_REMOTE_URL`` keeps working as one more entry (`rushes.engines.remote.configs_from_env`), first in the list.

Pairing (`pair`) reads the worker's certificate, sends a proof of the code shown there (`rushes.lan`) and keeps the
token it gets back with the certificate's sha256. Removing (`remove`) tells the worker to forget the pair when it
answers, and forgets it here in any case.

Invariants:
- Only an address on the user's own network can be paired with. Test: tests/test_lan_pairing.py::test_pairing_refuses_a_public_address
- A device switched off is never offered to a run. Test: tests/test_lan_workers.py::test_a_device_switched_off_is_not_used
"""

from __future__ import annotations

import json
import os
import platform
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from . import lan, settings

_LOCK = threading.Lock()
TIMEOUT_S = 10.0


class PairError(Exception):
    """Pairing or removing did not work; ``str(e)`` is for the person."""


def path() -> Path:
    given = os.environ.get("RUSHES_WORKERS")
    return Path(given) if given else settings.path().with_name("workers.json")


def entries() -> list[dict[str, Any]]:
    """The paired workers: ``id``, ``url``, ``token``, ``pin``, ``name`` and ``off`` (backends switched off)."""
    try:
        doc = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = doc.get("workers") if isinstance(doc, dict) else None
    good = []
    for w in rows if isinstance(rows, list) else []:
        if isinstance(w, dict) and all(isinstance(w.get(k), str) and w[k] for k in ("id", "url", "token", "pin")):
            w["off"] = sorted({str(b) for b in w.get("off") or [] if isinstance(b, str)})
            w["name"] = str(w.get("name") or "")
            good.append(w)
    return good


def _save(rows: list[dict[str, Any]]) -> None:
    f = path()
    f.parent.mkdir(parents=True, exist_ok=True)
    lan._write_private(f, (json.dumps({"workers": rows}, indent=2) + "\n").encode())  # noqa: SLF001


def find(worker_id: str) -> dict[str, Any] | None:
    return next((w for w in entries() if w["id"] == worker_id), None)


def address(text: str) -> str:
    """A typed address as the URL of a shared worker: ``https://host:port``, the share port when none is given."""
    raw = str(text).strip().rstrip("/")
    if "://" not in raw:
        raw = "https://" + raw
    p = urllib.parse.urlsplit(raw)
    if p.scheme != "https" or not p.hostname or p.path not in ("", "/") or p.query or p.username:
        raise PairError("type the other computer's address, for example 192.168.1.20 or gpu-box.local:8792")
    host = f"[{p.hostname}]" if ":" in p.hostname else p.hostname
    return f"https://{host}:{p.port or lan.SHARE_PORT}"


def _own(url: str) -> None:
    from .engines import remote  # noqa: PLC0415

    why = remote.worker_refusal(remote.RemoteConfig(url=url))
    if why:
        raise PairError("Rushes pairs only with computers on your own network; that address is a public one")


def _post(url: str, path_: str, body: dict, pin: str, token: str = "", method: str = "POST") -> dict:
    headers = {"Content-Type": "application/json", "User-Agent": "rushes-remote/1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url + path_, json.dumps(body).encode(), headers, method=method)
    try:
        with lan.opener(pin).open(req, timeout=TIMEOUT_S) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            err = (json.loads(e.read() or b"{}").get("error") or {}).get("message")
        except (ValueError, AttributeError):
            err = None
        raise PairError(err or f"the other computer answered {e.code}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        if isinstance(e, lan.CertificateChanged) or isinstance(getattr(e, "reason", None), lan.CertificateChanged):
            raise PairError("the other computer's certificate changed: remove it here and pair again") from e
        raise PairError(f"the other computer does not answer at {url} ({getattr(e, 'reason', e)})") from e


def start(text: str) -> str:
    """Ask the worker at ``text`` to show a pairing code; returns its URL."""
    url = address(text)
    _own(url)
    try:
        pin = lan.peer_fingerprint(url, TIMEOUT_S)
    except (OSError, ValueError) as e:
        raise PairError(f"the other computer does not answer at {url}: is sharing on there? ({e})") from e
    _post(url, "/v1/pair/start", {}, pin)
    return url


def pair(text: str, code: str, name: str | None = None) -> dict[str, Any]:
    """Pair with the worker at ``text`` using the ``code`` shown there; the new entry. PairError when it is refused."""
    url = address(text)
    _own(url)
    if len(lan.normal_code(code)) != lan.CODE_DIGITS:
        raise PairError(f"the code has {lan.CODE_DIGITS} digits")
    try:
        pin = lan.peer_fingerprint(url, TIMEOUT_S)
    except (OSError, ValueError) as e:
        raise PairError(f"the other computer does not answer at {url}: is sharing on there? ({e})") from e
    got = _post(url, "/v1/pair", {"proof": lan.proof(code, pin), "name": name or platform.node()[:60]}, pin)
    token = got.get("token")
    if not isinstance(token, str) or len(token) < 16:
        raise PairError("the other computer did not send a token")
    entry = {"id": uuid.uuid4().hex[:12], "url": url, "token": token, "pin": pin, "name": "", "off": [], "pair": got.get("id")}
    with _LOCK:
        rows = [w for w in entries() if w["url"] != url]  # pairing again replaces the pair with that address
        _save([*rows, entry])
    return entry


def remove(worker_id: str) -> bool:
    """Forget a worker here, after asking it to forget this pair (best effort: it may be asleep)."""
    w = find(worker_id)
    if w is None:
        return False
    try:
        _post(w["url"], "/v1/pair", {}, w["pin"], w["token"], method="DELETE")
    except PairError:
        pass
    with _LOCK:
        _save([x for x in entries() if x["id"] != worker_id])
    return True


def set_device(worker_id: str, backend: str, on: bool) -> dict[str, Any]:
    """Switch one of a worker's devices (a backend such as ``cuda``) on or off for Rushes."""
    with _LOCK:
        rows = entries()
        w = next((x for x in rows if x["id"] == worker_id), None)
        if w is None:
            raise PairError("that worker is not paired with this computer")
        off = set(w["off"]) - {backend} if on else set(w["off"]) | {backend}
        w["off"] = sorted(off)
        _save(rows)
        return w


ENV_ID = "env"  # the worker RUSHES_REMOTE_URL names: listed, tested, never paired or removed here


def _version_tuple(v: str) -> tuple[int, ...]:
    out = []
    for part in str(v).split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if not digits:
            break
        out.append(int(digits))
    return tuple(out)


def update_side(theirs: str, ours: str | None = None) -> str | None:
    """Which computer to update when a worker runs another Rushes version: ``"this computer"``, ``"the worker"`` or
    None when they are the same."""
    from . import __version__  # noqa: PLC0415

    ours = ours or __version__
    if not theirs or theirs == ours:
        return None
    return "this computer" if _version_tuple(theirs) > _version_tuple(ours) else "the worker"


def row(cfg: Any) -> dict[str, Any]:
    """What the studio shows of one worker, asked once with a short timeout: its address, name, version, state, why,
    which side to update, and each device with its memory and its switch. Never the token."""
    from . import __version__  # noqa: PLC0415
    from .engines import remote  # noqa: PLC0415

    st = remote.doctor_probe_config(cfg)
    devices = []
    backends = sorted({b for e in st.engines.values() for b in e.get("backends", []) if b != "cpu"})
    for b in backends:
        mem = st.device_memory_gb.get(b)
        devices.append(
            {"backend": b, "memory_gb": round(mem, 1) if isinstance(mem, (int, float)) else None, "on": b not in cfg.off}
        )
    side = update_side(st.version) if st.state in ("ok", "busy") else None
    state = st.state if st.state in ("ok", "busy") else ("update" if st.state == "protocol" else "missing")
    why = st.reason
    if side and st.version:
        state, why = "update", f"it runs Rushes {st.version} and this computer {__version__}: update {side}"
    if cfg.worker_id and st.machine:
        set_name(cfg.worker_id, st.machine)
    stored = find(cfg.worker_id) if cfg.worker_id else None
    return {
        "id": cfg.worker_id or ENV_ID,
        "address": remote.display_url(cfg.url),
        "name": st.machine or (stored or {}).get("name") or "",
        "source": "paired" if cfg.worker_id else "environment",
        "version": st.version,
        "state": state,
        "why": why,
        "update": side,
        "devices": devices,
    }


def rows() -> list[dict[str, Any]]:
    from .engines import remote  # noqa: PLC0415

    try:
        cfgs = remote.configs_from_env()
    except OSError:
        cfgs = [c for c in remote.configs_from_env({}) if c.worker_id]  # an unreadable token file: the paired ones
    return [row(c) for c in cfgs]


def config_of(worker_id: str) -> Any:
    from .engines import remote  # noqa: PLC0415

    cfg = next((c for c in remote.configs_from_env() if (c.worker_id or ENV_ID) == worker_id), None)
    if cfg is None:
        raise PairError("that worker is not set up on this computer")
    return cfg


def set_name(worker_id: str, name: str) -> None:
    """Keep the name the worker gave in its health answer (shown in the studio)."""
    with _LOCK:
        rows = entries()
        for w in rows:
            if w["id"] == worker_id and w["name"] != name:
                w["name"] = name
                _save(rows)
