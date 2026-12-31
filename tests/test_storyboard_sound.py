"""Music, its mood and the place's own sound as one answer for one video: asked, approved, followed, compared, undone (#849)."""

import numpy as np
import pytest
import soundfile as sf

from rushes.artifacts import read_artifact
from rushes.contract import RushesError
from rushes.pipeline import load_stages, run_stage
from rushes.stages.cut import build_edl
from rushes.storyboard import approve, bind, check, follow, pins, strategy

from .conftest import became, has_ffmpeg
from .storyboard_look import profile, silent, spoken
from .test_audio_chain import speechlike
from .test_beats import clicks, steady
from .test_highlights import _ride_ctx
from .test_on_beat import _library
from .test_sound_stage import _ctx as sound_ctx
from .test_storyboard_bind import approved, part
from .test_storyboard_strategy import WALK, Person, proposed, sketch

needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
QUIET = {"sound.music": "none", "sound.ambience": "none"}


@pytest.fixture(scope="module")
def take():
    return speechlike(30.0, seed=4, room_db=-62.0)


def mixed(ctx_factory, take, asked, **values):
    x, words = take
    ctx = sound_ctx(ctx_factory, x, words, **values)
    pins.write(ctx.work, {"audio": [{"key": "sound", "id": "", **asked}]} if asked else {})
    run_stage(ctx, load_stages()["audio"])
    rep = read_artifact(ctx.w("audio.json"), "audio")
    row = read_artifact(ctx.work / "followed/audio.json", "followed")["rows"][0] if asked else {}
    return rep, row, sf.read(str(ctx.w("mix.wav")), dtype="float32")[0]


def played(rep):
    return [d["chosen"] for d in rep["sound"]["decisions"] if d["kind"] == "music" and d["chosen"]]


# ---------------------------------------------------------------------------------------------------- the full edit
@needs_ffmpeg
def test_no_music_is_the_same_mix_as_a_profile_without_it(ctx_factory, take):
    rep, row, mix = mixed(ctx_factory, take, {"music": "none"}, **{"sound.music": "auto", "sound.ambience": "none"})
    assert became(row) == "followed" and not played(rep)
    assert np.array_equal(mix, mixed(ctx_factory, take, None, **QUIET)[2])


@needs_ffmpeg
def test_a_named_mood_plays_whatever_the_profile_says(ctx_factory, take):
    rep, row, _ = mixed(ctx_factory, take, {"music": "warm"}, **QUIET)
    assert became(row) == "followed" and played(rep) == ["warm-keys"]
    # a mood brings its own tempo, so the livelier track is found
    rep, row, _ = mixed(ctx_factory, take, {"music": "upbeat"}, **QUIET)
    assert became(row) == "followed" and played(rep) == ["upbeat-pulse"] and rep["sound"]["decisions"][0]["mood"] == "upbeat"


@needs_ffmpeg
def test_the_profiles_own_track_gives_way(ctx_factory, take, tmp_path):
    own = tmp_path / "own.wav"
    sf.write(own, np.zeros((48000, 2), np.float32) + 0.01, 48000)
    for asked in ("none", "warm"):
        rep, row, _ = mixed(ctx_factory, take, {"music": asked}, **{"audio.music": str(own), "sound.ambience": "none"})
        assert became(row) == "followed" and bool(played(rep)) == (asked == "warm")
        assert not rep["stages"].get("music") and "own.wav" not in str(rep["sound"]["assets"])


@needs_ffmpeg
def test_the_place_is_louder_or_gone_between_the_words(ctx_factory, take):
    values = {"sound.music": "none", "sound.ambience": "auto"}
    usual = mixed(ctx_factory, take, None, **values)[0]["sound"]["levels"]["ambience"]["measured_db"]
    rep, row, _ = mixed(ctx_factory, take, {"place": "up"}, **values)
    assert became(row) == "followed", row
    assert rep["sound"]["levels"]["ambience"]["measured_db"] == pytest.approx(usual + 8, abs=2.5) and rep["pass"]
    rep, row, _ = mixed(ctx_factory, take, {"place": "up"}, **QUIET)
    assert became(row) == "followed" and rep["sound"]["levels"]["ambience"]["source"] == "roomtone"
    rep, row, _ = mixed(ctx_factory, take, {"place": "down"}, **values)
    assert became(row) == "followed" and not (rep["sound"].get("levels") or {}).get("ambience")


