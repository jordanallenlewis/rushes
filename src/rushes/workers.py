"""The workers this computer is paired with (docs/how-to/two-computers.md): their address, token, pinned certificate
and which of their devices Rushes may use.

One file next to the settings, ``workers.json`` (mode 0600: it holds the tokens). A profile never holds a token.
``RUSHES_REMOTE_URL`` keeps working as one more entry (`rushes.engines.remote.configs_from_env`), first in the list.

Pairing (`pair`) resolves the typed address once and checks it is on the user's own network, reads the certificate of
the computer there and runs the code exchange with it (`rushes.lan`): it stores the token and pins the certificate's
sha256 only after that computer proved it knows the code shown on its screen. Removing (`remove`) tells the worker to
forget the pair, now or as soon as it answers, and forgets it here in any case. Pairing gives both devices the right to
use each other (`rushes.mesh`); each owner's switch decides whether their device is used at all. Every change of the file is a read-modify-write
under a lock shared with other Rushes processes (`rushes.lan.locked`), so the studio and the CLI lose no entry.

Invariants:
- Only an address on the user's own network can be paired with. Test: tests/test_lan_pairing.py::test_pairing_refuses_a_public_address
- A device switched off is never offered to a run. Test: tests/test_lan_workers.py::test_a_device_switched_off_is_not_used
- Two processes changing the file at once keep every entry. Test: tests/test_lan_pairing.py::test_two_processes_keep_every_entry
"""

from __future__ import annotations

import contextlib
import errno
import http.client
import json
import os
import platform
import re
import secrets
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from . import lan, mesh, settings

TIMEOUT_S = 10.0


class PairError(Exception):
    """Pairing or removing did not work; ``str(e)`` is for the person."""


class NoAnswer(PairError):
    """The other device did not answer, or its answer broke off: what it did is not known."""


class Unpaired(PairError):
    """The other device, known by its certificate, says for sure that it does not know this pair (any more)."""


def path() -> Path:
    given = os.environ.get("RUSHES_WORKERS")
    return Path(given) if given else settings.path().with_name("workers.json")


def entries() -> list[dict[str, Any]]:
    """The paired workers: ``id``, ``url``, ``token``, ``pin``, ``name`` and ``off`` (backends switched off), and for a
    pair in both directions its ``link``, the name that device gave itself (``peer``) and whether it is shared
    (``sharing``: false = its owner said no). A pair that is not finished is not one."""
    good = []
    for w in mesh.access_rows(lan._read_json(path())):  # noqa: SLF001
        if "pending" not in w:
            w["off"] = sorted({str(b) for b in w.get("off") or [] if isinstance(b, str)})
            w["name"] = str(w.get("name") or "")
            good.append(w)
    return good


def _save(rows: list[dict[str, Any]]) -> None:
    """Replace the entries; pending pairs and notices in the file stay."""
    doc = lan.read_doc(path())
    pending = [w for w in mesh.access_rows(doc) if "pending" in w]
    mesh.write_access(path(), [*rows, *pending], mesh.notices(doc))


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
    raise PairError(unanswered(url, err)) from err


LOOK_THERE = (
    "on that device, open Hardware in Rushes and look under Others may use this device. It says whether its firewall lets "
    "others in, and what to press"
)


def unanswered(url: str, err: BaseException | None) -> str:
    """Why nothing came back from ``url``, for a person. A firewall drops a connection without a word, so silence points
    there; a refusal means the computer was reached and nothing is shared on it."""
    if isinstance(err, ConnectionRefusedError):
        return f"the device at {url} was reached, but it is not shared: switch on Others may use this device there"
    text = (
        f"the other device does not answer at {url}. Its firewall may be keeping this one out: {LOOK_THERE}. "
        "Check too that both are on the same network."
    )
    if sys.platform == "darwin" and getattr(err, "errno", None) == errno.EHOSTUNREACH:
        text += (
            " This Mac may also be keeping Rushes off your network: open System Settings, Privacy & Security, Local "
            "Network, and switch on Rushes."
        )
    return text


ANSWER_BYTES = 64 * 1024  # the most read of an answer: the other side may be anything on the network


