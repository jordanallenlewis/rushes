"""One mesh, not only pairs: the devices of one person find each other (docs/design/plans/mesh-projects.md section 10).

A device is a **member** for this one when they are linked (`rushes.mesh`) and this owner said that it is their own
(``own`` in its grant). Members speak to each other with ``POST /v1/mesh``, over the pinned certificate and with the
token of their pair, and only when both owners said so. Such a call and its answer carry the same things:

- **Records**, one for each device that joined or was removed: a counter, which of the two, since when, and through which
  members the word came (``by``). Joining (a code typed by a person, and the word that it is their own) and removing add
  one to the counter. The higher one wins; at the same number removed wins. A member whose record says removed loses its
  link here, and no introduction brings it back.
  A word that came through a device that was removed has no standing against that: whatever a hostile device made the
  others believe before, its own removal and that of the devices it brought in count (`_counts`).
- **Links**: which members the sender is linked with. A device that sees two of its members without a link introduces
  them.
- **Introductions**: the certificate and the address of the other device, for both of them. One calls the other with
  mutual TLS (`rushes.lan.server_context`): each proves with its key that it is the device of that certificate, and over
  that connection each makes a new token for the other. The one that introduced them holds neither key nor token, so it
  can be neither of the two and learns nothing of their pair. A pair that is there is never replaced.
- **Its certificate**, for such an introduction.

A device that was introduced gets what this owner allowed the one that introduced it, and its row says ``via`` whom it came.
So every own device can bring in others, and remove them: that is what calling a device your own means.
Everything is kept in ``worker/members.json``. Nothing here is a vote or a shared key: every device decides for itself.

Invariants:
- Only devices both owners called their own introduce anybody. Test: tests/test_members.py::test_somebody_elses_device_brings_nobody_in
- A removed device does not come back without a code typed by a person. Test: tests/test_members.py::test_a_removed_device_does_not_come_back_by_itself
- An introduction pairs only the two devices whose keys it names, and replaces no pair. Test: tests/test_members.py::test_the_one_that_introduces_can_be_neither_of_the_two
- What a member sends is bounded and checked before it is kept. Test: tests/test_members.py::test_made_up_messages_change_nothing
- No member keeps a removal from the others. Test: tests/test_members.py::test_made_up_records_do_not_stop_a_removal
- What a device said about itself and its helpers does not outlast its removal. Test: tests/test_members.py::test_a_pumped_counter_does_not_outlast_a_removal
- A device cannot hide who brought it in. Test: tests/test_members.py::test_a_device_shown_to_one_member_only_goes_with_the_one_that_brought_it
"""

from __future__ import annotations

import base64
import contextlib
import copy
import ipaddress
import json
import re
import time
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import lan, mesh

MEMBERS_PATH = "/v1/mesh"
MOST_RECORDS, MOST_LINKS, MOST_TICKETS = 256, 64, 16
MOST_NEW = 64  # records of devices this one never heard of, kept from one member
ROOM = 64  # records only a person at this device, or one about a device it is linked with, may fill
MOST_BY, SHORT = 8, 16  # through how many members a word came, and how much of a certificate's hash names one there
MOST_N, STEP = 2**53, 64  # a counter moves this far at most with one message: nobody can use it up
KEEP_RECORD_S = 180 * 86400.0  # a record about a device this one is not linked with ends after this
CERT_BYTES = 2048
MESSAGE_BYTES = 128 * 1024
TICKET_S = 600.0
SEEN_S = 600.0  # what a member said about its links is used this long
TURN_S = 20.0  # the device with the higher certificate waits this long for the other one to call
AGAIN_S = (30.0, 120.0, 600.0, 3600.0)  # pauses between introductions of the same two devices
CALLS, CALLS_S = 30, 60.0  # a member may call this often
SHORT_RE = re.compile(rf"^[0-9a-f]{{{SHORT}}}$")


class NotOwn(PermissionError):
    """This owner did not say that the calling device is their own."""


def is_pin(v: Any) -> bool:
    return isinstance(v, str) and bool(mesh.PIN_RE.match(v))


