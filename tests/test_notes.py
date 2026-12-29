"""Timecoded notes in plain words: the phrasebook, "this video / always", and locks."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import feedback as fb
from rushes import notes, profiles
from rushes.artifacts import read_artifact

from .test_feedback import _cli, _doc, _fixed, _synthetic_run

BASE = {"captions.size": 0.05, "captions.position": 0.9, "cut.max_pause": 0.6, "moves.max_per_min": 0, "sound.sfx_max_per_min": 6}


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Cut this", "cut_this"),
        ("Remove that part.", "cut_this"),
        ("we don't need this", "cut_this"),
        ("we don't need that", "cut_this"),
        ("put it back please", "keep_this"),
        ("don't cut this bit", "keep_this"),
        ("Captions are too BIG", "captions_smaller"),
        ("bigger captions", "captions_bigger"),
        ("move the captions up a bit", "captions_higher"),
        ("music is too loud here", "music_quieter"),
        ("can't hear the music", "music_louder"),
        ("cut the music", "no_music"),
        ("too many zooms", "fewer_zooms"),
        ("no zoom here", "no_zoom"),
        ("hide this caption", "hide_caption"),
        ("remove the lower third", "no_graphic"),
        ("no b-roll here", "no_broll"),
        ("pauses are too long", "tighter"),
        ("feels rushed", "looser"),
        ("no sound effects", "no_sfx"),
        ("I like this part", None),
    ],
)
def test_the_phrasebook(text, want):
    assert notes.intent(text) == want


@pytest.mark.parametrize(
    "text",
    [
        "Drop its volume by 3 dB",
        "Remove the background",
        "Cut its volume",
        "Cut this noise",
        "If it clips, cut this",
        "Keep the intro unless we don't need this",
        "Remove that part of the background",
        "The effect is unnecessary",
    ],
)
def test_a_verb_with_its_own_object_is_not_a_sentence_cut(text):
    assert notes.intent(text) is None


@given(st.sampled_from([t for t, _ in notes.PHRASES]), st.sampled_from(["", "  ", "\t"]))
def test_intent_ignores_case_spacing_and_curly_quotes(intent_id, pad):
    sample = {"cut_this": "Don\u2019t need this", "keep_this": "PUT IT   back"}.get(intent_id)
    if sample:
        assert notes.intent(pad + sample + pad) == intent_id


@settings(max_examples=200)
@given(st.floats(0.01, 10), st.sampled_from(["mul", "add"]), st.floats(-5, 5), st.floats(0, 1), st.floats(1, 9))
def test_style_values_stay_inside_the_schema_bounds(base, op, amount, lo, hi):
    v = notes.style_value("k", op, amount, base, (lo, hi))
    assert lo <= v <= hi


def test_fewer_turns_a_preset_zero_into_a_number_and_halves_otherwise():
    assert notes.style_value("moves.max_per_min", "fewer", 4, 0) == 4
    assert notes.style_value("moves.max_per_min", "fewer", 4, 9.0) == 4.0


def _apply(p, ga, *ns, edits=None, locks=frozenset(), log=None):
    return fb.apply(
        p, _doc(notes=list(ns)), edits or {}, graphics_anchors=ga, base=BASE.get, bounds=fb._bounds, locks=locks, log=log
    )


def test_local_notes_patch_what_is_on_screen():
    p, ga = _fixed()
    one = next(c for c in p["cuts"] if c["sids"])
    cap = p["captions"][0]
    mid = (one["out0"] + one["out1"]) / 2
    sentences = [{"id": s, "t0": one["src0"], "t1": one["src1"]} for s in one["sids"][:1]]  # the one said at mid
    r = fb.apply(
        p,
        _doc(notes=[{"t": mid, "text": "cut this"}, {"t": (cap["t0"] + cap["t1"]) / 2, "text": "hide this caption"}]),
        {},
        graphics_anchors=ga,
        sentences=sentences,
        base=BASE.get,
    )
    assert [n["status"] for n in r["notes"]] == ["applied", "applied"]
    assert r["edits"]["cut"] == one["sids"][:1] and r["edits"]["captions"][0].get("hide")
    if len(one["sids"]) > 1:  # without sentence times a piece of several sentences needs a pick
        n = _apply(p, ga, {"t": mid, "text": "cut this"})["notes"][0]
        assert n["status"] == "needs_pick" and [o["cut"] for o in n["options"]] == [[s] for s in one["sids"]]
    assert all(c["source"].startswith("note@") for c in r["changes"]) and r["for_agent"]["notes"] == []


def test_keep_this_brings_back_the_sentence_removed_at_that_cut():
    p, ga = _fixed()
    if not p["removed"]:
        pytest.skip("the fixture removes nothing")
    rm = p["removed"][0]
    after = [c for c in p["cuts"] if c["src0"] >= rm["src1"] - 0.05]
    at = after[0]["out0"] + 0.2 if after else p["cuts"][-1]["out1"] - 0.2  # the cut it was removed at
    r = _apply(p, ga, {"t": at, "text": "put it back"})
    n = r["notes"][0]
    assert n["status"] in ("applied", "needs_pick")
    if n["status"] == "applied":
        assert n["keep"] == [rm["sid"]] and rm["sid"] in r["edits"]["keep"]
    else:
        assert {"keep": [rm["sid"]], "text": rm["text"]} in n["options"]


def test_unparsed_and_targetless_notes_are_listed_never_applied():
    p, ga = _fixed()
    r = _apply(p, ga, {"t": 0.4, "text": "hmm, not sure"}, {"t": 9999.0, "text": "no zoom here"})
    assert [n["status"] for n in r["notes"]] == ["not_understood", "no_target"]
    assert [n["text"] for n in r["for_agent"]["notes"]] == ["hmm, not sure", "no zoom here"] and r["edits"] == {}


def test_a_style_note_for_this_video_is_a_take_value_and_twice_is_once():
    p, ga = _fixed()
    note = {"t": 1.0, "text": "captions are too big"}
    once = _apply(p, ga, note)
    assert once["edits"]["profile"] == {"captions.size": 0.0425}  # 0.05 * 0.85, from the profile's value
    assert once["notes"][0]["scope"] == "video" and once["always"] == []
    twice = _apply(p, ga, note, edits=once["edits"], log={"applied": once["notes"]})
    assert twice["edits"] == once["edits"]


def test_always_is_collected_for_the_profile_and_a_lock_blocks_a_video_note():
    p, ga = _fixed()
    r = _apply(p, ga, {"t": 2.0, "text": "pauses are too long", "scope": "always"})
    assert r["always"] == [{"key": "cut.max_pause", "value": 0.48, "note": {"t": 2.0, "text": "pauses are too long"}}]
    assert "profile" not in r["edits"]
    r = _apply(p, ga, {"t": 2.0, "text": "feels rushed"}, locks={"cut.max_pause"})
    assert r["notes"][0]["status"] == "blocked" and r["notes"][0]["lock"] == "cut.max_pause" and "profile" not in r["edits"]


def test_an_applied_note_in_the_log_is_not_applied_again():
    p, ga = _fixed()
    note = {"t": 1.0, "text": "bigger captions"}
    log = {"applied": [{"entry": fb.note_fp(note)}]}
    r = _apply(p, ga, note, log=log)
    assert r["notes"][0]["status"] == "already" and r["edits"] == {}


def test_a_note_that_found_nothing_is_not_looked_up_again_on_a_recut_video():
    cuts = [
        {"id": "cut:a", "rev": "1", "sids": [0], "src0": 0.0, "src1": 10.0, "out0": 0.0, "out1": 10.0},
        {"id": "cut:b", "rev": "1", "sids": [1], "src0": 10.0, "src1": 20.0, "out0": 10.0, "out1": 20.0},
    ]
    removed = [{"id": "removed:c", "rev": "1", "sid": 2, "src0": 20.0, "src1": 21.0, "text": "s2"}]
    note = {"t": 10.0, "text": "put it back"}
    v1 = {"cuts": cuts, "removed": removed}
    first = _apply(v1, {}, note)
    assert first["notes"][0]["status"] == "no_target" and first["edits"] == {}
    # the recut video is one piece long, so the same time is now its end, where a sentence was removed
    v2 = {"cuts": cuts[:1], "removed": removed}
    assert _apply(v2, {}, note)["notes"][0]["status"] == "applied"  # a new note there does apply
    again = _apply(v2, {}, note, log={"applied": [], "unresolved": first["unresolved"]})
    assert again["notes"] == first["notes"] and again["changes"] == again["unresolved"] == [] and again["edits"] == {}


def test_the_log_keeps_an_unresolved_note_once_and_leaves_the_others_to_be_tried_again(tmp_path, capsys):
    take, run, _p = _synthetic_run(tmp_path)
    (take / "feedback.json").write_text(
        json.dumps(_doc(notes=[{"t": 9999.0, "text": "no zoom here"}, {"t": 1.0, "text": "hmm"}]))
    )
    for _ in range(2):
        rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run), "-p", "talking-head")
        assert rc == 0 and [n["status"] for n in env["data"]["notes"]] == ["no_target", "not_understood"]
        log = read_artifact(run / "feedback_log.json", "feedback_log")
        assert log["applied"] == [] and [u["result"]["text"] for u in log["unresolved"]] == ["no zoom here"]


PROFILE = """# my show: comments stay
description = "mine"
extends = "talking-head"

