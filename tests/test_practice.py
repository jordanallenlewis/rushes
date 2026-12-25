"""Editing practice a program can check on the finished video (``rushes.practice``): a dead opening, a graphic ahead of its word, a caption under the end screen's buttons, a word hidden by music. All warn."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from rushes import practice as P
from rushes import speech_check as SC
from rushes.failed_checks import failed_checks
from rushes.stages import qa

FPS = 30.0
PIECES = [
    {"rush": "main", "src0": 0.0, "src1": 4.0, "out0": 0.0, "out1": 4.0},
    {"rush": "main", "src0": 6.0, "src1": 10.0, "out0": 4.0, "out1": 8.0},
]
STILL = np.full((30, 9, 16), 90, np.uint8)


# ---------------------------------------------------------------- the start


def test_a_dead_opening_is_reported():
    assert P.starts_soon(2.4, P.picture_action(STILL, FPS))[0] is False
    assert P.starts_soon(None, P.picture_action(STILL, FPS))[0] is False


def test_speech_or_action_opens_the_video():
    assert P.starts_soon(0.9, None) == (True, {"time": 0.0, "first_word_s": 0.9, "action": None, "limit_s": 1.0})
    moving = STILL.copy()
    moving[15:, 2:6, 4:9] = 200
    assert P.starts_soon(None, P.picture_action(moving, FPS))[0] is True


def test_camera_noise_is_no_action():
    noise = np.random.default_rng(0).normal(90, 3, STILL.shape).astype(np.uint8)
    assert P.picture_action(noise, FPS) < P.ACTION_SHARE


# ---------------------------------------------------------------- graphics

WORDS = [[10.0, 10.3, "back"], [10.4, 10.8, "then"], [13.0, 13.6, "100,000"], [13.7, 14.0, "years"]]


def _card(title, at, kind="stat-card"):
    return {"id": "g1", "kind": kind, "out0": at, "out1": at + 4, "params": {"title": title}}


def test_a_number_shown_before_it_is_said_is_reported():
    ok, info = P.graphics_on_word([(_card("100,000 yrs", 10.0), 10.0)], WORDS)
    assert ok is False and info["early"] == [{"id": "g1", "t": 10.0, "word_s": 13.0, "lead_s": 3.0}]
    assert P.graphics_on_word([(_card("100,000 yrs", 12.5), 10.0)], WORDS)[0] is True  # half a second is allowed


def test_a_card_without_a_spoken_number_follows_its_phrase():
    assert P.graphics_on_word([(_card("Up", 10.0), 10.0)], WORDS)[0] is True
    assert P.graphics_on_word([(_card("Up", 9.0), 10.0)], WORDS)[0] is False


def test_titles_and_chapters_belong_to_no_word():
    cues = [(_card("Part 2", 1.0, kind), 10.0) for kind in ("chapter-card", "title-card", "lower-third", "end-card")]
    assert P.graphics_on_word(cues, WORDS) == (None, {})


# ---------------------------------------------------------------- the end screen


def test_a_caption_under_an_end_screen_button_is_reported():
    areas = [{"kind": "video", "x": 0.6, "y": 0.5, "w": 0.3, "h": 0.4}]
    low = {"t0": 50.0, "t1": 52.0, "box": [0.3, 0.85, 0.4, 0.08]}
    ok, info = P.end_screen_captions([low], areas, (48.0, 60.0))
    assert ok is False and info["hits"] == [{"t": 50.0, "areas": ["video"]}]
    assert P.end_screen_captions([{**low, "t0": 40.0, "t1": 47.0}], areas, (48.0, 60.0))[0] is True
    assert P.end_screen_captions([{**low, "box": [0.1, 0.85, 0.4, 0.08]}], areas, (48.0, 60.0))[0] is True
    assert P.end_screen_captions([low], [], (0.0, 0.0)) == (None, {})


# ---------------------------------------------------------------- hidden words

SAID = "we fly to the moon and back again today".split()
PLANNED = [{"w": w, "t0": 10.0 * k, "t1": 10.0 * k + 0.5, "i": k} for k, w in enumerate(SAID)]
MUSIC = [{"t0": 0.0, "t1": 1e9, "kind": "music", "name": "calm"}]


def _reader(mix_lacks=(), voice_lacks=()):
    calls = []

    def read(which, span):
        calls.append((which, span))
        lacks = mix_lacks if which == "mix" else voice_lacks
        return [[p["t0"], p["t1"], p["w"]] for p in PLANNED if span[0] <= p["t0"] <= span[1] and p["w"] not in lacks]

    return read, calls


def test_each_hidden_word_is_named_with_its_sound():
    read, calls = _reader(mix_lacks=("moon",))
    burst = {"t0": 40.1, "t1": 40.3, "kind": "effect", "name": "whoosh"}
    ok, info = P.words_audible(PLANNED, {4}, [*MUSIC, burst], read)
    assert ok is False and info["hidden"] == [{"t": 40.0, "word": "moon", "by": "effect whoosh"}]
    assert calls == [("mix", (38.5, 42.0)), ("voice", (38.5, 42.0))]


def test_a_word_missed_in_the_voice_alone_is_not_hidden():
    read, _ = _reader(mix_lacks=("moon",), voice_lacks=("moon",))
    assert P.words_audible(PLANNED, {4}, MUSIC, read)[0] is True


def test_a_skipped_stretch_is_not_hidden():
    read, calls = _reader()  # the first reading of the whole video left four words out; read again, they are there
    assert P.words_audible(PLANNED, {3, 4, 5, 6}, MUSIC, read)[0] is True
    assert len(calls) == 8


def test_a_missing_word_without_a_sound_is_not_read_again():
    read, calls = _reader(mix_lacks=("moon",))
    assert P.words_audible(PLANNED, {4}, [{**MUSIC[0], "t1": 20.0}], read)[0] is True and calls == []


def test_what_is_not_checked_is_said(monkeypatch):
    monkeypatch.setattr(P, "MOST_STRETCHES", 2)
    read, calls = _reader()
    _, info = P.words_audible(PLANNED, {1, 3, 5}, MUSIC, read)
    assert len(calls) == 4 and info["not_checked_from_s"] == 48.5
    assert P.words_audible(PLANNED, {1}, MUSIC, lambda *_: None)[0] is None


# ---------------------------------------------------------------- in qa


def _qa(ctx_factory, *, first=2.0, master=None, **profile):
    ctx = ctx_factory(**profile)
    r = qa.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
    r._arts["work/edl.json"] = {"fps": FPS, "out_fps": FPS, "runtime": 60.0, "pieces": PIECES}
    r._arts["work/words_out.json"] = [[first, first + 0.4, "hello"], [57.0, 57.5, "bye"]]
    r._arts["speech"] = r._arts["work/words_out.json"]
    r._arts["out/master.json"] = master or {}
    return r


def test_the_checks_only_warn(ctx_factory, monkeypatch):
    assert qa.practice_family in qa.GATE_FAMILIES
    monkeypatch.setattr(qa, "gray_frames", lambda *_a: STILL)
    end = {"graphics.end_screen": {"layout": "video+subscribe", "side": "auto", "hold": 12.0}}
    end |= {"render.width": 1920, "render.height": 1080}
    r = _qa(ctx_factory, master={"captions_burned": True, "intro_frames": 0}, **end)
    r._arts["work/graphics.json"] = {"cues": [{**_card("Up", 4.0), "anchor": {"t": 8.0}}]}
    r._arts["work/captions.json"] = {"placement": {"cues": [{"t0": 57.0, "t1": 58.0, "box": [0.0, 0.0, 1.0, 1.0]}]}}
    qa.practice_family(r)
    names = {"starts_soon", "graphics_on_word", "end_screen_captions"}
    assert r.gates.pop("opens_on_content") is True  # the first words are no greeting
    assert set(r.gates) == names and not any(r.gates.values())
    assert names <= r.warn_only
    times = {c["id"]: c["time"] for c in failed_checks(sorted(names), r.info, offset=0.5)}
    assert times == {"starts_soon": 0.0, "graphics_on_word": 4.5, "end_screen_captions": 57.5}


def test_a_lead_in_counts_toward_the_first_second(ctx_factory, monkeypatch):
    monkeypatch.setattr(qa, "gray_frames", lambda *_a: STILL)
    r = _qa(ctx_factory, first=0.8, master={"intro_frames": 15})
    qa.practice_family(r)
    assert r.gates["starts_soon"] is False and r.info["starts_soon"]["first_word_s"] == 1.3


def test_a_time_the_person_set_is_theirs(ctx_factory, monkeypatch):
    r = _qa(ctx_factory, first=0.2)
    r._arts["work/graphics.json"] = {"cues": [{**_card("Up", 4.0), "anchor": {"t": 8.0}}]}
    (r.ctx.take / "edits.json").write_text("{}")
    monkeypatch.setattr(type(r.ctx), "edits", lambda _self: {"graphics": [{"kind": "stat-card", "t": 8.0, "time": 4.0}]})
    qa.practice_family(r)
    assert "graphics_on_word" not in r.gates


def test_no_end_screen_asked_for_no_check(ctx_factory):
    r = _qa(ctx_factory, first=0.2, master={"captions_burned": True})
    r._arts["work/captions.json"] = {"placement": {"cues": [{"t0": 57.0, "t1": 58.0, "box": [0.0, 0.0, 1.0, 1.0]}]}}
    qa.practice_family(r)
    assert set(r.gates) == {"starts_soon", "opens_on_content"}


def test_qa_reads_both_the_master_and_the_voice(ctx_factory, monkeypatch):
    r = _qa(ctx_factory, master={"intro_frames": 30})
    r._arts["work/audio.json"] = {"sound": {"decisions": [{"kind": "music", "chosen": "calm", "t0": 0.0, "t1": 60.0}]}}
    r.ctx.work.mkdir(parents=True, exist_ok=True)
    bus = r.ctx.w("voice_bus.wav")
    bus.write_bytes(b"")
    calls = []

    def read(_ctx, path, _eng, span):
        calls.append((Path(path).name, span))
        return [[0, 0, "moon"]] if path == bus else []

    monkeypatch.setattr(SC, "transcribe_master", read)
    qa.words_audible_gate(r, "faster-whisper", [PLANNED[4]], [])
    assert r.gates["words_audible"] is False and "words_audible" in r.warn_only
    assert r.info["words_audible"]["hidden"] == [{"t": 40.0, "word": "moon", "by": "music calm"}]
    assert calls == [("unused.mp4", (39.5, 43.0)), ("voice_bus.wav", (38.5, 42.0))]  # the master has a second of intro


def test_unrendered_graphic_is_ignored(ctx_factory):
    r = _qa(ctx_factory, first=0.2, master={"overlay_ids": []})
    r._arts["work/graphics.json"] = {"cues": [{**_card("Up", 4.0), "anchor": {"t": 8.0}}]}
    qa.practice_family(r)
    assert "graphics_on_word" not in r.gates


# ---------------------------------------------------------------- how it opens, ends and sounds


def _said(text):
    return [[k * 0.4, k * 0.4 + 0.3, w] for k, w in enumerate(text.split())]


@pytest.mark.parametrize(
    "text, opens, ends",
    [
        ("Hello and welcome back. This boat was under water.", False, True),
        ("Hey guys, what is going on? The bread rose.", False, True),
        ("What is going on here? The pump leaks.", True, True),
        ("Guten Tag zusammen. Das Brot ging auf.", False, True),
        ("The bread rose. See you in the next one, take care!", True, False),
        ("Il pane è cresciuto. Ciao!", True, False),
        ("Hola a todos. El pan subió. ¡Hasta la próxima!", False, False),
        ("Welcome to my channel. The bread rose.", False, True),
        ("Hallo zusammen. Das Brot ging auf.", False, True),
        ("This boat was under water. Thanks for watching!", True, False),
        ("The bread rose. See you in the next video.", True, False),
        ("The bread rose. Don't forget to subscribe.", True, False),
        ("The bread rose. Bis zum nächsten Mal!", True, False),
        ("The bread rose. Like and subscribe and hit the bell!", True, False),
        ("The bread rose. I'll see you in the next one.", True, False),
        ("The bread rose. See you there!", True, False),
    ],
)
def test_a_greeting_and_a_goodbye_are_reported(text, opens, ends):
    assert (P.opens_on_content(_said(text))[0], P.ends_on_thought(_said(text))[0]) == (opens, ends)


@pytest.mark.parametrize(
    "text",
    [
        "Hello is the first word a child learns. People say goodbye in many ways here.",
        "High water came at night. I thank you for nothing, said the captain.",
        "Welcome news arrived. They will see you as a friend of the house.",
        "Heyday of the railway. That is how thanks were given.",
        "The hey hay harvest is late. And then the bus said bye to the old road.",
        "Hey, have you ever wondered why bread rises? After ten years I could finally see you.",
        "Hi, I am Anna, and this pan costs nine dollars. She never even said thank you.",
        "Good morning routines fail for one reason. The hardest word to say is goodbye.",
        "What's up with the price of eggs? So that is the whole trick, and it works, thanks for watching.",
        "Hola means hello in Spanish. Next time the seal has to hold.",
        "The door opens at nine. I will see you.",
        "The lamp is on. We can see you there now.",
        "The visitor came late. He hit the bell button.",
    ],
)
def test_only_a_real_greeting_or_goodbye_counts(text):
    assert P.opens_on_content(_said(text))[0] and P.ends_on_thought(_said(text))[0]


def test_nothing_said_is_nothing_to_judge():
    assert P.opens_on_content([])[0] is None and P.ends_on_thought(_said("Only one."))[0] is None
    assert P.effects_vary([])[0] is None


def test_the_same_effect_four_times_in_a_row_is_reported():
    row = [{"t": t, "asset": f"whoosh-soft@{t}"} for t in range(4)]
    ok, info = P.effects_vary(row)
    assert ok is False and info["in_a_row"] == 4 and info["sound"] == "whoosh-soft"
    assert P.effects_vary([*row[:3], {"t": 3.5, "asset": "click"}, *({"t": 4.0 + t, "asset": "whoosh-soft"} for t in range(3))])[
        0
    ]