def _post(  # noqa: PLR0913
    url: str,
    path_: str,
    body: dict,
    pin: str,
    token: str = "",
    method: str = "POST",
    *,
    source: str | None = None,
    timeout: float = TIMEOUT_S,
    most: int = 0,
    pem: Path | None = None,
) -> dict:
    """``source``: call from the address this device listens on, which is where the other one will look for it; from
    any address when that one does not lead there. ``most``: read an answer up to this size. ``pem``: prove with this
    device's certificate who calls."""
    headers = {"Content-Type": "application/json", "User-Agent": "rushes-remote/1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url + path_, json.dumps(body).encode(), headers, method=method)
    try:
        with lan.opener(pin, source or "", pem).open(req, timeout=timeout) as r:
            got = lan.parse(r.read(most or ANSWER_BYTES) or b"{}")
            if not isinstance(got, dict):
                raise ValueError("not a Rushes answer")
            return got
    except urllib.error.HTTPError as e:
        try:
            said = lan.parse(e.read(ANSWER_BYTES) or b"{}")
            err = (said.get("error") or {}).get("message")
        except (ValueError, AttributeError, OSError, http.client.HTTPException):
            said, err = {}, None
        if e.code == 401 and said.get("paired") is False:
            raise Unpaired("the other device does not know this pair any more: it was removed there") from e
        raise PairError(err or f"the other computer answered {e.code}") from e
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
        if isinstance(e, lan.CertificateChanged) or isinstance(getattr(e, "reason", None), lan.CertificateChanged):
            raise PairError("the other computer's certificate changed: remove it here and pair again") from e
        if source and isinstance(getattr(e, "reason", e), OSError) and _no_way_from(source, getattr(e, "reason", e)):
            return _post(url, path_, body, pin, token, method, timeout=timeout, most=most, pem=pem)
        raise NoAnswer(f"the other computer does not answer at {url} ({getattr(e, 'reason', e)})") from e


def _no_way_from(source: str, e: BaseException) -> bool:
    """The call never left: this computer cannot reach that address from ``source``."""
    away = {errno.EADDRNOTAVAIL, errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EINVAL, errno.EAFNOSUPPORT, 10049, 10051, 10065}
    return bool(source) and getattr(e, "errno", None) in away


BROKEN = "the connection broke before both devices were paired, so neither is. Show a new code there and try again"
CONFIRM_PAUSES = (0.0, 0.5, 1.5)  # the last steps are asked again on a broken connection: both give the same answer


def _persist(*args: Any, **kw: Any) -> dict:
    """`_post`, again after each of `CONFIRM_PAUSES` while the other device does not answer."""
    for pause in CONFIRM_PAUSES:
        time.sleep(pause)
        try:
            return _post(*args, **kw)
        except NoAnswer as e:
            err = e
    raise err


def pair(
    text: str, code: str, name: str | None = None, *, studio: bool = False, files: mesh.Files | None = None
) -> dict[str, Any]:
    """Pair with the device at ``text`` using the ``code`` shown on its screen, so that each may use the other; the new
    entry. PairError when it is refused, when the other side does not prove it knows the code, when the address is not
    on this network, or when the connection breaks: then neither device keeps anything that counts. A device with an
    older Rushes pairs in one direction (the entry has no ``link``). ``reached`` in the entry: whether that device could
    reach this one just now (absent: this one is not shared)."""
    url = address(text)
    if len(lan.normal_code(code)) != lan.CODE_DIGITS:
        raise PairError(f"the code has {lan.CODE_DIGITS} digits")
    at, pin = _reach(url, studio=studio)
    files = files or mesh.Files.at()
    name = mesh.said_name(name or local_name())
    try:
        exchange = lan.ClientExchange(code, pin)
        own = files.pin()
    except RuntimeError as e:
        raise PairError(str(e)) from e
    listening = files.listening()
    source = listening[0] if listening else None
    offer = {"cert": own, "port": listening[1] if listening else 0, "sharing": listening is not None}
    first: dict[str, Any] = {"msg": exchange.msg.hex(), "name": name}
    if own != pin:  # a device has no second direction with itself
        first |= {"v": lan.VERSION, "offer": offer}
    got = _post(at, "/v1/pair", first, pin, source=source)
    left = got.get("tries_left")
    both = own != pin and got.get("v") == lan.VERSION
    theirs = secrets.token_urlsafe(32)  # what that device will show here; only its sha256 stays on this one
    try:
        if both:
            mine = exchange.finish_both(got, offer, name, theirs)
        else:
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
    proof = {"session": str(got.get("session") or ""), "confirm": mine}
    if not both:
        done = _post(at, "/v1/pair/confirm", proof, pin)
        entry = _entry(url, pin, done)
        _add(entry, files)
        return entry
    link = exchange.link
    files.reserve(link=link, name=str(got.get("name") or ""), token=theirs, pin=pin)
    try:
        done = _persist(at, "/v1/pair/confirm", proof | {"token": theirs}, pin, source=source)
        entry = _entry(url, pin, done) | {"link": link, "peer": mesh.said_name(got.get("name")), "sharing": True}
        replaced = files.decide(link, entry)
        # The other device keeps the pair only once this one has used its token: until then nothing there counts.
        body = {"link": link, "port": offer["port"] or None, "sharing": offer["sharing"], "name": name}
        answer = _persist(at, "/v1/pair/here", body, pin, entry["token"], source=source)
    except BaseException as e:
        files.forget(link=link, tell=True)  # the notice takes back whatever that device kept
        if isinstance(e, (NoAnswer, Unpaired)):
            raise PairError(BROKEN) from e
        if isinstance(e, lan.PairingRefused):
            raise PairError(str(e)) from e
        raise
    if answer.get("reached") is False:
        with contextlib.suppress(OSError):
            files.edit(entry["id"], reached=False)  # until that device gets here (`mesh.Files.here`)
    if replaced:
        with contextlib.suppress(OSError):
            mesh.send_notices(files, only=replaced)
    return entry | ({"reached": answer["reached"] is True} if "reached" in answer else {})


def join(url: str, pin: str, said: dict[str, Any], files: mesh.Files) -> dict[str, Any]:
    """Pair with the device ``pin`` this one was introduced to (`rushes.members`), in both directions: mutual TLS shows each
    of the two that the other one holds the key of the certificate it was told. ``said``: what this owner allows it."""
    pem, own = files.folder / "worker.pem", files.pin()
    listening, name, theirs = files.listening(), mesh.said_name(local_name()), secrets.token_urlsafe(32)
    source, sharing = (listening[0] if listening else None), listening is not None
    if own == pin:
        raise PairError("that is this device")
    here = {"port": listening[1] if listening else 0, "sharing": sharing, "name": name}
    got = _post(url, "/v1/pair/join", here | {"token": theirs}, pin, source=source, pem=pem)
    if not lan.good_token(got.get("token")) or got.get("link") != lan.join_link(theirs, got["token"]):
        raise PairError("that device did not take the introduction")
    link, peer = got["link"], mesh.said_name(got.get("name"))
    entry = _entry(url, pin, got) | {"link": link, "peer": peer, "sharing": True}
    try:
        files.reserve(link=link, name=peer, token=theirs, pin=pin, said=said)
        files.decide(link, entry)
        body = here | {"link": link, "port": here["port"] or None}
        answer = _persist(url, "/v1/pair/here", body, pin, entry["token"], source=source)
    except BaseException as e:
        files.forget(link=link, tell=True)
        if isinstance(e, (mesh.PairedBefore, lan.PairingRefused)):
            raise PairError("the two are paired already, or the introduction ended") from e
        raise
    if answer.get("reached") is False:
        with contextlib.suppress(OSError):
            files.edit(entry["id"], reached=False)
    return entry


def _entry(url: str, pin: str, done: dict[str, Any]) -> dict[str, Any]:
    token = done.get("token")
    if not isinstance(token, str) or len(token) < 16:
        raise PairError("the other computer did not send a token")
    return {"id": uuid.uuid4().hex[:12], "url": url, "token": token, "pin": pin, "name": "", "off": [], "pair": done.get("id")}


def _add(entry: dict[str, Any], files: mesh.Files | None = None) -> None:
    """A pair in one direction. Pairing again replaces the pair with that address."""
    with (files or mesh.Files.at()).change() as d:
        for w in [w for w in d.access if "pending" not in w and w["url"] == entry["url"]]:
            d.access.remove(w)
            if w.get("link"):  # that device runs an older Rushes now: what this one gave it before is void
                d.grants = [g for g in d.grants if g.get("link") != w["link"]]
        d.access.append(entry)


def remove(worker_id: str, also: bool = False) -> bool:
    """End the pair with a device, both directions: here now, there when it answers (it may be asleep: then it is told as
    soon as it is reachable, `rushes.mesh.Keeper`). ``also``: the own devices that joined the mesh through it, too."""
    return find(worker_id) is not None and mesh.end(mesh.Files.at(), worker=worker_id, also=also)


def use_both_ways(worker_id: str) -> dict[str, Any]:
    """Offer a device this one already uses, by a pair in one direction, to use this one too: its owner has to agree
    there. The number both screens show, and the state (``waiting``, or ``agreed``)."""
    files = mesh.Files.at()
    if (w := find(worker_id)) is None:
        raise PairError("that device is not paired with this one")
    listening = files.listening()
    if listening is None:
        raise PairError("switch on Others may use this device first")
    try:
        own = files.pin()
        o = files.offer(worker_id, own)
    except (KeyError, RuntimeError, lan.PairingRefused) as e:
        raise PairError(str(e)) from e
    body = {"link": o["link"], "token": o["token"], "cert": own, "port": listening[1], "sharing": True, "name": local_name()}
    try:
        got = _post(w["url"], "/v1/pair/offer", body, w["pin"], w["token"], source=listening[0])
    except PairError as e:
        files.answered(worker_id, o["link"], False)
        if "not found" in str(e):
            raise PairError("update Rushes on that device first: its version pairs in one direction only") from e
        raise
    return {"number": o["number"], "state": str(got.get("state") or "waiting")}


def set_device(worker_id: str, backend: str, on: bool) -> dict[str, Any]:
    """Switch one of a worker's devices (a backend such as ``cuda``) on or off for Rushes."""
    with lan.locked(path()):
        rows = entries()
        w = next((x for x in rows if x["id"] == worker_id), None)
        if w is None:
            raise PairError("that device is not paired with this one")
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
    """Which computer to update when a worker runs another Rushes version: ``"this computer"``, ``"the other device"`` or
    None when they are the same."""
    from . import __version__  # noqa: PLC0415

    ours = ours or __version__
    if not theirs or theirs == ours:
        return None
    return "this computer" if _version_tuple(theirs) > _version_tuple(ours) else "the other device"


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
    reported = remote.printable(known.get("computer", "") or (stored or {}).get("peer", ""), 60)
    chosen = stored.get("name") if stored is not None else settings.computer_names().get("env")
    if chosen and chosen in {machine, *(part["name"] for part in _components(known))}:
        chosen = ""  # before computers had names, pairing stored the graphics card's here: nobody chose it
    default = reported or machine or gpu or address
    return {"name": chosen or default, "default_name": default, "machine": machine}


def quiet(cfg: Any) -> bool:
    """That device's owner has not switched on Others may use this device (it said so itself)."""
    return bool(cfg.worker_id) and (find(cfg.worker_id) or {}).get("sharing") is False


def row(cfg: Any, *, patient: bool = False, ask: bool = True) -> dict[str, Any]:
    """What the studio shows of one worker, asked once with a short timeout (``patient``: a run's, for one that was just
    switched on and still looks at its devices): its address, name, version, state, why,
    which side to update, and each device with its memory and its switch. Never the token. ``ask`` False: a device that said
    it is not shared, listed with that reason and what was known of it."""
    from . import __version__  # noqa: PLC0415
    from .engines import remote  # noqa: PLC0415

    if ask:
        st = remote.doctor_probe_config(cfg, wake=patient)
    else:
        st = remote.RemoteStatus("off", mesh.NOT_SHARED, worker=remote.display_url(cfg.url), client=remote.Client(cfg))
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
    state = st.state if st.state in ("ok", "busy", "off") else ("update" if st.state == "protocol" else "missing")
    why = st.reason
    if side and st.version:
        state, why = "update", f"it runs Rushes {st.version} and this computer {__version__}: update {side}"
    elif cfg.worker_id and st.state == "unreachable":
        why = f"{why}. If it is on and shared, its firewall may be keeping this one out: {LOOK_THERE}"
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
        # a pair in both directions; what an offer for the other direction waits for, or what became of it
        "both": bool((stored or {}).get("link")),
        "reached": (stored or {}).get("reached") is not False,  # False: it got no answer from this device when they were paired
        "offer": ((stored or {}).get("offer") or {}).get("number"),
        "said": (stored or {}).get("said"),
    }


