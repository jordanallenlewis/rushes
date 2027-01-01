"""What a shared computer says about its firewall, with made-up firewalls: runs on every system, touches no real one."""

from __future__ import annotations

import ipaddress
import json
import os
import socket
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rushes import firewall as fw
from rushes import worker  # loaded before a test pretends to be Windows

HOST, PORT = "169.254.1.20", 8792
EXE = r"C:\Apps\rushes\python\python.exe"
BLOCK_TCP = "TCP Query User{11111111-2222-3333-4444-555555555555}" + EXE.lower()
BLOCK_UDP = BLOCK_TCP.replace("TCP", "UDP", 1)
HEAD = "v2.33|Action={}|Active=TRUE|Dir=In|"


def allow(more: str = "", app: str = EXE) -> str:
    return HEAD.format("Allow") + more + (f"App={app}|" if app else "") + "Name=a rule|"


def block(more: str = "", app: str = EXE) -> str:
    return HEAD.format("Block") + more + (f"App={app}|" if app else "") + "Name=a block|"


def ask(rules: dict[str, str] | None = None, profile: str = "Private", **settings: int) -> fw.Answer:
    return fw.windows(fw.WindowsState(rules or {}, {profile: settings}, (profile,)), HOST, PORT, EXE)


NARROW = {
    "Rushes-Sharing-TCP": allow("Protocol=6|Profile=Private|LPort=8792|RA4=LocalSubnet|RA6=LocalSubnet|"),
    "Rushes-Sharing-UDP": allow("Protocol=17|Profile=Private|LPort=5353|RA4=LocalSubnet|RA6=LocalSubnet|"),
}
CANCELLED = {
    BLOCK_TCP: block("Protocol=6|Profile=Private|", EXE.lower()),
    BLOCK_UDP: block("Protocol=17|Profile=Private|", EXE.lower()),
}


def test_a_new_windows_computer_is_asked_before_anything_listens():
    a = ask()
    assert a.state == "ask" and a.stops and not a.remove
    said = " ".join(a.steps)
    assert "Press Continue" in said and "Choose Yes" in said and "Windows PowerShell" in said and "taskbar" in said
    assert "only an administrator may change the firewall" in said


def test_the_narrow_rule_lets_the_network_in():
    a = ask(NARROW)
    assert a.state == "open" and a.announce
    assert not ask({k: v for k, v in NARROW.items() if "TCP" in k}).announce  # announcing would raise its own question


def test_an_earlier_cancel_is_said_and_undone():
    a = ask(CANCELLED | NARROW)  # a block wins over the rule that allows
    assert a.state == "ask" and "earlier" in a.text and set(a.remove) == {BLOCK_TCP, BLOCK_UDP}


def test_a_public_network_gets_the_steps_not_a_rule():
    a = ask(NARROW, "Public")
    assert a.state == "blocked" and any("Private network" in s for s in a.steps)
    assert ask({"x": allow("Protocol=6|Profile=Public|")}, "Public").state == "open"  # allowed there by the person


@pytest.mark.parametrize(
    ("rules", "settings", "state"),
    [
        ({}, {"EnableFirewall": 0}, "open"),
        ({}, {"DefaultInboundAction": 0}, "open"),
        (NARROW, {"DoNotAllowExceptions": 1}, "blocked"),
        ({}, {"AllowLocalPolicyMerge": 0}, "blocked"),
        (NARROW | {"x": block("Protocol=6|")}, {}, "blocked"),  # someone's own block, not the question's
        ({"x": allow("Protocol=6|LPort=8792|RA4=169.254.1.7|", "")}, {}, "check"),  # one computer only
        (NARROW | {"x": block("RA4=0.0.0.0-169.254.1.6|RA4=169.254.1.8-255.255.255.255|")}, {}, "check"),
        ({"x": allow("Protocol=6|RA4=169.254.0.0/255.255.0.0|")}, {}, "open"),
        ({"x": allow("Protocol=6|LPort2_10=8000-9000|")}, {}, "open"),
        # rules that are not about this program, port, network or address
        ({"x": allow("AppPkgId=S-1-15-2|", "")}, {}, "ask"),
        ({"x": allow("Svc=other|", "")}, {}, "ask"),
        ({"x": allow("Protocol=6|LPort=80|")}, {}, "ask"),
        ({"x": allow("Protocol=17|")}, {}, "ask"),
        ({"x": allow("Protocol=6|Profile=Domain|")}, {}, "ask"),
        ({"x": allow("LA4=198.51.100.1|", "")}, {}, "ask"),
        ({"x": allow("Protocol=6|", r"C:\other\python.exe")}, {}, "ask"),
        ({"x": allow("Protocol=6|").replace("Active=TRUE", "Active=FALSE")}, {}, "ask"),
        ({"x": allow("Protocol=6|").replace("Dir=In", "Dir=Out")}, {}, "ask"),
    ],
)
def test_what_a_windows_firewall_means(rules, settings, state):
    assert ask(rules, **settings).state == state


