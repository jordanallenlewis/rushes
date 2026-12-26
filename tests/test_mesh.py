"""The device mesh (rushes.mesh, rushes.lan, rushes.workers): one code pairs both directions, or neither. Real shared
devices on loopback, each at an address of its own; every attack and every broken step is acted out."""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
pytest.importorskip("spake2")

from rushes import lan, mesh, workers  # noqa: E402
from rushes.engines import remote as rm  # noqa: E402
from rushes.worker import Sharing  # noqa: E402

from .test_lan_pairing import _other, _TLSServer  # noqa: E402


class Device:
    """One device: its own settings folder, its own certificate, its own address."""

    def __init__(self, root: Path, name: str, host: str):
        self.name, self.host, self.home = name, host, root / name
        self.home.mkdir(parents=True)
        self.sharing: Sharing | None = None
        self.port = 0
        self.starts = 0
        with self.at():
            self.files = mesh.Files.at()
            self.pin = self.files.pin()
        self.keeper = mesh.Keeper(self.files)

    @contextlib.contextmanager
    def at(self):
        """What runs in here runs on this device."""
        with pytest.MonkeyPatch.context() as m:
            m.setenv("RUSHES_SETTINGS", str(self.home / "settings.toml"))
            m.setattr(workers, "local_name", lambda gpu="": self.name)
            yield

    def share(self, host: str | None = None, **kw) -> Device:  # noqa: ANN003
        self.starts += 1
        with self.at():
            self.sharing = Sharing.start(
                host=host or self.host,
                port=0 if host else self.port,
                root=self.home / f"root{self.starts}",
                **{"engines": [], **kw},
            )
        self.port = self.sharing.server.server_address[1]
        self.sharing.pairing.begin = self._begin
        return self

    def _begin(self, *a):  # noqa: ANN002, ANN202
        """All devices of a test are one process: the one that shows the code answers with its own name."""
        with pytest.MonkeyPatch.context() as m:
            m.setattr(workers, "local_name", lambda gpu="": self.name)
            return lan.Pairing.begin(self.sharing.pairing, *a)

    def stop(self) -> None:
        if self.sharing is not None:
            self.sharing.stop()
            self.sharing = None

    def pair(self, other: Device, code: str | None = None) -> dict:
        code = code or other.sharing.show_code()
        with self.at():
            return workers.pair(other.sharing.url, code)

    def tick(self) -> None:
        """What the keeper does within its next rounds."""
        self.keeper.nudge()
        with self.at():
            self.keeper.tick()

    def uses(self) -> list[dict]:
        with self.at():
            return workers.entries()

    def used_by(self) -> list[dict]:
        return [g for g in self.files.read().grants if "pending" not in g]

    def reaches(self, other: Device) -> bool:
        """This device can really use the other one: the token and the certificate it holds are taken there."""
        for w in self.uses():
            if w["pin"] == other.pin:
                try:
                    return rm.Client(rm.RemoteConfig(url=w["url"], token=w["token"], pin=w["pin"])).health()["rushes_worker"] > 0
                except rm.EngineError:
                    return False
        return False


