"""One mesh, not only pairs (rushes.members): own devices are introduced to each other, and leave everywhere. Real shared
devices on loopback, as in test_mesh.py; a hostile device speaks with the tokens it holds."""

from __future__ import annotations

import base64
import hashlib
import itertools
import socket
import ssl
import threading
import time

import pytest

pytest.importorskip("cryptography")
pytest.importorskip("spake2")

from rushes import lan, members, mesh, workers  # noqa: E402

from .test_mesh import Device, device  # noqa: E402, F401


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(members, "TURN_S", 0.0)
    monkeypatch.setattr(members, "AGAIN_S", (0.0,))


def cert(d: Device) -> str:
    return base64.b64encode(lan.certificate(d.home / "worker" / "worker.pem")).decode()


def message(d: Device, **more) -> dict:  # noqa: ANN003
    return {"v": 1, "records": {}, "links": [], "tickets": [], "cert": cert(d)} | more


def rec(n: int = 1, removed: bool = True, at: float | None = None, by: tuple[str, ...] = ()) -> dict:
    return {"n": n, "removed": removed, "at": int(at or time.time()), "by": list(by)}


def ticket(d: Device, url: str | None = "") -> dict:
    return {"pin": d.pin, "url": d.sharing.url if url == "" else url, "cert": cert(d)}


def says(a: Device, b: Device, **more) -> dict:  # noqa: ANN003
    """``a`` sends ``b`` what it likes, with the token it holds."""
    w = next(w for w in a.uses() if w["pin"] == b.pin)
    return workers._post(w["url"], members.MEMBERS_PATH, message(a, **more), w["pin"], w["token"], most=members.MESSAGE_BYTES)


def own(a: Device, b: Device, projects: bool = True) -> None:
    """Both owners say that the other device is theirs."""
    for x, y in ((a, b), (b, a)):
        assert x.files.say(grant(x, y)["id"], own=True, projects=projects)


def grant(a: Device, b: Device) -> dict | None:
    return next((g for g in a.used_by() if g.get("pin") == b.pin), None)


def linked(a: Device, b: Device) -> bool:
    return bool(grant(a, b) and grant(b, a) and a.reaches(b) and b.reaches(a))


def rounds(*devices: Device, n: int = 3) -> None:
    for _ in range(n):
        for d in devices:
            d.keeper.said.clear()
            d.tick()


def record(d: Device, of: Device) -> tuple[int, bool] | None:
    r = members.Members(d.files).read()["records"].get(of.pin)
    return (r["n"], r["removed"]) if r else None


@pytest.fixture
def three(device):  # noqa: F811
    """Notebook and tower are paired with the desk, all of one person; nobody has spoken yet."""
    desk, book, tower = (device(n).share() for n in ("desk", "notebook", "tower"))
    book.pair(desk)
    tower.pair(desk)
    return desk, book, tower


def test_three_own_devices_become_one_mesh(three):
    desk, book, tower = three
    own(desk, book)
    own(desk, tower, projects=False)
    assert not linked(book, tower)
    rounds(desk, book, tower)
    assert linked(book, tower)
    # the pair is one of its own: the introducer holds none of its tokens
    seen = "".join(p.read_text() for p in desk.home.rglob("*.json"))
    assert all(w["token"] not in seen for d, o in ((book, tower), (tower, book)) for w in d.uses() if w["pin"] == o.pin)
    # each owner gave the introduced device what they gave the one that brought it, and its row says who that was
    for a, b, may in ((book, tower, True), (tower, book, False)):
        g = grant(a, b)
        assert (g["own"], g["projects"], g["via"], g["name"]) == (True, may, "desk", b.name)
    before = [w["link"] for w in book.uses()]
    rounds(desk, book, tower)
    assert [w["link"] for w in book.uses()] == before and len(tower.uses()) == 2  # and that is all


def test_a_fourth_device_meets_everybody_and_two_meshes_become_one(device):  # noqa: F811
    a, b, c, d = (device(n).share() for n in "abcd")
    b.pair(a)
    d.pair(c)
    own(a, b)
    own(c, d)
    rounds(a, b, c, d)
    assert not linked(a, c)
    c.pair(b)
    own(b, c)
    rounds(a, b, c, d, n=5)
    assert all(linked(x, y) for x, y in itertools.combinations((a, b, c, d), 2))


