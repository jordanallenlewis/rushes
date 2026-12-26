"""A person shares a new Windows computer and pairs it, acted out on any system: `Pc` stands in for Windows. Its firewall
drops what no rule lets in, its administrator question is answered by the test, and it carries out the very commands
Rushes hands to Windows PowerShell. What Windows itself does with them only a Windows computer proves: a test in
tests/test_firewall.py does that part on GitHub's own Windows runners, and the question itself (UAC) needs a person."""

from __future__ import annotations

import re
import socket
import time
from types import SimpleNamespace

import pytest

for _module in ("starlette", "httpx", "cryptography", "spake2"):
    pytest.importorskip(_module)

from rushes import firewall as fw  # noqa: E402
from rushes import lan, mesh, workers  # noqa: E402

from .test_mesh import device  # noqa: E402, F401
from .test_serve_api import AUTH  # noqa: E402
from .test_serve_mesh import _post, studio  # noqa: E402, F401
from .test_serve_workers import _ok  # noqa: E402

EXE = r"C:\Users\O'Neil\Apps\rushes\python\python.exe"
HOST = "169.254.1.20"  # what the made-up Windows sees; the listener itself is on loopback


class Pc:
    """A new Windows computer. ``answers``: what its owner chooses when Windows asks, one after the other."""

    def __init__(self) -> None:
        self.rules: dict[str, str] = {}
        self.network, self.answers, self.asked = "Private", [], 0

    def elevate(self, script: str) -> str:
        self.asked += 1
        answer = self.answers.pop(0)
        if answer != "yes":
            return "cancelled"
        for line in script.split("; "):
            name = re.search(r"-Name (?:\(\[WildcardPattern\]::Escape\()?'((?:[^']|'')+)'", line)
            if line.startswith("Remove-NetFirewallRule") and name:
                want = re.compile(re.escape(name[1].replace("''", "'")).replace(r"\*", ".*"), re.I)
                self.rules = {k: v for k, v in self.rules.items() if not want.fullmatch(k)}
            elif line.startswith("New-NetFirewallRule") and name:
                f = {k: v.strip("'").replace("''", "'") for k, v in re.findall(r"-(\w+) ('(?:[^']|'')*'|\S+)", line)}
                assert (f["Direction"], f["Action"], f["RemoteAddress"]) == ("Inbound", "Allow", "LocalSubnet")
                self.rules[name[1]] = (
                    f"v2.33|Action=Allow|Active=TRUE|Dir=In|Protocol={ {'TCP': 6, 'UDP': 17}[f['Protocol']] }"
                    f"|Profile={f['Profile']}|LPort={f['LocalPort']}|RA4=LocalSubnet|RA6=LocalSubnet|App={f['Program']}"
                    f"|Name={f['DisplayName']}|EmbedCtxt={f['Group']}|"
                )
            else:
                assert line.startswith(("$ErrorActionPreference=", "$env:PSModulePath=")), line
        return "done"

    def check(self, host: str, port: int) -> fw.Answer:
        return fw.windows(fw.WindowsState(self.rules, {}, (self.network,)), HOST, port, EXE)

    def lets_in(self, port: int) -> bool:
        return self.check(HOST, port).state == "open"


@pytest.fixture
def pc(studio, monkeypatch):  # noqa: F811
    """This studio runs on that computer."""
    pc = Pc()
    monkeypatch.setattr(fw, "sys", SimpleNamespace(platform="win32", executable=EXE))
    monkeypatch.setattr(fw, "program", lambda: EXE)
    monkeypatch.setattr(fw, "check", pc.check)
    monkeypatch.setattr(fw, "elevate", pc.elevate)
    monkeypatch.setattr(fw, "_values", lambda key: pc.rules)
    real = lan.peer_fingerprint

    def peer(url, timeout=10.0):  # noqa: ANN001, ANN202
        if timeout == lan.REACH_S and "127.0.0.41" in url and not pc.lets_in(0):  # the other device tries: dropped in silence
            raise TimeoutError("timed out")
        return real(url, timeout)

    monkeypatch.setattr(lan, "peer_fingerprint", peer)
    return pc


def _state(studio):  # noqa: ANN001, ANN202, F811
    return _ok(studio.get("/api/sharing", headers=AUTH))


def _shares_after(studio, pc, *answers):  # noqa: ANN001, ANN002, ANN202, F811
    """The person switches sharing on and follows what the page says, answering Windows with ``answers``."""
    pc.answers, rules = list(answers), dict(pc.rules)
    s = _post(studio, "/api/sharing", {"on": True})
    for n in range(len(answers)):
        assert not s["on"] and s["firewall"]["state"] == "ask" and pc.asked == n, "Windows asked before Rushes explained"
        said = " ".join(s["firewall"]["steps"])
        assert "press Continue" in said or "Press Continue" in said
        assert "Windows PowerShell, not Rushes" in said and "Choose Yes" in said or "choose Yes" in said
        s = _post(studio, "/api/sharing", {"on": True, "allow": s["firewall"]["id"]})
        if answers[n] == "no":
            assert "nothing is shared and nothing was changed" in s["firewall"]["text"] and pc.rules == rules
    return s


