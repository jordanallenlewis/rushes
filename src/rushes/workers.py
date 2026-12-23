"""The workers this computer is paired with (docs/how-to/two-computers.md): their address, token, pinned certificate
and which of their devices Rushes may use.

One file next to the settings, ``workers.json`` (mode 0600: it holds the tokens). A profile never holds a token.
``RUSHES_REMOTE_URL`` keeps working as one more entry (`rushes.engines.remote.configs_from_env`), first in the list.

Pairing (`pair`) resolves the typed address once and checks it is on the user's own network, reads the certificate of
the computer there and runs the code exchange with it (`rushes.lan`): it stores the token and pins the certificate's
sha256 only after that computer proved it knows the code shown on its screen. Removing (`remove`) tells the worker to
forget the pair when it answers, and forgets it here in any case. Every change of the file is a read-modify-write
under a lock shared with other Rushes processes (`rushes.lan.locked`), so the studio and the CLI lose no entry.

Invariants:
- Only an address on the user's own network can be paired with. Test: tests/test_lan_pairing.py::test_pairing_refuses_a_public_address
- A device switched off is never offered to a run. Test: tests/test_lan_workers.py::test_a_device_switched_off_is_not_used
- Two processes changing the file at once keep every entry. Test: tests/test_lan_pairing.py::test_two_processes_keep_every_entry
"""

from __future__ import annotations

import json
import os
import platform
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from . import lan, settings

TIMEOUT_S = 10.0


class PairError(Exception):
    """Pairing or removing did not work; ``str(e)`` is for the person."""


def path() -> Path:
    given = os.environ.get("RUSHES_WORKERS")
    return Path(given) if given else settings.path().with_name("workers.json")


def entries() -> list[dict[str, Any]]:
    """The paired workers: ``id``, ``url``, ``token``, ``pin``, ``name`` and ``off`` (backends switched off)."""
    doc = lan._read_json(path())  # noqa: SLF001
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


ADDRESS_HELP = "type the other computer's address: the one it shows, or its name such as gpu-box.local"


def address(text: str) -> str:
    """A typed address as the URL of a shared worker: ``https://host:port``, the share port when none is given.
    PairError for anything else (a bad port, a broken IPv6 address, a path)."""
    raw = str(text).strip().rstrip("/")
    if "://" not in raw:
        raw = "https://" + raw
    try:
        p = urllib.parse.urlsplit(raw)
        port = p.port
    except ValueError as e:
        raise PairError(ADDRESS_HELP) from e
    if p.scheme != "https" or not p.hostname or p.path not in ("", "/") or p.query or p.username or port == 0:
        raise PairError(ADDRESS_HELP)
    host = f"[{p.hostname}]" if ":" in p.hostname else p.hostname
    return f"https://{host}:{port or lan.SHARE_PORT}"


def _checked(url: str, *, studio: bool = False) -> list[str]:
    """``url`` with its host replaced by each address it resolves to now, once every one is on the user's own network:
    pairing connects to an address it checked, never to a second lookup's answer."""
    p = urllib.parse.urlsplit(url)
    try:
        infos = socket.getaddrinfo(p.hostname, p.port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError) as e:
        raise PairError(f"the other computer does not answer at {url}: its name is not found ({e})") from e
    addrs = list(dict.fromkeys(str(i[4][0]) for i in infos))
    if studio and any(lan.is_this_computer(a) for a in addrs):
        raise PairError("That address belongs to this computer. Enter the other computer’s address.")
    if not addrs or not all(lan.private(a) for a in addrs):
        raise PairError("Rushes pairs only with computers on your own network; that address is a public one")
    return [f"https://{f'[{a}]' if ':' in a else a}:{p.port}" for a in addrs]


def _reach(url: str, *, studio: bool = False) -> tuple[str, str]:
    """``(checked URL, certificate sha256)`` of the first address of ``url`` that answers."""
    err: Exception | None = None
    for at in _checked(url, studio=studio):
        try:
            return at, lan.peer_fingerprint(at, TIMEOUT_S)
        except (OSError, ValueError) as e:
            err = e
    raise PairError(f"the other computer does not answer at {url}: is sharing on there? ({err})")


ANSWER_BYTES = 64 * 1024  # the most read of an answer: the other side may be anything on the network


