"""Typed directions (#453): a small deterministic parser turns common requests about the selected decision or the
playhead into a proposed feedback change in plain words; anything else goes to the language model when one is set up,
and otherwise stays a note that says plainly it was not applied."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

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
    p["broll"] = [
        {"id": "broll:abcdef0123", "rev": "22222222", "insert": "map", "src": 5.0, "out0": 2.6, "out1": 6.1},
        {"id": "broll:fedcba9876", "rev": "33333333", "insert": "city", "src": 9.0, "out0": 9.0, "out1": 11.0},
    ]
    p["runtime"] = 12.0  # the B-roll and the lower third run past the two pieces of this small cut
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


def test_leave_out_one_named_sentence_even_in_the_middle_of_a_piece():
    pack = _pack(kept=(0, 1, 2, 3))
    c = _one(D.parse("Leave out this sentence: “Five six seven eight.”", pack))
    assert c["stage"] == "cut"
    assert fb.apply(pack, {"decisions": [c["decision"]]}, {})["edits"]["cut"] == [1]
    assert not D.parse("Leave out this sentence: Five six", pack)["understood"]
    assert not D.parse("Don't leave out this sentence: Five six seven eight.", pack)["understood"]


def test_leave_out_a_sentence_needs_a_unique_match_in_the_cut():
    pack = _pack()
    first = pack["cuts"][0]
    request = "Leave out this sentence: One two three four."
    assert _one(D.parse(request, pack))["decision"] == {"id": first["id"], "rev": first["rev"], "action": "reject"}
    pack["cuts"].append(dict(first, id="cut:0123456789", sids=[4]))
    assert not D.parse(request, pack)["understood"]
    assert not D.parse("Leave out this sentence: Five six seven eight.", pack, selected=first["id"])["understood"]


@pytest.mark.parametrize(
    ("said", "asked"),
    [
        ("$1.20", "$120"),
        ("€1,20", "€120"),
        ("£20", "$20"),
        ("-10", "10"),
        ("2%", "2"),
        ("1/2", "12"),
        ("3:45", "345"),
        ('10"', "10"),
        ("5'", "5"),
    ],
)
def test_leave_out_a_sentence_preserves_the_numbers_and_their_signs(said, asked):
    pack = _pack(kept=(0, 1, 2, 3))
    lines = pack["cuts"][0]["sentences"]
    lines[1]["text"] = f"It costs {said}."
    request = f"Leave out this sentence: It costs {asked}."
    refused = D.parse(request, pack)
    assert refused.get("refused") and not refused["changes"]
    lines[2]["text"] = f"It costs {asked}."
    assert _one(D.parse(request, pack))["decision"]["sid"] == 2
    assert _one(D.parse(f"Leave out this sentence: “it costs {said}”", pack))["decision"]["sid"] == 1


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


def test_a_piece_longer_by_a_wait_only_says_no_more_than_that():
    p = _full()
    first = p["cuts"][0]
    p["removed"], p["trims"] = [], []  # nothing was said after it: only the wait comes in
    c = _one(D.parse("make this 1 s longer", p, selected=first["id"]))
    assert c["say"] == f"Make {D.name('cuts', first)} 1 s longer"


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


@pytest.mark.parametrize("args", [["--at", "nan"], ["--at", "inf"], ["--at", "-2"], ["--text", "x" * 3000]])
def test_cli_parse_refuses_a_non_finite_playhead_or_an_overlong_text(tmp_path, capsys, args):
    take, run, _ = _synthetic_run(tmp_path)
    argv = ["feedback", "parse", str(take), "--out", str(run), "--text", "remove this", *args]
    rc, env = _cli(capsys, *argv)
    assert rc != 0 and env["error"]["kind"] == "usage"


def test_cli_parse_hands_what_it_does_not_understand_to_the_model(tmp_path, capsys, monkeypatch):
    from rushes import disclosure

    take, run, p = _synthetic_run(tmp_path)
    cap = p["captions"][0]
    seen = {}

    def fake(provider, pack, for_agent, profile, standing):
        seen.update(for_agent)
        assert standing.talk == []  # a direction on its own is no conversation
        assert disclosure.current() is not None and disclosure.current().take == take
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


# ---------------------------------------------------------------- a strict grammar: the whole sentence or nothing
# The parser used to look for keywords anywhere, so it acted on sentences that meant something else. Now the whole
# direction (after "please" and end punctuation) must match a small grammar, and a named target must be a real
# decision; anything else is not understood, and nothing is proposed for it.

BROLL = "broll:abcdef0123"
THIRD = "graphic:lower-third:0123456789"

NOT_UNDERSTOOD = [
    # measured with the map insert selected: each of these used to propose a change
    "do not remove this",
    "why did you remove this?",
    "remove the background noise",
    "remove the word uh here",
    "don't make this longer, 2 seconds is fine",
    "never move the camera to the top left",
    "the camera on the left looks too dark",
    "remove the camera move on the left",
    "I like the captions at the bottom",
    "remove the captions at the top",
    "make the captions at the bottom bigger",
    "make this shorter than 3 seconds",
    "make the intro 2 seconds shorter",
    "hold this 2 seconds longer and remove the title",
    "hold this 2 to 3 seconds longer",
    "make this two seconds longer but not if it covers the face",
    # negation
    "don't remove this",
    "please don't remove this",
    "do not make this 2 seconds longer",
    "I don't want to remove this",
    "never put the captions at the top",
    "not 2 seconds longer",
    # questions
    "remove this?",
    "can you remove this?",
    "should I remove this",
    "is this 2 seconds longer?",
    "why is the camera at the top left?",
    # opinions and statements
    "I think you should remove this",
    "it was 2 seconds longer before",
    "2 seconds longer would be too much",
    "the captions at the top look odd",
    "the camera is fine",
    # hedges and conditionals
    "maybe remove this",
    "remove this maybe",
    "remove this if it is too long",
    "if it covers the face remove this",
    "remove this later",
    # ranges, vague and odd amounts
    "make this 2 or 3 seconds longer",
    "make this 2-3 seconds longer",
    "make this between 2 and 3 seconds long",
    "make this about 2 seconds longer",
    "make this at least 2 seconds longer",
    "make this a bit longer",
    "make this much longer",
    "make this longer",
    "make this 0 seconds longer",
    "make this -2 seconds longer",
    "make this 2 minutes longer",
    # comparisons
    "make this longer than the lower third",
    "make this as long as the lower third",
    "make this 2 seconds longer than the last one",
    "extend this to more than 5 seconds",
    # two requests: both understood or nothing
    "hold this 2 seconds longer and make it more cinematic",
    "remove the lower third and fix the colour",
    "hold this 2 seconds longer, remove the lower third",
    "remove this and remove this",
    "make this 2 seconds longer and 1 second shorter",
    "move the camera to the top left and the bottom right",
    "remove this and",
    # unknown targets: never the selected one instead
    "make the outro 2 seconds longer",
    "make the forest insert 2 seconds longer",
    "remove the music",
    "remove the logo",
    "remove everything",
    "remove all of this",
    "get rid of the intro",
    "remove the map insert from the intro",
    # other uses of camera, captions, trim, restore
    "move the camera",
    "move the camera closer",
    "zoom the camera in",
    "camera",
    "the captions are too small",
    "captions",
    "hide the captions",
    "put the captions back",
    "put the camera at the top left of the captions",
    "trim the silence",
    "trim the start",
    "trim 2 seconds from the start",
    "trim this",
    "restore the colour",
    "restore the original audio",
    "put this back where it was",
    "bring this back later",
    "undo",
    "make it 2 seconds longer for the map",
    "remove this remove this",
]


@pytest.mark.parametrize("text", NOT_UNDERSTOOD)
def test_a_sentence_the_grammar_does_not_account_for_is_not_understood(text):
    r = D.parse(text, _full(), at=3.0, selected=BROLL)
    assert not r["understood"] and r["changes"] == [], (text, r)
    assert r["message"]


# (text, selected, what the change must hold): the good forms keep working
UNDERSTOOD = [
    ("Hold the map two seconds longer.", BROLL, {"id": BROLL, "hold": 5.5}),
    ("make this 2 s longer", BROLL, {"id": BROLL, "hold": 5.5}),
    ("Make the map longer by 2 seconds", BROLL, {"id": BROLL, "hold": 5.5}),
    ("please make this 2 seconds longer", BROLL, {"id": BROLL, "hold": 5.5}),
    ("make this 2 seconds longer, please", BROLL, {"id": BROLL, "hold": 5.5}),
    ("Make this 2s longer!", BROLL, {"id": BROLL, "hold": 5.5}),
    ("2 seconds longer", BROLL, {"id": BROLL, "hold": 5.5}),
    ("extend this by 2 seconds", BROLL, {"id": BROLL, "hold": 5.5}),
    ("lengthen the map insert by 2 seconds", BROLL, {"id": BROLL, "hold": 5.5}),
    ("hold this insert 2 seconds longer", BROLL, {"id": BROLL, "hold": 5.5}),
    ("shorten this by 1.5 seconds", BROLL, {"id": BROLL, "hold": 2.0}),
    ("trim this by one and a half seconds", BROLL, {"id": BROLL, "hold": 2.0}),
    ("make this half a second shorter", BROLL, {"id": BROLL, "hold": 3.0}),
    ("extend this to 5 seconds", BROLL, {"id": BROLL, "hold": 5.0}),
    ("make this 5 seconds long", BROLL, {"id": BROLL, "hold": 5.0}),
    ("trim this to 3 seconds", BROLL, {"id": BROLL, "hold": 3.0}),
    ("hold this for 5 seconds", BROLL, {"id": BROLL, "hold": 5.0}),
    ("keep the map on screen for 5 seconds", BROLL, {"id": BROLL, "hold": 5.0}),
    ("make the lower third one second shorter", BROLL, {"id": THIRD, "hold": 3.0}),
    ("remove this", BROLL, {"id": BROLL, "action": "reject"}),
    ("Delete it.", BROLL, {"id": BROLL, "action": "reject"}),
    ("get rid of the map", None, {"id": BROLL, "action": "reject"}),
    ("take this out", BROLL, {"id": BROLL, "action": "reject"}),
    ("cut the lower third", BROLL, {"id": THIRD, "action": "reject"}),
    ("remove the lower third", BROLL, {"id": THIRD, "action": "reject"}),
    ("move the camera to the top left", BROLL, {"camoverlay.corner": "top-left"}),
    ("put the camera in the bottom right corner", BROLL, {"camoverlay.corner": "bottom-right"}),
    ("camera to the upper right", BROLL, {"camoverlay.corner": "top-right"}),
    ("put the captions at the top", BROLL, {"captions.position": D.CAPTION_PLACES["top"]}),
    ("captions at the bottom", BROLL, {"captions.position": D.CAPTION_PLACES["bottom"]}),
    ("move the subtitles to the centre", BROLL, {"captions.position": D.CAPTION_PLACES["middle"]}),
]


@pytest.mark.parametrize(("text", "selected", "want"), UNDERSTOOD)
def test_the_good_forms_keep_working(text, selected, want):
    c = _one(D.parse(text, _full(), at=3.0, selected=selected))
    got = c.get("decision") or c["profile"]
    assert {k: got.get(k) for k in want} == want, (text, c)


def test_put_this_back_with_the_removed_sentence_selected():
    p = _full()
    rm = p["removed"][0]
    for text in ("put this back", "bring it back", "restore this sentence", "put back that"):
        c = _one(D.parse(text, p, selected=rm["id"]))
        assert c["decision"] == {"id": rm["id"], "rev": rm["rev"], "action": "reject"}, text


def test_two_requests_are_both_proposed():
    r = D.parse("hold this 2 seconds longer and remove the lower third", _full(), selected=BROLL)
    assert r["understood"], r["message"]
    a, b = r["changes"]
    assert a["decision"]["hold"] == 5.5 and b["decision"] == {"id": THIRD, "rev": "11111111", "action": "reject"}
    r = D.parse("remove the lower third, then move the camera to the top right", _full(), selected=BROLL)
    assert r["understood"] and [bool(c.get("profile")) for c in r["changes"]] == [False, True]


def test_two_requests_with_one_unknown_target_propose_nothing():
    r = D.parse("hold this 2 seconds longer and remove the title", _full(), selected=BROLL)
    assert not r["understood"] and r["changes"] == [] and "title" in r["message"]


def test_a_named_target_never_falls_back_to_the_selected_one():
    r = D.parse("make the intro 2 seconds shorter", _full(), selected=BROLL)
    assert not r["understood"] and "intro" in r["message"]


@pytest.mark.parametrize(
    ("text", "hold", "said"),
    [
        ("make this 200 seconds longer", 6.4, "the city insert starts at 0:09.0"),
        ("extend this to 10 seconds", 6.4, "the city insert starts at 0:09.0"),
        ("make this 30 seconds shorter", 0.5, "0.5 s is the shortest"),
        ("trim this to 0.1 seconds", 0.5, "0.5 s is the shortest"),
    ],
)
def test_a_length_is_clamped_to_what_is_possible_and_the_message_says_so(text, hold, said):
    c = _one(D.parse(text, _full(), selected=BROLL))
    assert c["decision"]["hold"] == hold and said in c["say"] and "you asked for" in c["say"], c["say"]


def test_a_graphic_stops_at_the_end_of_the_video():
    c = _one(D.parse("hold this 20 seconds longer", _full(), selected=THIRD))
    assert c["decision"]["hold"] == 11.5 and "the video ends at 0:12.0" in c["say"]


def test_a_piece_stops_at_the_next_piece():
    p = _full()
    first, second = p["cuts"]
    c = _one(D.parse("make this piece 100 seconds longer", p, selected=first["id"]))
    assert c["decision"]["edges"] == {"src1": second["src0"]} and "piece 2" in c["say"] and "you asked for" in c["say"]


def test_a_change_that_cannot_happen_is_refused():
    p = _full()
    p["broll"][0]["out1"] = 9.0  # already reaches the city insert
    r = D.parse("make this 2 seconds longer", p, selected=BROLL)
    assert not r["understood"] and "cannot be longer" in r["message"]
    r = D.parse("extend this to 1 second", _full(), selected=BROLL)  # extend, but shorter than it is
    assert not r["understood"]


def test_this_with_a_kind_must_fit_what_is_picked():
    r = D.parse("make this piece 2 seconds longer", _full(), selected=BROLL)
    assert not r["understood"]


def test_a_pick_that_cannot_change_that_way_is_refused_not_swapped_for_what_is_on_screen():
    p = _full()
    r = D.parse("make this 2 seconds longer", p, at=3.0, selected=p["removed"][0]["id"])
    assert not r["understood"] and "cannot be changed that way" in r["message"]


def test_the_camera_is_not_a_camera_move():
    p = _full()
    p["moves"] = [{"id": "move:0a1b2c3d4e", "rev": "44444444", "kind": "punch-in", "out0": 0.0, "out1": 1.0}]
    for text in ("remove the camera", "hide the webcam"):
        assert not D.parse(text, p, at=0.5)["understood"], text
    assert _one(D.parse("remove the camera punch in", p, at=3.0))["decision"]["id"] == "move:0a1b2c3d4e"


def test_an_ambiguous_name_asks_which_one():
    r = D.parse("remove the insert", _full(), at=7.0)  # two inserts, neither on screen at 0:07.0
    assert not r["understood"] and "which" in r["message"]


_SELECTED = {t: s for t, s, _ in UNDERSTOOD}
_KNOWN = {"map", "insert", "lower", "third", "city", "piece", "please", "thanks", "thank", "you"}


@given(
    st.sampled_from(sorted(_SELECTED)),
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=9),
    st.integers(min_value=0, max_value=20),
)
@settings(max_examples=300, deadline=None)
def test_one_unknown_word_anywhere_makes_an_understood_sentence_not_understood(text, word, where):
    """Appending (or inserting) a word the grammar does not know turns any understood direction into one it does not."""
    if word in getattr(D, "VOCAB", set()) | _KNOWN:
        return
    sel = _SELECTED[text]
    assert D.parse(text, _full(), at=3.0, selected=sel)["understood"]
    words = text.split()
    for i in {len(words), where % (len(words) + 1)}:
        bad = " ".join([*words[:i], word, *words[i:]])
        assert not D.parse(bad, _full(), at=3.0, selected=sel)["understood"], bad


@pytest.mark.parametrize("word", ["not", "don't", "never", "maybe", "why", "if", "than", "about", "more", "less", "too"])
def test_a_word_that_changes_the_meaning_at_any_place_makes_it_not_understood(word):
    for text, sel, _ in UNDERSTOOD:
        words = text.split()
        for i in range(len(words) + 1):
            bad = " ".join([*words[:i], word, *words[i:]])
            assert not D.parse(bad, _full(), at=3.0, selected=sel)["understood"], bad