@pytest.mark.parametrize(
    ("answers", "blocked"),
    [(("yes",), False), (("no", "yes"), False), (("no", "no", "yes"), False), (("yes",), True), (("no", "yes"), True)],
)
def test_a_new_windows_computer_shares_and_pairs(studio, pc, device, answers, blocked):  # noqa: F811
    if blocked:  # an earlier program made Windows ask about Python, and the person pressed Cancel there
        pc.rules = {
            f"{p} Query User{{1-2}}{EXE.lower()}": f"v2.33|Action=Block|Active=TRUE|Dir=In|Protocol={n}|Profile=Private|App={EXE}|"
            for p, n in (("TCP", 6), ("UDP", 17))
        }
    first = dict(pc.rules)
    s = _shares_after(studio, pc, *answers)
    assert not set(first) & set(pc.rules)
    assert s["on"] and s["firewall"]["state"] == "open"
    assert set(pc.rules) <= {f"{fw.RULE}-TCP", f"{fw.RULE}-UDP"} and f"{fw.RULE}-TCP" in pc.rules
    laptop = device("laptop").share()
    code = _post(studio, "/api/sharing/code", {})["code"]
    with laptop.at():
        entry = workers.pair(s["address"], code)
        assert entry["reached"] is True and workers.rows()[0]["both"]
    assert _state(studio)["pairs"][0]["both"] is True and pc.asked == len(answers)


def test_a_new_network_that_windows_calls_public(studio, pc):  # noqa: F811
    """Windows often does that with a network it has not seen: no question helps then, the steps do."""
    pc.network = "Public"
    s = _post(studio, "/api/sharing", {"on": True})
    assert not s["on"] and s["firewall"]["state"] == "blocked" and "Private network" in s["firewall"]["steps"][-1]
    s = _post(studio, "/api/sharing", {"on": True})  # Try again, before anything was changed
    assert not s["on"] and pc.asked == 0
    pc.network = "Private"  # the person followed the steps
    assert _shares_after(studio, pc, "no", "yes")["on"]


def test_the_network_turns_public_and_both_devices_say_so(studio, pc, device, monkeypatch):  # noqa: F811
    """The laptop is taken to a café, or Windows forgets the kind of network: the switch is on, a code shows, and without
    this nobody would hear why the other device gets no answer."""
    from rushes.serve import app

    assert _shares_after(studio, pc, "yes")["on"]
    tower = device("tower").share()
    _post(studio, "/api/workers", {"address": tower.sharing.url, "code": tower.sharing.show_code(), "share": True})
    monkeypatch.setattr(lan, "REACH_EVERY_S", 0.0)
    monkeypatch.setattr(app, "FIREWALL_AGAIN_S", 0.0)
    monkeypatch.setattr(app, "FIREWALL_LATER_S", 0.0)
    mesh.Keeper().tick()
    assert _state(studio)["firewall"]["kept_out"] == []
    pc.network = "Public"
    mesh.Keeper().tick()  # the next hello: that device tries to get through
    s = _state(studio)
    assert s["firewall"]["kept_out"] == ["tower"] and s["firewall"]["reached"] is False
    for _ in range(100):
        if (s := _state(studio))["firewall"]["state"] == "blocked":
            break
        time.sleep(0.02)
    assert s["on"] and any("Private network" in step for step in s["firewall"]["steps"])
    ask = lan.PinnedHandler.https_open

    def dropped(self, req):  # noqa: ANN001, ANN202
        if "127.0.0.41" in req.host:
            raise TimeoutError("timed out")
        return ask(self, req)

    with monkeypatch.context() as m, tower.at():  # the other device's own screen
        m.setattr(lan.PinnedHandler, "https_open", dropped)
        (there,) = workers.rows()
        assert there["state"] == "missing" and "firewall may be keeping this one out" in there["why"]
        assert "open Hardware in Rushes and look under Others may use this device" in there["why"]
    row = _ok(studio.get("/api/workers", headers=AUTH))["workers"][0]
    assert row["reached"] is False and row["both"] is True
    pc.network = "Private"
    mesh.Keeper().tick()
    assert _state(studio)["firewall"]["kept_out"] == []


def test_the_command_that_closes_a_port_is_shown_after_switching_off(studio, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        fw, "check", lambda host, port: fw.Answer("check", "ufw is on.", (), "sudo ufw allow x", "sudo ufw delete x")
    )
    assert _post(studio, "/api/sharing", {"on": True})["firewall"]["command"] == "sudo ufw allow x"
    s = _post(studio, "/api/sharing", {"on": False})
    assert s["firewall"]["undo"] == "sudo ufw delete x" == _state(studio)["firewall"]["undo"]


def test_nothing_stays_open_when_sharing_is_off(studio, pc, device):  # noqa: F811
    s = _shares_after(studio, pc, "yes")
    port = int(s["address"].rsplit(":", 1)[1])
    laptop = device("laptop").share()
    code = _post(studio, "/api/sharing/code", {})["code"]
    with laptop.at():
        workers.pair(s["address"], code)
    _post(studio, "/api/sharing/code", {})
    s = _post(studio, "/api/sharing", {"on": False})
    assert (s["on"], s["address"], s["code"], s["jobs"]) == (False, None, None, 0)
    with pytest.raises(ConnectionRefusedError), socket.create_connection(("127.0.0.41", port), 2):
        pass
    assert not mesh.Files.at().folder.joinpath("listening.json").exists()
    assert s["firewall"]["permission"] is True  # with nothing behind it, for the next time
    pc.answers = ["no", "yes"]
    s = _post(studio, "/api/sharing", {"on": False, "forget": True})
    assert "still there" in s["error"] and pc.rules
    s = _post(studio, "/api/sharing", {"on": False, "forget": True})
    assert s["firewall"]["permission"] is False and pc.rules == {} and s["error"] is None