[captions]
# the band
size = 0.05   # small
max_chars = 28

[cut]
max_pause = 0.6
"""


def test_feedback_apply_writes_an_always_note_as_a_locked_key_explain_shows(tmp_path, capsys):
    take, run, p = _synthetic_run(tmp_path)
    pdir = tmp_path / "profiles"
    pdir.mkdir()
    (pdir / "mine.toml").write_text(PROFILE)
    doc = _doc(notes=[{"t": 1.0, "text": "captions are too big", "scope": "always"}, {"t": 1.5, "text": "what"}])
    (take / "feedback.json").write_text(json.dumps(doc))
    rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run), "-p", "mine", "--profile-path", str(pdir))
    d = env["data"]
    assert rc == 0 and d["always"][0]["key"] == "captions.size" and d["always"][0]["value"] == 0.0425
    assert [n["status"] for n in d["notes"]] == ["applied", "not_understood"]
    prof = profiles.load("mine", extra=[str(pdir)])
    rows = {k: label for k, _v, label in profiles.explain(prof)}
    assert prof.get("captions.size") == 0.0425 and "[locked]" in rows["captions.size"]
    assert "note at 0:01.0 on take" in rows["captions.size"] and '"captions are too big"' in rows["captions.size"]
    log = read_artifact(run / "feedback_log.json", "feedback_log")
    assert [r["id"] for r in log["applied"]] == ["note@1"]
    rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run), "-p", "mine", "--profile-path", str(pdir))
    assert env["data"]["always"] == [] and env["data"]["notes"][0]["status"] == "already"


def test_applying_the_same_notes_twice_gives_the_same_files(tmp_path, capsys):
    """#548: the second apply of the same feedback leaves every file (profile, edits, logs) byte for byte the same."""
    take, run, _p = _synthetic_run(tmp_path)
    pdir = tmp_path / "profiles"
    pdir.mkdir()
    (pdir / "mine.toml").write_text(PROFILE)
    doc = _doc(
        notes=[
            {"t": 1.0, "text": "captions are too big", "scope": "always"},
            {"t": 1.2, "text": "pauses are too long"},
            {"t": 1.5, "text": "what"},
        ]
    )
    (take / "feedback.json").write_text(json.dumps(doc))

    def files():
        return {str(f.relative_to(tmp_path)): f.read_bytes() for f in sorted(tmp_path.rglob("*")) if f.is_file()}

    argv = ("feedback", "apply", str(take), "--out", str(run), "-p", "mine", "--profile-path", str(pdir))
    assert _cli(capsys, *argv)[0] == 0
    once = files()
    assert _cli(capsys, *argv)[0] == 0
    twice = files()
    assert twice.keys() == once.keys()
    assert [k for k in once if once[k] != twice[k]] == []


