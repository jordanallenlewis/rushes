"""A split piece only speaks for its own words. Reject still acts on whole sentences."""

import json

from rushes import feedback, review_pack
from rushes.artifacts import read_artifact, write_artifact
from rushes.stages.cut import place

from .test_feedback import _cli, _synthetic_run


def reject(pack, *pieces):
    decisions = [{"id": pack["cuts"][i]["id"], "action": "reject"} for i in pieces]
    return feedback.apply(pack, {"decisions": decisions}, {})


def interview():
    spans = [
        (0.43, 1.9),
        (2.07, 4.34),
        (4.44, 7.74),
        (8.61, 10.64),
        (11.08, 16.42),
        (17.18, 20.29),
        (20.72, 25.29),
        (25.59, 27.96),
        (28.23, 35.10),
        (35.7357, 37.1371),
        (38.17, 41.01),
        (42.41, 43.01),
        (45.31, 51.42),
        (52.29, 56.56),
        (56.92, 62.60),
    ]
    pieces = place([{"src0": a, "src1": b, "sids": [0, 1, 2]} for a, b in spans], 30.0)
    words = [{"w": "Here", "t0": a + 0.05, "t1": a + 0.25} for a, _ in spans]
    words.insert(3, {"w": "Next", "t0": 5.2, "t1": 5.6})
    words.insert(9, {"w": "Then", "t0": 26.68, "t1": 27.2})
    words[11:12] = [{"w": w, "t0": 35.8 + i / 4, "t1": 36.0 + i / 4} for i, w in enumerate("but in the other direction,".split())]
    sentences = [
        {"id": sid, "t0": words[a]["t0"], "t1": words[b]["t1"], "w0": a, "w1": b, "text": "Full sentence."}
        for sid, (a, b) in enumerate([(0, 2), (3, 8), (9, len(words) - 1)])
    ]
    return review_pack.pack({"pieces": pieces, "fps": 30.0}, words=words, sentences=sentences)


def test_reject_each_split_piece():
    pack = interview()
    tenth = pack["cuts"][9]
    assert reject(pack, 9)["edits"] == {"cut": [2]}
    assert tenth["text"] == "but in the other direction,"
    expected = [[0], [0], [0, 1], *([[1]] * 4), [1, 2], *([[2]] * 7)]
    for i, (piece, sids) in enumerate(zip(pack["cuts"], expected, strict=True)):
        assert piece["sids"] == [s["sid"] for s in piece["sentences"]] == sids
        assert reject(pack, i)["edits"] == {"cut": sids}


def test_two_rejections_would_leave_no_edit():
    result = reject(interview(), 2, 9)
    assert result["edits"] == {} and not result["applied"]
    assert len(result["for_agent"]["unmapped"]) == 2
    assert "empty" in result["for_agent"]["unmapped"][0]["reason"]


def test_rejection_with_a_sentence_change_and_a_copy():
    pack = interview()
    first, last = pack["cuts"][2], pack["cuts"][9]
    pack["cuts"].append(dict(last, id="cut:abcdef0000", cold_open=True))
    decisions = [{"id": first["id"], "action": "reject"}, {"id": last["id"], "action": "change", "sid": 2}]
    result = feedback.apply(pack, {"decisions": decisions}, {})
    assert first["id"] in {d["id"] for d in result["for_agent"]["unmapped"]}
    assert result["edits"] == {"cut": [2]}
    decisions[1]["rev"] = "00000000"  # the change conflicts, so it cannot empty the edit
    assert feedback.apply(pack, {"decisions": decisions}, {})["edits"] == {"cut": [0, 1]}


def test_rejection_and_a_drag_that_together_remove_all_sentences():
    pack = interview()
    decisions = [
        {"id": pack["cuts"][2]["id"], "action": "reject"},
        {"id": pack["cuts"][7]["id"], "action": "change", "edges": {"src1": 26.5}},
    ]
    result = feedback.apply(pack, {"decisions": decisions}, {})
    assert result["edits"] == {"cut": [2]}
    assert "empty" in result["for_agent"]["unmapped"][0]["reason"]