def good_url(v: Any) -> str | None:
    """``v`` when it is the address of a device on the user's own network, as `rushes.mesh.url_at` writes it."""
    if not isinstance(v, str) or len(v) > 100:
        return None
    try:
        p = urllib.parse.urlsplit(v)
        return v if mesh.url_at(p.hostname or "", p.port) == v else None
    except ValueError:
        return None


def near(url: str, giver: str | None) -> bool:
    """A member may name an address in its own network, or the port every shared device has: an introduction is not a way
    to make this device call something else that listens somewhere."""
    p = urllib.parse.urlsplit(url)
    at = ipaddress.ip_address(p.hostname or "")
    by = ipaddress.ip_address(urllib.parse.urlsplit(giver).hostname or "") if giver else None
    if at.is_loopback:
        return by is not None and by.is_loopback
    if p.port == lan.SHARE_PORT:
        return True
    return by is not None and at in ipaddress.ip_network(f"{by}/{24 if by.version == 4 else 64}", strict=False)


def cert_of(text: Any, pin: str) -> bytes | None:
    """The certificate in ``text`` (base64) when it is the one with the hash ``pin``."""
    if not isinstance(text, str) or len(text) > CERT_BYTES:
        return None
    try:
        der = base64.b64decode(text, validate=True)
    except ValueError:
        return None
    return der if lan.fingerprint(der) == pin and lan.one_certificate(der) else None


def _record(r: Any) -> dict[str, Any] | None:
    if not isinstance(r, dict) or set(r) != {"n", "removed", "at", "by"} or not isinstance(r["removed"], bool):
        return None
    if any(isinstance(r[k], bool) or not isinstance(r[k], int) or not 0 < r[k] <= MOST_N for k in ("n", "at")):
        return None
    by = r["by"]
    if not isinstance(by, list) or len(by) > MOST_BY or not all(isinstance(b, str) and SHORT_RE.match(b) for b in by):
        return None
    return dict(r)


def _counts(new: dict[str, Any], old: dict[str, Any], gone: set[str]) -> tuple[bool, int]:
    """Whether the word ``new`` about a device takes the place of ``old``, and the counter to go on from. The higher counter
    wins, at the same one removed. A member can make a counter anything, so it says nothing in a word that came through one
    of the devices ``gone`` (the start of the hashes of those that were removed):

    - Joined by such a word: a removal always ends it, and it never ends a removal.
    - Removed by such a word: a person who paired the two again after that is right."""
    lost_new, lost_old = bool(gone & set(new["by"])), bool(gone & set(old["by"]))
    if new["removed"] and not old["removed"]:
        if lost_old:
            return True, 0
        if lost_new and old["at"] > new["at"]:
            return False, 0
    elif not new["removed"] and lost_new:
        return False, 0
    elif not new["removed"] and old["removed"] and lost_old and new["at"] > old["at"]:
        return True, 0
    n = min(new["n"], old["n"] + STEP)
    return (n, new["removed"]) > (old["n"], old["removed"]), old["n"]


def check_message(doc: Any, sender: str) -> dict[str, Any] | None:
    """What the member with the certificate ``sender`` said, in its one form, or None. More than the most, or one bad
    entry: None."""
    if not isinstance(doc, dict) or doc.get("v") != 1:
        return None
    records, links, tickets = doc.get("records"), doc.get("links"), doc.get("tickets")
    if not isinstance(records, dict) or not isinstance(links, list) or not isinstance(tickets, list):
        return None
    if len(records) > MOST_RECORDS or len(links) > MOST_LINKS or len(tickets) > MOST_TICKETS:
        return None
    if cert_of(doc.get("cert"), sender) is None or not all(is_pin(p) for p in links):
        return None
    if not all(is_pin(pin) and _record(r) for pin, r in records.items()):
        return None
    for t in tickets:
        if not isinstance(t, dict) or set(t) != {"pin", "url", "cert"} or not is_pin(t["pin"]):
            return None
        if cert_of(t["cert"], t["pin"]) is None or (t["url"] is not None and good_url(t["url"]) is None):
            return None
    return {"records": records, "links": links, "tickets": tickets, "cert": doc["cert"]}