@pytest.mark.parametrize("who", ["desk", "book"])
def test_somebody_elses_device_brings_nobody_in(three, who):
    desk, book, tower = three
    own(desk, tower)
    said, other = (desk, book) if who == "desk" else (book, desk)
    said.files.say(grant(said, other)["id"], own=True, projects=True)  # only one of the two owners
    other.files.say(grant(other, said)["id"], own=False, projects=True)
    rounds(desk, book, tower)
    assert not linked(book, tower) and grant(tower, book) is None and grant(desk, book)
    assert not tower.reaches(book) and len(tower.used_by()) == 1
    with pytest.raises(workers.PairError):
        says(said, other)


def test_an_own_no_beats_an_introduction(three):
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    tower.pair(book)
    book.files.say(grant(book, tower)["id"], own=False, projects=False)
    rounds(desk, book, tower)
    g = grant(book, tower)
    assert g is None or (g["own"], g["projects"]) == (False, False)


def test_a_device_that_was_off_joins_when_it_is_back(three):
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    tower.stop()
    rounds(desk, book)
    assert not linked(book, tower)
    tower.share()
    rounds(desk, book, tower)
    assert linked(book, tower)


def test_a_device_that_is_not_shared_joins_by_calling(three):
    """It gets its ticket with the answer to its own call, and calls the other one itself."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    book.stop()
    rounds(book, desk, tower)
    assert book.reaches(tower) and grant(tower, book)


def test_removing_a_device_ends_it_everywhere(three):
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    with desk.at():
        assert mesh.end(desk.files, pair=grant(desk, book)["id"])
    rounds(desk, tower, book)
    assert book.uses() == [] and book.used_by() == [] and grant(tower, book) is None and linked(desk, tower)
    assert record(tower, book) == record(desk, book) and record(desk, book)[1]


def test_a_removed_device_does_not_come_back_by_itself(three):
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    book.stop()  # the lost notebook is off while it is removed
    desk.sharing.remove_pair(grant(desk, book)["id"])
    tower.stop()
    tower.share()
    rounds(desk, tower)
    assert grant(tower, book) is None  # learned from the desk
    book.share()
    rounds(book, desk, tower)
    assert book.uses() == [] and book.used_by() == []
    # an old record or a ticket for it changes nothing, whoever sends it
    m = members.Members(tower.files)
    giver = grant(tower, desk)
    old = {book.pin: rec(record(tower, book)[0], False)}
    assert m.take(message(desk, records=old, tickets=[ticket(book)]), giver)
    assert record(tower, book)[1] and m.read()["tickets"] == []
    # a person who types a code again brings it back, to all
    book.pair(desk)
    own(desk, book)
    rounds(desk, book, tower)
    assert linked(book, tower) and not record(tower, book)[1]


def test_a_member_that_was_off_for_the_removal_learns_it(three):
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    tower.stop()
    with desk.at():
        mesh.end(desk.files, worker=next(w["id"] for w in desk.uses() if w["pin"] == book.pin))
    rounds(desk, book)
    assert grant(tower, book)  # it does not know yet
    tower.share()
    rounds(tower, desk, book)
    assert grant(tower, book) is None and grant(book, tower) is None


def test_leaving_ends_every_own_pair_and_no_other(three, device):  # noqa: F811
    desk, book, tower = three
    friend = device("friend").share()
    friend.pair(book)
    book.files.say(grant(book, friend)["id"], own=False, projects=False)
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    with book.at():
        assert members.leave(book.files) == 2
    rounds(desk, tower, book)
    assert [g["pin"] for g in book.used_by()] == [friend.pin] and linked(book, friend)
    assert grant(desk, book) is None and grant(tower, book) is None and linked(desk, tower)
    book.pair(tower)  # and it may come back by hand
    own(book, tower)
    rounds(desk, tower, book)
    assert linked(book, desk) and linked(book, tower)


def test_not_my_device_any_more_leaves_the_mesh_and_keeps_the_pair(three):
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    desk.files.say(grant(desk, book)["id"], own=False)
    rounds(desk, tower, book)
    assert grant(tower, book) is None and linked(desk, book)


def test_an_introduction_works_once_and_for_its_device_only(three, device):  # noqa: F811
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    thief = device("thief").share()
    m = members.Members(tower.files)

    def tries(d: Device) -> None:
        with d.at():
            workers.join(tower.sharing.url, tower.pin, {"own": True, "via": "desk", "via_pin": desk.pin}, d.files)

    with pytest.raises(workers.PairError):
        tries(book)  # nobody introduced it
    assert m.take(message(desk, tickets=[ticket(book, None)]), grant(tower, desk))
    with pytest.raises(workers.PairError):
        tries(thief)  # another key
    assert grant(tower, thief) is None and m.expected(book.pin)
    code = tower.sharing.show_code()  # a code on the screen is not touched by any of it
    tries(book)
    assert linked(book, tower) and tower.sharing.pairing.current()[0] == code
    assert m.expected(book.pin) is None and m.read()["tickets"] == []
    with pytest.raises(workers.PairError):
        tries(book)
    assert linked(book, tower)
    # with the word of the owner about the introducer, its introductions end
    assert m.take(message(desk, tickets=[ticket(thief, None)]), grant(tower, desk)) and m.expected(thief.pin)
    tower.files.say(grant(tower, desk)["id"], own=False)
    assert m.expected(thief.pin) is None


def test_the_one_that_introduces_can_be_neither_of_the_two(three):
    """The desk knows both certificates and the introduction it made, but no key: it cannot take the place of the notebook,
    whether the two are paired already or not."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)

    def poses(pem) -> None:  # noqa: ANN001
        body = {"port": desk.port, "sharing": True, "name": "notebook", "token": "t" * 43}
        with pytest.raises((workers.PairError, OSError)):
            workers._post(tower.sharing.url, "/v1/pair/join", body, tower.pin, pem=pem)

    key = (desk.home / "worker" / "worker.pem").read_text().split("-----BEGIN CERTIFICATE")[0]
    fake = desk.home / "fake.pem"
    fake.write_text(key + ssl.DER_cert_to_PEM_cert(lan.certificate(book.home / "worker" / "worker.pem")))
    with pytest.raises(ssl.SSLError):  # TLS itself does not take a certificate without its key
        lan._client_context().load_cert_chain(fake)
    for before in (True, False):
        says(desk, tower, tickets=[ticket(book)])
        poses(desk.home / "worker" / "worker.pem")  # with its own certificate
        poses(None)  # and without one
        assert grant(tower, book) is None if before else linked(book, tower)
        if before:
            rounds(desk, book, tower)
            assert linked(book, tower)
    pair = grant(tower, book)
    # not even the notebook itself replaces the pair with an introduction
    with pytest.raises(workers.PairError), book.at():
        workers.join(tower.sharing.url, tower.pin, {"own": True, "via": "x"}, book.files)
    assert grant(tower, book)["id"] == pair["id"] and linked(book, tower)
    # so a removed introducer is gone
    with book.at():
        mesh.end(book.files, pair=grant(book, desk)["id"])
    rounds(book, tower, desk)
    assert desk.used_by() == [] and desk.uses() == [] and [g["pin"] for g in tower.used_by()] == [book.pin]


