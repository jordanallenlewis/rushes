"""The device mesh: both directions of a pair (docs/design/plans/home-computers.md section 5.4, docs/how-to/two-computers.md).

Every device keeps two files: ``worker/pairs.json``, who may use this device (a token's sha256, never the token), and
``workers.json``, the devices this one may use (their token and pinned certificate). A pair that works in both directions
is one **link**: one row in each file, on both devices, with the same ``link`` id, which both derive from the code
exchange (`rushes.lan`). The rows of a link live and end together:

- Pairing writes them ``pending`` on the device that shows the code. The device that typed it writes its own rows, which
  is the decision, and says so (``POST /v1/pair/here`` with its new token); only that makes the pending rows count. When
  it cannot say so it takes its rows back. Pending rows count for nothing and end after `PENDING_S`.
- `Files.settle` finishes or undoes what a crash between the two files left behind.
- `Files.forget` ends a link on both sides: here at once, there with a kept notice (``removed`` in workers.json) that is
  sent until the other device takes it. A device that was not reached learns it from the other side's answer, too: a
  token that is known to be unknown (``"paired": false``, over the pinned certificate).
- A pair in one direction (made by an older Rushes) gets the other one after a click on each device (`Files.offer`,
  `rushes.lan.Pairing.ask`), with a number both screens show.

`Keeper` runs beside the studio and ``rushes worker share``. It only calls devices this one is paired with: it says where
this device listens and whether it is shared, sends kept notices and asks for the answer to an offer.

Invariants:
- A pair counts on both devices or on neither, whatever breaks in between. Test: tests/test_mesh.py::test_a_broken_connection_never_leaves_half_a_pair
- A paired device changes only its own link: its address, shared or not. Test: tests/test_mesh.py::test_a_paired_device_cannot_widen_its_rights
- A pair in one direction gets the other one only with a click on each device. Test: tests/test_mesh.py::test_an_old_pair_gets_the_other_direction_with_a_click_on_each_device
- Removing a link on one device ends it on the other, also when that one was off. Test: tests/test_mesh.py::test_a_removed_pair_reaches_a_device_that_was_off
- Only this device's owner opens its projects to a paired one, and says it is their own. Test: tests/test_mesh_projects.py::test_a_pair_never_opens_projects_by_itself
- Two devices paired with a third are not paired with each other, unless the owners call all of them their own
  (`rushes.members`). Test: tests/test_mesh.py::test_three_devices_are_paired_by_people_only
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import threading
import time
import urllib.parse
import uuid
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import lan

log = logging.getLogger(__name__)
PENDING_S = 60.0  # an unfinished pair counts for nothing and is dropped after this long
TICK_S = 10.0  # the keeper looks at the files this often; it calls nobody while nothing changed
LOOK_S = 60.0  # ... and checks its own listener this often
HELLO_S = 120.0  # ... and says hello to every device it is linked with this often
EACH_S = 30.0  # one device's turn in a round
RETRY_S = (10.0, 30.0, 60.0)  # pauses after a device did not answer
KEEP_NOTICE_S = 90 * 86400.0  # a removal that never reached the other device
LINK_RE = re.compile(r"^[0-9a-f]{24}$")
PIN_RE = re.compile(r"^[0-9a-f]{64}$")
NOT_SHARED = "its owner has not switched on Others may use this device"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_link() -> str:
    return secrets.token_hex(12)


def said_name(name: Any) -> str:
    """A name another device sent, for a screen."""
    return "".join(ch for ch in str(name or "") if ch.isprintable())[:60]


def url_at(address: str, port: Any) -> str | None:
    """Where the device that calls from ``address`` listens: only ever the address the call came from, never one it
    names, and only on the user's own network."""
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536 or "%" in address:
        return None
    if not lan.private(address):
        return None
    return f"https://{f'[{address}]' if ':' in address else address}:{port}"