class Members:
    """``members.json`` of one device. Its lock is never held while the files of the pairs are locked, or the other way."""

    def __init__(self, files: mesh.Files):
        self.files, self.path = files, files.folder / "members.json"

    def _clean(self, doc: Any) -> dict[str, Any]:
        d = doc if isinstance(doc, dict) else {}
        kinds = {"records": dict, "tickets": list, "mail": list, "seen": dict, "tried": dict, "along": dict}
        d = {k: d[k] if isinstance(d.get(k), kind) else kind() for k, kind in kinds.items()}
        now = time.time()
        d["tickets"] = [t for t in d["tickets"] if t["until"] > now]
        d["mail"] = [t for t in d["mail"] if t["until"] > now]
        d["along"] = {p: at for p, at in d["along"].items() if now - at < KEEP_RECORD_S}
        old = {p for p, r in d["records"].items() if now - r["at"] > KEEP_RECORD_S}
        if old and (old := old - self._linked() - {self.files.pin()}):
            d["records"] = {p: r for p, r in d["records"].items() if p not in old}
        return d

    def _linked(self) -> set[str]:
        rows = self.files.read()
        return {str(r["pin"]) for r in (*rows.grants, *rows.access) if r.get("pin") and "pending" not in r}

    def read(self) -> dict[str, Any]:
        return self._clean(lan.read_doc(self.path))

    @contextlib.contextmanager
    def change(self) -> Iterator[dict[str, Any]]:
        with lan.locked(self.path):
            d = self._clean(lan.read_doc(self.path))
            before = copy.deepcopy(d)
            yield d
            if d != before:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                lan._write_private(self.path, json.dumps(d, indent=1).encode())  # noqa: SLF001

    # ---- what a person decided on this device
    def _decide(self, d: dict[str, Any], pin: str, removed: bool) -> None:
        old = d["records"].pop(pin, {"n": 0})
        spare = MOST_RECORDS - 1
        if len(d["records"]) > spare:  # there is always room for what a person decides: the oldest word of others goes
            linked = self._linked()
            order = sorted(d["records"], key=lambda p: (p in linked, not d["records"][p]["by"], d["records"][p]["at"]))
            for p in order[: len(order) - spare]:
                del d["records"][p]
        d["along"].pop(pin[:SHORT], None)
        d["records"][pin] = {"n": min(old["n"] + 1, MOST_N), "removed": removed, "at": int(time.time()), "by": []}
        d["tried"] = {k: v for k, v in d["tried"].items() if pin not in k}
        if removed:
            d["tickets"] = [t for t in d["tickets"] if t["pin"] != pin]
            d["mail"] = [t for t in d["mail"] if pin not in (t["pin"], t["to"])]
            d["seen"].pop(pin, None)

    def joined(self, pin: str) -> None:
        """This owner said that the device ``pin``, paired with a code, is their own. This device is in the mesh, too."""
        me = self.files.pin()
        with self.change() as d:
            self._decide(d, pin, False)
            if d["records"].get(me, {}).get("removed"):
                self._decide(d, me, False)

    def removed(self, *pins: str, also: bool = False) -> None:
        """This owner removes the devices ``pins``. ``also``: and what joined through them, also a device this one only hears
        of later, from a member that did not know of the removal yet (`take`)."""
        with self.change() as d:
            for pin in pins:
                self._decide(d, pin, True)
                if also:
                    d["along"][pin[:SHORT]] = int(time.time())
            d["along"] = dict(sorted(d["along"].items(), key=lambda a: -a[1])[:MOST_RECORDS])

    def introduced(self, pin: str, via: str) -> None:
        """The two are linked now: the device ``pin`` joined through the member ``via``. The others hear that from here."""
        with self.change() as d:
            d["tickets"] = [t for t in d["tickets"] if t["pin"] != pin]
            r = d["records"].setdefault(pin, {"n": 1, "removed": False, "at": int(time.time()), "by": [via[:SHORT]]})
            if not r["removed"] and r["by"]:
                r["by"] = list(dict.fromkeys([*r["by"], via[:SHORT]]))[:MOST_BY]

    # ---- the members now
    def own(self) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """``(its row in workers.json, its grant)`` of every member linked with this device."""
        rows = self.files.read()
        found = []
        for w in rows.access:
            g = rows.grant(str(w.get("link") or "")) if "pending" not in w else None
            if g is not None and "pending" not in g and g.get("own") is True:
                found.append((w, g))
        return found

    def is_removed(self, pin: str) -> bool:
        return bool(self.read()["records"].get(pin, {}).get("removed"))

    def brought(self, pin: str) -> list[str]:
        """The members that joined through the member ``pin``, as far as this device knows: it introduced them here, the word
        that they joined came through it, or one that joined through it did so. Not those a person here called their own."""
        rows = {w["pin"]: g for w, g in self.own()}
        by = {p: set(r["by"]) for p, r in self.read()["records"].items()}
        for p, g in rows.items():
            by.setdefault(p, set()).add(str(g.get("via_pin") or "")[:SHORT])
        through, more = set[str](), {pin}
        while more:
            through |= more
            starts = {p[:SHORT] for p in more}
            more = {p for p, b in by.items() if p not in through and b & starts and (p not in rows or rows[p].get("via"))}
        return [p for p, g in rows.items() if p in through and p != pin and g.get("via")]

    def brought_names(self) -> dict[str, list[str]]:
        """For each member through which others joined (its pair's id): the names of those (`brought`)."""
        own = self.own()
        names = {w["pin"]: g["name"] for w, g in own}
        return {g["id"]: [names[p] for p in found] for w, g in own if (found := self.brought(w["pin"]))}

    def enforce(self, but: str = "") -> None:
        """End the link with every member whose record says removed. The other device is told, too (`mesh.send_notices`)."""
        records = self.read()["records"]
        for w, _ in self.own():
            if w["pin"] != but and records.get(w["pin"], {}).get("removed"):
                self.files.forget(link=w["link"], tell=True)

    # ---- messages
    def message(self, to: str) -> dict[str, Any]:
        """What this device says to the member ``to``. The tickets for it leave with this message: when it gets lost, the
        two are introduced again."""
        links = [w["pin"] for w, _ in self.own() if w["pin"] != to][:MOST_LINKS]
        with self.change() as d:
            mail = [t for t in d["mail"] if t["to"] == to][:MOST_TICKETS]
            d["mail"] = [t for t in d["mail"] if t not in mail]
            records = sorted(d["records"].items(), key=lambda r: (not r[1]["removed"], bool(r[1]["by"]), -r[1]["at"]))
        return {
            "v": 1,
            "records": dict(records[:MOST_RECORDS]),  # removals first, and of those what a person decided here
            "links": links,
            "tickets": [{k: t[k] for k in ("pin", "url", "cert")} for t in mail],
            "cert": base64.b64encode(lan.certificate(self.files.folder / "worker.pem")).decode(),
        }

    def take(self, doc: Any, giver: dict[str, Any]) -> bool:
        """Keep what the member with the grant ``giver`` said; False when that is no message."""
        sender = str(giver.get("pin"))
        said = check_message(doc, sender)
        if said is None:
            return False
        me, now, rows = self.files.pin(), time.time(), self.files.read()
        linked = self._linked() | {me}
        address = next((where(w) for w in rows.access if w["pin"] == sender), None)
        came = {t["pin"] for t in said["tickets"]}
        with self.change() as d:
            mine = d["records"]
            new = sum(1 for p, r in mine.items() if p not in linked and r["by"][:1] == [sender[:SHORT]])
            gone = {p[:SHORT] for p, r in (*mine.items(), *said["records"].items()) if r["removed"]}
            unsaid = set()  # there was no room for the word about these
            # removals first, then the devices it introduces
            for pin, r in sorted(said["records"].items(), key=lambda r: (not r[1]["removed"], r[0] not in came)):
                old = mine.get(pin)
                if pin == sender and not r["removed"]:  # that it is a member, the others say
                    continue
                by = list(dict.fromkeys([*(old["by"] if old else ()), sender[:SHORT], *r["by"]]))
                word = {"removed": r["removed"], "at": min(r["at"], int(now)), "by": by[:MOST_BY]}
                if old is None:
                    if pin not in linked:
                        full = len(mine) >= (MOST_RECORDS if pin in came else MOST_RECORDS - ROOM)
                        many = new >= MOST_NEW and pin not in came
                        if (full or many) and not gone & set(by):  # what removed devices left behind makes room
                            left = (p for p, x in mine.items() if p not in linked and gone & set(x["by"]))
                            spare = next((p for p in left if full or mine[p]["by"][0] == sender[:SHORT]), None)
                            if spare is not None:
                                new -= mine.pop(spare)["by"][0] == sender[:SHORT]
                                full = many = False
                        if full or many or now - r["at"] > KEEP_RECORD_S:
                            unsaid.add(pin)
                            continue
                        new += 1
                        if not r["removed"] and d["along"].keys() & set(by):  # it joined through one that was to go with all
                            self._decide(d, pin, True)  # it brought in
                            d["along"][pin[:SHORT]] = int(now)
                            continue
                    mine[pin] = {"n": min(r["n"], STEP), **word}
                    continue
                wins, n = _counts({**r, "by": [sender[:SHORT], *r["by"]]}, old, gone)
                if wins and (r["removed"] or len(by) <= MOST_BY):  # nobody drops out of the list of whom it came through
                    mine[pin] = {"n": min(r["n"], n + STEP), **word}
            for t in said["tickets"]:
                if t["pin"] in linked or t["pin"] in unsaid or mine.get(t["pin"], {}).get("removed"):
                    continue
                if t["url"] is not None and not near(t["url"], address):
                    continue
                others = [x for x in d["tickets"] if (x["pin"], x["giver"]) != (t["pin"], giver["id"])]
                if sum(x["giver"] == giver["id"] for x in others) < MOST_TICKETS:
                    after = now + (TURN_S if me > t["pin"] else 0.0)
                    d["tickets"] = [*others, {**t, "giver": giver["id"], "until": now + TICKET_S, "after": after}]
            d["seen"][sender] = {"links": said["links"], "at": now, "cert": said["cert"]}
        self.enforce()
        return True

    def meet(self, pair_id: str, doc: Any) -> dict[str, Any] | None:
        """``POST /v1/mesh`` from the paired device ``pair_id``: the answer, None for a message that is none. `NotOwn`
        when this owner did not call it their own."""
        g = next((g for w, g in self.own() if g["id"] == pair_id), None)
        if g is None:
            raise NotOwn
        if not self.take(doc, g):
            return None
        if all(x["id"] != pair_id for _, x in self.own()):  # it was itself removed: what it said is kept, no more
            raise NotOwn
        return self.message(g["pin"])

    # ---- introductions
    def introduce(self) -> bool:
        """Write tickets for every two members that are not linked with each other. True when there are new ones."""
        own = {w["pin"]: w for w, _ in self.own()}
        now, new = time.time(), False
        with self.change() as d:
            seen = {p: s for p, s in d["seen"].items() if p in own and now - s["at"] < SEEN_S}
            d["seen"] = seen
            pins = sorted(p for p in seen if not d["records"].get(p, {}).get("removed"))
            for i, a in enumerate(pins):
                for b in pins[i + 1 :]:
                    key = f"{a}|{b}"
                    if b in seen[a]["links"] and a in seen[b]["links"]:
                        d["tried"].pop(key, None)
                        continue
                    tried = d["tried"].get(key, {"n": 0, "after": 0.0})
                    if now < tried["after"]:
                        continue
                    d["tried"][key] = {"n": tried["n"] + 1, "after": now + AGAIN_S[min(tried["n"], len(AGAIN_S) - 1)]}
                    for to, other in ((a, b), (b, a)):
                        t = {"to": to, "pin": other, "url": where(own[other]), "cert": seen[other]["cert"]}
                        d["mail"].append({**t, "until": now + TICKET_S})
                    new = True
        return new

    def expected(self, pin: str) -> dict[str, Any] | None:
        """What this owner allows the device ``pin`` while an introduction of it counts, or None. An introduction ends with
        the word of this owner about the device that gave it."""
        d = self.read()
        if d["records"].get(pin, {}).get("removed") or pin in self._linked():
            return None
        givers = {g["id"]: g for _, g in self.own()}
        g = next((givers[t["giver"]] for t in d["tickets"] if t["pin"] == pin and t["giver"] in givers), None)
        if g is None:
            return None
        said = {"own": True, "via": g["name"], "via_pin": g["pin"]}
        if isinstance(g.get("projects"), bool):
            said["projects"] = g["projects"]
        return said

    def callers(self) -> list[bytes]:
        """The certificates of the devices that may prove who they are now (`rushes.lan.server_context`)."""
        certs = {t["pin"]: cert_of(t["cert"], t["pin"]) for t in self.read()["tickets"]}
        return [certs[p] for p in sorted(certs) if certs[p]]

    def used(self, pin: str) -> None:
        with self.change() as d:
            d["tickets"] = [t for t in d["tickets"] if t["pin"] != pin]

    def waiting(self) -> list[dict[str, Any]]:
        """The devices this one was introduced to and may call now."""
        return [t for t in self.read()["tickets"] if t["url"] is not None and t["after"] <= time.time()]

    def join(self, *tickets: dict[str, Any]) -> None:
        """Call the device of these introductions (`waiting`): one device, at each address somebody named, until it answers."""
        from . import workers  # noqa: PLC0415

        pin, urls = tickets[0]["pin"], dict.fromkeys(t["url"] for t in tickets)
        for i, url in enumerate(urls):
            said = self.expected(pin)
            if said is None:
                self.used(pin)
                return
            try:
                workers.join(url, pin, said, self.files)
            except Exception:  # off, not there yet, or it was not introduced yet
                if i + 1 < len(urls):
                    continue
                with self.change() as d:
                    for x in d["tickets"]:
                        if x["pin"] == pin:
                            x["after"] = time.time() + TURN_S
                raise
            self.introduced(pin, said["via_pin"])
            return