def test_a_pair_made_by_hand_is_not_touched_by_an_introduction(three):
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    tower.pair(book)  # nobody said yet whose it is
    ids = [grant(book, tower)["id"], grant(tower, book)["id"]]
    rounds(desk, book, tower)
    assert [grant(book, tower)["id"], grant(tower, book)["id"]] == ids and grant(book, tower).get("own") is None


def test_the_wrong_device_at_the_address_gets_nothing(three, device):  # noqa: F811
    desk, book, tower = three
    own(desk, tower)
    m = members.Members(tower.files)
    m.take(message(desk, tickets=[ticket(book, desk.sharing.url)]), grant(tower, desk))
    n = len(tower.files.read().grants)
    with tower.at():
        for t in m.waiting():
            with pytest.raises(workers.PairError, match="certificate"):
                m.join(t)
    assert len(tower.files.read().grants) == n and grant(tower, book) is None


def test_an_introduction_names_an_address_near_its_giver_or_the_port_of_shared_devices():
    at = "https://192.0.2.20:9000"
    assert members.near("https://192.0.2.9:22", at) and members.near(f"https://203.0.113.1:{lan.SHARE_PORT}", at)
    assert members.near(f"https://203.0.113.1:{lan.SHARE_PORT}", None)
    for url in (
        "https://198.51.100.9:22",
        "https://203.0.113.1:443",
        "https://127.0.0.1:8080",
        f"https://127.0.0.1:{lan.SHARE_PORT}",
    ):
        assert not members.near(url, at) and not members.near(url, None)
    assert members.near("https://127.0.0.3:1", "https://127.0.0.1:2")
    assert members.near("https://[fe80::1]:1", "https://[fe80::2]:2") and not members.near(
        "https://[fd00::1]:1", "https://[fe80::2]:2"
    )


