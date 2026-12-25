"""Which version runs, how it is updated, and the one question to GitHub (rushes.newest, /api/updates)."""

import io
import json
import re
import shutil
import time
import urllib.error
from pathlib import Path

import pytest

from rushes import newest, open_edit, pipeline

NOTES = "Rushes 9.1 finds every pause.\n\n### Added\n\n- x"


@pytest.fixture
def github(tmp_path, monkeypatch):
    """GitHub answers with ``said``; ``asked`` counts the questions."""
    monkeypatch.setenv("RUSHES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(newest, "_path", lambda: tmp_path / "studio" / "updates.json")
    monkeypatch.setattr(newest, "method", lambda: "pip")

    class Answer(io.BytesIO):
        pass

    class Hub:
        asked = 0
        page = None
        said = {"tag_name": "v9.1.0", "body": NOTES}
        steps = None  # what the release's steps are made from; None: it does not say

    def answer(request, timeout):
        if "/steps.json" in request.full_url:
            assert request.full_url == newest.STEPS.format(version="9.1.0") and set(request.headers) == {"User-agent"}
            if Hub.steps is None:
                raise urllib.error.HTTPError(request.full_url, 404, "not found", None, None)
            return io.BytesIO(json.dumps(Hub.steps).encode())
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
        ("", "0.4.0", False),
    ],
)
def test_newer(theirs, ours, yes):
    assert newest.newer(theirs, ours) is yes


def test_the_state_asks_nobody(github):
    s = newest.state()
    assert github.asked == 0
    assert s["newest"] is None and s["newer"] is False and s["auto"] is False and s["checked"] is None
    assert s["version"] == newest.__version__ and s["command"].startswith("python -m pip install -U")
    assert Path.home().name not in s["system"].split() and re.fullmatch(r"[0-9a-f]{0,9}", s["build"])


def test_a_check_is_kept(github):
    s = newest.check()
    assert (s["newest"], s["newer"], s["summary"]) == ("9.1.0", True, "Rushes 9.1 finds every pause.")
    assert s["url"].endswith("/tag/v9.1.0") and s["why"] is None and abs(s["checked"] - time.time()) < 5
    assert newest.state() == s and github.asked == 1


def test_automatic_checks_wait_for_the_switch_and_a_day(github):
    newest.check(auto=True)
    assert github.asked == 0  # off at first
    newest.set_auto(True)
    newest.check(auto=True)
    newest.check(auto=True)
    assert github.asked == 1
    newest._save({"checked": int(time.time()) - newest.AUTO_EVERY_S - 1})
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


OURS = json.loads(open_edit.STEPS.read_text(encoding="utf-8"))
NEXT = {**OURS, "matte": {**OURS["matte"], "is": "another"}}  # the next version cuts people out in another way


def test_a_check_reads_what_the_release_changes(github):
    github.steps = NEXT
    newest.check()
    assert newest.steps() == NEXT and "steps" not in newest.state()
    github.steps = {"matte": "?"}
    newest.check()
    assert newest.steps() is None, "not what a release says, so it is not known"


@pytest.fixture
def held(root):  # noqa: F811
    """``take1``, stopped for its person: the words and the cut-out are finished."""
    run = root / "take1" / "_rushes" / "talking-head"
    run.mkdir(parents=True, exist_ok=True)
    now = pipeline.load_stages()
    made = lambda n: {
        "status": "done",
        "key": n,
        "made_of": open_edit.made_of(now[n], pipeline.tool_fingerprint(now[n].tool), {}),
    }  # noqa: E731
    stages = {n: made(n) for n in ("ingest", "transcribe", "cut", "matte", "bokeh")} | {"render": {"status": "held"}}
    (run / "state.json").write_text(json.dumps({"schema": "rushes.state/2", "stages": stages, "history": []}))
    deps = {"cut": ["transcribe"], "matte": ["cut"], "bokeh": ["matte"]}
    open_edit._write(run, {"schema": open_edit.SCHEMA, "open": True, "deps": deps, "builds": [], "chosen": []})
    return run


SAYS = "Updating now makes 2 finished steps of “take1” again: person cut-out, blur."