@needs_ffmpeg
@pytest.mark.parametrize("room_db", [-85.0, -95.0])
def test_too_little_sound_of_the_place_is_said_and_holds_nothing(ctx_factory, monkeypatch, room_db):
    seen, record = {}, pins.record
    monkeypatch.setattr(pins, "record", lambda ctx, *a, **k: (seen.update(ctx=ctx), record(ctx, *a, **k))[1])
    x, words = speechlike(8.0, seed=3, room_db=room_db)
    _, row, _ = mixed(ctx_factory, (x, words), {"place": "up"}, **{"sound.music": "none"})
    assert became(row) == "not_possible" and "place" in row["why"]
    open_ = []
    assert check.missing(seen["ctx"], "audio", {"parts": []}, {"sound": "The sound of the place"}, open_=open_) == open_ == []


@needs_ffmpeg
def test_where_nobody_speaks_the_place_and_the_music_change_places(ctx_factory):
    x = (np.random.default_rng(2).standard_normal(48000 * 8) * 0.02).astype(np.float32)
    gap = {}
    for asked in ({"music": "calm"}, {"music": "calm", "place": "up"}, {"music": "calm", "place": "down"}):
        rep, row, _ = mixed(ctx_factory, (x, []), asked, **{"sound.ambience": "none"})
        assert became(row) == "followed", row
        gap[asked.get("place", "")] = rep["sound"]["levels"]["music"]["gap_db"]
    assert gap["up"] > gap[""] > 0 > gap["down"]


@needs_ffmpeg
def test_the_simple_chain_says_what_it_cannot_do(ctx_factory, take):
    values = {"audio.chain": "simple", "sound.music": "none", "sound.ambience": "none"}
    _, row, _ = mixed(ctx_factory, take, {"music": "calm"}, **values)
    assert became(row) == "not_possible" and "audio.chain" in row["why"]
    assert became(mixed(ctx_factory, take, {"music": "none"}, **values)[1]) == "followed"


@needs_ffmpeg
def test_the_cut_on_the_beat_hears_the_same_music(tmp_path):
    over = _library(tmp_path, clicks(steady(126, 90), 90), bpm=126)
    ctx = _ride_ctx(tmp_path, **over, **{"render.fps": 30.0, "graphics.end_screen": False, "sound.ambience": "none"})
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    clip = ing["clips"][0]
    doc = approved([part(1, 2.0, 5.4, file=clip["file"], seen={"kind": "picture"})], [])
    for music, plays in ((None, True), ("none", False)):
        doc |= {"sound": {"music": music}} if music else {}
        pins.write(ctx.work, bind.pins_of(doc, bind.fit(doc, [], ing), ing, beat=True))
        build_edl(ctx)
        f = ctx.w("music.json")
        assert (f.exists() and read_artifact(f, "music")["asset"]["id"] == "ride-music") == plays
    pins.write(ctx.work, bind.pins_of({**doc, "sound": {"music": "upbeat"}}, bind.fit(doc, [], ing), ing, beat=True))
    build_edl(ctx)
    assert read_artifact(ctx.w("music.json"), "music")["pick"]["mood"] == "upbeat"


# ------------------------------------------------------------------------------------------- approved and compared
def test_only_what_was_decided_is_asked_of_the_steps():
    doc = approved([part(1, 0.0, 2.0)], [])
    ing = {"main": "/x/take.mp4", "duration": 40.0, "offsets": {}}
    rows = bind.fit(doc, [], ing)
    assert "audio" not in bind.pins_of(doc, rows, ing, beat=True)
    one = {**doc, "sound": {"music": "none"}}
    assert bind.pins_of(one, rows, ing)["audio"] == [{"key": "music", "id": "", "music": "none"}]
    keys = lambda beat: [a["key"] for a in bind.pins_of(one, rows, ing, beat=beat)["cut"]]  # noqa: E731
    assert "beat" in keys(True) and "beat" not in keys(False)  # the cut is only made again when it listens to the music
    place = {**doc, "sound": {"place": "up"}, "music": {"track": "", "mood": "calm", "where": "all"}}
    assert [a["key"] for a in bind.pins_of(place, rows, ing, beat=True)["audio"]] == ["music", "sound"]
    assert "beat" not in [a["key"] for a in bind.pins_of(place, rows, ing, beat=True)["cut"]]


@needs_ffmpeg
@pytest.mark.parametrize("gone", [True, False])
@pytest.mark.parametrize("now", ["ride-music", "auto"])
def test_an_approved_track_that_is_gone_is_a_fault_and_another_choice_a_question(ctx_factory, take, tmp_path, gone, now):
    values = _library(tmp_path, clicks(steady(126, 30), 30)) | {"sound.music": now, "sound.ambience": "none"}
    if gone:
        (tmp_path / "library" / "ride-music.wav").unlink()
    elif now == "auto":
        values["sound.music"] = "warm-keys"
    bed = {"track": "ride-music", "mood": "", "where": "all"}
    x, words = take
    ctx = sound_ctx(ctx_factory, x, words, **values)
    pins.write(ctx.work, {"audio": [{"key": "music", "id": "", "music": bed}]})
    assert run_stage(ctx, load_stages()["audio"])
    open_ = []
    problems = check.missing(ctx, "audio", {"parts": []}, {"music": "The music"}, open_=open_)
    assert (len(problems), len(open_)) == ((1, 0) if gone else (0, 0) if now == "ride-music" else (0, 1)), (problems, open_)