PIN = "a" * 64
RECORD = {"n": 1, "removed": True, "at": 1, "by": []}
BAD_CERT = {
    "pin": hashlib.sha256(b"no certificate").hexdigest(),
    "url": None,
    "cert": base64.b64encode(b"no certificate").decode(),
}


@pytest.mark.parametrize(
    "bad",
    [
        {"v": 2},
        {"cert": None},
        {"cert": BAD_CERT["cert"]},
        {"records": {"x": RECORD}},
        {"records": {PIN: RECORD | {"n": True}}},
        {"records": {PIN: RECORD | {"n": 0}}},
        {"records": {PIN: RECORD | {"n": members.MOST_N + 1}}},
        {"records": {PIN: RECORD | {"removed": 1}}},
        {"records": {PIN: RECORD | {"own": True}}},
        {"records": {PIN: RECORD | {"at": 1.5}}},
        {"records": {PIN: RECORD | {"by": ["x"]}}},
        {"records": {PIN: RECORD | {"by": ["a" * 16] * (members.MOST_BY + 1)}}},
        {"records": {f"{i:064x}": RECORD for i in range(members.MOST_RECORDS + 1)}},
        {"links": ["x"]},
        {"links": [PIN] * (members.MOST_LINKS + 1)},
        {"tickets": [{"pin": PIN, "url": None, "secret": "1" * 78}]},
        {"tickets": [BAD_CERT]},
        *(
            {"tickets": [("other", url)]}
            for url in ("https://192.0.2.7:1/x", "https://example.com:8792", "https://8.8.8.8:8792", "http://127.0.0.2:8792")
        ),
        {"tickets": [("wrong", None)]},
    ],
)
def test_made_up_messages_change_nothing(three, bad):
    desk, book, tower = three
    own(desk, book)
    before = members.Members(desk.files).read()
    if "tickets" in bad and isinstance(bad["tickets"][0], tuple):
        what, url = bad["tickets"][0]
        bad = {"tickets": [ticket(tower, url) | ({"pin": PIN} if what == "wrong" else {})]}
    with pytest.raises(workers.PairError, match="not a message"):
        says(book, desk, **bad)
    assert members.Members(desk.files).read() == before


@pytest.mark.parametrize("body", [b"[" * 60_000, b'{"v":' + b"[" * 60_000, b'{"v": NaN}', b"[]", b"\xff"])
def test_what_is_no_json_is_refused(three, body):
    desk, book, _ = three
    own(desk, book)
    w = next(w for w in book.uses() if w["pin"] == desk.pin)
    c = lan.PinnedConnection("127.0.0.1", desk.port, pin=desk.pin, timeout=10)
    c.host = desk.sharing.url.removeprefix("https://").rsplit(":", 1)[0]
    c.request("POST", members.MEMBERS_PATH, body, {"Authorization": f"Bearer {w['token']}"})
    r = c.getresponse()
    assert r.status in (400, 403, 413) and b"Traceback" not in r.read()
    c.close()


def many(k: int, n: int = members.MOST_RECORDS) -> dict:
    return {f"{k * 1000 + i:064x}": rec() for i in range(n)}