def number(showing_pin: str, asking_pin: str, link: str, token: str) -> str:
    """Six digits both screens show while one device asks for the other direction: they differ when somebody else asks."""
    n = int.from_bytes(hashlib.sha256("|".join((showing_pin, asking_pin, link, token)).encode()).digest()[:8], "big")
    return lan.shown(f"{n % 10**6:06d}")


def _is_ip(host: str | None) -> bool:
    try:
        ipaddress.ip_address(host or "")
    except ValueError:
        return False
    return True


def _expired(row: dict[str, Any]) -> bool:
    until = row.get("pending")
    return bool(until) and isinstance(until, (int, float)) and until < time.time()


@dataclass
class Rows:
    """Both files, read under their locks (`Files.change`)."""

    grants: list[dict[str, Any]]  # who may use this device
    access: list[dict[str, Any]]  # the devices this one may use
    removed: list[dict[str, Any]]  # notices for devices whose pair was removed here
    told: list[str] = field(default_factory=list)  # the tokens of the notices this change added

    def grant(self, link: str) -> dict[str, Any] | None:
        return next((g for g in self.grants if link and g.get("link") == link), None)

    def by_token(self, token: str) -> dict[str, Any] | None:
        """The row of ``token``, a pending one too, unless it has expired."""
        want = digest(token)
        for g in self.grants:
            if hmac.compare_digest(str(g.get("token_sha256", "")), want) and not _expired(g):
                return g
        return None

    def reach(self, link: str) -> dict[str, Any] | None:
        return next((w for w in self.access if link and w.get("link") == link), None)

    def paired(self, pin: str) -> bool:
        """There is a pair with the device of this certificate that counts, in whichever direction."""
        return any(r.get("pin") == pin and "pending" not in r for r in (*self.grants, *self.access))

    def stands(self, g: dict[str, Any], pin: str) -> bool:
        """The pair of the grant ``g`` with the device ``pin`` may count now. One made by an introduction (``via``) only while
        the device that made it is still this owner's own, and never in the place of another pair."""
        if not g.get("via"):
            return True
        by = any(x.get("pin") == g.get("via_pin") and x.get("own") is True and "pending" not in x for x in self.grants)
        return by and not self.paired(pin)

    def tell(self, w: dict[str, Any]) -> None:
        self.removed.append({"url": w["url"], "pin": w["pin"], "token": w["token"], "at": int(time.time())})
        self.told.append(w["token"])

    def replace(self, *, pin: str, url: str, keep: str) -> None:
        """One pair per device: a new one with the certificate ``pin`` ends the ones before it, on both sides. A pair in
        one direction with another certificate on the same address can no longer work and is dropped; a link stays, since
        its device says where it is when it has moved (`here`)."""
        for w in [
            w
            for w in self.access
            if "pending" not in w and w.get("link") != keep and (w["pin"] == pin or (w["url"] == url and not w.get("link")))
        ]:
            self.access.remove(w)
            if w["pin"] == pin:
                self.tell(w)
            links = {str(w.get("link") or ""), str((w.get("offer") or {}).get("link") or "")} - {""}
            self.grants = [g for g in self.grants if g.get("link") not in links]
        self.grants = [g for g in self.grants if "pending" in g or g.get("pin") != pin or g.get("link") == keep]


