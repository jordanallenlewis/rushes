"""Typed directions (#453): a small deterministic parser turns common requests about the selected decision or the
playhead into a proposed feedback change in plain words; anything else goes to the language model when one is set up,
and otherwise stays a note that says plainly it was not applied."""

from __future__ import annotations

import json

import pytest

from rushes import directions as D
from rushes import feedback as fb

from .test_feedback import _cli, _synthetic_run
from .test_feedback_edges import _pack


def _full():
    p = _pack()
    p["graphics"] = [
        {
            "id": "graphic:lower-third:0123456789",
            "rev": "11111111",
            "kind": "lower-third",
            "out0": 0.5,
            "out1": 4.5,
            "params": {"title": "Sam"},
        }
    ]
    p["broll"] = [{"id": "broll:abcdef0123", "rev": "22222222", "insert": "map", "src": 5.0, "out0": 2.6, "out1": 6.1}]
    return p


def _one(r):
    assert r["understood"], r["message"]
    (c,) = r["changes"]
    return c


@pytest.mark.parametrize("text", ["Hold the map two seconds longer.", "make this 2 s longer", "Make the map longer by 2 seconds"])
def test_a_broll_span_held_longer(text):
    c = _one(D.parse(text, _full(), selected="broll:abcdef0123"))
    assert c["decision"] == {"id": "broll:abcdef0123", "rev": "22222222", "action": "change", "hold": 5.5}
    assert c["stage"] == "broll" and c["say"] == "Keep the map insert on screen 2 s longer (5.5 s)"


def test_a_graphic_at_the_playhead_held_shorter_by_half_a_second():
    c = _one(D.parse("half a second shorter", _full(), at=1.0))
    assert c["decision"]["id"] == "graphic:lower-third:0123456789" and c["decision"]["hold"] == 3.5
    assert c["stage"] == "graphics" and "0.5 s shorter" in c["say"]


def test_remove_this_and_put_this_back():
    p = _full()
    c = _one(D.parse("Remove this.", p, selected="graphic:lower-third:0123456789"))
    assert c["decision"] == {"id": "graphic:lower-third:0123456789", "rev": "11111111", "action": "reject"}
    assert c["say"].startswith("Remove the lower third")
    rm = p["removed"][0]
    c = _one(D.parse("put this back", p, selected=rm["id"]))
    assert c["decision"] == {"id": rm["id"], "rev": rm["rev"], "action": "reject"} and c["stage"] == "cut"
    assert c["say"] == "Put back “five six seven eight.”"


def test_remove_this_at_the_playhead_takes_what_is_on_screen():
    c = _one(D.parse("get rid of this", _full(), at=5.0))  # the B-roll span is on screen over the piece
    assert c["decision"]["id"] == "broll:abcdef0123" and c["decision"]["action"] == "reject"
    c = _one(D.parse("remove this", _full(), at=3.0))  # the lower third sits on top of the B-roll
    assert c["decision"]["id"].startswith("graphic:")
    c = _one(D.parse("remove the map", _full(), at=3.0))  # unless the words name the insert
    assert c["decision"]["id"] == "broll:abcdef0123" and c["decision"]["action"] == "reject"


def test_a_piece_longer_brings_words_back_and_a_change_with_no_effect_is_refused():
    p = _full()
    first = p["cuts"][0]
    c = _one(D.parse("make this piece 2 seconds longer", p, selected=first["id"]))
    assert c["decision"]["edges"] == {"src1": round(first["src1"] + 2, 3)} and c["stage"] == "cut"
    assert "brings back" in c["say"]
    r = D.parse("make this 0.1 s longer", p, selected=first["id"])
    assert not r["understood"] and "would change nothing" in r["message"]


def test_camera_and_captions_to_a_place():
    c = _one(D.parse("Move the camera to the top left", _full()))
    assert c["profile"] == {"camoverlay.corner": "top-left"} and c["say"] == "Move the camera to the top left corner"
    assert c["stage"] == fb.rerun_from([{"path": "profile.camoverlay.corner"}])
    c = _one(D.parse("put the captions at the top", _full()))
    assert c["profile"] == {"captions.position": D.CAPTION_PLACES["top"]} and c["stage"] == "broll"


@pytest.mark.parametrize(
    ("text", "kw"),
    [
        ("make it more cinematic", None),
        ("remove this", {}),
        ("make this longer", {"selected": "broll:abcdef0123"}),
        ("Tighter cut in the intro", {"at": 1.0}),  # "cut" here is no removal
    ],
)
def test_what_it_does_not_understand_is_said_plainly(text, kw):
    r = D.parse(text, _full(), **(kw or {}))
    assert not r["understood"] and r["changes"] == [] and r["message"]


def test_every_change_it_proposes_is_a_valid_feedback_entry():
    p = _full()
    index = fb._index(p)
    for text, kw in [
        ("Hold the map two seconds longer.", {"selected": "broll:abcdef0123"}),
        ("one second shorter", {"at": 1.0}),
        ("remove this", {"at": 7.0}),
        ("put this back", {"selected": p["removed"][0]["id"]}),
    ]:
        for c in D.parse(text, p, **kw)["changes"]:
            assert fb.check_entry(c["decision"], index) == [], (text, c)


def test_cli_parse_without_a_model_says_it_was_not_applied(tmp_path, capsys):
    take, run, p = _synthetic_run(tmp_path)
    g = p["graphics"][0]
    rc, env = _cli(capsys, "feedback", "parse", str(take), "--out", str(run), "--text", "remove this", "--id", g["id"])
    d = env["data"]
    assert rc == 0 and d["understood"] and d["via"] == "rules" and d["changes"][0]["decision"]["action"] == "reject"
    assert not (take / "feedback.json").exists() and not (take / "edits.json").exists()  # nothing written
    rc, env = _cli(capsys, "feedback", "parse", str(take), "--out", str(run), "--text", "warmer please", "--propose")
    d = env["data"]
    assert rc == 0 and not d["understood"] and d["via"] is None and d["changes"] == []
    assert "NOT applied" in d["message"] and "no language model" in d["message"]


def test_cli_parse_hands_what_it_does_not_understand_to_the_model(tmp_path, capsys, monkeypatch):
    take, run, p = _synthetic_run(tmp_path)
    cap = p["captions"][0]
    seen = {}

    def fake(provider, pack, for_agent, profile=None):
        seen.update(for_agent)
        return (
            [{"id": cap["id"], "action": "change", "text": "Hello there", "why": "the reviewer asked", "proposed": True}],
            {},
            [],
        )

    monkeypatch.setattr(fb, "propose", fake)
    monkeypatch.setattr("rushes.llm.Provider.enabled", True, raising=False)
    rc, env = _cli(
        capsys, "feedback", "parse", str(take), "--out", str(run), "--text", "say hello there", "--at", "0.5", "--propose"
    )
    d = env["data"]
    assert rc == 0 and d["understood"] and d["via"] == "model", d
    assert seen["notes"][0]["text"] == "say hello there" and seen["notes"][0]["t"] == 0.5
    (c,) = d["changes"]
    assert c["decision"] == {"id": cap["id"], "action": "change", "text": "Hello there"}
    assert "language model" in c["say"] and c["stage"] == "captions"


def test_contract_lists_feedback_parse():
    from rushes.cli import build_parser
    from rushes.contract import contract

    c = contract(build_parser())["commands"]["feedback"]
    assert {"--text", "--at", "--id"} <= set(c["flags"])
    assert json.dumps(c).count("parse") >= 1