def test_made_up_records_do_not_stop_a_removal(three, device):  # noqa: F811
    """A member fills the lists of all the others with devices that do not exist. What a person removes is gone everywhere."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    for k in range(4):
        for d in (desk, tower):
            says(book, d, records=many(k))
    rounds(desk, tower)
    for d in (desk, tower):
        known = members.Members(d.files).read()["records"]
        assert len(known) < members.MOST_RECORDS - members.ROOM
    with desk.at():
        mesh.end(desk.files, pair=grant(desk, book)["id"])
    rounds(desk, tower)
    assert grant(tower, book) is None and record(tower, book)[1] and linked(desk, tower)
    # also with a full list: the word of the person takes the place of an old one of others
    m = members.Members(desk.files)
    with m.change() as d:
        d["records"] |= {p: rec(by=("b" * 16,)) for p in itertools.islice(many(50), members.MOST_RECORDS - len(d["records"]))}
    assert len(m.read()["records"]) == members.MOST_RECORDS
    with desk.at():
        mesh.end(desk.files, pair=grant(desk, tower)["id"])
    said = m.message(tower.pin)
    assert len(said["records"]) == members.MOST_RECORDS and list(said["records"])[0] in (book.pin, tower.pin)
    assert members.check_message(said, desk.pin) and record(desk, tower)[1]


def test_made_up_records_leave_room_for_a_device_that_joins_and_goes(device):  # noqa: F811
    """The list was filled before the tower came: it still joins, and its removal still reaches the others."""
    desk, book, tower, more = (device(n).share() for n in ("desk", "notebook", "tower", "more"))
    book.pair(desk)
    own(desk, book)
    for k in range(3):
        says(book, desk, records=many(k))
    for d in (tower, more):
        d.pair(desk)
        own(desk, d)
    rounds(desk, tower, more)
    assert linked(tower, more)
    with desk.at():
        mesh.end(desk.files, pair=grant(desk, tower)["id"])
    rounds(desk, more)
    assert grant(more, tower) is None


def test_a_counter_cannot_be_used_up_and_old_records_end(three):
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    says(book, desk, records={tower.pin: rec(members.MOST_N)})
    n, removed = record(desk, tower)
    assert removed and n <= 1 + members.STEP
    tower.pair(desk)  # a person brings it back
    own(desk, tower)
    rounds(desk, book, tower)
    assert linked(desk, tower) and linked(book, tower)
    old = time.time() - members.KEEP_RECORD_S - 60
    says(book, desk, records={PIN: rec(at=old), "b" * 64: rec()})
    m = members.Members(desk.files)
    assert PIN not in m.read()["records"] and "b" * 64 in m.read()["records"]
    with m.change() as d:
        for r in d["records"].values():
            r["at"] = int(old)
    assert set(m.read()["records"]) <= {desk.pin, book.pin, tower.pin}  # about the devices of the mesh they stay


def test_a_member_cannot_fill_the_file_or_call_without_end(three):
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    with pytest.raises(workers.PairError, match="too many calls"):
        for _ in range(members.CALLS + 1):
            says(book, desk, tickets=[ticket(tower)])
    assert len(members.Members(desk.files).read()["tickets"]) <= members.MOST_TICKETS and linked(desk, book)


@pytest.mark.parametrize("what", ["nested", "slow", "list"])
def test_one_odd_device_does_not_silence_the_others(three, monkeypatch, what):
    """The notebook answers nonsense, or a byte now and then: the desk and the tower still speak in the same round."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    monkeypatch.setattr(mesh, "EACH_S", 0.5)
    free = threading.Event()

    def odd(self, code, obj):  # noqa: ANN001, ANN202, ARG001
        body = {"nested": b'{"mesh":' + b"[" * 50_000, "list": b"[1]", "slow": b"{}"}[what]
        if what == "slow":
            free.wait(20)
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    monkeypatch.setattr(book.sharing.server.RequestHandlerClass, "_json", odd)
    begin = time.monotonic()
    desk.files.forget(worker="none", tell=False)
    for w in desk.files.read().access:
        desk.files.edit(w["id"], sharing=None)
    desk.tick()
    assert time.monotonic() - begin < 10
    free.set()
    assert members.Members(tower.files).read()["seen"].get(desk.pin) and desk.keeper.said  # the tower heard from the desk
    assert any("mesh" in k and v[0] for k, v in desk.keeper.after.items())  # and the notebook is asked again later