def test_the_finished_video_is_compared_with_it():
    calm = {"kind": "music", "mood": "calm", "chosen": "x", "candidates": [{"id": "x", "mood": "calm"}]}
    rep = {"sound": {"decisions": [calm], "asked": {"music": "calm"}}}
    assert follow.sound({"music": "calm"}, rep) == ""
    assert follow.sound({"music": "warm"}, rep)
    assert follow.sound({"music": "none"}, rep) == "music plays"
    other = {**calm, "candidates": [{"id": "x", "mood": "focus"}]}
    assert follow.sound({"music": "calm"}, {"sound": {"decisions": [other]}}) == "no calm music fits; focus music plays"
    look = check._Look.__new__(check._Look)
    look.docs, look.own = {"audio": rep}, ""
    assert look._audio({"key": "sound", "music": "none"}) == "music plays"
    assert not look._audio({"key": "sound", "music": "calm"})


# ------------------------------------------------------------------------------------------------------ the question
def test_one_question_with_what_this_video_can_have():
    p = sketch(spoken(WALK), **{"sound.music": "auto"})
    row = p.rows()["sound"]
    assert row["about"] == "Sound" and [o["id"] for o in row["options"]][:2] == ["as-is", "none"] and len(row["options"]) == 3
    assert "sound" in p.ask("hands-on") and "sound" not in p.ask("guided")
    assert not any(o["touches"] for o in row["options"])
    p = sketch(spoken(WALK), **{"sound.music": "none"})
    ids = [o["id"] for o in p.rows()["sound"]["options"]]
    assert ids[0] == "as-is" and "none" not in ids and "place" in ids
    p = sketch(silent(), **{"sound.music": "auto"})
    assert "front" in [o["id"] for o in p.rows()["sound"]["options"]]


def test_a_sound_chain_that_plays_no_beds_is_asked_nothing():
    p = sketch(spoken(WALK), **{"audio.chain": "simple", "sound.music": "auto"})
    assert "sound" not in p.rows()


def test_a_track_named_in_the_profile_is_no_question(tmp_path):
    p = sketch(spoken(WALK), **{"audio.music": "/somewhere/song.wav"})
    row = p.rows()["sound"]
    assert row["state"] == "known" and "song" in row["chosen"] and "/somewhere" not in str(row)


def test_the_answer_is_approved_and_can_be_undone():
    p = sketch(spoken(WALK), **{"sound.music": "auto"})
    whole = lambda: approve.whole(p.doc, p.entries)  # noqa: E731
    was = whole()
    assert was["music"]["mood"] == "" and "sound" not in was
    op = p.answer("sound", "none")
    assert whole()["music"] is None and whole()["sound"] == {"music": "none"}
    mood = p.option("sound", "mood:")["id"].partition(":")[2]
    p.answer("sound", "mood:")
    assert whole()["music"]["mood"] == mood == whole()["sound"]["music"]
    p.undo(p.ops[-1]["op"])
    assert whole()["sound"] == {"music": "none"}
    p.undo(op)
    assert whole() == was
    p.answer("sound", "none")
    p.answer("sound", "as-is")
    assert "sound" not in p.entries and whole() == was


def test_a_change_of_the_sound_waits_for_a_new_approval():
    p = proposed()
    old = {"parts": [], **approve.whole(p.doc, {})}
    said = lambda entries: [c["title"] for c in approve.changes(old, [], approve.whole(p.doc, entries))]  # noqa: E731
    assert said({"sound": {"place": "up"}}) == ["the sound of the place"]
    assert said({"sound": {"music": "warm"}}) == ["the music"] and said({}) == []


def test_refused():
    p = proposed()
    for bad in ({"music": "loud"}, {"place": 3}, {"tempo": 90}, {}, "none"):
        with pytest.raises((RushesError, ValueError)):
            p.hand("sound", bad)


def test_the_mood_fits_how_fast_somebody_speaks():
    assert strategy.mood_for(3.2) == "upbeat" and strategy.mood_for(2.0) == "calm"
    assert isinstance(sketch(spoken(WALK), **{"sound.music": "none"}), Person) and profile()