@pytest.fixture
def device(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setattr(workers, "CONFIRM_PAUSES", (0.0, 0.01, 0.01))
    made: list[Device] = []

    def make(name: str) -> Device:
        made.append(d := Device(tmp_path, name, f"127.0.0.{len(made) + 11}"))
        return d

    yield make
    for d in made:
        d.stop()


@pytest.fixture
def two(device):
    return device("desk").share(), device("tower").share()


def _nothing(*devices: Device) -> None:
    for d in devices:
        rows = d.files.read()
        assert (rows.grants, rows.access, rows.removed) == ([], [], []), d.name


# ------------------------------------------------------------------------------------------------- one code, both ways
def test_one_code_pairs_both_directions(two):
    desk, tower = two
    news: list[dict] = []
    tower.sharing.pairing.on_pair = news.append
    entry = desk.pair(tower)
    assert entry["reached"] is True
    assert desk.reaches(tower) and tower.reaches(desk)
    (a,), (b,) = desk.uses(), tower.uses()
    assert a["link"] == b["link"] == desk.used_by()[0]["link"] == tower.used_by()[0]["link"]
    assert (a["peer"], b["peer"]) == ("tower", "desk") and (a["pin"], b["pin"]) == (tower.pin, desk.pin)
    assert b["url"] == desk.sharing.url and a["token"] != b["token"]
    assert [n["both"] for n in news] == [True] and len(tower.sharing.pairs()) == 1
    for grants, token in ((desk.files.pairs, b["token"]), (tower.files.pairs, a["token"])):
        assert token not in grants.read_text()  # the device that is used keeps only the token's sha256
    desk.tick()
    tower.tick()
    assert desk.reaches(tower) and tower.reaches(desk)


def test_pairing_again_leaves_one_pair_per_device(two):
    desk, tower = two
    first = desk.pair(tower)
    tower.pair(desk)  # the other way round this time
    for d, other in ((desk, tower), (tower, desk)):
        d.tick()
        assert len(d.uses()) == len(d.used_by()) == 1 and d.reaches(other)
        assert not d.files.read().removed
    assert first["link"] not in {w["link"] for w in desk.uses()}


def test_two_old_pairs_become_one(two, monkeypatch):
    """People used to pair twice, once in each direction."""
    desk, tower = two
    with monkeypatch.context() as m:
        m.setattr(lan, "VERSION", 1)
        m.setattr(lan, "check_offer", lambda doc: None)
        _old_server(m)
        desk.pair(tower)
        tower.pair(desk)
    assert not desk.uses()[0].get("link") and not tower.uses()[0].get("link")
    desk.pair(tower)
    desk.tick()
    tower.tick()
    for d, other in ((desk, tower), (tower, desk)):
        assert len(d.uses()) == len(d.used_by()) == 1 and d.uses()[0]["link"] and d.reaches(other)


# ------------------------------------------------------------------------------------------------- neither, never half
def test_a_wrong_code_leaves_nothing_on_either_side(two):
    desk, tower = two
    code = tower.sharing.show_code()
    with pytest.raises(workers.PairError, match="wrong code"):
        desk.pair(tower, _other(code))
    _nothing(desk, tower)


def test_a_relay_leaves_nothing_on_either_side(two, tmp_path):
    desk, tower = two
    seen: list[str] = []

    def forward(path, body):  # noqa: ANN001, ANN202
        seen.append(path)
        if "offer" in body:  # it also tries to put its own certificate in the place of the desk's
            body["offer"]["cert"] = relay.fp
        return 200, workers._post(tower.sharing.url, path, body, tower.pin)

    relay = _TLSServer(tmp_path / "relay", forward)
    try:
        code = tower.sharing.show_code()
        with desk.at(), pytest.raises(workers.PairError, match="wrong code"):
            workers.pair(relay.url, code)
    finally:
        relay.stop()
    assert seen == ["/v1/pair"]
    _nothing(desk, tower)


@pytest.mark.parametrize("when", ["before", "after"])  # the request is lost, or its answer
@pytest.mark.parametrize("path", ["/v1/pair", "/v1/pair/confirm", "/v1/pair/here"])
def test_a_broken_connection_never_leaves_half_a_pair(two, monkeypatch, path, when):
    desk, tower = two
    real, down = workers._post, [False]

    def post(url, path_, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        if down[0] or path_ == path:
            if not down[0] and when == "after":
                real(url, path_, *a, **kw)
            down[0] = True
            raise workers.NoAnswer("the connection broke")
        return real(url, path_, *a, **kw)

    with monkeypatch.context() as m:
        m.setattr(workers, "_post", post)
        with pytest.raises(workers.PairError):
            desk.pair(tower)
        assert desk.uses() == [] and desk.used_by() == []
        assert not desk.reaches(tower) and not tower.reaches(desk)  # no direction works, whatever is written where
    desk.tick()  # the network is back
    tower.tick()
    monkeypatch.setattr(time, "time", lambda now=time.time: now() + mesh.PENDING_S + 1)
    tower.tick()
    _nothing(desk, tower)
    monkeypatch.undo()


@pytest.mark.parametrize("path", ["/v1/pair/confirm", "/v1/pair/here"])
def test_a_lost_answer_is_asked_for_again_and_pairs_once(two, monkeypatch, path):
    desk, tower = two
    real, lost = workers._post, []

    def post(url, path_, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        got = real(url, path_, *a, **kw)
        if path_ == path and not lost:
            lost.append(path_)
            raise workers.NoAnswer("the connection broke")
        return got

    monkeypatch.setattr(workers, "_post", post)
    desk.pair(tower)
    assert lost and desk.reaches(tower) and tower.reaches(desk)
    assert len(tower.uses()) == len(tower.used_by()) == len(desk.uses()) == len(desk.used_by()) == 1


class _PowerCut(BaseException):
    pass


def _dies_at(monkeypatch, dead: Device, n: int) -> list[bool]:
    """From its ``n``-th write on, nothing reaches the disk of ``dead``; whether it came to that."""
    real, writes, off = lan._write_private, [0], [False]

    def write(f, data):  # noqa: ANN001, ANN202
        if dead.home in Path(f).parents and Path(f).name in ("pairs.json", "workers.json"):
            off[0] = off[0] or writes[0] == n
            if off[0]:
                raise _PowerCut
            writes[0] += 1
        return real(f, data)

    monkeypatch.setattr(lan, "_write_private", write)
    return off


def _pair_with_a_power_cut(device, monkeypatch, who: str, n: int) -> tuple[bool, tuple[bool, bool]]:  # noqa: ANN001
    desk, tower = device(f"desk-{n}").share(), device(f"tower-{n}").share()
    dead = desk if who == "desk" else tower
    with monkeypatch.context() as m:
        off = _dies_at(m, dead, n)
        with contextlib.suppress(_PowerCut, workers.PairError):
            desk.pair(tower)
    dead.stop()
    dead.share()
    for d in (dead, desk, tower, desk, tower):
        d.tick()
    with monkeypatch.context() as m:
        m.setattr(time, "time", lambda now=time.time: now() + mesh.PENDING_S + 1)
        for d in (desk, tower, desk, tower):
            d.tick()
    end = desk.reaches(tower), tower.reaches(desk)
    assert (len(desk.uses()), len(desk.used_by()), len(tower.uses()), len(tower.used_by())) == (int(end[0]),) * 4, (who, n)
    desk.stop()
    tower.stop()
    return off[0], end


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize("who", ["desk", "tower"])
def test_a_power_cut_at_any_write_leaves_both_directions_or_none(device, monkeypatch, who):
    """The device ``who`` dies at its n-th write, for every n there is, and starts again. Whatever was on its disk then,
    both devices end up with the whole pair or without one."""
    ends = []
    for n in range(20):
        died, end = _pair_with_a_power_cut(device, monkeypatch, who, n)
        assert end in ((True, True), (False, False)), (who, n)
        ends.append(end)
        if not died:
            break
    assert len(ends) >= 4 and not died and ends[0] == (False, False) and ends[-1] == (True, True)


def test_the_device_with_the_code_restarts_in_the_middle(two, monkeypatch):
    desk, tower = two
    real = workers._post

    def post(url, path_, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        if path_ == "/v1/pair/here":
            monkeypatch.setattr(workers, "_post", real)
            tower.stop()
            tower.share()
        return real(url, path_, *a, **kw)

    monkeypatch.setattr(workers, "_post", post)
    desk.pair(tower)
    assert desk.reaches(tower) and tower.reaches(desk)


# ------------------------------------------------------------------------------------------------- the exchange
OFFER = {"cert": "c" * 64, "port": 8792, "sharing": True}
TOKEN = "t" * 43


def _exchange(tmp_path, change):  # noqa: ANN001, ANN202
    """One exchange in which somebody changes what is said on the way (``change(step, message)``)."""
    p = lan.Pairing(tmp_path / "worker" / "pairs.json", "ab" * 32)
    c = lan.ClientExchange(p.open(), "ab" * 32)
    ask = {"msg": c.msg, "name": "desk", "offer": dict(OFFER)}
    change("ask", ask)
    got = p.begin(ask["msg"], ask["name"], ask["offer"])
    change("got", got)
    mine = c.finish_both(got, OFFER, "desk", TOKEN)
    proof = {"session": got["session"], "got": mine, "token": TOKEN, "address": "169.254.1.4"}
    change("proof", proof)
    return p, p.confirm(proof["session"], proof["got"], token=proof["token"], address=proof["address"])


@pytest.mark.parametrize(
    ("step", "key", "value"),
    [
        ("ask", "offer", {**OFFER, "cert": "d" * 64}),
        ("ask", "offer", {**OFFER, "port": 22}),
        ("ask", "offer", {**OFFER, "sharing": False}),
        ("ask", "name", "tower"),
        ("got", "name", "somebody else"),
        ("proof", "token", "u" * 43),
        ("proof", "token", None),
        ("proof", "got", "0" * 64),
    ],
)
def test_nothing_in_the_exchange_can_be_swapped(tmp_path, step, key, value):
    def swap(at, message):  # noqa: ANN001, ANN202
        if at == step:
            assert message[key] != value
            message[key] = value

    with pytest.raises(lan.PairingRefused):
        _exchange(tmp_path, swap)
    assert not (tmp_path / "worker" / "pairs.json").exists()


def test_a_replayed_exchange_does_nothing(tmp_path):
    said: dict[str, dict] = {}
    p, answer = _exchange(tmp_path, lambda step, m: said.__setitem__(step, dict(m)))
    again = said["proof"]
    assert p.confirm(again["session"], again["got"], token=TOKEN) == answer  # a lost answer, asked for again
    assert len(p.files.read().grants) == 1
    with pytest.raises(lan.PairingRefused, match="already used"):
        p.confirm(again["session"], again["got"], token="u" * 43)
    with pytest.raises(lan.PairingRefused, match="already used"):
        p.begin(said["ask"]["msg"], "desk", OFFER)
    p.here(answer["token"], "169.254.1.4", {"link": p.files.read().grants[0]["link"], "port": 8792, "sharing": True})
    with pytest.raises(lan.PairingRefused, match="already used"):  # and nobody gets the token a second time after that
        p.confirm(again["session"], again["got"], token=TOKEN)
    p.open()
    with pytest.raises(lan.PairingRefused):
        p.confirm(again["session"], again["got"], token=TOKEN)
    assert len(p.pairs()) == 1


@pytest.mark.parametrize(
    "offer",
    [
        [],
        {},
        {**OFFER, "cert": "C" * 64},
        {**OFFER, "port": 70000},
        {**OFFER, "port": True},
        {**OFFER, "port": 0},
        {**OFFER, "host": "192.0.2.1"},
        {**OFFER, "cert": "ab" * 32},  # this device itself
    ],
)
def test_a_made_up_offer_is_refused(tmp_path, offer):
    p = lan.Pairing(tmp_path / "worker" / "pairs.json", "ab" * 32)
    p.open()
    with pytest.raises(lan.PairingRefused):
        p.begin(b"S" * 33, "x", offer)


# ------------------------------------------------------------------------------------------------- rights
def _as(d: Device, other: Device, path: str, body: dict, *, source: str | None = None, token: str | None = None) -> dict:
    w = next(w for w in d.uses() if w["pin"] == other.pin)
    return workers._post(w["url"], path, body, w["pin"], token or w["token"], source=source)


def test_a_paired_device_cannot_widen_its_rights(device):
    desk, tower, laptop = device("desk").share(), device("tower").share(), device("laptop").share()
    desk.pair(tower)
    laptop.pair(tower)
    before = tower.files.read()
    link = desk.uses()[0]["link"]

    # the laptop speaks about the desk's link: nothing of the desk's changes
    _as(laptop, tower, "/v1/pair/here", {"link": link, "port": 9, "sharing": False, "name": "desk"}, source=laptop.host)
    after = tower.files.read()
    assert after.reach(link) == before.reach(link) and after.grant(link) == before.grant(link)

    # about its own link: only where it listens (at the address it calls from, whatever it names) and whether it is shared
    mine = laptop.uses()[0]["link"]
    said = {"link": mine, "port": 9, "sharing": True, "host": "127.0.0.99", "url": "https://127.0.0.99:9", "pin": "e" * 64}
    _as(laptop, tower, "/v1/pair/here", {**said, "token": "x" * 43, "off": [], "id": "zz"}, source="127.0.0.50")
    row, old = tower.files.read().reach(mine), before.reach(mine)
    assert row["url"] == "https://127.0.0.50:9" and row["name"] == ""
    assert {k: row[k] for k in ("id", "token", "pin", "link")} == {k: old[k] for k in ("id", "token", "pin", "link")}
    for body in ({"port": 0}, {"port": 65536}, {"port": "22"}, {"port": True}, {}):
        _as(laptop, tower, "/v1/pair/here", {"link": mine, "sharing": True, **body})
        row = tower.files.read().reach(mine)
        assert row["url"] == "https://127.0.0.50:9" and row["sharing"] is False
    # a pair that has both directions has nothing to ask for
    with pytest.raises(workers.PairError, match="already use each other"):
        ask = {"link": mesh.new_link(), "token": "x" * 43, "cert": "e" * 64, "port": 9, "sharing": True}
        _as(laptop, tower, "/v1/pair/offer", ask)
    assert tower.sharing.pairing.asks() == []
    # and it can end its own pair only
    workers._post(tower.sharing.url, "/v1/pair", {"link": link}, tower.pin, laptop.uses()[0]["token"], method="DELETE")
    assert desk.reaches(tower) and tower.reaches(desk) and not laptop.reaches(tower)


def test_a_stolen_token_does_not_lead_a_device_to_another_one(two, tmp_path):
    """Somebody has the token the desk uses the tower with. They can use the tower, as before, and end the pair; they
    cannot make the tower send anything to themselves: it still wants the desk's certificate, before it sends a byte."""
    desk, tower = two
    desk.pair(tower)
    stolen, seen = desk.uses()[0]["token"], []
    thief = _TLSServer(tmp_path / "thief", lambda path, body: seen.append(path) or (200, {"rushes_worker": 3}))
    try:
        port = int(thief.url.rsplit(":", 1)[1])
        body = {"link": desk.uses()[0]["link"], "port": port, "sharing": True, "name": "desk"}
        workers._post(tower.sharing.url, "/v1/pair/here", body, tower.pin, stolen)
        assert tower.uses()[0]["url"] == thief.url  # it says it moved
        assert not tower.reaches(desk) and seen == []  # and gets neither the token nor a request
    finally:
        thief.stop()
    desk.tick()  # the desk says where it really is
    assert tower.reaches(desk)


def test_the_token_of_an_unfinished_pair_opens_nothing(two, monkeypatch):
    desk, tower = two
    real, got = workers._post, []

    def post(url, path_, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        answer = real(url, path_, *a, **kw)
        if path_ == "/v1/pair/confirm":
            got.append(answer["token"])
            with pytest.raises(rm.EngineError, match="token"):
                rm.Client(rm.RemoteConfig(url=url, token=answer["token"], pin=tower.pin)).health()
            for path, body in (("/v1/pair/offer", {"link": "0" * 24}), ("/v1/prepare", {"ids": []}), ("/v1/run", {})):
                with pytest.raises(workers.PairError):
                    real(url, path, body, tower.pin, answer["token"])
            with pytest.raises(workers.PairError, match="token"):  # it has to name the link it knows from the exchange
                real(url, "/v1/pair/here", {"link": "0" * 24, "port": 1, "sharing": True}, tower.pin, answer["token"])
            assert tower.sharing.pairs() == [] and tower.uses() == []
        return answer

    monkeypatch.setattr(workers, "_post", post)
    desk.pair(tower)
    assert got and desk.reaches(tower)


def test_three_devices_are_paired_by_people_only(device):
    desk, tower, laptop = device("desk").share(), device("tower").share(), device("laptop").share()
    desk.pair(tower)
    laptop.pair(tower)
    for d in (desk, tower, laptop, desk, tower, laptop):
        d.tick()
    assert {w["peer"] for w in tower.uses()} == {"desk", "laptop"}
    assert [w["peer"] for w in desk.uses()] == ["tower"] == [w["peer"] for w in laptop.uses()]
    for token in (desk.uses()[0]["token"], *(w["token"] for w in tower.uses() if w["pin"] == desk.pin)):
        with pytest.raises(workers.Unpaired):  # no token of a pair is worth anything on a third device
            workers._post(laptop.sharing.url, "/v1/pair/here", {"link": desk.uses()[0]["link"]}, laptop.pin, token)
    with tower.at():
        assert workers.remove(next(w["id"] for w in tower.uses() if w["peer"] == "desk"))
    assert not desk.reaches(tower) and not tower.reaches(desk) and laptop.reaches(tower) and tower.reaches(laptop)
    assert desk.uses() == [] and desk.used_by() == []


# ------------------------------------------------------------------------------------------------- switches, addresses, the end
def test_a_device_that_is_not_shared_is_listed_with_that_reason(device):
    desk, tower = device("desk"), device("tower").share()  # the desk's owner never switched sharing on
    entry = desk.pair(tower)
    assert "reached" not in entry and desk.reaches(tower)
    assert not (desk.files.folder / "listening.json").exists()  # and pairing did not do it for them
    with tower.at():
        (row,) = workers.rows()
        assert (row["state"], row["why"], row["name"], row["both"]) == ("off", mesh.NOT_SHARED, "desk", True)
        assert rm.paired_configs() == []  # a run does not wait for it
    desk.share()
    desk.tick()
    with tower.at():
        assert workers.rows()[0]["state"] == "ok" and len(rm.paired_configs()) == 1
    assert tower.reaches(desk)
    desk.stop()
    desk.tick()
    with tower.at():
        assert workers.rows()[0]["state"] == "off"


def test_a_device_shared_again_is_found_by_the_one_it_cannot_reach(device):
    desk, tower = device("desk").share(), device("tower").share()
    desk.pair(tower)
    desk.stop()
    desk.tick()
    tower.stop()
    assert tower.uses()[0]["sharing"] is False
    desk.port = int(tower.uses()[0]["url"].rsplit(":", 1)[1])
    desk.share()
    desk.tick()  # nobody listens there
    assert tower.uses()[0]["sharing"] is False
    tower.tick()
    assert tower.uses()[0]["sharing"] is True and tower.reaches(desk)


def test_a_new_address_is_followed(two):
    desk, tower = two
    desk.pair(tower)
    desk.stop()
    desk.share("127.0.0.77")
    assert not tower.reaches(desk)
    desk.tick()
    assert tower.uses()[0]["url"] == desk.sharing.url and tower.reaches(desk)
    tower.stop()
    tower.share("127.0.0.78")
    tower.tick()  # the device that showed the code moves
    assert desk.reaches(tower)


def test_a_typed_name_stays_when_the_address_changes():
    w = {"url": "https://tower.local:8792"}
    mesh.moved(w, "https://192.0.2.7:8800")
    assert w["url"] == "https://tower.local:8800"


@pytest.mark.parametrize("remover", ["uses", "used_by"])  # Remove on the device's row, or under Share
def test_removing_on_one_device_ends_it_on_both(two, remover):
    desk, tower = two
    for here, there in ((desk, tower), (tower, desk)):
        desk.pair(tower)
        with here.at():
            row = getattr(here, remover)()[0]
            assert mesh.end(here.files, **({"worker": row["id"]} if remover == "uses" else {"pair": row["id"]}))
        assert not desk.reaches(tower) and not tower.reaches(desk)
        _nothing(here, there)


def test_a_removed_pair_reaches_a_device_that_was_off(two):
    desk, tower = two
    desk.pair(tower)
    tower.stop()  # asleep
    with desk.at():
        assert workers.remove(desk.uses()[0]["id"])
    assert desk.uses() == [] and desk.used_by() == [] and len(desk.files.read().removed) == 1
    assert tower.uses()  # it does not know yet, and cannot use the desk
    assert not tower.reaches(desk)
    desk.tick()
    assert len(desk.files.read().removed) == 1
    tower.share()
    desk.tick()
    _nothing(desk, tower)


def test_a_device_learns_that_it_was_removed_when_it_asks(two):
    """The remover cannot reach the other device (it is not shared); that one finds out by itself."""
    desk, tower = two
    desk.pair(tower)
    desk.stop()
    desk.tick()
    assert mesh.end(tower.files, pair=tower.used_by()[0]["id"])
    assert tower.uses() == [] and desk.uses()
    desk.keeper.said.clear()  # HELLO_S later
    desk.tick()
    assert desk.uses() == [] and desk.used_by() == []


def test_a_file_that_cannot_be_read_now_ends_no_pair(two, monkeypatch):
    desk, tower = two
    desk.pair(tower)
    from rushes import cache

    real = cache.read_text_shared

    def read(f, **kw):  # noqa: ANN001, ANN003, ANN202
        if Path(f) == tower.files.pairs:
            raise PermissionError(13, "in use")
        return real(f, **kw)

    with monkeypatch.context() as m:
        m.setattr(cache, "read_text_shared", read)
        desk.tick()
        assert not desk.reaches(tower)
        with pytest.raises(OSError):
            tower.files.settle()
    assert desk.reaches(tower) and tower.reaches(desk)


def test_a_new_certificate_ends_the_pairs_on_both_sides(two):
    desk, tower = two
    desk.pair(tower)
    tower.stop()
    (tower.files.folder / "worker.pem").write_text("damaged")
    tower.share()
    tower.tick()
    _nothing(desk, tower)


# ------------------------------------------------------------------------------------------------- other versions
def _old_server(m: pytest.MonkeyPatch) -> None:
    """The worker's side as it was: it reads neither the offer nor the version."""
    begin = lan.Pairing.begin
    m.setattr(lan.Pairing, "begin", lambda self, msg, name, offer=None: begin(self, msg, name))


def _old_pair(desk: Device, tower: Device) -> None:
    with pytest.MonkeyPatch.context() as m:
        _old_server(m)
        assert not desk.pair(tower).get("link")


def test_an_older_device_pairs_in_one_direction(two):
    desk, tower = two
    _old_pair(desk, tower)  # an older device shows the code
    assert desk.reaches(tower) and tower.uses() == [] and desk.used_by() == []
    # an older device types it: no offer, no version
    code = desk.sharing.show_code()
    x = lan.ClientExchange(code, desk.pin)
    got = workers._post(desk.sharing.url, "/v1/pair", {"msg": x.msg.hex(), "name": "old"}, desk.pin)
    assert "v" not in got and "name" not in got
    mine = x.finish(bytes.fromhex(got["msg"]), got["confirm"])
    done = workers._post(desk.sharing.url, "/v1/pair/confirm", {"session": got["session"], "confirm": mine}, desk.pin)
    assert set(done) == {"ok", "token", "id"}
    assert desk.sharing.pairs()[-1]["both"] is False and len(desk.uses()) == 1


def test_an_old_pair_gets_the_other_direction_with_a_click_on_each_device(two):
    desk, tower = two
    _old_pair(desk, tower)
    asked: list[dict] = []
    tower.sharing.pairing.on_ask = asked.append
    with desk.at():
        offer = workers.use_both_ways(desk.uses()[0]["id"])  # the first click
    (ask,) = tower.sharing.pairing.asks()
    assert ask["number"] == offer["number"] == asked[0]["number"] and ask["name"] == "desk"
    desk.tick()
    assert not tower.reaches(desk) and tower.uses() == [] and desk.used_by() == []  # one click changes nothing
    tower.sharing.pairing.answer(ask["id"], True)  # the second
    assert tower.uses() == []
    desk.tick()
    assert desk.reaches(tower) and tower.reaches(desk)
    assert desk.uses()[0]["link"] == tower.uses()[0]["link"] and "offer" not in desk.uses()[0]
    with desk.at():
        assert workers.remove(desk.uses()[0]["id"])
    _nothing(desk, tower)


def test_not_now_keeps_the_one_direction_and_the_quiet(two):
    desk, tower = two
    _old_pair(desk, tower)
    wid = desk.uses()[0]["id"]
    with desk.at():
        workers.use_both_ways(wid)
    tower.sharing.pairing.answer(tower.sharing.pairing.asks()[0]["id"], False)
    desk.tick()
    (row,) = desk.uses()
    assert row["said"] == mesh.ANSWERS["refused"] and "offer" not in row and desk.files.read().grants == []
    assert desk.reaches(tower) and tower.uses() == []
    with desk.at(), pytest.raises(workers.PairError, match="Not now"):  # it does not ask again and again
        workers.use_both_ways(wid)
    assert tower.sharing.pairing.asks() == [] and desk.files.read().grants == []


def test_an_offer_survives_a_restart_of_either_device_after_the_answer(two):
    desk, tower = two
    _old_pair(desk, tower)
    with desk.at():
        workers.use_both_ways(desk.uses()[0]["id"])
    tower.sharing.pairing.answer(tower.sharing.pairing.asks()[0]["id"], True)
    for d in (desk, tower):
        d.stop()
        d.share()
        d.keeper = mesh.Keeper(d.files)
    desk.tick()
    assert desk.reaches(tower) and tower.reaches(desk)


def test_an_offer_nobody_answered_ends(two):
    desk, tower = two
    _old_pair(desk, tower)
    with desk.at():
        workers.use_both_ways(desk.uses()[0]["id"])
    tower.sharing.pairing.clock = lambda now=time.monotonic: now() + lan.ASK_S + 1
    assert tower.sharing.pairing.asks() == []
    with pytest.raises(lan.PairingRefused, match="no longer open"):
        tower.sharing.pairing.answer(tower.used_by()[0]["id"], True)
    desk.tick()
    assert desk.uses()[0]["said"] == mesh.ANSWERS["none"] and desk.files.read().grants == []


def test_a_stolen_token_cannot_agree_for_the_owner(two, tmp_path):
    """With the token of a pair in one direction somebody offers *their* device in the desk's name: the tower's owner sees
    a number no screen of theirs shows, and without that click nothing changes."""
    desk, tower = two
    _old_pair(desk, tower)
    thief_pin = lan.ensure_cert(tmp_path / "thief")[1]
    link, token = mesh.new_link(), "x" * 43
    body = {"link": link, "token": token, "cert": thief_pin, "port": 9, "sharing": True, "name": "tower's best friend"}
    _as(desk, tower, "/v1/pair/offer", body)
    (ask,) = tower.sharing.pairing.asks()
    assert ask["name"] == "desk"  # the name it is known by, never the one the caller gives
    pid = ask["id"]
    for path in (f"/v1/pair/{pid}/answer", "/v1/pair/answer", "/v1/pair/agree"):
        with pytest.raises(workers.PairError):
            _as(desk, tower, path, {"allow": True, "link": link})
    _as(desk, tower, "/v1/pair/here", {"link": link, "port": 9, "sharing": True})  # as if it had been agreed
    assert tower.uses() == [] and not tower.used_by()[0].get("link")
    with desk.at():
        offer = workers.use_both_ways(desk.uses()[0]["id"])  # the real desk asks too: its own number, for its own device
    assert offer["number"] == tower.sharing.pairing.asks()[0]["number"] != ask["number"]


# ------------------------------------------------------------------------------------------------- two real processes
def _rushes(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "rushes", *args], env=env, capture_output=True, text=True, timeout=90)


def test_two_real_processes_pair_both_ways(tmp_path):
    """The terminal way, each device a process of its own: share, pair, list, a restart, remove."""
    procs: dict[str, subprocess.Popen] = {}
    envs: dict[str, dict] = {}
    logs: dict[str, Path] = {}

    def start(name: str, host: str) -> None:
        logs[name] = tmp_path / f"{name}-{len(list(tmp_path.glob('*.log')))}.log"
        cmd = [sys.executable, "-m", "rushes", "worker", "share", "--host", host, "--port", "18792"]
        procs[name] = subprocess.Popen(
            cmd, env=envs[name], stdin=subprocess.PIPE, stdout=logs[name].open("wb"), stderr=subprocess.STDOUT
        )

    def until(what, seconds: float = 60.0):  # noqa: ANN001, ANN202
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if got := what():
                return got
            time.sleep(0.2)
        raise AssertionError("\n".join(f"--- {n}\n{f.read_text()[-3000:]}" for n, f in logs.items()))

    def listed(name: str) -> list[dict]:
        got = _rushes(envs[name], "worker", "list", "--json")
        assert got.returncode == 0, got.stderr
        return json.loads(got.stdout)["data"]["workers"]

    hosts = {"desk": "127.0.0.31", "tower": "127.0.0.32"}
    try:
        for name, host in hosts.items():
            home = tmp_path / name
            home.mkdir()
            envs[name] = {**os.environ, "RUSHES_SETTINGS": str(home / "settings.toml"), "RUSHES_CACHE": str(home / "cache")}
            start(name, host)
        code = until(lambda: re.search(r"Pairing code: (\d{3} \d{3})", logs["tower"].read_text()))[1]
        until(lambda: "Pairing code:" in logs["desk"].read_text())
        got = _rushes(envs["desk"], "worker", "pair", f"{hosts['tower']}:18792", "--code", code, "--json")
        assert got.returncode == 0, got.stdout + got.stderr
        assert (doc := json.loads(got.stdout)["data"])["both"] is True and doc["reached"] is True
        until(lambda: "you may use each other" in logs["tower"].read_text())
        for name in hosts:
            (row,) = until(lambda name=name: [r for r in listed(name) if r["state"] in ("ok", "busy")])
            assert row["both"] is True

        procs["desk"].kill()  # no goodbye
        procs["desk"].wait(20)
        start("desk", "127.0.0.33")  # and another address
        until(lambda: [r for r in listed("tower") if r["state"] in ("ok", "busy") and "127.0.0.33" in r["address"]])

        gone = _rushes(envs["tower"], "worker", "remove", listed("tower")[0]["id"], "--json")
        assert gone.returncode == 0, gone.stderr
        until(lambda: not listed("desk"))
        for name in hosts:
            pairs = json.loads(_rushes(envs[name], "worker", "pairs", "--json").stdout)["data"]["pairs"]
            assert pairs == []
    finally:
        for p in procs.values():
            p.kill()
            p.wait(20)


def test_both_devices_know_when_one_is_kept_out(two, monkeypatch):
    """No device can test its own firewall from the inside: the paired one tries, and says whether it got through."""
    desk, tower = two
    desk.pair(tower)
    monkeypatch.setattr(lan, "REACH_EVERY_S", 0.0)
    real, tries, out = lan.peer_fingerprint, [], [False]

    def peer(url, timeout=10.0):  # noqa: ANN001, ANN202
        if timeout == lan.REACH_S and desk.host in url:
            tries.append(url)
            if out[0]:
                raise TimeoutError("dropped")
        return real(url, timeout)

    monkeypatch.setattr(lan, "peer_fingerprint", peer)
    news = []
    desk.keeper.on_reach = lambda name, ok: news.append((name, ok))
    desk.tick()
    assert desk.files.kept_out() == [] and tries == [desk.sharing.url] and news == []
    out[0] = True  # the network of the desk is a public one now, for example
    desk.tick()
    desk.tick()
    assert desk.files.kept_out() == ["tower"] and news == [("tower", False)], "said once"
    tower.stop()  # no answer in this direction says nothing about the other direction
    desk.tick()
    assert desk.files.kept_out() == ["tower"] and len(news) == 1
    tower.share()
    desk.tick()
    assert desk.files.kept_out() == ["tower"] and len(news) == 1
    out[0] = False
    desk.tick()
    assert desk.files.kept_out() == [] and news[-1] == ("tower", True)
    monkeypatch.setattr(lan, "REACH_EVERY_S", 60.0)
    before = len(tries)
    out[0] = True
    desk.tick()
    desk.tick()
    assert len(tries) == before and desk.files.kept_out() == []  # not tried again so soon, and nothing is made up


def test_a_device_is_tried_only_where_it_calls_from(two, monkeypatch):
    """A paired device names a port, never an address: this one tries no third computer for it."""
    desk, tower = two
    desk.pair(tower)
    monkeypatch.setattr(lan, "REACH_EVERY_S", 0.0)
    tried = []
    monkeypatch.setattr(lan, "peer_fingerprint", lambda url, timeout: tried.append(url) or "0" * 64)
    (w,) = desk.uses()
    body = {"link": w["link"], "port": 9, "sharing": True, "name": "x", "url": "https://192.0.2.7:9", "address": "192.0.2.7"}
    got = workers._post(w["url"], "/v1/pair/here", body, w["pin"], w["token"], source=desk.host)
    assert tried == [f"https://{desk.host}:9"] and got["reached"] is False  # another certificate is not that device
    body["sharing"] = False
    assert "reached" not in workers._post(w["url"], "/v1/pair/here", body, w["pin"], w["token"], source=desk.host)
    assert len(tried) == 1