def test_devices_that_came_through_a_removed_one_can_go_with_it(three, device):  # noqa: F811
    """The notebook brings in a device of its own. Removing the notebook names it, and takes it along when asked."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    more = device("more").share()
    more.pair(book)
    own(book, more)
    rounds(desk, book, tower, more, n=4)
    assert linked(desk, more) and linked(tower, more)
    assert members.Members(desk.files).brought(book.pin) == [more.pin]
    assert members.Members(tower.files).brought(book.pin) == [more.pin]
    assert members.Members(desk.files).brought(tower.pin) == []
    book.stop()
    desk.sharing.remove_pair(grant(desk, book)["id"], also=True)
    rounds(desk, tower, more)
    assert grant(tower, more) is None and grant(tower, book) is None and linked(desk, tower)
    assert [g["pin"] for g in more.used_by()] == [book.pin]  # its own pair with the notebook is between those two


def test_a_device_stays_when_only_the_one_that_brought_it_goes(three, device):  # noqa: F811
    desk, book, tower = three
    own(desk, book)
    more = device("more").share()
    more.pair(book)
    own(book, more)
    rounds(desk, book, more, n=4)
    desk.files.say(grant(desk, book)["id"], own=False)
    rounds(desk, more)
    assert linked(desk, more) and grant(desk, book)


def test_the_mesh_address_needs_the_token_of_an_own_pair(three):
    desk, book, _ = three
    for token in ("", "x" * 43):
        with pytest.raises(workers.PairError, match="token|does not know this pair"):
            workers._post(desk.sharing.url, members.MEMBERS_PATH, message(book), desk.pin, token)
    with pytest.raises(workers.PairError, match="has not said"):
        says(book, desk)


def test_an_introduction_ends_after_a_while(three, monkeypatch):
    desk, book, tower = three
    own(desk, tower)
    m = members.Members(tower.files)
    m.take(message(desk, tickets=[ticket(book, None)]), grant(tower, desk))
    assert m.expected(book.pin)
    later = time.time() + members.TICKET_S + 1
    monkeypatch.setattr(members.time, "time", lambda: later)
    assert m.expected(book.pin) is None and m.callers() == []


def test_a_lost_answer_pairs_once(three, monkeypatch):
    """When the answer to an introduction got lost, the next try pairs the two, once."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    real, lost = lan.Pairing.join, []

    def join(self, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        got = real(self, *a, **kw)
        if not lost:
            lost.append(got)
            raise BrokenPipeError
        return got

    monkeypatch.setattr(lan.Pairing, "join", join)
    rounds(desk, book, tower)
    assert lost and linked(book, tower) and len(book.used_by()) == 2


# ------------------------------------------------------------------------- an own device that was taken over, and then removed
def brings(e: Device, new: Device, *to: Device) -> None:
    """The device ``e`` brings its helper ``new`` to these members, with messages of its own making."""
    if not grant(e, new):
        new.pair(e)
        own(e, new)
    for d in to:
        says(e, d, tickets=[ticket(new)])
        says(e, new, tickets=[ticket(d)])
        with new.at():
            m = members.Members(new.files)
            m.join(*(t for t in m.waiting() if t["pin"] == d.pin))
        assert linked(new, d)


def test_a_pumped_counter_does_not_outlast_a_removal(three, device):  # noqa: F811
    """The notebook and its helper raise each other's counter at the tower, far beyond what the desk knows. Removed at the
    desk, both are gone from both, and stay so."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    helper = device("helper").share()
    brings(book, helper, desk, tower)
    for i in range(1, 9):
        for a, b in ((book, helper), (helper, book), (book, book), (helper, helper)):
            says(a, tower, records={b.pin: rec(members.STEP * i, False)})
    assert record(tower, book)[0] > 100 > record(desk, book)[0]
    with desk.at():
        mesh.end(desk.files, pair=grant(desk, book)["id"], also=True)
    rounds(tower, desk)  # the tower speaks first
    for d in (book, helper):
        assert grant(tower, d) is None and grant(desk, d) is None
        assert record(tower, d)[1] and record(desk, d)[1]
    rounds(book, helper, tower, desk)
    assert not any(grant(a, b) for a in (desk, tower) for b in (book, helper)) and linked(desk, tower)


def test_a_device_says_nothing_about_itself_but_that_it_leaves(three):
    desk, book, _ = three
    own(desk, book)
    before = record(desk, book)
    says(book, desk, records={book.pin: rec(40, False)})
    assert record(desk, book) == before
    with pytest.raises(workers.PairError):
        says(book, desk, records={book.pin: rec(41)})
    assert record(desk, book)[1] and grant(desk, book) is None


@pytest.mark.parametrize("hides", [False, True])
def test_a_device_shown_to_one_member_only_goes_with_the_one_that_brought_it(three, device, hides):  # noqa: F811
    """The notebook shows its helpers to the tower only. The desk, where it is removed with all it brought in, has not heard
    of them. The helpers may say that nobody brought them, or each other."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    one, two = device("one").share(), device("two").share()
    brings(book, one, tower)
    brings(one, two, tower)
    if hides:
        for n in range(2, 6):
            for a, b in ((one, one), (one, two), (two, one), (two, two)):
                says(a, tower, records={b.pin: rec(n, False)})
        assert sorted(members.Members(tower.files).brought(book.pin)) == sorted((one.pin, two.pin))
    with desk.at():
        mesh.end(desk.files, pair=grant(desk, book)["id"], also=True)
    rounds(tower, desk, one, two, n=4)
    assert not any(grant(a, b) for a in (desk, tower) for b in (book, one, two)) and linked(desk, tower)


def test_a_device_cannot_hide_who_brought_it(three, device):  # noqa: F811
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    helper = device("helper").share()
    brings(book, helper, tower)
    says(helper, tower, records={helper.pin: rec(3, False)})
    rounds(tower, desk, helper)  # the desk meets it through the tower
    assert linked(desk, helper) and members.Members(desk.files).brought(book.pin) == [helper.pin]
    # kept on purpose: the person removes the notebook only
    with desk.at():
        mesh.end(desk.files, pair=grant(desk, book)["id"])
    rounds(desk, tower, helper)
    assert linked(desk, helper) and linked(tower, helper) and grant(tower, book) is None


def test_a_device_removed_by_a_hostile_one_can_be_paired_again(three, device):  # noqa: F811
    """The notebook ends the pair of the new device with a counter nobody reaches. Once it is gone, a code brings that device
    back, to all."""
    desk, book, tower = three
    new = device("new").share()
    new.pair(desk)
    for d in (book, tower, new):
        own(desk, d)
    rounds(desk, book, tower, new)
    before = time.time() - 30
    for i in range(1, 9):
        says(book, tower, records={new.pin: rec(members.STEP * i, at=before)})
    rounds(tower, desk)
    assert grant(desk, new) is None and grant(tower, new) is None and record(tower, new)[0] > 400
    with desk.at():
        mesh.end(desk.files, pair=grant(desk, book)["id"])
    rounds(desk, tower)
    new.files.forget(link=next((w["link"] for w in new.uses()), ""), tell=False)
    new.pair(desk)
    own(desk, new)
    rounds(tower, desk, new, n=4)
    assert linked(new, desk) and linked(new, tower) and not record(tower, new)[1]


def test_what_removed_devices_left_makes_room(three, device):  # noqa: F811
    """Three devices of a hostile owner fill the list of the tower. They are removed; a removal of a device the tower never
    met still gets a place."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    helpers = [device(n).share() for n in ("one", "two")]
    for h in helpers:
        brings(book, h, desk, tower)
    for k, h in enumerate((book, *helpers)):
        says(h, tower, records=many(k + 1))
    assert len(members.Members(tower.files).read()["records"]) >= members.MOST_RECORDS - members.ROOM
    with desk.at():
        mesh.end(desk.files, pair=grant(desk, book)["id"], also=True)
    rounds(desk, tower)
    assert [g["pin"] for g in tower.used_by()] == [desk.pin]
    other = "e" * 64
    says(desk, tower, records={other: rec()})
    assert members.Members(tower.files).read()["records"][other]["removed"]


def test_dead_addresses_do_not_hold_up_a_round(three):
    """The notebook introduces devices at an address that takes a call and says nothing."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    with socket.create_server(("127.0.0.99", 0)) as dead:
        url = f"https://127.0.0.99:{dead.getsockname()[1]}"
        made = [Device(desk.home.parent, f"none{i}", "127.0.0.99") for i in range(5)]
        says(book, tower, tickets=[ticket(d, url) for d in made])
        begin = time.monotonic()
        tower.tick()
        assert time.monotonic() - begin < 2.5 * workers.TIMEOUT_S


def test_a_wrong_address_does_not_hide_the_right_one(three):
    desk, book, tower = three
    own(desk, tower)
    book.pair(tower)
    own(book, tower)
    new = Device(desk.home.parent, "new", "127.0.0.31").share()
    try:
        says(book, tower, tickets=[ticket(new, desk.sharing.url)])
        says(desk, tower, tickets=[ticket(new)])
        new.pair(desk)
        own(new, desk)
        says(desk, new, tickets=[ticket(tower, None)])
        with tower.at():
            m = members.Members(tower.files)
            m.join(*m.waiting())
        assert linked(new, tower) and grant(tower, new)["via"] and m.waiting() == []
    finally:
        new.stop()


def test_a_certificate_signed_by_an_introduced_one_is_nobody(three, tmp_path):
    """The introduced certificate is an authority with the name all certificates of Rushes have. What it signed is not it."""
    from cryptography import x509  # noqa: PLC0415
    from cryptography.hazmat.primitives import hashes, serialization  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import ec  # noqa: PLC0415

    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    root, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ours = x509.load_der_x509_certificate(lan.certificate(book.home / "worker" / "worker.pem"))

    def make(public, ca: bool):  # noqa: ANN001, ANN202
        b = x509.CertificateBuilder(ours.subject, ours.subject, public, x509.random_serial_number())
        b = b.not_valid_before(ours.not_valid_before_utc).not_valid_after(ours.not_valid_after_utc)
        return b.add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True).sign(root, hashes.SHA256())

    pem, der = serialization.Encoding.PEM, serialization.Encoding.DER
    top, leaf = make(root.public_key(), True), make(key.public_key(), False)
    raw = top.public_bytes(der)
    says(desk, tower, tickets=[{"pin": lan.fingerprint(raw), "url": None, "cert": base64.b64encode(raw).decode()}])
    f = tmp_path / "leaf.pem"
    f.write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        + leaf.public_bytes(pem)
        + top.public_bytes(pem)
    )
    body = {"port": 9, "sharing": True, "name": "x", "token": "t" * 43}
    with pytest.raises((workers.PairError, OSError)):
        workers._post(tower.sharing.url, "/v1/pair/join", body, tower.pin, pem=f)
    assert len(tower.files.read().grants) == 1