def _configs() -> list[Any]:
    from .engines import remote  # noqa: PLC0415

    try:
        return remote.configs_from_env(quiet=True)
    except OSError:
        return [c for c in remote.configs_from_env({}, quiet=True) if c.worker_id]  # an unreadable token file: the paired ones


def rows(paired: bool = False) -> list[dict[str, Any]]:
    """Every device this one may use, asked now; one whose owner does not share it is listed with that reason.
    ``paired``: only the paired ones, over their pinned connection. The worker of RUSHES_REMOTE_URL is then neither asked
    nor sent its token."""
    return [row(c, ask=not quiet(c)) for c in _configs() if c.worker_id or not paired]


def look_again() -> None:
    """Without a studio running (the command line): ask the devices that said they are not shared whether they are now,
    and those that were offered the other direction what their owner said."""
    files = mesh.Files.at()
    for w in entries():
        with contextlib.suppress(PairError):
            if w.get("offer"):
                mesh.ask_again(files, w)
            elif w.get("link") and w.get("sharing") is False:
                mesh.hello(files, w, files.listening(), timeout=5.0)
                files.edit(w["id"], sharing=True)


def config_of(worker_id: str) -> Any:
    from .engines import remote  # noqa: PLC0415

    cfg = next((c for c in remote.configs_from_env(quiet=True) if (c.worker_id or ENV_ID) == worker_id), None)
    if cfg is None:
        raise PairError("that device is not set up on this one")
    return cfg


def set_name(worker_id: str, name: str) -> None:
    """Only an explicit rename changes a local alias. Empty restores the reported name."""
    if worker_id in ("local", ENV_ID):
        if worker_id == ENV_ID and not os.environ.get("RUSHES_REMOTE_URL", "").strip():
            raise PairError("No address is set for the other device.")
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
