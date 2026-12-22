"""The narration-led shot list core: format, speech-led timing, joins and checks (#541)."""

from __future__ import annotations

import pytest

from rushes import shots as S

WORDS = [{"i": i, "w": f"w{i}", "t0": t, "t1": t + 0.3} for i, t in enumerate([0.5, 0.9, 1.3, 1.7, 5.0, 5.4, 5.8, 6.2, 6.6, 7.0])]
SENTENCES = [
    {"id": 0, "w0": 0, "w1": 3, "t0": 0.5, "t1": 2.0, "text": "Revenue rose to 4.2 million."},
    {"id": 1, "w0": 4, "w1": 7, "t0": 5.0, "t1": 6.5, "text": "Churn fell in March."},
    {"id": 2, "w0": 8, "w1": 9, "t0": 6.6, "t1": 7.3, "text": "Remember revenue."},
]
REC = {"rush": "dash.mp4", "t": 12.0, "mode": "hold"}


def _doc():
    return {
        "sentences": {
            "0": [{"id": "rev", **REC, "region": [0, 0, 960, 540], "highlight": [[100, 100, 200, 50]]}],
            "1": [
                {**REC, "region": [400, 200, 960, 540], "highlight": [[500, 300, 100, 40]], "word": 2},
                {"card": {"kicker": "Churn", "title": "-3 %", "sub": "March"}, "word": 3},
            ],
            "2": [{"ref": "rev"}],
        },
        "keep_out": [[1700, 0, 220, 120]],
    }


def test_retime_keeps_sentence_lengths_and_clamps_pauses():
    timed = S.retime(SENTENCES, gap_min=0.15, gap_max=0.6)
    assert [r["t0"] for r in timed] == [0.0, 2.1, 3.75]  # a 3 s pause becomes 0.6 s, a 0.1 s one 0.15 s
    assert [round(r["t1"] - r["t0"], 6) for r in timed] == [1.5, 1.5, 0.7]


def test_timeline_follows_the_speech():
    segs = S.timeline(SENTENCES, WORDS, S.parse(_doc()))
    assert [s["sentence"] for s in segs] == ["0", "1", "1", "2"]
    assert segs[0]["t0"] == 0.0 and segs[-1]["t1"] == pytest.approx(4.45)
    for a, b in zip(segs, segs[1:]):
        assert b["t0"] == pytest.approx(a["t1"])  # no gap, no overlap
    # the card starts on word 3 of sentence 1 (w7 at 6.2 s source = 3.3 s output)
    assert segs[2]["shot"].kind == "card" and segs[2]["t0"] == pytest.approx(3.3)
    # the highlight of sentence 1's first shot fades in on its word 2 (w6 at 5.8 s source = 2.9 s output)
    assert segs[1]["highlight_at"] == pytest.approx(2.9)
    assert segs[3]["shot"].rush == "dash.mp4" and segs[3]["shot"].region == (0, 0, 960, 540)  # the recap callback


def test_same_still_is_a_move_other_cuts_dissolve():
    segs = S.timeline(SENTENCES, WORDS, S.parse(_doc()))
    assert [s["join"] for s in segs] == [None, "move", "dissolve", "dissolve"]
    assert segs[1]["join_s"] == 0.0 and segs[2]["join_s"] == S.DISSOLVE_S
    played = _doc()
    played["sentences"]["1"][0]["mode"] = "play"
    assert S.timeline(SENTENCES, WORDS, S.parse(played))[1]["join"] == "dissolve"


def test_check_passes_a_good_map():
    assert S.check(SENTENCES, _doc()) == []


def test_check_finds_each_problem():
    doc = _doc()
    del doc["sentences"]["2"]
    doc["sentences"]["0"][0]["highlight"] = [[900, 100, 200, 50]]  # past the view's right edge
    doc["sentences"]["1"][0]["region"] = [1500, 0, 400, 225]  # into the keep-out corner
    doc["sentences"]["1"][0]["highlight"] = [[1600, 150, 50, 40]]
    found = {(p["check"], p["sentence"]) for p in S.check(SENTENCES, doc)}
    assert found == {("unproved", "2"), ("highlight_outside", "0"), ("keep_out", "1")}


def test_check_keeps_the_proof_above_the_caption_band():
    doc = _doc()
    doc["sentences"]["0"][0]["highlight"] = [[100, 400, 200, 100]]  # ends at 500 of a 540-tall view
    problems = S.check(SENTENCES, doc, output_h=1080, band_top=860)
    assert [(p["check"], p["sentence"]) for p in problems] == [("under_captions", "0"), ("under_captions", "2")]  # and its recap
    assert S.check(SENTENCES, _doc(), output_h=1080, band_top=860) == []


def test_check_reports_a_callback_to_no_earlier_shot():
    doc = _doc()
    doc["sentences"]["2"] = [{"ref": "nope"}]
    assert [p["check"] for p in S.check(SENTENCES, doc)] == ["callback"]


@pytest.mark.parametrize(
    "shot",
    [
        {"rush": "a.mp4"},
        {"rush": "a.mp4", "t": 1, "region": [0, 0, 0, 5]},
        {"card": {"kicker": "x"}},
        {**REC, "region": [0, 0, 9, 9], "mode": "loop"},
    ],
)
def test_parse_rejects_bad_shots(shot):
    with pytest.raises(ValueError):
        S.parse({"sentences": {"0": [shot]}})
    assert S.check(SENTENCES[:1], {"sentences": {"0": [shot]}})[0]["check"] == "format"


def test_another_moment_of_the_same_recording_dissolves():
    doc = _doc()
    doc["sentences"]["1"][0]["t"] = 30.0  # the same recording, another frame: not one still
    assert S.timeline(SENTENCES, WORDS, S.parse(doc))[1]["join"] == "dissolve"