def test_a_removed_device_can_say_nothing_more(three, device):  # noqa: F811
    """Its tokens open nothing, and what it introduced before counts no more."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    second = device("second").share()
    says(book, tower, tickets=[ticket(second, None)])
    held = [(w["url"], w["pin"], w["token"]) for w in book.uses()]
    with desk.at():
        mesh.end(desk.files, pair=grant(desk, book)["id"])
    rounds(desk, tower)
    said = message(book, records={book.pin: rec(9999, False)}, tickets=[ticket(book)])
    for url, pin, token in held:
        for path in (members.MEMBERS_PATH, "/v1/pair/here", "/v1/pair/offer"):
            with pytest.raises(workers.PairError):
                workers._post(url, path, said, pin, token)
    with pytest.raises(workers.PairError), second.at():
        workers.join(tower.sharing.url, tower.pin, {"own": True, "via": "x"}, second.files)
    rounds(desk, tower)
    assert not any(grant(a, b) for a in (desk, tower) for b in (book, second))


@pytest.mark.parametrize("ends", ["removed", "not own"])
def test_an_introduction_left_open_ends_with_the_one_that_made_it(three, device, ends):  # noqa: F811
    """The helper begins to join and waits with its last call until the notebook, which introduced it, is gone."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    helper = device("helper").share()
    says(book, tower, tickets=[ticket(helper, None)])
    pem = helper.home / "worker" / "worker.pem"
    here = {"port": helper.port, "sharing": True, "name": "helper"}
    got = workers._post(tower.sharing.url, "/v1/pair/join", here | {"token": "t" * 43}, tower.pin, pem=pem)
    with tower.at():
        if ends == "removed":
            mesh.end(tower.files, pair=grant(tower, book)["id"], also=True)
        else:
            tower.files.say(grant(tower, book)["id"], own=False, also=True)
    with pytest.raises(workers.PairError):
        workers._post(tower.sharing.url, "/v1/pair/here", here | {"link": got["link"]}, tower.pin, got["token"])
    assert grant(tower, helper) is None and not [w for w in tower.uses() if w["pin"] == helper.pin]


def test_a_slow_answer_to_a_join_ends_with_the_introducer(three, device, monkeypatch):  # noqa: F811
    """The same from the other side: the tower calls, and the notebook is removed before the helper answers."""
    desk, book, tower = three
    own(desk, book)
    own(desk, tower)
    rounds(desk, book, tower)
    helper = device("helper").share()
    says(book, tower, tickets=[ticket(helper)])
    helper.pair(book)
    own(helper, book)
    says(book, helper, tickets=[ticket(tower, None)])
    real = lan.Pairing.join

    def join(self, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        got = real(self, *a, **kw)
        tower.files.forget(pair=grant(tower, book)["id"], tell=False)
        return got

    monkeypatch.setattr(lan.Pairing, "join", join)
    with tower.at(), pytest.raises(workers.PairError):
        m = members.Members(tower.files)
        m.join(*m.waiting())
    assert grant(tower, helper) is None and not [w for w in tower.uses() if w["pin"] == helper.pin]