def test_the_update_waits_for_an_edit_it_would_make_again(github, root, held):  # noqa: F811
    c = make_client(root)
    ask = lambda **body: c.post("/api/updates/edits", json=body, headers=AUTH).json()["data"]  # noqa: E731
    going = lambda: c.get("/api/going", headers=AUTH).json()["data"]  # noqa: E731
    got = ask(steps=NEXT)
    assert got["say"] == SAYS and not got["waits"]
    assert [(e["take"], e["running"], e["again"]) for e in got["edits"]] == [("take1", False, ["matte", "bokeh"])]
    assert ask(steps=OURS) == {"edits": [], "say": None, "waits": False}
    assert ask(steps=None)["say"] == "This update may make the finished steps of “take1” again."
    assert not going()["busy"], "nobody asked the update to wait"
    ask(steps=NEXT, wait=True)
    assert going()["work"] == [{"kind": "person", "count": 1}]
    ask(steps=NEXT, wait=False)
    assert not going()["busy"]
    ask(steps=NEXT, wait=True)
    was = open_edit.read(held)
    open_edit._write(held, {**was, "open": False})
    assert not going()["busy"], "the edit is finished, so the update goes on"
    open_edit._write(held, was)
    github.steps = NEXT
    newest.check()
    assert ask()["say"] == SAYS, "without the app, by the newest release the engine knows"


def test_the_wait_is_on_disk_and_of_one_version(github, root, held, monkeypatch):  # noqa: F811
    going = lambda c: c.get("/api/going", headers=AUTH).json()["data"]["work"]  # noqa: E731
    assert make_client(root).post("/api/updates/edits", json={"steps": NEXT, "wait": True}, headers=AUTH).json()["data"]["waits"]
    again = make_client(root)  # the engine started anew
    assert going(again) == [{"kind": "person", "count": 1}]
    assert again.post("/api/updates/edits", json={"steps": NEXT}, headers=AUTH).json()["data"]["waits"]
    monkeypatch.setattr(newest, "__version__", "9.1.0")
    assert newest.waiting() is None and going(again) == [], "the update is there: it waits no longer"


def test_an_edit_that_is_stopped_is_still_waited_for(github, root, held):  # noqa: F811
    """Stop on the edit that runs: nothing is held, and its finished steps are as dear as before."""
    c = make_client(root)
    c.post("/api/updates/edits", json={"steps": NEXT, "wait": True}, headers=AUTH)
    state = json.loads((held / "state.json").read_text())
    state["stages"]["render"] = {"status": "failed", "kind": "interrupted"}
    (held / "state.json").write_text(json.dumps(state))
    assert c.get("/api/going", headers=AUTH).json()["data"]["work"] == [{"kind": "person", "count": 1}]


def test_a_wait_that_cannot_be_noted_is_no_wait(github, root, held, monkeypatch):  # noqa: F811
    def full(change):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(newest, "_save", full)
    r = make_client(root).post("/api/updates/edits", json={"steps": NEXT, "wait": True}, headers=AUTH)
    assert r.status_code == 500 and not r.json()["ok"] and "Free some space" in r.json()["error"]["fix"]


@pytest.mark.parametrize("bad", [1, [], {"for": newest.__version__}, {"for": newest.__version__, "steps": [1]}, {"steps": NEXT}])
def test_a_damaged_wait_breaks_nothing(github, root, held, bad):  # noqa: F811
    newest._save({"wait": bad})
    assert make_client(root).get("/api/going", headers=AUTH).status_code == 200


def test_rushes_update_finds_the_project_it_runs_in(github, root, held, capsys, tmp_path):  # noqa: F811
    from rushes.cli import main

    github.steps = NEXT
    for folder in (root / "take1", root / "take1" / "_rushes", held):
        assert main(["update", str(folder)]) == 0
        assert SAYS in capsys.readouterr().out, folder
    elsewhere = tmp_path / "elsewhere"
    shutil.copytree(held, elsewhere)
    assert main(["update", str(elsewhere)]) == 0
    assert "Updating now makes 2 finished steps" in capsys.readouterr().out
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["update", str(empty)]) == 0
    said = capsys.readouterr().out
    assert "No edits were found" in said and "--out" in said and "pip install" in said


def test_rushes_update_says_it_and_waits_by_default(github, root, held, capsys):  # noqa: F811
    from rushes.cli import main

    github.steps = NEXT
    assert main(["update", str(root)]) == 0
    said = capsys.readouterr().out
    assert SAYS in said and "Update after this edit" in said and "pip install" not in said
    assert main(["update", str(root), "--now"]) == 0
    said = capsys.readouterr().out
    assert SAYS in said and "pip install" in said
    github.steps = OURS
    assert main(["update", str(root), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["newest"] == "9.1.0" and data["edits"] == [] and not data["after_this_edit"] and data["command"]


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
    assert c.post("/api/updates/check", json={}, headers=AUTH).json()["data"]["newest"] == "9.1.0"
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