def test_the_windows_rule_is_narrow(monkeypatch):
    monkeypatch.setattr(fw, "announces", lambda: True)
    script = fw.allow_script(ask(), PORT, EXE)
    assert '"' not in script  # it is one quoted argument
    adds = [line for line in script.split("; ") if line.startswith("New-")]
    assert len(adds) == 2
    for line, port in zip(adds, ("TCP -LocalPort 8792", "UDP -LocalPort 5353"), strict=True):
        assert port in line and f"-Program '{EXE}'" in line
        assert "-Profile Private " in line and "-RemoteAddress LocalSubnet" in line and "'Rushes sharing'" in line
    said = fw.scope(PORT)
    assert "8792" in said and "5353" in said and "private network" in said and "Rushes sharing" in said
    monkeypatch.setattr(fw, "announces", lambda: False)
    assert "5353" not in fw.allow_script(ask(), PORT, EXE) + fw.scope(PORT)


def test_only_the_blocks_of_the_question_are_removed():
    other = BLOCK_TCP.replace("python.exe", "other.exe")
    a = ask(CANCELLED | {other: block("Protocol=6|", r"C:\other.exe")})
    script = fw.allow_script(a, PORT, EXE)
    assert BLOCK_TCP in script and BLOCK_UDP in script and other not in script
    assert ask({"x": block("Protocol=6|")}).remove == ()


def test_a_path_cannot_leave_its_quotes():
    odd = "C:\\it's \u2019; Remove-Item x\\python.exe"
    assert fw._quoted(odd) == "'C:\\it''s \u2019\u2019; Remove-Item x\\python.exe'"
    with pytest.raises(ValueError):
        fw._quoted('C:\\a" -x')


@pytest.fixture
def windows_pc(monkeypatch):
    """A made-up new Windows computer: ``rules`` change when its owner answers ``answers``."""
    pc = SimpleNamespace(rules={}, answers=[], scripts=[])

    def elevate(script: str) -> str:
        pc.scripts.append(script)
        said = pc.answers.pop(0)
        if said == "done":
            pc.rules = dict(NARROW) if "New-Net" in script else {}
        return said

    monkeypatch.setattr(fw.sys, "platform", "win32")
    monkeypatch.setattr(fw, "program", lambda: EXE)
    monkeypatch.setattr(fw, "read_windows", lambda host: fw.WindowsState(pc.rules, {}, ("Private",)))
    monkeypatch.setattr(fw, "_values", lambda key: pc.rules)
    monkeypatch.setattr(fw, "elevate", elevate)
    return pc


def test_no_then_yes(windows_pc):
    windows_pc.rules, windows_pc.answers = dict(CANCELLED), ["cancelled", "failed", "done"]
    a = fw.allow(HOST, PORT, fw.check(HOST, PORT).id)
    assert a.state == "ask" and "did not get your permission" in a.text and "Continue" in a.steps[0]
    a = fw.allow(HOST, PORT, a.id)
    assert "could not add" in a.text
    assert fw.allow(HOST, PORT, a.id).state == "open" and fw.permitted()
    assert fw.allow(HOST, PORT, a.id).state == "open" and len(windows_pc.scripts) == 3  # allowed: Windows is not asked again
    windows_pc.answers = ["cancelled", "done"]
    assert fw.forget() is False
    assert fw.forget() is True and "New-" not in windows_pc.scripts[-1]


