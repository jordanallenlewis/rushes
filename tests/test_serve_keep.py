"""The studio's side of ``rushes keep`` (#906): the question, its answers, its pictures and one click back."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("starlette")

from rushes import keep_style as ks  # noqa: E402
from rushes import profiles as P  # noqa: E402
from rushes.artifacts import read_artifact  # noqa: E402

from .test_keep_style import World  # noqa: E402
from .test_serve_api import AUTH, make_client  # noqa: E402

POST = {**AUTH, "Content-Type": "application/json"}


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """A finished, signed video whose person moved the captions and turned the music off in the studio."""
    world = World(tmp_path, monkeypatch)
    world.profile()
    ctx = world.take("take1")
    c = make_client(tmp_path / "projects")
    post = lambda url, body: c.post(url, headers=POST, content=json.dumps(body)).json()  # noqa: E731
    doc = {"schema": "rushes.feedback/1", "decisions": [], "profile": {"captions.position": 0.7, "sound.music": "none"}}
    assert post("/api/takes/take1/feedback?profile=mine", doc)["ok"]
    assert post("/api/takes/take1/feedback/apply", {"profile": "mine"})["ok"]
    return world, ctx, c, post


def _get(c, url="/api/takes/take1/keep?profile=mine"):
    return c.get(url, headers=AUTH).json()


def test_an_edit_made_in_the_studio_is_the_persons(studio):
    _world, ctx, c, _post = studio
    log = read_artifact(ctx.outdir / "feedback_log.json", "feedback_log")
    assert {s["by"] for s in log["settings"]} == {"person"}
    q = _get(c)
    assert q["ok"] and q["command"] == "keep" and q["data"]["ask"]
    assert {r["key"] for r in q["data"]["rows"]} == {"captions.position", "sound.music"}


def test_an_edit_under_an_agent_session_is_not(studio, monkeypatch):
    _world, ctx, c, post = studio
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    doc = {"schema": "rushes.feedback/1", "decisions": [], "profile": {"captions.position": 0.6, "sound.music": "none"}}
    assert post("/api/takes/take1/feedback?profile=mine", doc)["ok"]
    assert post("/api/takes/take1/feedback/apply", {"profile": "mine"})["ok"]
    assert {r["key"] for r in _get(c)["data"]["rows"]} == {"sound.music"}
    rev = _get(c)["data"]["rev"]
    assert not post("/api/takes/take1/keep?profile=mine", {"rev": rev, "answers": {"sound.music": "always"}})["ok"]
    assert P.load("mine").get("sound.music") != "none"


def test_answers_are_saved_and_one_click_takes_them_back(studio):
    _world, _ctx, c, post = studio
    rev = _get(c)["data"]["rev"]
    d = post(
        "/api/takes/take1/keep?profile=mine", {"rev": rev, "answers": {"captions.position": "always", "sound.music": "video"}}
    )
    assert d["ok"] and d["data"]["written"] == ["captions.position"] and P.load("mine").get("captions.position") == 0.7
    assert not _get(c)["data"]["ask"]
    assert post("/api/profiles/mine/restore", {"n": d["data"]["undo"]})["ok"]
    assert P.load("mine").get("captions.position") != 0.7
    assert {r["key"] for r in _get(c)["data"]["rows"]} == {"captions.position", "sound.music"}


def test_close_and_bad_bodies(studio):
    world, ctx, c, post = studio
    before = (world.profiles / "mine.toml").read_bytes()
    url = "/api/takes/take1/keep?profile=mine"
    rev = _get(c)["data"]["rev"]
    always = {"captions.position": "always"}
    for bad in (
        {},
        {"answers": always},
        {"rev": "old", "answers": always},
        {"rev": rev, "answers": {"captions.position": "yes"}},
        {"rev": rev, "answers": {"captions.position,sound.music": "always"}},
        {"rev": rev, "answers": {"cut.max_pause": "always"}},
        {"rev": rev, "answers": always, "close": True},
        {"rev": rev, "answers": always, "take": "x"},
    ):
        assert not post(url, bad)["ok"], bad
    assert not (ctx.outdir / ks.FILE).exists()
    assert post(url, {"close": True})["ok"]
    assert (world.profiles / "mine.toml").read_bytes() == before and not _get(c)["data"]["ask"]
    assert not post("/api/profiles/mine/restore", {"n": True})["ok"]


def test_the_pictures(studio, monkeypatch):
    _world, ctx, c, _post = studio
    url = "/media/take1/mine/keep/before"
    assert c.get(url, headers=AUTH).status_code == 404  # no version from before the change was kept
    (ctx.outdir / "work" / "keep").mkdir(parents=True)
    (ctx.outdir / "work" / "keep" / "x.png").write_bytes(b"png")
    monkeypatch.setattr(ks, "picture", lambda *_: {"t": 1.0, "before": "work/keep/x.png", "after": "work/keep/x.png"})
    r = c.get(url, headers=AUTH)
    assert r.status_code == 200 and r.content == b"png" and r.headers["content-type"] == "image/png"
    assert c.get("/media/take1/mine/keep/other", headers=AUTH).status_code == 404