def test_an_always_note_never_edits_a_built_in_profile(tmp_path, capsys):
    take, run, _p = _synthetic_run(tmp_path)
    (take / "feedback.json").write_text(json.dumps(_doc(notes=[{"t": 1.0, "text": "bigger captions", "scope": "always"}])))
    rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run), "-p", "talking-head")
    assert rc == 2 and env["error"]["kind"] == "usage" and "rushes profile new" in env["error"]["fix"]


# --------------------------------------------------------------------------------------------------- repeats


def _n(text, t=1.0, scope="video"):
    return {"t": t, "text": text, "scope": scope}


def test_the_second_repeat_raises_a_proposal_and_the_rate_is_per_video():
    log = {"videos": {}}
    log, r1 = notes.record(log, "v1", [_n("captions too big"), _n("cut this", 3)], "d1")
    assert r1 == {"video": 1, "rate": 0.0, "repeated": [], "proposals": []}
    log, r2 = notes.record(log, "v2", [_n("Captions are too BIG"), _n("great bit", 2)], "d2")
    assert r2["video"] == 2 and r2["rate"] == 0.5 and r2["repeated"][0]["earlier"] == ["v1"] and r2["proposals"] == []
    log, r3 = notes.record(log, "v3", [_n("the captions are too big here", 4), _n("cut this"), _n("x"), _n("y")], "d3")
    assert r3["rate"] == 0.5  # captions + cut this repeat; x, y are new
    assert [(p["key"], p["videos"]) for p in r3["proposals"]] == [
        ("captions.size", ["v1", "v2", "v3"])
    ]  # local notes: no proposal
    assert r3["proposals"][0]["note"] == {"t": 4.0, "text": "the captions are too big here", "scope": "always"}
    assert [v["repeat_rate"] for v in log["videos"].values()] == [0.0, 0.5, 0.5]


