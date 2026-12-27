"""The studio's style panel endpoints (#397): mirrors of rushes profile explain | history | learn | notes and style-match."""

from __future__ import annotations

import json
import tomllib

import pytest

pytest.importorskip("starlette")

from tests.test_serve_api import AUTH, make_client  # noqa: E402

POST = {**AUTH, "Content-Type": "application/json"}


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    (r / "profiles").mkdir(parents=True)
    (r / "profiles" / "mine.toml").write_text('# mine\nextends = "talking-head"\n')
    (r / "take1").mkdir()
    (r / "take1" / "take.mp4").write_bytes(b"\x00" * 10)
    return r


def test_notes_propose_then_write_into_the_users_profile(root):
    c = make_client(root)
    r = c.post("/api/profiles/mine/notes", headers=POST, content=json.dumps({"text": "tight cuts, no music"}))
    d = r.json()["data"]
    assert r.json()["ok"] and {x["key"] for x in d["rows"]} == {"cut.max_pause", "sound.music"}
    assert "sound" not in tomllib.loads((root / "profiles" / "mine.toml").read_text())
    body = {"text": "tight cuts, no music", "write": True, "accept": ["sound.music"]}
    r = c.post("/api/profiles/mine/notes", headers=POST, content=json.dumps(body))
    doc = tomllib.loads((root / "profiles" / "mine.toml").read_text())
    assert r.json()["ok"] and doc["sound"]["music"] == "none" and "cut" not in doc
    hist = c.get("/api/profiles/mine/history", headers=AUTH).json()["data"]["versions"]
    assert len(hist) == 1 and hist[0]["reason"].startswith("rushes profile notes --write")


def test_approved_rows_are_saved_exactly_and_only_with_write(root):
    c = make_client(root)
    rows = [{"key": "moves.max_per_min", "value": 3, "phrase": "a few zooms"}]
    post = lambda body: c.post("/api/profiles/mine/notes", headers=POST, content=json.dumps(body)).json()  # noqa: E731
    assert not post({"text": "a few zooms", "rows": rows})["ok"]
    r = post({"text": "a few zooms", "write": True, "rows": rows})
    assert r["ok"] and r["data"]["saved"]["moves.max_per_min"] == 3
    assert tomllib.loads((root / "profiles" / "mine.toml").read_text())["moves"]["max_per_min"] == 3
    assert not post({"text": "x", "write": True, "rows": [{"key": "plugins.allow", "value": True}]})["ok"]


def test_notes_text_is_never_read_as_a_flag_and_bad_bodies_are_refused(root):
    c = make_client(root)
    r = c.post("/api/profiles/mine/notes", headers=POST, content=json.dumps({"text": "--write"})).json()
    assert r["ok"] and r["data"]["unmapped"] == ["write"] and "written" not in r["data"]  # notes, not the --write flag
    assert not c.post("/api/profiles/mine/notes", headers=POST, content=json.dumps({"txt": "x"})).json()["ok"]
    assert not c.post("/api/profiles/mine/notes", headers=POST, content=json.dumps({"text": "x", "write": "yes"})).json()["ok"]
    built_in = c.post("/api/profiles/talking-head/notes", headers=POST, content=json.dumps({"text": "no music", "write": True}))
    assert "built-in" in built_in.json()["error"]["message"]
    assert c.post("/api/profiles/..%2Fx/notes", headers=POST, content="{}").status_code in (200, 400, 404)


def test_explain_marks_locks_and_learn_reads_only_takes_under_the_root(root):
    (root / "profiles" / "mine.toml").write_text('extends = "talking-head"\nlocks = ["sound.music"]\n')
    c = make_client(root)
    rows = {r["key"]: r for r in c.get("/api/profiles/mine/explain", headers=AUTH).json()["data"]}
    assert rows["sound.music"]["from"].endswith("[locked]") and "[locked]" not in rows["cut.max_pause"]["from"]
    d = c.get("/api/profiles/mine/learn", headers=AUTH).json()
    assert d["ok"] and d["data"]["rows"] == [] and d["data"]["takes"] == []


def test_learn_accepts_and_rejects_rows(root):
    from tests.test_style_learn import _entry, _take

    for name, pos in (("a", 0.8), ("b", 0.82), ("c", 0.85)):
        _take(
            root,
            name,
            profile={"captions.position": pos},
            log=[_entry(f"caption:{name}", "profile.captions.position", pos, "change")],
        )
    c = make_client(root)
    rows = c.get("/api/profiles/mine/learn", headers=AUTH).json()["data"]["rows"]
    assert [r["key"] for r in rows] == ["captions.position"] and rows[0]["evidence"]["takes"] == ["a", "b", "c"]
    r = c.post("/api/profiles/mine/learn", headers=POST, content=json.dumps({"accept": ["captions.position"]})).json()
    assert r["ok"] and r["data"]["written"] == ["captions.position"]
    assert tomllib.loads((root / "profiles" / "mine.toml").read_text())["captions"]["position"] == 0.82
    assert not c.post("/api/profiles/mine/learn", headers=POST, content="{}").json()["ok"]
    assert not c.post("/api/profiles/mine/learn", headers=POST, content=json.dumps({"accept": [1]})).json()["ok"]