def _post(url: str, path_: str, body: dict, pin: str, token: str = "", method: str = "POST") -> dict:
    headers = {"Content-Type": "application/json", "User-Agent": "rushes-remote/1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url + path_, json.dumps(body).encode(), headers, method=method)
    try:
        with lan.opener(pin).open(req, timeout=TIMEOUT_S) as r:
            got = json.loads(r.read(ANSWER_BYTES) or b"{}")
            if not isinstance(got, dict):
                raise ValueError("not a Rushes answer")
            return got
    except urllib.error.HTTPError as e:
        try:
            err = (json.loads(e.read(ANSWER_BYTES) or b"{}").get("error") or {}).get("message")
        except (ValueError, AttributeError):
            err = None
        raise PairError(err or f"the other computer answered {e.code}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        if isinstance(e, lan.CertificateChanged) or isinstance(getattr(e, "reason", None), lan.CertificateChanged):
            raise PairError("the other computer's certificate changed: remove it here and pair again") from e
        raise PairError(f"the other computer does not answer at {url} ({getattr(e, 'reason', e)})") from e


def pair(text: str, code: str, name: str | None = None, *, studio: bool = False) -> dict[str, Any]:
    """Pair with the worker at ``text`` using the ``code`` shown on its screen; the new entry. PairError when it is
    refused, when the other side does not prove it knows the code, or when the address is not on this network."""
    url = address(text)
    if len(lan.normal_code(code)) != lan.CODE_DIGITS:
        raise PairError(f"the code has {lan.CODE_DIGITS} digits")
    at, pin = _reach(url, studio=studio)
    try:
        exchange = lan.ClientExchange(code, pin)
    except RuntimeError as e:
        raise PairError(str(e)) from e
    got = _post(at, "/v1/pair", {"msg": exchange.msg.hex(), "name": name or local_name()}, pin)
    left = got.get("tries_left")
    try:
        mine = exchange.finish(bytes.fromhex(str(got.get("msg") or "")), str(got.get("confirm") or ""))
    except (lan.PairingRefused, ValueError) as e:
        # Nothing is stored or pinned, and the client's own confirmation is never sent: it would let a fake server
        # test guesses of the code offline.
        more = f" ({left} {'try' if left == 1 else 'tries'} left)" if isinstance(left, int) and left > 0 else ""
        raise PairError(
            f"wrong code{more}, or that address is not the computer showing it: check the code shown on that computer"
            if left != 0
            else "wrong code, and no tries are left: show a new code on that computer"
        ) from e
    done = _post(at, "/v1/pair/confirm", {"session": str(got.get("session") or ""), "confirm": mine}, pin)
    token = done.get("token")
    if not isinstance(token, str) or len(token) < 16:
        raise PairError("the other computer did not send a token")
    entry = {"id": uuid.uuid4().hex[:12], "url": url, "token": token, "pin": pin, "name": "", "off": [], "pair": done.get("id")}
    _add(entry)
    return entry


def _add(entry: dict[str, Any]) -> None:
    with lan.locked(path()):
        rows = [w for w in entries() if w["url"] != entry["url"]]  # pairing again replaces the pair with that address
        _save([*rows, entry])


def remove(worker_id: str) -> bool:
    """Forget a worker here, after asking it to forget this pair (best effort: it may be asleep)."""
    w = find(worker_id)
    if w is None:
        return False
    try:
        _post(w["url"], "/v1/pair", {}, w["pin"], w["token"], method="DELETE")
    except PairError:
        pass
    with lan.locked(path()):
        _save([x for x in entries() if x["id"] != worker_id])
    return True


def set_device(worker_id: str, backend: str, on: bool) -> dict[str, Any]:
    """Switch one of a worker's devices (a backend such as ``cuda``) on or off for Rushes."""
    with lan.locked(path()):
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


def host_name() -> str:
    """This computer's own name, without the suffix a network adds ("desk.local" is "desk")."""
    return re.sub(r"\.(local|lan|home|localdomain|home\.arpa)\.?$", "", platform.node(), flags=re.IGNORECASE)[:60]


def local_name(gpu: str = "") -> str:
    return settings.computer_names().get("local") or host_name() or gpu or lan.lan_address() or "This computer"


PROCESSOR_ENGINES = frozenset(
    {"matte_finish/tiles", "qa_alpha/screen"}
)  # work a paired computer's processor does (`engines.processors`)


def _components(known: dict) -> list[dict]:
    """Only display fields from the authenticated health response."""
    from .engines import remote  # noqa: PLC0415

    parts = known.get("components")
    if not isinstance(parts, list):
        return []
    return [
        {"kind": part["kind"], "name": remote.printable(part["name"], 120), "backend": part.get("backend")}
        for part in parts[:32]
        if isinstance(part, dict)
        and isinstance(part.get("name"), str)
        and part.get("kind") in ("GPU", "CPU", "Built-in graphics")
    ]


def identity(st: Any, address: str, stored: dict | None = None) -> dict:
    """Display names never replace the machine label used by schedules and benchmarks."""
    from .engines import remote  # noqa: PLC0415

    known = (st.client.known() if st.client else None) or {}
    machine = st.machine or remote.printable(remote.redact_url(known.get("machine", "")), 80)
    gpu = next((part["name"] for part in _components(known) if part["kind"] != "CPU"), "")
    reported = remote.printable(known.get("computer", ""), 60)
    chosen = stored.get("name") if stored is not None else settings.computer_names().get("env")
    if chosen and chosen in {machine, *(part["name"] for part in _components(known))}:
        chosen = ""  # before computers had names, pairing stored the graphics card's here: nobody chose it
    default = reported or machine or gpu or address
    return {"name": chosen or default, "default_name": default, "machine": machine}


def row(cfg: Any, *, patient: bool = False) -> dict[str, Any]:
    """What the studio shows of one worker, asked once with a short timeout (``patient``: a run's, for one that was just
    switched on and still looks at its devices): its address, name, version, state, why,
    which side to update, and each device with its memory and its switch. Never the token."""
    from . import __version__  # noqa: PLC0415
    from .engines import remote  # noqa: PLC0415

    st = remote.doctor_probe_config(cfg, wake=patient)
    known = (st.client.known() if st.client else None) or {}
    devices = []
    engines = st.engines or known.get("engines", {})
    backends = sorted(
        {
            b
            for e in engines.values()
            if isinstance(e, dict) and isinstance(e.get("backends"), list)
            for b in e["backends"]
            if isinstance(b, str) and b in remote.ENGINE_BACKENDS and b != "cpu"
        }
    )
    extra = _components(known)
    for b in backends:
        mem = (st.device_memory_gb or known.get("device_memory_gb", {})).get(b)
        match = next((d for d in extra if d["backend"] == b), {})
        if match:
            extra.remove(match)
        if not match and len(backends) == 1 and (st.machine or known.get("machine")):
            match = {"name": st.machine or remote.printable(remote.redact_url(known["machine"]), 80), "kind": "GPU"}
        devices.append(
            {**match, "backend": b, "memory_gb": round(mem, 1) if isinstance(mem, (int, float)) else None, "on": b not in cfg.off}
        )
    if any(eid in PROCESSOR_ENGINES and "cpu" in (e.get("backends") or []) for eid, e in engines.items() if isinstance(e, dict)):
        part = next((d for d in extra if d["kind"] == "CPU"), {"name": "Processor", "kind": "CPU"})
        extra = [d for d in extra if d is not part]
        devices.append({**part, "backend": "cpu", "memory_gb": None, "on": "cpu" not in cfg.off})
    side = update_side(st.version) if st.state in ("ok", "busy") else None
    state = st.state if st.state in ("ok", "busy") else ("update" if st.state == "protocol" else "missing")
    why = st.reason
    if side and st.version:
        state, why = "update", f"it runs Rushes {st.version} and this computer {__version__}: update {side}"
    stored = (find(cfg.worker_id) or {}) if cfg.worker_id else None
    return {
        "id": cfg.worker_id or ENV_ID,
        "address": remote.display_url(cfg.url),
        **identity(st, remote.display_url(cfg.url), stored),
        "components": [{"name": d["name"], "kind": d["kind"]} for d in extra],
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
    """Only an explicit rename changes a local alias. Empty restores the reported name."""
    if worker_id in ("local", ENV_ID):
        if worker_id == ENV_ID and not os.environ.get("RUSHES_REMOTE_URL", "").strip():
            raise PairError("No worker address is set.")
        settings.write({}, names={worker_id: name})
        return
    with lan.locked(path()):
        rows = entries()
        for w in rows:
            if w["id"] == worker_id:
                w["name"] = name
                _save(rows)
                return
        raise PairError("That computer is not paired.")