def test_no_proposal_for_a_locked_key_or_a_note_already_always():
    log = {"videos": {}}
    for v in ("v1", "v2"):
        log, _ = notes.record(log, v, [_n("pauses are too long")], "d")
    assert notes.record(log, "v3", [_n("pauses are too long")], "d", locks={"cut.max_pause"})[1]["proposals"] == []
    assert notes.record(log, "v3", [_n("pauses are too long", scope="always")], "d")[1]["proposals"] == []
    assert len(notes.record(log, "v3", [_n("pauses are too long")], "d")[1]["proposals"]) == 1


@settings(max_examples=100)
@given(
    st.lists(
        st.tuples(
            st.sampled_from(["a", "b", "c", "d"]),
            st.lists(st.sampled_from(["captions too big", "cut this", "hmm", "no music"]), max_size=4),
        ),
        max_size=8,
    )
)
def test_recording_again_is_idempotent_and_the_rate_counts_only_earlier_videos(runs):
    log = {"videos": {}}
    for video, texts in runs:
        ns = [_n(t, i) for i, t in enumerate(texts)]
        log, rep = notes.record(log, video, ns, "now")
        again, rep2 = notes.record(log, video, ns, "later")
        assert again == log and rep2 == rep  # same notes again: same log, same "at"
        order = list(log["videos"])
        earlier = {n["sig"] for v in order[: order.index(video)] for n in log["videos"][v]["notes"]}
        want = sum(notes.signature(n) in earlier for n in ns) / len(ns) if ns else 0.0
        assert rep["rate"] == round(want, 4) and 0 <= rep["rate"] <= 1


def test_feedback_apply_logs_notes_per_profile_and_proposes_on_the_third_video(tmp_path, capsys):
    pdir = tmp_path / "profiles"
    pdir.mkdir()
    (pdir / "mine.toml").write_text(PROFILE)
    args = ["-p", "mine", "--profile-path", str(pdir)]
    for i in range(3):
        (tmp_path / f"v{i}").mkdir()
        take, run, _p = _synthetic_run(tmp_path / f"v{i}")
        (take / "feedback.json").write_text(json.dumps(_doc(notes=[{"t": 1.0, "text": "music is too loud"}])))
        rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run), *args)
        assert rc == 0
    rep = env["data"]["repeats"]
    assert rep["video"] == 3 and rep["rate"] == 1.0 and [p["key"] for p in rep["proposals"]] == ["sound.music_under_db"]
    log = read_artifact(fb.notes_log_path("mine"), "notes_log")
    assert [v["repeat_rate"] for v in log["videos"].values()] == [0.0, 1.0, 1.0]
    rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run), *args, "--dry-run")
    assert env["data"]["repeats"] == rep and read_artifact(fb.notes_log_path("mine"), "notes_log") == log


def test_negated_edits_do_not_remove_content():
    assert notes.intent("do not cut this") == "keep_this"
    for text in ("don't remove the music", "do not hide this caption", "don't drop the zoom"):
        result = _apply(*_fixed(), _n(text))
        assert result["notes"][0]["status"] == "needs_pick"
        assert not result["changes"]