def test_reject_when_the_last_remaining_words_are_already_marked_for_removal():
    pack = interview()
    decisions = [{"id": pack["cuts"][7]["id"], "action": "reject"}]  # leaves sentence 0
    for c in pack["cuts"][:3]:
        out = [w["ref"] for w in c["words"] if w["sid"] == 0]
        decisions.append({"id": c["id"], "action": "change", "words": {"out": out}})
    result = feedback.apply(pack, {"decisions": decisions}, {})
    assert "cut" not in result["edits"]
    assert "empty" in result["for_agent"]["unmapped"][0]["reason"]


def test_a_pause_inside_a_sentence_and_omitted_words_are_not_speech():
    words = [
        {"w": "Start", "t0": 0.1, "t1": 0.5},
        {"w": "um", "t0": 0.6, "t1": 0.7},
        {"w": "end.", "t0": 3.1, "t1": 3.5},
    ]
    sentences = [{"id": 0, "t0": 0.1, "t1": 3.5, "text": "Start um end.", "w0": 0, "w1": 2}]
    pieces = place([{"src0": t, "src1": t + 1.0, "sids": [0]} for t in (3, 1, 0)], 30.0)
    pack = review_pack.pack({"fps": 30, "pieces": pieces, "trimmed_words": [1]}, words=words, sentences=sentences)
    last, silent, first = pack["cuts"]
    assert first["text"] == "Start" and last["text"] == "end."
    assert first["words"][1]["out"] and not silent["sids"]
    assert reject(pack, 1)["edits"] == {"cut_spans": ["main:1000-2000"]}
    assert reject(pack, 0, 1)["edits"] == {}


def test_an_older_pack_with_only_sentence_times():
    pieces = place([{"src0": t, "src1": t + 1, "sids": [0, 1]} for t in (1, 0)], 30.0)
    sentences = [{"id": i, "t0": i, "t1": i + 1, "text": str(i)} for i in (0, 1)]
    pack = review_pack.pack({"fps": 30, "pieces": pieces}, sentences=sentences)
    a, b = pack["cuts"]
    assert a["sids"] == [1] and b["sids"] == [0]
    a.update(sids=[0, 1], sentences=b["sentences"] + a["sentences"])
    assert reject(pack, 0)["edits"] == {"cut": [1]}


def test_missing_sentence_times_cannot_turn_one_rejection_into_a_guess():
    pack = interview()
    pack["cuts"][9].update(sids=[1, 2], sentences=[], words=[])
    result = reject(pack, 9)
    assert not result["edits"]
    assert "Refresh" in result["for_agent"]["unmapped"][0]["reason"]


def test_a_repeated_stretch_without_words_cannot_take_its_other_use_with_it():
    pieces = place([{"src0": t, "src1": t + 1, "sids": []} for t in (1, 0, 1)], 30.0)
    pack = review_pack.pack({"fps": 30, "pieces": pieces})
    assert reject(pack, 0)["edits"] == {}
    assert reject(pack, 1)["edits"] == {"cut_spans": ["main:0-1000"]}


def test_a_saved_empty_rejection_never_writes_edits_or_history(tmp_path, capsys):
    take, run, before = _synthetic_run(tmp_path)
    path = run / "work/edl.json"
    edl = read_artifact(path, "edl")
    edl["pieces"][0]["sids"] = edl["kept_sentences"]
    write_artifact(path, "edl", edl)
    pack = review_pack.build(run, take=take)
    assert pack["cuts"] == before["cuts"]
    assert pack["edl_sids"] == {pack["cuts"][0]["id"]: edl["kept_sentences"]}
    decisions = [{"id": c["id"], "rev": c["rev"], "action": "reject"} for c in pack["cuts"]]
    (take / "feedback.json").write_text(json.dumps({"schema": "rushes.feedback/1", "decisions": decisions}))
    for flags in (["--dry-run"], []):
        rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run), *flags)
        assert rc == 0 and not env["data"]["edits_changed"]
        assert len(env["data"]["for_agent"]["unmapped"]) == len(decisions)
        assert not (take / "edits.json").exists() and not (run / feedback.LOG_FILE).exists()