def where(w: dict[str, Any]) -> str | None:
    """The address of a member for another one: numbers, not a name only this device may know. None: it cannot be called."""
    from . import workers  # noqa: PLC0415

    if w.get("sharing") is False:
        return None
    if good_url(w["url"]):
        return w["url"]
    try:
        return next((u for u in workers._checked(w["url"]) if good_url(u)), None)  # noqa: SLF001
    except workers.PairError:
        return None


def call(members: Members, w: dict[str, Any], g: dict[str, Any]) -> None:
    """Exchange messages with a member. `workers.PairError` when it did not answer, or not as a member."""
    from . import workers  # noqa: PLC0415

    got = workers._post(w["url"], MEMBERS_PATH, members.message(w["pin"]), w["pin"], w["token"], most=MESSAGE_BYTES)  # noqa: SLF001
    if not members.take(got.get("mesh"), g):
        raise workers.PairError("that device gave no answer about the mesh")


def leave(files: mesh.Files) -> int:
    """This device leaves its mesh: every member learns it (one that is off, from the others), and every link with one ends
    here and there. How many there were. Pairs with somebody else's devices stay."""
    from . import workers  # noqa: PLC0415

    members = Members(files)
    own = members.own()
    if not own:
        return 0
    members.removed(files.pin())
    told: list[str] = []
    for w, g in own:
        with contextlib.suppress(workers.PairError):
            call(members, w, g)
    for w, _ in own:
        told += files.forget(link=w["link"], tell=True)[1]
    if told:
        mesh.send_notices(files, only=told)
    return len(own)


def end_record(files: mesh.Files, *, pair: str = "", worker: str = "", also: bool = False) -> None:
    """Before this owner removes a pair: when it is a member, it is removed from the mesh, with ``also`` together with the
    members that joined through it."""
    members = Members(files)
    pins = [w["pin"] for w, g in members.own() if (pair and g["id"] == pair) or (worker and w["id"] == worker)]
    if pins:
        members.removed(*pins, *(p for pin in pins if also for p in members.brought(pin)), also=also)
        for pin in pins:  # that pair itself ends with the caller
            members.enforce(but=pin)


def state(folder: Path) -> str:
    """Changes when there is something new to say to the members."""
    d = lan.read_doc(folder / "members.json")
    return json.dumps(d.get("records") if isinstance(d, dict) else None, sort_keys=True)