def test_sentence_containment_precedes_tolerance():
    pack = {"cuts": [{"out0": 0, "out1": 2, "src0": 0, "sids": [1, 2]}]}
    sentences = [{"id": 1, "t0": 0, "t1": 1}, {"id": 2, "t0": 1, "t1": 2}]
    assert notes.resolve(_n("cut this", 1.01), pack, sentences, BASE.get)["cut"] == [2]


def test_always_batch_is_atomic_on_late_layout_error(tmp_path):
    from rushes.contract import RushesError

    path = tmp_path / "mine.toml"
    original = "cut = { max_pause = 0.6 }\n" + PROFILE.split("[cut]")[0]
    path.write_text(original)
    profile = profiles.load("mine", extra=[str(tmp_path)])
    batch = [{"key": k, "value": v, "note": _n("test")} for k, v in [("captions.size", 0.04), ("cut.max_pause", 0.4)]]
    with pytest.raises(RushesError):
        fb.write_always(profile, batch, tmp_path)
    assert path.read_text() == original


def test_always_keeps_parent_locks(tmp_path):
    (tmp_path / "parent.toml").write_text('locks = ["sound.music"]\n' + PROFILE)
    (tmp_path / "mine.toml").write_text('extends = "parent"\n')
    profile = profiles.load("mine", extra=[str(tmp_path)])
    fb.write_always(profile, [{"key": "captions.size", "value": 0.04, "note": _n("smaller captions")}], tmp_path)
    assert profiles.load("mine", extra=[str(tmp_path)]).get("locks") == ["captions.size", "sound.music"]


def test_dry_run_previews_always_note(tmp_path, capsys):
    from rushes.cli import main

    take, run, _ = _synthetic_run(tmp_path)
    (take / "feedback.json").write_text(json.dumps(_doc(notes=[_n("bigger captions", scope="always")])))
    assert main(["feedback", "apply", str(take), "--out", str(run), "--dry-run"]) == 0
    assert "would lock" in capsys.readouterr().out
    assert not (run / "feedback_log.json").exists()


def test_note_history_hides_take_paths_including_legacy_keys(tmp_path):
    log, _ = notes.record({}, str(tmp_path / "one"), [_n("no music")], "d")
    legacy = {"videos": {str(tmp_path / "one"): next(iter(log["videos"].values()))}}
    new, report = notes.record(legacy, str(tmp_path / "two"), [_n("no music")], "d")
    assert report["rate"] == 1
    assert str(tmp_path) not in json.dumps([log, new, report])


def test_profile_log_locked_for_read_modify_write(tmp_path, monkeypatch, capsys):
    from contextlib import contextmanager

    from rushes import cache

    take, run, _ = _synthetic_run(tmp_path)
    (take / "feedback.json").write_text(json.dumps(_doc(notes=[_n("no music")])))
    lock = cache.file_lock
    held = set()

    @contextmanager
    def track(path):
        with lock(path):
            held.add(path)
            yield
            held.remove(path)

    monkeypatch.setattr(cache, "file_lock", track)
    record = notes.record
    during = []

    def observe(*args):
        during.extend(held)
        return record(*args)

    monkeypatch.setattr(notes, "record", observe)
    assert _cli(capsys, "feedback", "apply", str(take), "--out", str(run), "-p", "talking-head")[0] == 0
    assert fb.notes_log_path("talking-head").with_suffix(".lock") in during


@pytest.mark.parametrize("scope", ["always", "video"])
def test_agent_feedback_stays_in_take(tmp_path, capsys, monkeypatch, scope):
    take, run, _ = _synthetic_run(tmp_path)
    profile = tmp_path / "mine.toml"
    profile.write_text(PROFILE)
    log = tmp_path / "global.json"
    monkeypatch.setattr(fb, "notes_log_path", lambda name: log)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    doc = _doc(notes=[{"t": 1.0, "text": "captions are too big", "scope": scope}])
    (take / "feedback.json").write_text(json.dumps(doc))
    rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run), "-p", str(profile))
    assert profile.read_text() == PROFILE and not log.exists()
    if scope == "always":
        assert rc == 2 and "always" in env["error"]["message"]
        assert not (run / "feedback_log.json").exists()
    else:
        assert rc == 0 and (take / "edits.json").exists()