def test_style_match_scores_a_run(root):
    from tests.test_style_match import _run_with_edl

    _run_with_edl(root / "take1" / "_rushes" / "mine")
    c = make_client(root)
    d = c.get("/api/takes/take1/style-match", headers=AUTH, params={"profile": "mine"}).json()
    assert d["ok"] and d["data"]["profile"] == "mine" and d["data"]["measured"]["cuts_per_min"] == pytest.approx(1.5)
    assert not d["data"]["has_look"] and "look_problem" not in d["data"]


def test_style_match_reports_a_damaged_look_before_comparing(root):
    from tests.test_style_match import _run_with_edl

    _run_with_edl(root / "take1" / "_rushes" / "mine")
    (root / "profiles" / "mine.look.json").write_text("{")
    c = make_client(root)
    d = c.get("/api/takes/take1/style-match", headers=AUTH, params={"profile": "mine"}).json()
    assert d["ok"] and not d["data"]["has_look"]
    assert "mine.look.json" in d["data"]["look_problem"] and "damaged" in d["data"]["look_problem"]


def test_contract_says_the_style_panel_is_there(root):
    caps = make_client(root).get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]
    assert caps["style"] is True


def test_a_level_is_chosen_beside_the_notes_and_listed(root):
    c = make_client(root)
    level = lambda: {r["name"]: r["level"] for r in c.get("/api/profiles", headers=AUTH).json()["data"]}  # noqa: E731
    write = lambda v: c.post(  # noqa: E731
        "/api/profiles/mine/notes",
        headers=POST,
        content=json.dumps({"write": True, "rows": [{"key": "review.level", "value": v, "phrase": "chosen in the studio"}]}),
    ).json()
    assert level()["mine"] == "" and level()["talking-head"] == ""
    assert write("hands-on")["ok"] and level()["mine"] == "hands-on"
    assert not write("never-ask")["ok"] and level()["mine"] == "hands-on"
    assert write("")["ok"] and level()["mine"] == ""


def test_a_saved_level_leaves_the_profile_editor_working(root, monkeypatch):
    """#1030: the style panel writes the level, then the editor checks, previews and saves the same choices with it."""
    from rushes.profile_builder import defaults

    from .test_serve_api import set_home

    set_home(monkeypatch, root / "home")
    monkeypatch.setenv("USERPROFILE", str(root / "home"))  # the home folder on Windows
    c = make_client(root)
    post = lambda path, **body: c.post(f"/api/profile/{path}", headers=POST, content=json.dumps(body)).json()  # noqa: E731
    answers, level = defaults() | {"name": "Asks Me"}, {"review.level": "hands-on"}
    assert post("draft", answers=answers, set=level)["data"]["errors"] == []
    assert post("preview", answers=answers, set=level)["ok"]
    saved = post("save", answers=answers, set=level | {"moves.style": "off"})
    assert saved["ok"], saved
    with open(saved["data"]["path"], "rb") as f:
        doc = tomllib.load(f)
    assert doc["review"] == {"level": "hands-on"} and doc["moves"]["style"] == "off"
    # back to the level chosen last: nothing about it is left in the file
    assert "review" not in tomllib.loads(post("draft", answers=answers, set={"review.level": ""})["data"]["toml"])
    # the level only: the other ways of asking stay out, and so does a level that does not exist
    for bad in ({"review.level": "never-ask"}, {"review.storyboard": "off"}, {"review.signoff": False}):
        assert post("draft", answers=answers, set=bad)["data"]["toml"] is None, bad


def test_an_agent_cannot_put_a_level_into_a_profile_draft(monkeypatch):
    from rushes.contract import RushesError
    from rushes.profile_builder import build_profile

    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    with pytest.raises(RushesError, match="cannot decide what you are asked"):
        build_profile({"name": "Mine"}, {"review.level": "hands-off"})


def test_the_same_answer_goes_into_a_profile_and_out_again(root):
    from rushes import edit_log

    for n in (1, 2, 3):
        (folder := root / f"video-{n}").mkdir()
        (folder / "_rushes" / "mine").mkdir(parents=True)
        (folder / "take.mp4").write_bytes(b"\x00" * 10)
        rows = [
            {"schema": edit_log.SCHEMA, "start": {}},
            {
                "schema": edit_log.SCHEMA,
                "op": "a",
                "by": "person",
                "at": f"2026-01-0{n}T10:00:00Z",
                "set": [{"entry": "strategy/sound", "to": {"choice": "none", "by": "person", "entries": []}}],
            },
        ]
        (folder / edit_log.LOG).write_text("".join(json.dumps(r) + "\n" for r in rows))
    c = make_client(root)
    answer = lambda body, prof="mine": c.post(  # noqa: E731
        f"/api/profiles/{prof}/learn", headers=POST, content=json.dumps(body)
    ).json()
    done = answer({"accept": ["sound.music"]})
    assert done["ok"] and done["data"]["profile"] == "mine" and done["data"]["undo"] == 1
    settled = c.get("/api/profiles/mine/learn", headers=AUTH).json()["data"]["settled"]
    assert [r["what"] for r in settled] == ["sound"]
    assert answer({"ask_again": ["sound"]})["ok"]
    assert c.get("/api/profiles/mine/learn", headers=AUTH).json()["data"]["settled"] == []
    assert not answer({"ask_again": ["title"]})["ok"]
    assert not answer({"accept": ["sound.music"], "name": 5})["ok"]