@dataclass(frozen=True)
class Files:
    """One device's two files. The grants are always written first, so what a crash can leave between them is known
    (`settle`)."""

    pairs: Path
    access: Path

    @classmethod
    def at(cls, folder: Path | None = None) -> Files:
        """This device's own files, or those beside another certificate folder (tests, a second set-up)."""
        from . import workers  # noqa: PLC0415
        from .worker import share_folder  # noqa: PLC0415

        own = share_folder()
        folder = Path(folder) if folder is not None else own
        return cls(folder / "pairs.json", workers.path() if folder == own else folder / "workers.json")

    @property
    def folder(self) -> Path:
        return self.pairs.parent

    @contextlib.contextmanager
    def change(self) -> Iterator[Rows]:
        """A read-modify-write of both files under both locks, always taken in this order. OSError when one of them
        cannot be read now: then nothing is written (it may be fine a moment later)."""
        with lan.locked(self.pairs), lan.locked(self.access):
            a, b = lan.read_doc(self.pairs), lan.read_doc(self.access)
            rows = Rows(lan.pair_rows(a), access_rows(b), notices(b))
            before = copy.deepcopy(rows)
            rows.grants = [g for g in rows.grants if not _expired(g)]
            rows.access = [w for w in rows.access if not _expired(w)]
            yield rows
            if rows.grants != before.grants:
                lan._write_private(self.pairs, json.dumps({"pairs": rows.grants}, indent=2).encode())
            if rows.access != before.access or rows.removed != before.removed:
                write_access(self.access, rows.access, rows.removed)

    def read(self) -> Rows:
        b = lan.read_doc(self.access)
        return Rows(lan.pair_rows(lan.read_doc(self.pairs)), access_rows(b), notices(b))

    # ---- pairing with a code
    def reserve(
        self,
        *,
        link: str,
        name: str,
        token: str,
        pin: str,
        access: dict[str, Any] | None = None,
        until: float | None = None,
        said: dict[str, Any] | None = None,
    ) -> str:
        """The rows of a pair that is not decided yet; the id of the new grant. They count for nothing. ``said``: what this
        owner allows a device that was introduced (`rushes.members.Members.expected`); such a pair never takes the place of
        another one (`PairedBefore`)."""
        pending = time.time() + PENDING_S if until is None else until
        gid = uuid.uuid4().hex[:12]
        with self.change() as d:
            if said is not None:
                if d.paired(pin):
                    raise PairedBefore
                d.grants = [g for g in d.grants if g.get("pin") != pin]  # a try before this one that broke off
                d.access = [w for w in d.access if w["pin"] != pin]
            d.grants.append(
                {
                    "id": gid,
                    "name": said_name(name) or "a device",
                    "token_sha256": digest(token),
                    "added": int(time.time()),
                    "used": None,
                    "link": link,
                    "pin": pin,
                    "pending": pending,
                }
                | (said or {})
            )
            if access is not None:
                row = {"id": uuid.uuid4().hex[:12], "name": "", "off": [], "link": link, "pin": pin}
                d.access.append({**row, **access, "pending": pending})
        return gid

    def decide(self, link: str, entry: dict[str, Any]) -> list[str]:
        """This device's decision for the pair ``link`` it typed the code for: both rows count now. The tokens of the
        pairs with that device this one replaced (`send_notices`)."""
        with self.change() as d:
            g = d.grant(link)
            if g is None:
                raise lan.PairingRefused("this took too long: show a new code on that device")
            if not d.stands(g, entry["pin"]):
                raise lan.PairingRefused("the two are paired already, or the introduction ended")
            g.pop("pending", None)
            d.replace(pin=entry["pin"], url=entry["url"], keep=link)
            d.access.append(entry)
        return d.told

    def here(self, token: str, address: str, body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """A paired device says where it listens and whether it is shared (``POST /v1/pair/here``): ``(answer, the new
        pair or None)``. For a pending link this is the other side's decision. It changes the caller's own link only."""
        link, new = str(body.get("link") or ""), None
        with self.change() as d:
            g = d.by_token(token)
            w = d.reach(link)
            if g is None or ("pending" in g and (w is None or g.get("link") != link)):
                raise lan.NotPaired("this device is not paired with that one")
            if "pending" in g or (w is not None and "pending" in w and not g.get("link") and w.get("for") == g["id"]):
                assert w is not None
                if not d.stands(g, w["pin"]):
                    raise lan.NotPaired("the two are paired already, or the introduction ended")
                g.pop("pending", None)
                g.update(link=link, pin=w["pin"])
                w.pop("pending", None)
                w.pop("for", None)
                d.replace(pin=w["pin"], url=w["url"], keep=link)
                new = g
            if link and g.get("link") == link and w is not None:
                w.pop("reached", None)  # it got here, whatever kept it out when the two were paired
                moved(w, url_at(address, body.get("port")))
                w["sharing"] = body.get("sharing") is True and url_at(address, body.get("port")) is not None
                if name := said_name(body.get("name")):
                    w["peer"] = g["name"] = name
            answer = {"ok": True, "link": g.get("link")}, dict(new) if new else None
        if new and new.get("own") is True:
            from .members import Members  # noqa: PLC0415

            if new.get("via"):
                Members(self).introduced(new["pin"], str(new.get("via_pin") or ""))
            else:  # said while the pair had one direction
                Members(self).joined(new["pin"])
        return answer

    # ---- the other direction for a pair made before
    def offer(self, worker_id: str, own_pin: str) -> dict[str, Any]:
        """Offer the device ``worker_id``, which this one already uses, to use this one too: what to send it. The rows
        count only once its owner agreed (`answered`)."""
        link, token = new_link(), secrets.token_urlsafe(32)
        with self.change() as d:
            w = next((w for w in d.access if w["id"] == worker_id and "pending" not in w), None)
            if w is None:
                raise KeyError(worker_id)
            if w.get("link"):
                raise lan.PairingRefused("you may already use each other")
            if old := w.get("offer"):
                d.grants = [g for g in d.grants if g.get("link") != old["link"]]
            code = number(w["pin"], own_pin, link, token)
            w["offer"] = {"link": link, "number": code}
            w.pop("said", None)
            d.grants.append(
                {
                    "id": uuid.uuid4().hex[:12],
                    "name": w.get("name") or w.get("peer") or urllib.parse.urlsplit(w["url"]).hostname or "a device",
                    "token_sha256": digest(token),
                    "added": int(time.time()),
                    "used": None,
                    "link": link,
                    "pin": w["pin"],
                    "pending": 0,  # until the other owner answered, however long this device is off meanwhile
                }
            )
            return {"entry": dict(w), "link": link, "token": token, "number": code}

    def answered(self, worker_id: str, link: str, yes: bool, said: str = "") -> bool:
        """The other owner's answer to `offer`. True when both directions count here now."""
        with self.change() as d:
            w = next((w for w in d.access if w["id"] == worker_id), None)
            g = d.grant(link)
            if w is None or (w.get("offer") or {}).get("link") != link:
                return False
            w.pop("offer")
            if yes and g is not None:
                g.pop("pending", None)
                w["link"] = link
                return True
            d.grants = [x for x in d.grants if x.get("link") != link]
            if said:
                w["said"] = said
            return False

    def agree(self, pair_id: str, ask: dict[str, Any]) -> None:
        """This owner agreed to use the device of ``pair_id`` too: kept, and counts once that device says it is so."""
        with self.change() as d:
            if not any(g["id"] == pair_id and "pending" not in g and not g.get("link") for g in d.grants):
                raise lan.PairingRefused("that device is no longer paired in one direction")
            d.access = [w for w in d.access if w.get("for") != pair_id]
            row = {"id": uuid.uuid4().hex[:12], "name": "", "off": [], "for": pair_id, "pending": 0}
            d.access.append(row | {k: ask[k] for k in ("url", "token", "pin", "link", "peer", "sharing")})

    # ---- what this owner said about a paired device
    def say(
        self, pair_id: str, *, own: bool | None = None, projects: bool | None = None, also: bool = False
    ) -> dict[str, Any] | None:
        """This device's owner says about the device of ``pair_id``: it is their ``own`` too, and it may open the
        ``projects`` here (ADR 0027). Kept in its grant; a field that is missing there was never asked. The new row, or
        None for no such pair. Never called for a request from the network. An own device joins the mesh, one that is no
        longer called own leaves it, with ``also`` together with the devices that joined through it (`rushes.members`)."""
        from .members import Members  # noqa: PLC0415

        row = next((g for g in self.read().grants if g["id"] == pair_id and "pending" not in g), None)
        if row and own and row.get("own") is not True and row.get("link"):  # first the record: a removed member ends at once
            Members(self).joined(row["pin"])
        with self.change() as d:
            g = next((g for g in d.grants if g["id"] == pair_id and "pending" not in g), None)
            if g is None:
                return None
            g |= {k: v for k, v in (("own", own), ("projects", projects)) if v is not None}
            now = dict(g)
        if row and own is False and row.get("own") is True and row.get("link"):
            m = Members(self)
            m.removed(row["pin"], *(m.brought(row["pin"]) if also else ()), also=also)
            m.enforce(but=row["pin"])
        return now

    # ---- the end of a pair
    def forget(self, *, link: str = "", pair: str = "", worker: str = "", tell: bool) -> tuple[bool, list[str]]:
        """End a pair here, both directions of it: by its link, by the row under Share (``pair``) or by the row of the
        device this one uses (``worker``). ``tell``: keep a notice for the other device; False when it was the one that
        said so. ``(whether there was one, the tokens of the new notices)``."""
        with self.change() as d:
            links = {link} - {""}
            gone_g = [g for g in d.grants if g["id"] == pair]
            gone_w = [w for w in d.access if w["id"] == worker or (pair and w.get("for") == pair)]
            for row in (*gone_g, *gone_w):
                links |= {str(row.get("link") or ""), str((row.get("offer") or {}).get("link") or "")} - {""}
            gone_g += [g for g in d.grants if g not in gone_g and g.get("link") in links]
            gone_w += [w for w in d.access if w not in gone_w and w.get("link") in links]
            for w in gone_w:
                if tell and "pending" not in w:
                    d.tell(w)
            d.grants = [g for g in d.grants if g not in gone_g]
            d.access = [w for w in d.access if w not in gone_w]
            return bool(gone_g or gone_w), d.told

    def settle(self) -> None:
        """Finish or undo what a crash between the two files left: a decided grant completes its other row, or goes
        when there is none; a device this one uses without the grant that belongs to it is a removal that was cut off."""
        with self.change() as d:
            for g in [g for g in d.grants if g.get("link") and "pending" not in g]:
                w = d.reach(g["link"])
                asked = next((x for x in d.access if (x.get("offer") or {}).get("link") == g["link"]), None)
                if w is not None:
                    w.pop("pending", None)
                    w.pop("for", None)
                elif asked is not None:
                    asked["link"] = asked.pop("offer")["link"]
                else:
                    d.grants.remove(g)
            for w in [w for w in d.access if w.get("link") and "pending" not in w and d.grant(w["link"]) is None]:
                d.tell(w)
                d.access.remove(w)
            now = time.time()
            d.removed = [n for n in d.removed if now - n["at"] < KEEP_NOTICE_S]

    def one_way(self, worker_id: str) -> None:
        """The other device no longer holds its direction (its files were lost): this one takes back what belongs to it."""
        with self.change() as d:
            for w in d.access:
                if w["id"] == worker_id and (link := w.pop("link", None)):
                    d.grants = [g for g in d.grants if g.get("link") != link]

    def edit(self, worker_id: str, **values: Any) -> None:
        with self.change() as d:
            for w in d.access:
                if w["id"] == worker_id:
                    w |= values

    # ---- where this device listens
    def listening(self) -> tuple[str, int] | None:
        """``(address, port)`` while this device is shared, by whichever Rushes process: the note `listens` left, once
        the listener there shows this device's own certificate."""
        doc = lan._read_json(self.folder / "listening.json")
        if not isinstance(doc, dict):
            return None
        host, port = doc.get("host"), doc.get("port")
        if not isinstance(host, str) or not _is_ip(host) or (url := url_at(host, port)) is None:
            return None
        try:
            ok = lan.peer_fingerprint(url, 2.0) == self.pin()
        except (OSError, ValueError, RuntimeError):
            return None
        return (host, port) if ok else None

    def listens(self, at: tuple[str, int] | None) -> None:
        f = self.folder / "listening.json"
        if at is None:
            f.unlink(missing_ok=True)
        else:
            lan._write_private(f, json.dumps({"host": at[0], "port": at[1]}).encode())

    def pin(self) -> str:
        """The sha256 of this device's own certificate, made now when it has none."""
        return lan.ensure_cert(self.folder)[1]


def moved(w: dict[str, Any], url: str | None) -> None:
    """The device of ``w`` listens at ``url`` now. A name the user typed stays (it follows the device by itself); only
    its port changes."""
    if url is None:
        return
    old, new = urllib.parse.urlsplit(w["url"]), urllib.parse.urlsplit(url)
    if _is_ip(old.hostname):
        w["url"] = url
    elif old.port != new.port:
        w["url"] = f"https://{old.hostname}:{new.port}"


def access_rows(doc: Any) -> list[dict[str, Any]]:
    """The well-formed rows of workers.json, pending ones too."""
    rows = doc.get("workers") if isinstance(doc, dict) else None
    good = []
    for w in rows if isinstance(rows, list) else []:
        if isinstance(w, dict) and all(isinstance(w.get(k), str) and w[k] for k in ("id", "url", "token", "pin")):
            if not isinstance(w.get("offer"), dict) or not LINK_RE.match(str(w["offer"].get("link"))):
                w.pop("offer", None)
            good.append(w)
    return good


def notices(doc: Any) -> list[dict[str, Any]]:
    rows = doc.get("removed") if isinstance(doc, dict) else None
    return [
        n
        for n in (rows if isinstance(rows, list) else [])
        if isinstance(n, dict)
        and all(isinstance(n.get(k), str) and n[k] for k in ("url", "token", "pin"))
        and isinstance(n.get("at"), (int, float))
    ]


def write_access(f: Path, rows: list[dict[str, Any]], removed: list[dict[str, Any]]) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    doc = {"workers": rows} | ({"removed": removed} if removed else {})
    lan._write_private(f, (json.dumps(doc, indent=2) + "\n").encode())


# ------------------------------------------------------------------------------------------------- calls to the others
def hello(files: Files, w: dict[str, Any], at: tuple[str, int] | None, *, timeout: float = 10.0) -> dict[str, Any]:
    """Say where this device listens to the device of ``w`` (linked with this one); its answer. `workers.Unpaired` when
    it no longer knows this pair."""
    from . import workers  # noqa: PLC0415

    body = {"link": w["link"], "port": at[1] if at else None, "sharing": at is not None, "name": workers.local_name()}
    got = workers._post(w["url"], "/v1/pair/here", body, w["pin"], w["token"], source=at[0] if at else None, timeout=timeout)
    if got.get("link") != w["link"]:  # it still lets this device in, but does not hold the other direction
        files.one_way(w["id"])
    return got


def send_notices(files: Files, *, only: list[str] | None = None) -> list[str]:
    """Tell each device whose pair was removed here; the tokens of those that did not answer (told again later)."""
    from . import workers  # noqa: PLC0415

    missed = []
    for n in files.read().removed:
        if only is not None and n["token"] not in only:
            continue
        try:
            workers._post(n["url"], "/v1/pair", {}, n["pin"], n["token"], method="DELETE")
        except workers.NoAnswer:
            missed.append(n["token"])
            continue
        except workers.PairError:
            pass  # it answered: it does not know the pair any more, or is another device now
        with files.change() as d:
            d.removed = [x for x in d.removed if x["token"] != n["token"]]
    return missed


def end(files: Files, *, pair: str = "", worker: str = "", also: bool = False) -> bool:
    """This device's owner removes a pair: here now, there at once or as soon as that device is reachable (`Keeper`). A
    member of the mesh is removed from all of it, with ``also`` the devices that joined through it, too."""
    from .members import end_record  # noqa: PLC0415

    end_record(files, pair=pair, worker=worker, also=also)
    found, told = files.forget(pair=pair, worker=worker, tell=True)
    if told:
        send_notices(files, only=told)
    return found


class PairedBefore(Exception):
    """An introduction never replaces a pair that is there."""


def _quietly(fn: Any, *args: Any) -> None:
    with contextlib.suppress(OSError, RuntimeError):
        fn(*args)


ANSWERS = {
    "refused": "Its owner chose Not now.",
    "none": "Nobody answered there in time.",
}


class Keeper:
    """Keeps the links of this device true while Rushes runs (see the module docstring)."""

    def __init__(self, files: Files | None = None):
        self.files = files or Files.at()
        self.closing, self.woken = threading.Event(), threading.Event()
        self.said: dict[str, tuple[tuple[Any, ...], float]] = {}  # link -> what it was told, when
        self.after: dict[str, tuple[int, float]] = {}  # link or notice -> (misses, not before)
        self.turns: dict[str, threading.Thread] = {}  # the turns that did not end yet
        self.at: tuple[tuple[str, int] | None, float] = (None, 0.0)  # where this device listens, and until when that holds

    def start(self) -> Keeper:
        threading.Thread(target=self._run, daemon=True, name="rushes-mesh").start()
        return self

    def stop(self) -> None:
        self.closing.set()
        self.woken.set()

    def last_word(self) -> None:
        """Before this process ends with sharing switched off: say so to the devices this one is paired with."""
        self.stop()
        with contextlib.suppress(OSError, RuntimeError):
            for w in self.files.read().access:
                if w.get("link") and "pending" not in w and w.get("sharing") is not False:
                    _quietly(self._say_off, w)

    def _say_off(self, w: dict[str, Any]) -> None:
        from . import workers  # noqa: PLC0415

        with contextlib.suppress(workers.PairError):
            hello(self.files, w, None, timeout=2.0)

    def nudge(self) -> None:
        """Something changed on this device: tell the others now, those that did not answer before too."""
        self.after.clear()
        self.at = (None, 0.0)
        self.woken.set()

    def _run(self) -> None:
        while not self.closing.is_set():
            _quietly(self.tick)
            self.woken.wait(TICK_S)
            self.woken.clear()

    def _missed(self, key: str) -> None:
        n = self.after.get(key, (0, 0.0))[0]
        self.after[key] = (n + 1, time.monotonic() + RETRY_S[min(n, len(RETRY_S) - 1)])

    def _due(self, key: str) -> bool:
        return time.monotonic() >= self.after.get(key, (0, 0.0))[1]

    def _each(self, turns: Iterable[tuple[str, str, Callable[[], Any]]]) -> set[str]:
        """A turn for each device, ``(key, address, what)``, all at the same time: the keys of those that went well. Whatever
        one answers, and however slowly, the others get their turn: it has `EACH_S`, and none again before that one ended."""
        from . import workers  # noqa: PLC0415

        ended: dict[str, BaseException | None] = {}

        def turn(key: str, url: str, what: Callable[[], Any]) -> None:
            try:
                what()
                ended[key] = None
            except workers.PairError as e:  # off, an older Rushes, or its owner has not said that this one is their own
                ended[key] = e
            except Exception as e:  # noqa: BLE001
                log.warning("the device at %s was skipped this time (%s)", url, type(e).__name__)
                ended[key] = e

        begun: list[tuple[str, str, threading.Thread]] = []
        for key, url, what in turns:
            if self.closing.is_set() or ((old := self.turns.get(key)) is not None and old.is_alive()):
                continue
            self.turns[key] = t = threading.Thread(target=turn, args=(key, url, what), daemon=True, name="rushes-mesh-turn")
            t.start()
            begun.append((key, url, t))
        until, well = time.monotonic() + EACH_S, set[str]()
        for key, url, t in begun:
            t.join(max(0.0, until - time.monotonic()))
            if t.is_alive():
                log.warning("the device at %s takes too long: skipped this time", url)
            else:
                del self.turns[key]
                if ended.get(key, t) is None:
                    self.after.pop(key, None)
                    well.add(key)
                    continue
            self._missed(key)
        return well

    def tick(self) -> None:
        from . import workers  # noqa: PLC0415

        rows = self.files.read()
        if not (rows.access or rows.removed or rows.grants):
            return
        self.files.settle()
        rows = self.files.read()
        self._each([(n["token"], n["url"], lambda n=n: self._notice(n)) for n in rows.removed if self._due(n["token"])])
        links = [w for w in rows.access if w.get("link") and "pending" not in w]
        asked = [w for w in rows.access if w.get("offer")]
        if not links and not asked:
            return
        at, until = self.at
        if time.monotonic() >= until or not (self.files.folder / "listening.json").exists():
            at = self.files.listening()
            self.at = (at, time.monotonic() + (LOOK_S if at else 0.0))
        self._each([(f"offer {w['id']}", w["url"], lambda w=w: ask_again(self.files, w)) for w in asked])
        due = {}
        for w in links:
            state = (at, w["url"], workers.local_name())
            told, when = self.said.get(w["link"], ((), 0.0))
            if self.closing.is_set() or not self._due(w["link"]):
                continue
            if told == state and time.monotonic() - when < HELLO_S and w.get("sharing") is not False:
                continue
            due[w["link"]] = state, (w["link"], w["url"], lambda w=w: self._hello(w, at))
        for link in self._each([turn for _, turn in due.values()]):
            self.said[link] = (due[link][0], time.monotonic())
        self.meet()

    def _hello(self, w: dict[str, Any], at: tuple[str, int] | None) -> None:
        from . import workers  # noqa: PLC0415

        try:
            hello(self.files, w, at)
        except workers.Unpaired:
            self.files.forget(link=w["link"], tell=False)
        else:
            if w.get("sharing") is False:  # it answers here, so it is shared
                self.files.edit(w["id"], sharing=True)

    def _notice(self, n: dict[str, Any]) -> None:
        from . import workers  # noqa: PLC0415

        if send_notices(self.files, only=[n["token"]]):
            raise workers.NoAnswer("not reached")

    def meet(self) -> None:
        """Talk with the members of the mesh, introduce those that do not know each other, and call the ones this device was
        introduced to (`rushes.members`)."""
        from . import members  # noqa: PLC0415

        m = members.Members(self.files)
        m.enforce()
        for again in (False, True):
            own = m.own()
            news = f"{members.state(self.files.folder)}|{sorted(w['pin'] for w, _ in own)}"
            mail = {t["to"] for t in m.read()["mail"]}
            turns = []
            for w, g in own:
                key = f"mesh {w['link']}"
                told, when = self.said.get(key, ((), 0.0))
                due = w["pin"] in mail or told != (news,) or time.monotonic() - when >= HELLO_S
                if self.closing.is_set() or not due or not self._due(key):
                    continue
                turns.append((key, w["url"], lambda w=w, g=g: members.call(m, w, g)))
            for key in self._each(turns):
                self.said[key] = ((news,), time.monotonic())
            if again or not m.introduce():
                break
        waiting: dict[str, list[dict[str, Any]]] = {}
        for t in m.waiting():  # several members may have introduced the same device, with other addresses
            waiting.setdefault(t["pin"], []).append(t)
        self._each([(f"join {pin}", ts[0]["url"], lambda ts=ts: m.join(*ts)) for pin, ts in waiting.items()])


def ask_again(files: Files, w: dict[str, Any]) -> str:
    """Ask what the other owner answered to this device's offer: ``waiting``, ``agreed``, ``refused`` or ``none``."""
    from . import workers  # noqa: PLC0415

    link = w["offer"]["link"]
    try:
        got = workers._post(w["url"], "/v1/pair/offer", {"link": link}, w["pin"], w["token"])
    except workers.NoAnswer:
        return "waiting"
    except workers.PairError:
        got = {"state": "none"}
    state = got.get("state")
    if state == "agreed" and files.answered(w["id"], link, True):
        row = next((x for x in files.read().access if x["id"] == w["id"]), None)
        if row is not None:
            with contextlib.suppress(workers.PairError):  # the keeper says it again
                hello(files, row, files.listening())
        return "agreed"
    if state != "waiting":
        files.answered(w["id"], link, False, ANSWERS.get(str(state), ANSWERS["none"]))
        return "refused" if state == "refused" else "none"
    return "waiting"
