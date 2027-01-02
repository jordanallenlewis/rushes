"""Which version runs, how it is updated, and the one question to GitHub (rushes.newest, /api/updates)."""

import io
import json
import re
import time
import urllib.error
from pathlib import Path

import pytest

from rushes import newest

NOTES = "Rushes 9.1 finds every pause.\n\n### Added\n\n- x"


@pytest.fixture
def github(tmp_path, monkeypatch):
    """GitHub answers with ``said``; ``asked`` counts the questions."""
    monkeypatch.setenv("RUSHES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(newest, "testing", lambda: False)
    monkeypatch.setattr(newest, "_path", lambda: tmp_path / "studio" / "updates.json")
    monkeypatch.setattr(newest, "method", lambda: "pip")

    class Answer(io.BytesIO):
        pass

    class Hub:
        asked = 0
        page = None
        said = {"tag_name": "v9.1.0", "body": NOTES}

    def answer(request, timeout):
        Hub.asked += 1
        assert timeout and request.headers["User-agent"] == "rushes" and set(request.headers) <= {"User-agent", "Accept"}
        if request.full_url != newest.LATEST:
            assert request.full_url == newest.RELEASES + "/latest" and request.method == "HEAD"
            if Hub.page is None:
                raise urllib.error.HTTPError(request.full_url, 429, "limit", None, None)
            page = Answer()
            page.geturl = lambda: Hub.page
            return page
        if isinstance(Hub.said, Exception):
            raise Hub.said
        return io.BytesIO(json.dumps(Hub.said).encode())

    monkeypatch.setattr(newest.urllib.request, "urlopen", answer)
    return Hub


@pytest.mark.parametrize(
    ("theirs", "ours", "yes"),
    [
        ("0.4.0", "0.4.0b2", True),
        ("0.4.0-beta.3", "0.4.0b2", True),
        ("0.4.0b10", "0.4.0b9", True),
        ("0.4.0rc1", "0.4.0b9", True),
        ("0.10.0", "0.9.9", True),
        ("v1.0", "0.9.9", True),
        ("0.4.0b2", "0.4.0b2", False),
        ("0.4.7.1", "0.4.7", True),
        ("0.4.7", "0.4.7.1", False),
        ("0.4.8b1", "0.4.7.1", True),
        ("0.4.0b2", "0.4.0", False),
        ("0.3.1", "0.4.0b2", False),
        ("nightly", "0.4.0", False),
        ("9.9.9-/../../evil/repo", "0.4.0", False),
        ("9.9.9+a/b", "0.4.0", False),
        ("9.9.9 ", "0.4.0", False),
        ("9.9.9\n", "0.4.0", False),
        ("9.9.9..1", "0.4.0", False),
        ("\u0669.9.9", "0.4.0", False),
        ("0.5.0.dev3+g1a2b3c", "0.4.0", True),
        ("0.5.0", "0.5.0.dev20270102", True),
        ("0.5.0a1", "0.5.0.dev20270102", True),
        ("0.5.0.dev20270103", "0.5.0.dev20270102", True),
        ("0.5.0rc2.dev20270102", "0.5.0rc1", True),
        ("0.5.0rc2", "0.5.0rc2.dev20270102", True),
        ("", "0.4.0", False),
    ],
)
def test_newer(theirs, ours, yes):
    assert newest.newer(theirs, ours) is yes


def test_the_state_asks_nobody(github):
    s = newest.state()
    assert github.asked == 0
    assert s["newest"] is None and s["newer"] is False and s["auto"] is True and s["checked"] is None
    assert s["version"] == newest.__version__ and s["command"].startswith("python -m pip install -U")
    assert Path.home().name not in s["system"].split() and re.fullmatch(r"[0-9a-f]{0,9}", s["build"])


@pytest.mark.parametrize("fails", [False, True])
def test_opening_counts_attempts_across_windows(github, monkeypatch, fails):
    clock = 100000
    monkeypatch.setattr(newest.time, "time", lambda: clock)
    if fails:
        github.said = OSError("offline")
    first = newest.check(auto=True, opening=True)
    assert github.asked == 1 and first["newer"] is not fails
    clock += 599
    newest.check(auto=True, opening=True)
    assert github.asked == 1
    clock += 1
    newest.check(auto=True)
    assert github.asked == 1  # the daily timer is independent of opening
    newest.check(auto=True, opening=True)
    assert github.asked == 2
    newest.check()
    assert github.asked == 3
    newest.set_auto(False)
    clock += 86400
    assert newest.state()["auto"] is False
    newest.check(auto=True, opening=True)
    assert github.asked == 3


def test_a_clock_that_was_wrong_does_not_stop_the_checks(github, monkeypatch):
    clock = 9_000_000
    monkeypatch.setattr(newest.time, "time", lambda: clock)
    newest.check(auto=True, opening=True)
    clock = 1000  # set right again
    newest.check(auto=True, opening=True)
    assert github.asked == 2


def test_another_window_during_the_request(github, monkeypatch):
    ask = newest._ask

    def during():
        monkeypatch.setattr(newest, "_ask", ask)
        newest.check(auto=True, opening=True)
        return ask()

    monkeypatch.setattr(newest, "_ask", during)
    newest.check(auto=True, opening=True)
    assert github.asked == 1


def test_desktop_menu_also_controls_the_packaged_engine(github, tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    monkeypatch.setenv("RUSHES_DESKTOP_STATE", str(path))
    for state in ({"welcomed": False}, {"welcomed": True, "auto_update": False}):
        path.write_text(json.dumps(state))
        newest.check(auto=True, opening=True)
        assert github.asked == 0
    path.write_text(json.dumps({"welcomed": True}))
    newest.check(auto=True, opening=True)
    assert github.asked == 1


def test_ci_and_tests_stay_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(newest, "_path", lambda: tmp_path / "updates.json")
    monkeypatch.setattr(newest, "method", lambda: "pip")
    monkeypatch.setattr(newest, "_ask", lambda: pytest.fail("unexpected lookup"))
    newest.check(auto=True, opening=True)
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.setenv("CI", "true")
    newest.check(auto=True, opening=True)
    newest.check()
    assert not newest._path().exists()


def test_a_check_is_kept(github):
    s = newest.check()
    assert (s["newest"], s["newer"], s["summary"]) == ("9.1.0", True, "Rushes 9.1 finds every pause.")
    assert s["url"].endswith("/tag/v9.1.0") and s["why"] is None and abs(s["checked"] - time.time()) < 5
    assert newest.state() == s and github.asked == 1


def test_automatic_checks_wait_for_the_switch_and_a_day(github, monkeypatch):
    start = time.time()
    monkeypatch.setattr(newest.time, "time", lambda: start)
    newest.set_auto(False)
    newest.check(auto=True)
    assert github.asked == 0  # remember an opt-out
    newest.set_auto(True)
    newest.check(auto=True)
    newest.check(auto=True)
    assert github.asked == 1
    start += newest.AUTO_EVERY_S
    newest.check(auto=True)
    assert github.asked == 2


@pytest.mark.parametrize(
    ("said", "why"),
    [
        (urllib.error.URLError("no network"), "could not be reached"),
        (urllib.error.HTTPError(newest.LATEST, 403, "limit", None, None), "asks to wait"),
        ({"tag_name": "latest"}, "could not be reached"),
        ({"tag_name": "v9.9.9-/../../evil/repo"}, "could not be reached"),
        ({}, "could not be reached"),
        ([], "could not be reached"),
    ],
)
def test_a_failed_check_says_why_and_forgets_nothing(github, said, why):
    newest.check()
    github.said = said
    s = newest.check()
    assert why in s["why"] and s["newest"] == "9.1.0"
    assert newest.state()["why"] is None


def test_a_network_that_asked_too_often_still_gets_the_version(github):
    github.said = urllib.error.HTTPError(newest.LATEST, 403, "limit", None, None)
    github.page = newest.RELEASES + "/tag/v9.1.0"
    s = newest.check()
    assert (s["newest"], s["summary"], s["why"]) == ("9.1.0", "", None)


def test_the_desktop_app_looks_for_itself(github, monkeypatch):
    monkeypatch.setattr(newest, "method", lambda: "menu")
    newest.set_auto(True)
    assert newest.check()["newest"] is None and newest.check(auto=True)["newest"] is None
    assert github.asked == 0


@pytest.mark.parametrize(
    ("notes", "line"),
    [
        (NOTES, "Rushes 9.1 finds every pause."),
        ("Two\nlines.\r\n\r\nMore", "Two lines."),
        ("### Fixed\n\n- x", ""),
        ("- a list", ""),
        ("See https://example.org", ""),
        ("With `code`", ""),
        ("x" * 241, ""),
        ("", ""),
    ],
)
def test_only_a_plain_first_line_is_a_summary(notes, line):
    assert newest.summary(notes) == line


@pytest.mark.parametrize(
    "prefix",
    [("pipx", "/data/pipx/venvs/rushes"), ("uv", "/data/uv/tools/rushes"), ("pip", "/opt/env")],
)
def test_how_it_was_installed(prefix, monkeypatch):
    monkeypatch.setattr(newest, "update_method", lambda: "python")
    monkeypatch.setattr(newest, "_checkout", lambda: None)
    monkeypatch.setattr(newest, "_direct", dict)
    monkeypatch.setattr(newest.Path, "exists", lambda self: False)
    monkeypatch.setattr(newest.sys, "prefix", prefix[1])
    assert newest.method() == prefix[0]


def test_every_method_says_what_to_do(monkeypatch):
    for how in ("menu", "package", "installer", "something"):
        monkeypatch.setattr(newest, "update_method", lambda how=how: how)
        assert newest.method() == (how if how in newest.HOW else "installer")
    monkeypatch.setattr(newest, "update_method", lambda: "python")
    monkeypatch.setattr(newest, "_checkout", lambda: Path("/src"))
    assert newest.method() == "source"
    assert all(text for text, _ in newest.HOW.values())


# ------------------------------------------------------------------------------------------------ the studio's API

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from .test_serve_api import AUTH, make_client, root  # noqa: E402, F401


def _get(c, path="/api/updates"):
    r = c.get(path, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_the_api(github, root, tmp_path):  # noqa: F811
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "index.html").write_text(
        '<script src="/theme.js"></script><script type="module" crossorigin src="/assets/index-Ab_1-2.js"></script>'
    )
    c = make_client(root, ui_dir=ui)
    s = _get(c)
    assert s["page"] == "index-Ab_1-2.js" and s["here"] is True and s["version"] == newest.__version__
    assert c.post("/api/updates", json={"auto": True}, headers=AUTH).json()["data"]["auto"] is True
    assert _get(c)["auto"] is True and github.asked == 0
    for _ in range(2):
        r = c.post("/api/updates/check", json={"auto": True, "opening": True}, headers=AUTH)
        assert r.status_code == 200 and r.json()["data"]["newest"] == "9.1.0"
    assert github.asked == 1
    assert c.post("/api/updates/check", json={}, headers=AUTH).json()["data"]["newest"] == "9.1.0"
    assert github.asked == 2
    for data in ({"opening": True}, {"auto": True, "opening": 1}):
        assert c.post("/api/updates/check", json=data, headers=AUTH).status_code == 400
    for path, body in [("/api/updates", {}), ("/api/updates", {"auto": 1}), ("/api/updates/check", {"url": "x"})]:
        assert c.post(path, json=body, headers=AUTH).status_code == 400
    assert c.get("/api/updates").status_code == 401


def test_only_this_device_may_ask(github, root):  # noqa: F811
    c = make_client(root, client=("192.0.2.7", 50000))
    assert _get(c)["here"] is False
    assert c.get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]["updates"] is False
    for path, body in [("/api/updates", {"auto": True}), ("/api/updates/check", {})]:
        r = c.post(path, json=body, headers=AUTH)
        assert r.status_code == 403 and r.json()["error"]["fix"]
    assert github.asked == 0


def test_room(root, monkeypatch):  # noqa: F811
    from rushes.serve import updates

    c = make_client(root)
    monkeypatch.setattr(updates.shutil, "disk_usage", lambda p: type("U", (), {"free": 3 << 30}))
    assert _get(c, "/api/takes/take1/room") == {"free": 3 << 30, "low": True}
    monkeypatch.setattr(updates.shutil, "disk_usage", lambda p: type("U", (), {"free": 9 << 30}))
    assert _get(c, "/api/takes/take1/room")["low"] is False
    assert c.get("/api/takes/none/room", headers=AUTH).status_code == 404