def test_an_unreadable_firewall_waits_for_the_owner(monkeypatch):
    def broken(*a):  # noqa: ANN002, ANN202
        raise OSError("no")

    for name in ("read_windows", "macos", "linux"):
        monkeypatch.setattr(fw, name, broken)
    a = fw.check(HOST, PORT)
    assert a.stops and a.state == "ask" and "Python" in a.text
    monkeypatch.setattr(fw, "elevate", lambda script: pytest.fail("there is nothing to change"))
    assert not fw.allow(HOST, PORT, a.id).stops  # they went on
    assert fw.check("127.0.0.1", PORT).state == "open"


@pytest.mark.parametrize("changed", [False, True])
def test_windows_approved_but_the_check_timed_out(windows_pc, monkeypatch, capsys, changed):
    private = fw.read_windows(HOST)
    reads = [TimeoutError] if changed else []
    monkeypatch.setattr(fw, "read_windows", Mock(side_effect=[*reads, private, private, TimeoutError]))
    monkeypatch.setattr(worker.lan, "require_pairing", lambda: None)
    monkeypatch.setattr(worker.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    enter = Mock(return_value="")
    monkeypatch.setattr("builtins.input", enter)
    windows_pc.answers = ["done"]
    answer = worker._terminal_firewall(HOST, PORT)
    assert enter.call_count == (2 if changed else 1)
    assert windows_pc.rules and answer.state == "check" and "could not read" in capsys.readouterr().out


def _commands(monkeypatch, answers: dict[str, str | int]) -> None:
    def run(argv):  # noqa: ANN001, ANN202
        got = next((v for k, v in answers.items() if any(k in a for a in argv)), None)
        if got is None:
            raise FileNotFoundError(argv[0])
        return subprocess.CompletedProcess(argv, got if isinstance(got, int) else 0, got if isinstance(got, str) else "", "")

    monkeypatch.setattr(fw, "_run", run)


ON = "Firewall is enabled. (State = 1)"


@pytest.mark.parametrize(
    ("overall", "app", "state"),
    [
        ("Firewall is disabled. (State = 0)", "", "open"),
        ("Firewall is enabled. (State = 2)", "", "blocked"),
        (ON, "Incoming connection to the application is permitted", "open"),
        (ON, "Incoming connection to the application is blocked", "blocked"),
        (ON, "The application is not part of the firewall", "ask"),
    ],
)
def test_macos(monkeypatch, overall, app, state):
    _commands(monkeypatch, {"globalstate": overall, "blockall": "Block all DISABLED!", "getappblocked": app})
    a = fw.macos("/opt/python/bin/python3.13")
    assert a.state == state and "administrator" not in " ".join(a.steps)
    if app and state != "open":
        assert "python3.13" in a.text


def test_macos_starts_after_the_explanation(monkeypatch):
    monkeypatch.setattr(fw.sys, "platform", "darwin")
    _commands(monkeypatch, {"globalstate": ON, "blockall": "", "getappblocked": "not part of the firewall"})
    shown = fw.check(HOST, PORT)
    assert shown.stops
    a = fw.allow(HOST, PORT, shown.id)
    assert not a.stops and "Choose Allow" in a.steps[0]


def test_linux(monkeypatch, tmp_path):
    monkeypatch.setattr(fw, "UFW", tmp_path / "ufw.conf")
    _commands(monkeypatch, {})
    assert fw.linux(HOST, PORT).state == "open"
    addresses = json.dumps([{"addr_info": [{"local": HOST, "prefixlen": 16}, {"local": "fd12::3", "prefixlen": 64}]}])
    _commands(monkeypatch, {"--state": 0, "--query": 1, "-j": addresses})
    a = fw.linux(HOST, PORT)
    assert a.state == "check" and not a.stops and "password" in a.steps[0]
    assert 'address="169.254.0.0/16"' in a.command and 'port="8792"' in a.command
    _commands(monkeypatch, {"--state": 0, "--query-port": 0, "-j": addresses})
    assert fw.linux(HOST, PORT).state == "open"
    fw.UFW.write_text("# x\nENABLED=yes\n")
    assert fw.linux("fd12::3", PORT).command == "sudo ufw allow proto tcp from fd12::/64 to any port 8792"
    assert fw.linux("fd12::3", PORT).undo == "sudo ufw delete allow proto tcp from fd12::/64 to any port 8792"


@pytest.mark.parametrize("ufw", [False, True])
def test_linux_uses_only_the_network_of_the_shared_address(monkeypatch, tmp_path, ufw):
    monkeypatch.setattr(fw, "UFW", tmp_path / "ufw.conf")
    if ufw:
        fw.UFW.write_text("ENABLED=yes")
    host = "192.0.2.29"
    for prefixes in ([24], [21], [28], [], [24, 16], [33]):
        rows = [{"local": HOST, "prefixlen": 16}, *({"local": host, "prefixlen": n} for n in prefixes)]
        _commands(monkeypatch, {"--state": 0, "--query": 1, "-j": json.dumps([{"addr_info": rows}])})
        a = fw.linux(host, PORT)
        if len(prefixes) == 1 and prefixes[0] <= 32:
            network = str(ipaddress.ip_interface(f"{host}/{prefixes[0]}").network)
            assert network in a.command and network in a.undo
        else:
            assert not a.command and not a.undo and "network" in a.text


@pytest.mark.parametrize("ufw", [False, True])
@pytest.mark.parametrize(
    "block", ["100.64.0.0/10", "fd7a:115c:a1e0::/48", "192.168.0.0/16", "fc00::/7", "192.0.2.0/24", "2001:db8::/32"]
)
def test_linux_a_single_address_needs_a_private_block(monkeypatch, tmp_path, ufw, block):
    monkeypatch.setattr(fw, "UFW", tmp_path / "ufw.conf")
    if ufw:
        fw.UFW.write_text("ENABLED=yes")
    ip = ipaddress.ip_network(block)[7]
    rows = [{"local": str(ip), "prefixlen": ip.max_prefixlen}]
    _commands(monkeypatch, {"--state": 0, "--query": 1, "-j": json.dumps([{"addr_info": rows}])})
    a = fw.linux(str(ip), PORT)
    if block in ("192.0.2.0/24", "2001:db8::/32"):
        assert not a.command and not a.undo and "network" in a.text
    else:
        assert block in a.command and block in a.undo


def test_linux_rules_somebody_wrote_are_not_taken_for_none(monkeypatch, tmp_path):
    monkeypatch.setattr(fw, "UFW", tmp_path / "ufw.conf")
    _commands(monkeypatch, {"nftables": 0})
    a = fw.linux(HOST, PORT)
    assert a.state == "check" and "nftables" in a.text and "8792" in a.steps[0] and not a.command
    _commands(monkeypatch, {"nftables": 3, "iptables": 3, "netfilter": 3})
    assert fw.linux(HOST, PORT).state == "open"


def test_the_permission_of_linux_can_be_taken_back(monkeypatch, tmp_path):
    monkeypatch.setattr(fw, "UFW", tmp_path / "ufw.conf")
    addresses = json.dumps([{"addr_info": [{"local": HOST, "prefixlen": 16}]}])
    _commands(monkeypatch, {"--state": 0, "--query": 1, "-j": addresses})
    a = fw.linux(HOST, PORT)
    assert a.undo == a.command.replace("--add-", "--remove-") != a.command and a.public()["undo"] == a.undo
    _commands(monkeypatch, {"--state": 0, "--query-port": 1, "--query-rich": 0, "-j": addresses})  # the command was run
    assert fw.linux(HOST, PORT).state == "open" and fw.linux(HOST, PORT).undo == a.undo
    _commands(monkeypatch, {"--state": 0, "--query-port": 0})  # open for something else: not Rushes' to close
    assert fw.linux(HOST, PORT).undo == ""


def test_pairing_warning_clears_when_the_same_device_answers(tmp_path, monkeypatch):
    from rushes import lan

    pairing = lan.Pairing(tmp_path / "pairs.json", "")
    access = {"url": f"https://{HOST}:{PORT}", "token": "t"}
    pairing.files.reserve(link="pair", name="Desk", token="one", pin="pin", access=access)
    news = []
    pairing.on_pair = news.append
    body = {"link": "pair", "port": 8792, "sharing": True}
    monkeypatch.setattr(lan, "peer_fingerprint", lambda *_: "wrong")
    args = "one", HOST, body
    assert pairing.here(*args)["reached"] is False
    assert news[0]["reached"] is False
    monkeypatch.setattr(lan, "peer_fingerprint", lambda *_: "pin")
    assert "reached" not in pairing.here(*args) and news[0]["reached"] is False
    monkeypatch.setattr(lan, "REACH_EVERY_S", 0)
    assert pairing.here(*args)["reached"] is True
    assert len(news) == 1 and news[0]["reached"] is True


def test_a_missed_check_keeps_the_last_answer(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from rushes import mesh, workers

    files = mesh.Files.at(tmp_path)
    with files.change() as rows:
        rows.grants.append(dict(id="one", link="pair"))
        rows.access.append(dict(id="two", link="pair", url="https://192.0.2.1", name="Desk", pin="p", token="t"))
    monkeypatch.setattr(mesh.Files, "listening", lambda self: (HOST, PORT))
    keeper = mesh.Keeper(files)
    news = []
    keeper.on_reach = lambda name, ok: news.append(ok)

    answers = [{"reached": False}, workers.NoAnswer("offline"), workers.PairError("no reply"), {}, {"reached": True}]
    monkeypatch.setattr(mesh, "hello", Mock(side_effect=answers))
    for expected in (["Desk"], ["Desk"], ["Desk"], ["Desk"], []):
        keeper.nudge()
        keeper.tick()
        assert files.kept_out() == expected
    assert news == [False, True]


def test_the_terminal_says_when_a_device_is_kept_out(monkeypatch, capsys):
    monkeypatch.setattr(fw, "check", lambda host, port: fw.Answer("check", "ufw is on.", ("Run this:",), "sudo ufw allow x"))
    worker._say_reach("tower", False, HOST, PORT)
    said = capsys.readouterr().out
    assert "tower gets no answer from this device. ufw is on." in said and "  sudo ufw allow x" in said
    monkeypatch.setattr(fw, "check", lambda host, port: fw.Answer("open", "Off."))
    worker._say_reach("tower", False, HOST, PORT)
    assert "same network" in capsys.readouterr().out
    worker._say_reach("tower", True, HOST, PORT)
    assert "tower reaches this device now" in capsys.readouterr().out


def test_the_other_computer_says_where_to_look(monkeypatch):
    from rushes import workers

    monkeypatch.setattr(workers, "_checked", lambda url, studio=False: [url])

    def fails(error):  # noqa: ANN001, ANN202
        def connect(*a):  # noqa: ANN002, ANN202
            raise error

        monkeypatch.setattr(workers.lan, "peer_fingerprint", connect)
        with pytest.raises(workers.PairError) as e:
            workers.pair(HOST, "123456")
        return str(e.value)

    silent = fails(TimeoutError("timed out"))
    assert "firewall" in silent and "Others may use this device" in silent and "same network" in silent
    refused = fails(ConnectionRefusedError())
    assert "not shared" in refused and "firewall" not in refused
    monkeypatch.setattr(workers.sys, "platform", "darwin")
    assert "Local Network" in fails(OSError(workers.errno.EHOSTUNREACH, "no route"))


@pytest.fixture
def windows_studio(request, monkeypatch, tmp_path):
    for module in ("starlette", "httpx", "cryptography"):
        pytest.importorskip(module)
    from .test_serve_api import AUTH, make_client

    monkeypatch.setattr(worker.lan, "require_pairing", lambda: None)
    client = make_client(tmp_path, share_host=HOST)
    client.headers.update(AUTH)
    assert not client.get("/api/sharing").json()["data"]["on"]  # start asyncio before pretending to be Windows
    return client, request.getfixturevalue("windows_pc")


def test_the_studio_shares_only_after_the_permission(windows_studio, monkeypatch, tmp_path):
    from .test_serve_api import AUTH, make_client

    client, windows_pc = windows_studio
    started = []

    def start(**kw):  # noqa: ANN003, ANN202
        started.append(kw)
        parts = SimpleNamespace(standing=lambda: False, snapshot=lambda: None)
        pairing = SimpleNamespace(current=lambda: None, on_pair=None, asks=list)
        return SimpleNamespace(
            worker=SimpleNamespace(preparation=parts),
            pairing=pairing,
            pairs=list,
            jobs=lambda: 0,
            url="https://x",
            server=SimpleNamespace(server_address=(HOST, 8792)),
            reached=False,
            stop=lambda: None,
        )

    monkeypatch.setattr(worker.Sharing, "start", start)

    def post(status=200, client=client, **body):  # noqa: ANN001, ANN003, ANN202
        r = client.post("/api/sharing", json=body, headers=AUTH)
        assert r.status_code == status, r.text
        return r.json()["data"]

    windows_pc.answers = ["cancelled", "done", "cancelled", "failed", "done", "done"]
    with monkeypatch.context() as m:

        def unreadable(host):
            raise PermissionError

        m.setattr(fw, "read_windows", unreadable)
        s = post(on=True)
        assert not started and not s["on"] and not windows_pc.scripts
        assert "Python" in s["firewall"]["text"]
    s = post(on=True, allow=s["firewall"]["id"])
    assert not s["on"] and s["firewall"]["state"] == "ask" and "Rushes sharing" in s["firewall"]["scope"]
    assert not windows_pc.scripts and not started  # explained first: nothing asked, nothing listens
    with monkeypatch.context() as m:
        m.setattr(fw, "read_windows", unreadable)
        s = post(on=True, allow=s["firewall"]["id"])
        assert not s["on"] and "Python" in s["firewall"]["text"] and not windows_pc.scripts and not started
    s = post(on=True, allow=s["firewall"]["id"])
    assert s["firewall"]["scope"] and not windows_pc.scripts
    s = post(on=True, allow=s["firewall"]["id"])
    assert not s["on"] and "nothing was changed" in s["firewall"]["text"] and not started
    s = post(on=True, allow=s["firewall"]["id"])
    assert s["on"] and s["firewall"]["state"] == "open" and s["firewall"]["reached"] is False
    assert len(started) == 1 and started[0]["announce"] is True
    windows_pc.rules.clear()
    s = post(on=True, allow=s["firewall"]["id"])
    assert s["firewall"]["scope"] and len(windows_pc.scripts) == 2
    for _ in range(2):
        s = post(on=True, allow=s["firewall"]["id"])
        assert s["on"] and s["address"] == "https://x" and len(started) == 1
        assert "still on" in s["firewall"]["text"] and "nothing is shared" not in s["firewall"]["text"]
    assert post(on=True, allow=s["firewall"]["id"])["firewall"]["state"] == "open"
    s = post(on=False)
    assert not s["on"] and s["firewall"]["permission"] and s["firewall"]["state"] is None
    assert post(on=False, forget=True)["firewall"]["permission"] is False
    for bad in ({"on": True, "forget": True}, {"on": False, "allow": True}, {"on": True, "allow": False}, {"allow": True}):
        post(400, **bad)
    away = make_client(tmp_path, share_host=HOST, client=("169.254.1.9", 50000))
    post(403, away, on=True, allow="old")


def test_pairing_waits_for_the_new_question(windows_studio, monkeypatch):
    client, pc = windows_studio
    private = fw.read_windows(HOST)
    monkeypatch.setattr(fw, "read_windows", Mock(side_effect=[TimeoutError, private, private, private]))
    body = {"address": HOST, "code": "123456", "share": True}
    pc.answers = ["cancelled"]
    for expected in ("Python", "PowerShell", "nothing was changed"):
        result = client.post("/api/workers", json=body).json()["data"]
        assert result["worker"] is None and expected in str(result["sharing"]["firewall"])
        body["allow"] = result["sharing"]["firewall"]["id"]
    assert len(pc.scripts) == 1


@pytest.mark.parametrize("pair", [False, True])
@pytest.mark.parametrize("unread_first", [False, True])
def test_continue_answers_only_the_question_on_screen(windows_studio, monkeypatch, pair, unread_first):
    client, pc = windows_studio
    monkeypatch.setattr(worker.Sharing, "start", lambda **kw: pytest.fail("started before explaining Python"))
    pc.answers = ["cancelled"]
    reads = [TimeoutError, fw.read_windows(HOST)]
    if not unread_first:
        reads.reverse()
    monkeypatch.setattr(fw, "read_windows", Mock(side_effect=[*reads, reads[1], reads[1]]))
    path = "/api/workers" if pair else "/api/sharing"
    body = {"address": HOST, "code": "123456", "share": True} if pair else {"on": True}

    def post(**extra) -> dict:  # noqa: ANN003
        r = client.post(path, json=body | extra).json()["data"]
        if pair:
            assert r["worker"] is None
            r = r["sharing"]
        assert not r["on"]
        return r["firewall"]

    first, second = post(), post()
    again = post(allow=first["id"])
    assert not pc.scripts and again == second
    assert first["id"] != second["id"]
    old = client.post(path, json=body | {"allow": True})
    assert old.status_code == 400 and "Reload the page" in old.json()["error"]["message"]


def test_another_computer_that_connects_is_the_proof(monkeypatch):
    server = worker._SharedServer(("127.0.0.1", 0), None)
    try:
        for who, reached in (("127.0.0.1", False), ("169.254.1.30", True)):
            with socket.socket() as s:
                assert server.verify_request(s, (who, 1))
            assert server.reached is reached
    finally:
        server.server_close()


@pytest.mark.parametrize("person", [True, False])
def test_the_terminal_explains_then_asks(windows_pc, monkeypatch, capsys, person):
    monkeypatch.setattr(worker.lan, "require_pairing", lambda: None)
    monkeypatch.setattr(worker.sys, "stdin", SimpleNamespace(isatty=lambda: person))
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    windows_pc.answers = ["cancelled", "done"]
    first = worker._terminal_firewall(HOST, PORT)
    said = capsys.readouterr().out
    assert "Windows PowerShell" in said
    if not person:  # a service: nobody is there to answer, so nothing is asked and it shares as before
        assert first is not None and not windows_pc.scripts
        return
    assert first is None and "nothing was changed" in said and "Rushes sharing" in said
    again = worker._terminal_firewall(HOST, PORT)
    assert again is not None and again.state == "open"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own firewall and PowerShell")
@pytest.mark.skipif(os.environ.get("GITHUB_ACTIONS") != "true", reason="it changes the firewall of the computer it runs on")
def test_windows_takes_the_rule_as_rushes_reads_it():
    """On GitHub's Windows runners, which are thrown away and where the user is an administrator: the commands as they are,
    without the question."""
    port, exe = 48792, fw.program()

    def run(script: str) -> None:
        done = subprocess.run(
            [fw._powershell(), "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, timeout=120
        )
        assert done.returncode == 0, done.stderr

    def state() -> str:
        rules = {k: v for k, v in fw._values(fw._LOCAL + r"\FirewallRules").items() if isinstance(v, str)}
        assert len(rules) > 10
        return fw.windows(fw.WindowsState(rules, {}, ("Private",)), HOST, port, exe).state

    host = worker.lan.lan_address()
    if host is not None:
        # A fresh runner loads PowerShell's network module for the first time here, which can take longer than the limit in use.
        run("Get-NetIPAddress | Out-Null; Get-NetConnectionProfile | Out-Null")
        assert len(fw.read_windows(host).rules) > 10
    before = fw.windows(fw.WindowsState({}, {}, ("Private",)), HOST, port, exe)
    run(fw._script((), []))
    try:
        run(fw.allow_script(before, port, exe))
        assert state() == "open" and fw.permitted()
    finally:
        run(fw._script((), []))
    assert not fw.permitted()