@pytest.mark.parametrize(
    ("text", "setting"),
    [
        ("remove filler words", {"cut.fillers": "remove"}),
        ("remove the filler words", {"cut.fillers": "remove"}),
        ("remove fillers", {"cut.fillers": "remove"}),
        ("remove the fillers", {"cut.fillers": "remove"}),
        ("remove the ums", {"cut.fillers": "remove"}),
        ("remove the uhs", {"cut.fillers": "remove"}),
        ("cut the ums", {"cut.fillers": "remove"}),
        ("take out the uhs and ums", {"cut.fillers": "remove"}),
        ("cut the dead air", {"cut.max_pause": 0.48}),
        ("remove the dead air", {"cut.max_pause": 0.48}),
        ("remove pauses", {"cut.max_pause": 0.48}),
        ("remove the pauses", {"cut.max_pause": 0.48}),
        ("remove silences", {"cut.max_pause": 0.48}),
    ],
)
def test_cleanup_changes_only_the_setting_even_over_a_sentence(text, setting):
    pack = {"cuts": [{"id": "cut:a", "out0": 0, "out1": 2, "sids": [4]}]}
    assert _apply(pack, {}, _n("cut this"))["edits"] == {"cut": [4]}
    got = _apply(pack, {}, _n(text))
    assert got["edits"] == {"profile": setting}
    assert got["notes"][0]["why"] == (
        "Rushes will trim filler words where timing allows."
        if "cut.fillers" in setting
        else "Rushes will use a 0.48-second pause limit."
    )


def test_cleanup_matches_only_whole_requests():
    assert notes.intent("Please, remove the ums!") == "remove_fillers"
    assert notes.intent("Cut the dead air, please.") == "tighter"
    assert notes.intent("Please remove the uh") is None
    assert notes.intent("Please remove filler words here") is None


def test_a_filler_note_applied_before_stays_applied():
    """An older Rushes cut the sentence for this note. A later change must not add the setting on top of it."""
    old, new = _n("Remove filler words"), _n("no music", 3.0)
    log = {"applied": [{"entry": fb.note_fp(old)}]}
    got = fb.apply({}, _doc(notes=[old, new]), {"cut": [4]}, base=profiles.load("vlog").get, log=log)
    assert got["edits"] == {"cut": [4], "profile": {"sound.music": "none"}}
    assert [n["status"] for n in got["notes"]] == ["already", "applied"]


def test_filler_lock_beats_an_old_override():
    note = _n("Remove filler words")
    edits = {"profile": {"cut.fillers": "remove"}}
    got = fb.apply({}, _doc(notes=[note]), edits, base=profiles.load("vlog").get, locks={"cut.fillers"})
    assert got["notes"][0]["status"] == "blocked" and got["notes"][0]["lock"] == "cut.fillers"
    assert not got["changes"] and got["edits"] == edits


def test_filler_note_uses_the_effective_setting():
    doc = _doc(notes=[_n("Remove filler words")])
    edits = {"profile": {"cut.fillers": "remove"}}
    got = fb.apply({}, doc, edits, base=profiles.load("vlog").get)
    assert not got["changes"] and got["notes"][0]["status"] == "already"
    assert got["notes"][0]["why"] == "Filler removal is already on."
    keep = {"profile": {"cut.fillers": "keep"}}
    assert fb.apply({}, doc, keep, base=profiles.load("talking-head").get)["edits"] == edits


def test_filler_note_is_for_this_video_only():
    got = _apply({}, {}, _n("Remove filler words", scope="always"))
    assert not got["always"] and not got["edits"] and "cut.fillers" in got["notes"][0]["why"]
    log = {}
    for video in ("a", "b", "c"):
        log, report = notes.record(log, video, [_n("remove fillers")], "now")
    assert not report["proposals"]


def test_filler_setting_is_not_a_shared_override():
    from rushes.agent import tools
    from rushes.contract import RushesError
    from rushes.setkeys import is_safe_set_key

    assert not is_safe_set_key("cut.fillers")
    assert fb.profile_errors({"cut.fillers": "remove"})
    assert "cut.fillers" not in fb.model_keys(profiles.load("vlog"))
    with pytest.raises(RushesError):
        tools._check_set(['cut.fillers="remove"'])


def test_pause_note_reports_the_clamped_limit_or_names_the_missing_setting():
    doc = _doc(notes=[_n("Remove pauses")])
    row = fb.apply({}, doc, {}, base={"cut.max_pause": 0.1}.get, bounds=fb._bounds)["notes"][0]
    assert row["why"] == "Rushes will use a 0.1-second pause limit."
    missing = fb.apply({}, doc, {})["notes"][0]
    assert missing["status"] == "no_target" and "cut.max_pause" in missing["why"]


@pytest.mark.parametrize(
    ("text", "key", "start", "first", "second"),
    [
        ("bigger captions", "captions.size", 0.12, 0.138, 0.1587),
        ("bigger captions", "captions.size", 0.17, 0.1955, 0.2),
        ("smaller captions", "captions.size", 0.06, 0.051, 0.0433),
        ("captions higher", "captions.position", 0.7, 0.67, 0.64),
        ("captions lower", "captions.position", 0.94, 0.97, 0.98),
        ("louder music", "sound.music_under_db", 16.0, 13.0, 12),
        ("quieter music", "sound.music_under_db", 32.0, 35.0, 38.0),
        ("tighter", "cut.max_pause", 0.5, 0.4, 0.32),
        ("looser", "cut.max_pause", 0.4, 0.5, 0.625),
        ("fewer zooms", "moves.max_per_min", 10.0, 5.0, 2.0),
        ("fewer sound effects", "sound.sfx_max_per_min", 12, 6, 3),
    ],
)
def test_relative_notes_use_each_current_video_value(text, key, start, first, second):
    base = profiles.load("talking-head").get
    assert base(key) != start
    doc = _doc(notes=[_n(text), _n(text)])
    got = fb.apply({}, doc, {"profile": {key: start}}, base=base)
    assert [r["value"] for r in got["notes"]] == [first, second]
    assert got["edits"]["profile"][key] == second


@pytest.mark.parametrize(
    "text",
    [
        "bigger captions",
        "smaller captions",
        "Move the captions higher",
        "captions lower",
        "louder music",
        "quieter music",
        "no music",
        "tighter",
        "too rushed",
        "fewer zooms",
        "fewer sound effects",
        "no sound effects",
        "remove filler words",
        "cut the dead air",
    ],
)
def test_timed_setting_offers_only_a_whole_video_note(text):
    note = _n(f"{text} from 0:01 to 0:02")
    got = fb.apply({}, _doc(notes=[note]), {}, base=profiles.load("talking-head").get)
    assert not got["changes"] and not got["always"] and not got["edits"]
    row = got["notes"][0]
    assert row["status"] == "needs_pick" and "whole video" in row["why"]
    proposal = row["options"][0]["text"]
    assert notes.intent(proposal) == notes.intent(text)
    accepted = fb.apply({}, _doc(notes=[_n(proposal)]), {}, base=profiles.load("talking-head").get)
    assert accepted["notes"][0]["status"] in ("applied", "already")


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("Move the captions higher for the first minute", "captions_higher"),
        ("In the last second, smaller captions", "captions_smaller"),
        ("Quieter music from 1m30s to 2m", "music_quieter"),
        ("Remove filler words from 1 to 2 seconds", "remove_fillers"),
        ("Cut the dead air between 5 and 10 seconds", "tighter"),
    ],
)
def test_settings_with_a_time_in_words_or_units_wait_for_confirmation(text, intent):
    got = fb.apply({}, _doc(notes=[_n(text)]), {}, base=profiles.load("talking-head").get)
    assert not got["changes"] and not got["edits"] and not got["always"]
    (row,) = got["notes"]
    assert row["status"] == "needs_pick" and "whole video" in row["why"]
    assert notes.intent(row["options"][0]["text"]) == intent


def test_a_word_ending_in_s_is_not_a_time():
    assert notes.timed_style("Bigger captions as usual") is None


def test_retry_keeps_the_step_taken_after_an_explicit_setting():
    doc = _doc(profile={"captions.size": 0.12}, notes=[_n("bigger captions")])
    first = fb.apply({}, doc, {}, base=BASE.get)
    again = fb.apply({}, doc, first["edits"], base=BASE.get, log={"applied": first["notes"], "settings": first["settings"]})
    assert again["edits"] == first["edits"] and not again["changes"]
