"""#400: no frame of another source shot reaches the picture at a piece edge or inside a kept piece.

(a) The recogniser's word end overshoots a hard picture cut whose voice has already ended: the piece ends on the cut.
(b) Speech runs on over a cut into another shot (a glitch transition, a title card): the picture holds the presenter.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import decisions, edges, holds
from rushes.render.compose import Source, WindowSources, held_runs, run_chain
from rushes.render.fastpath import cut_chain, piece_starts
from rushes.stages.cut import protect_joins, validate, voiced_words
from rushes.stages.transcribe import sentences_from_words
from rushes.timeline import Piece, from_dicts

HOP = 0.01
ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def env_of(total: float, voiced: list[tuple[float, float]], floor: float = -60.0, level: float = -25.0) -> np.ndarray:
    e = np.full(int(round(total / HOP)), floor)
    for a, b in voiced:
        e[int(round(a / HOP)) : int(round(b / HOP))] = level
    return e


def words_of(spec: list[tuple[str, float, float]]) -> list[dict]:
    return [{"w": w, "t0": a, "t1": b, "i": i, "aligned": True} for i, (w, a, b) in enumerate(spec)]


# ------------------------------------------------------------------ (a) word-end overshoot


def test_overshoot_cut_ends_on_a_cut_inside_the_last_word_when_the_voice_has_stopped():
    e = env_of(4.0, [(1.0, 1.95)])
    word = {"t0": 1.5, "t1": 2.0}
    c = edges.overshoot_cut([1.92], word, e, edges.floor_db(e))
    assert c == pytest.approx(1.92 - edges.SCENE_END_GUARD)


def test_overshoot_cut_leaves_speech_that_runs_on_past_the_cut():
    e = env_of(4.0, [(1.0, 2.0)])  # voice 0.2 s past the cut: real speech, a hold covers it
    assert edges.overshoot_cut([1.8], {"t0": 1.5, "t1": 2.0}, e, edges.floor_db(e)) is None
    assert edges.overshoot_cut([2.5], {"t0": 1.5, "t1": 2.0}, e, edges.floor_db(e)) is None  # no cut in the word


def test_fit_edges_last_piece_ends_on_a_cut_the_word_end_overshoots():
    # the recogniser puts the end of "there." at 2.0 s but the voice stops at 1.95 s and the source cuts to a title
    # card at 1.92 s: before #400 next_scene only looked after 2.0 s and the tail ran half a second into the card
    w = words_of([("Hello", 1.0, 1.4), ("there.", 1.5, 2.0)])
    s = sentences_from_words(w)
    e = env_of(5.0, [(1.0, 1.95)])
    pieces = [{"src0": 0.6, "src1": 2.5, "sids": [0]}]
    edges.fit_edges(
        pieces, w, {0}, s, e, edges.floor_db(e), duration=5.0, scene_starts=[1.92],
        lead_in=0.3, tail=0.5, post_roll=0.45, forbidden=[],
    )  # fmt: skip
    assert pieces[-1]["src1"] <= 1.92


def _validated(end: float, voiced_to: float, scenes: list[float]) -> list[str]:
    w = words_of([("more", 1.0, 1.3), ("effectively.", 1.5, 2.0), ("Then", 3.1, 3.5)])
    s = sentences_from_words(w)
    e = env_of(5.0, [(1.0, voiced_to), (3.1, 3.5)])
    pieces = [{"src0": 0.9, "src1": end, "sids": [0]}, {"src0": 3.0, "src1": 4.0, "sids": [1]}]
    frame = 1 / 30
    heard = voiced_words(pieces, w, scenes, e, edges.floor_db(e), frame)
    assert [x["t1"] for x in w] == [1.3, 2.0, 3.5]  # the transcript itself is untouched
    return validate(pieces, heard, {x["id"] for x in s}, s, {"frame": frame, "max_pause": 5.0, "min_piece": 0.1})[0]


def test_validate_accepts_a_piece_that_ends_on_an_overshot_cut():
    # the word's end lies more than a frame past the picture cut the piece ends on; its voice stopped before it
    assert _validated(1.956, 1.94, [1.96]) == []


def test_validate_still_rejects_a_cut_inside_a_voiced_word():
    assert _validated(1.8, 2.0, [1.804])  # the voice runs on past the picture cut
    assert _validated(1.8, 2.0, [])  # no picture cut there at all
    assert _validated(1.7, 1.94, [1.96])  # a cut in the word, but the piece ends well before it


def test_protect_joins_inner_piece_ends_on_an_overshot_cut():
    words = [dict(i=0, w="emissions.", t0=0.5, t1=1.0), dict(i=1, w="Then", t0=3.1, t1=3.5)]
    pieces = [dict(src0=0.0, src1=1.0), dict(src0=3.0, src1=4.0)]
    env = env_of(4.0, [(0.5, 0.99), (3.1, 3.5)])
    protect_joins(pieces, words, {0, 1}, {0: 0, 1: 1}, set(), set(), env, 50, 0.15, [0.97])
    assert pieces[0]["src1"] <= 0.97


# ------------------------------------------------------------------ (b) holds over a foreign shot

FACES_ON = [{"t": t / 5, "box": [0.4, 0.1, 0.2, 0.3]} for t in range(0, 50)]  # 0-10 s at 5 fps


def faces(gone: tuple[float, float]) -> list[dict]:
    return [dict(s, box=None) if gone[0] <= s["t"] < gone[1] else s for s in FACES_ON]


def test_foreign_spans_marks_a_card_without_the_presenter():
    spans = holds.foreign_spans(2.0, 6.0, [4.0], faces((4.0, 10.0)))
    assert spans == [(4.0, 6.0, "no presenter")]


def test_foreign_spans_marks_a_transition_and_skips_two_presenter_shots():
    act = [{"t": float(t), "value": 0.3 if t == 4 else 0.01} for t in range(10)]
    assert holds.foreign_spans(2.0, 7.0, [4.0, 5.2], FACES_ON, act) == [(4.0, 5.2, "transition")]
    assert holds.foreign_spans(2.0, 7.0, [4.0], FACES_ON) == []  # a second angle of the presenter: no hold
    assert holds.foreign_spans(2.0, 7.0, [4.0], faces((0.0, 10.0))) == []  # a screen recording: nothing to hold


def test_foreign_spans_one_card_frame_before_a_cut_and_a_cut_spike_after_it():
    # a piece starts one frame before the cut out of a black title card; the cut's own one-second activity spike is not
    # a transition, and the presenter after it is the piece's own shot: only the card frame is foreign
    fc = faces((0.0, 4.0))  # card until the cut at 4.0 (face samples at 3.8 empty, 4.0 on)
    act = [{"t": float(t), "value": 0.14 if t == 4 else 0.01} for t in range(10)]
    spans = holds.foreign_spans(3.967, 7.0, [4.0], fc, act)
    assert spans == [(3.967, 4.0, "no presenter")]
    assert holds.piece_holds(3.967, 90, 30.0, spans) == [[0, 1]]


@pytest.mark.parametrize("fps", [23.976, 25.0, 29.97, 30.0, 50.0, 60.0])
@pytest.mark.parametrize("early", [0.55, 1.0, 1.4, 3.0])
def test_a_start_a_frame_inside_a_card_is_held_at_every_frame_rate(fps, early):
    """#992: one frame of 50 or 60 fps is shorter than the 20 ms that once counted as the piece's own edge."""
    cut = round(4.0 * fps) / fps
    src0 = cut - early / fps
    piece = {"src0": src0, "src1": src0 + 60 / fps, "f0": 0, "f1": 60}
    frames = round(4.0 * fps) - round(src0 * fps)  # what the render reads before the presenter's first frame
    bare = holds.unheld_crossings([dict(piece)], fps, [cut], faces((0.0, cut)))
    made = holds.mark_holds([piece], fps, [cut], faces((0.0, cut)))
    assert piece["hold"] == [[0, frames]] and made[0]["frames"] == frames and bare[0]["frames"] == frames


@pytest.mark.parametrize("fps", [30.0, 50.0, 60.0])
def test_one_frame_of_the_presenter_never_freezes_a_piece_of_the_screen(fps):
    """The piece shows a screen recording; the last frame of the shot before it is no picture to hold for five seconds."""
    piece = {"src0": 4.0 - 1 / fps, "src1": 9.0, "f0": 0, "f1": round(5 * fps) + 1}
    assert holds.mark_holds([piece], fps, [4.0], faces((4.0, 10.0))) == [] and "hold" not in piece
    assert holds.unheld_crossings([piece], fps, [4.0], faces((4.0, 10.0))) == []


def test_a_face_sample_just_before_the_cut_may_already_show_the_presenter():
    """The 5 samples a second take the nearest frame, up to 0.1 s later: the one at 4.0 shows the shot that starts at 4.05."""
    seen = faces((0.0, 4.0))
    piece = {"src0": 4.05 - 1 / 30, "src1": 6.0, "f0": 0, "f1": 58}
    holds.mark_holds([piece], 30.0, [4.05], seen)
    assert piece["hold"][0][0] == 0
    two_angles = {"src0": 4.05 - 1 / 30, "src1": 6.0, "f0": 0, "f1": 58}
    assert holds.mark_holds([two_angles], 30.0, [4.05], FACES_ON) == []


@pytest.mark.parametrize("early", range(1, 16))
def test_a_start_anywhere_in_a_card_is_held(early):
    """The face sample just before the cut may show the presenter already. It does not outvote the one that shows the card."""
    cut = 163 / 30  # samples at 5.2 (the card) and 5.4 (0.03 s before the cut: the presenter)
    piece = {"src0": round(cut - early / 30, 4), "src1": 8.0, "f0": 0, "f1": 77 + early}
    seen = faces((0.0, 5.3))
    holds.mark_holds([piece], 30.0, [round(cut, 4)], seen)
    assert piece.get("hold") == [[0, early]]
    del piece["hold"]
    assert holds.unheld_crossings([piece], 30.0, [round(cut, 4)], seen)[0]["frames"] == early


def _plain_spans(src0, src1, scenes, seen):
    """The rule without a second look at the samples: every sample in the stretch votes, or the one next to it (#400)."""
    cuts = sorted(s for s in scenes if src0 + 0.02 < s < src1 - 0.02)
    bounds, kinds = [src0, *cuts, src1], []
    for a, b in zip(bounds, bounds[1:]):
        votes = [s for s in seen if a <= s["t"] < b]
        if not votes and b < src1:
            votes = [s for s in seen if s["t"] < b][-1:]
        votes = votes or [s for s in seen if s["t"] >= a][:1] or seen[-1:]
        kinds.append(sum(1 for s in votes if s["box"]) >= 0.5 * len(votes))
    return [(a, b) for (a, b), own in zip(zip(bounds, bounds[1:]), kinds) if not own] if cuts and any(kinds) else []


@pytest.mark.parametrize("src0", [3.65, 3.75, 3.85, 3.95, 4.02])
@pytest.mark.parametrize("missed", [3.4, 3.6, 3.8])
def test_a_missed_face_before_a_camera_change_never_freezes_the_speaker(src0, missed):
    """Two angles of one speaker, cut at 4.05 s; the face finder misses one sample. The shot shows the speaker all the same."""
    seen = [dict(s, box=None) if s["t"] == pytest.approx(missed) else s for s in FACES_ON]
    piece = {"src0": src0, "src1": 6.0, "f0": 0, "f1": round((6.0 - src0) * 30)}
    assert holds.mark_holds([piece], 30.0, [4.05], seen) == [] and "hold" not in piece
    assert holds.unheld_crossings([piece], 30.0, [4.05], seen) == []


@pytest.mark.parametrize("edge", ["start", "end"])
def test_a_missed_face_never_holds_a_single_frame_at_the_edge(edge):
    """60 fps, one frame over a camera change; the only sample next to it has no face, all others of the shot do."""
    gone = 4.0 if edge == "end" else 3.8
    seen = [dict(s, box=None) if s["t"] == pytest.approx(gone) else s for s in FACES_ON]
    src0, src1 = (3.99 - 1 / 60, 5.0) if edge == "start" else (3.0, 3.99 + 1 / 60)
    piece = {"src0": src0, "src1": src1, "f0": 0, "f1": round((src1 - src0) * 60)}
    assert holds.mark_holds([piece], 60.0, [3.99], seen) == [] and "hold" not in piece


@pytest.mark.parametrize(
    ("src0", "src1", "fps", "scenes", "missed"),
    [
        (4.41, 7.0, 30.0, [4.9], (4.4, 4.8)),  # a sample just before the piece has no vote
        (3.813, 6.532, 30.0, [4.281], (3.8, 4.0)),
        (4.4, 6.0, 30.0, [4.4167, 4.7667], (4.6,)),  # a second camera change at the very edge of the piece
        (3.1722, 3.772, 60.0, [3.6167, 3.7667], (3.6,)),
    ],
)
def test_missed_faces_around_short_shots_never_freeze_the_speaker(src0, src1, fps, scenes, missed):
    seen = [dict(s, box=None) if any(s["t"] == pytest.approx(m) for m in missed) else s for s in FACES_ON]
    piece = {"src0": src0, "src1": src1, "f0": 0, "f1": round((src1 - src0) * fps)}
    assert holds.mark_holds([piece], fps, scenes, seen) == []


def test_a_shot_with_two_samples_is_too_short_to_be_sure_of():
    """Both are missed; the third lies so close before the camera change that it may show the next shot."""
    seen = [{"t": round(0.135 + k / 5, 3), "box": None if k < 2 else [0.4, 0.1, 0.2, 0.3]} for k in range(12)]
    piece = {"src0": 0.357, "src1": 1.033, "f0": 0, "f1": 20}
    assert holds.mark_holds([piece], 30.0, [0.5558], seen) == []


def test_a_moving_shot_between_samples_is_not_a_still_card(tmp_path, monkeypatch):
    frames = np.full((90, 8, 8), 155, np.uint8)
    frames[10:13] = np.arange(20, 50, 10, dtype=np.uint8)[:, None, None]
    monkeypatch.setattr(holds, "grey_frames", lambda path, first, end, fps: frames[first:end])
    messages = []
    monkeypatch.setattr(holds, "log", messages.append)
    seen = [{"t": i / 5, "box": None if i == 2 else [0.4, 0.1, 0.2, 0.3]} for i in range(15)]
    piece = {"src0": 0.4, "src1": 2.9, "f0": 0, "f1": 75}
    assert holds.mark_holds([piece], 30.0, [], seen, rush=tmp_path / "shot.mkv") == []
    assert "hold" not in piece and len(messages) == 1


def test_a_missed_face_before_the_piece_does_not_let_go_of_a_card():
    seen = [dict(s, box=None) if s["t"] == pytest.approx(4.4) or s["t"] > 4.75 else s for s in FACES_ON]
    piece = {"src0": 4.41, "src1": 7.0, "f0": 0, "f1": 78}
    holds.mark_holds([piece], 30.0, [4.85], seen)
    assert piece["hold"] == [[13, 78]]


@pytest.mark.parametrize(("fps", "speaker", "card"), [(30.0, 1, 5), (25.0, 1, 10), (60.0, 2, 10)])
def test_a_few_frames_of_a_card_after_a_sliver_of_the_speaker_are_held(fps, speaker, card):
    piece = {"src0": 4.0 - speaker / fps, "src1": 4.0 + card / fps, "f0": 0, "f1": speaker + card}
    holds.mark_holds([piece], fps, [4.0], faces((4.0, 10.0)))
    assert piece["hold"] == [[speaker, speaker + card]]


@pytest.mark.parametrize(
    ("shots", "src0", "src1", "want"),
    [([4.0, 6.02, 6.18], 3.96, 7.4, [[1, 103]]), ([5.8, 6.02, 6.29], 5.76, 7.5, [[1, 8], [16, 52]])],
)
def test_a_card_stays_held_when_no_sample_surely_lies_in_the_short_shot_of_the_speaker(shots, src0, src1, want):
    """Speaker, card, speaker for a moment, card. The one sample of the short shot lies just before its end."""
    seen = [dict(s, box=None) if shots[0] <= s["t"] < shots[1] or s["t"] >= shots[2] else s for s in faces((0.0, 0.0))]
    seen += [{"t": 10.0 + k / 5, "box": None} for k in range(10)]
    piece = {"src0": src0, "src1": src1, "f0": 0, "f1": round((src1 - src0) * 30)}
    holds.mark_holds([piece], 30.0, shots, seen)
    held = {k for a, b in piece.get("hold") or [] for k in range(a, b)}
    assert held >= {k for a, b in want for k in range(a + 1, b - 1)}


def test_a_cut_on_half_a_frame_leaves_the_only_frame_of_the_speaker_as_the_still():
    """A 50 fps recording at 25: the card starts exactly on a half. Counted as inside it, the piece would hold nothing."""
    seen = [dict(s, box=None) if s["t"] > 3.85 else s for s in FACES_ON]
    piece = {"src0": 3.8692, "src1": 4.4692, "f0": 0, "f1": 15}
    holds.mark_holds([piece], 25.0, [3.9], seen)
    assert piece["hold"] == [[1, 15]]


def test_no_more_is_held_than_without_the_second_look_unless_the_whole_shot_has_no_face():
    """Every pair of missed samples near a camera change, for pieces that start, end or lie anywhere around it, and for a
    short shot in the middle of a piece. All shots show the speaker, so whatever is held is a mistake."""
    spots = [round(3.2 + k / 5, 1) for k in range(9)]
    for scenes in ([4.05], [4.0], [3.95, 4.55], [3.75, 4.05]):
        for one in range(len(spots)):
            for two in range(one, len(spots)):
                gone = {spots[one], spots[two]}
                seen = [dict(s, box=None) if round(s["t"], 1) in gone else s for s in FACES_ON]
                for src0 in (3.05, 3.41, 3.61, 3.81, 3.97, 4.02):
                    for src1 in (4.09, 4.3, 4.85, 6.0):
                        frames = round((src1 - src0) * 30)
                        piece = {"src0": src0, "src1": src1, "f0": 0, "f1": frames}
                        holds.mark_holds([piece], 30.0, scenes, seen)
                        new = {k for a, b in piece.get("hold") or [] for k in range(a, b)}
                        spans = [(a - 0.5 / 30, b + 0.5 / 30, "") for a, b in _plain_spans(src0, src1, scenes, seen)]
                        old = {k for a, b in holds.piece_holds(src0, frames + 9, 30.0, spans) for k in range(a, b)}
                        assert new <= old, (scenes, gone, src0, src1, sorted(new - old))


@pytest.mark.parametrize("off", [-0.0005, 0.0005])
def test_a_time_rounded_to_a_millisecond_leaves_no_card_frame(off):
    """The person, then the card, start on a half between two output frames; the recording's own clock may round either way."""
    half = 4.0 + 0.5 / 30
    assert holds.piece_holds(3.9, 60, 30.0, [(3.9, half + off, "no presenter")]) == [[0, 4]]
    assert holds.piece_holds(3.9, 60, 30.0, [(half + off, 6.0, "no presenter")]) == [[3, 60]]


def test_a_face_sample_from_before_the_take_counts():
    """The recording starts before the Take does; the last sample that surely shows the card lies there."""
    seen = [{"t": round(k / 5 - 0.51, 2), "box": None if k < 3 else [0.4, 0.1, 0.2, 0.3]} for k in range(13)]
    piece = {"src0": 0.095, "src1": 1.5, "f0": 0, "f1": 42}
    holds.mark_holds([piece], 30.0, [0.157], seen, offset=0.51)
    assert piece.get("hold") and piece["hold"][0][0] == 0


def test_a_start_on_the_scene_or_less_than_half_a_frame_before_it_is_not_held():
    for early in (0.0, 0.3, -0.4):
        piece = {"src0": 4.0 - early / 60, "src1": 6.0, "f0": 0, "f1": 120}
        assert holds.mark_holds([piece], 60.0, [4.0], faces((0.0, 3.99))) == [] and "hold" not in piece


@ffmpeg_only
@pytest.mark.parametrize(
    ("rate", "fps"), [(60, 30), (50, 25), (60, 24), (24, 30), (25, 30), (60000 / 1001, 30000 / 1001), (30, 30)]
)
def test_no_frame_of_a_card_is_read_at_another_output_rate(tmp_path, rate, fps):
    """What the decoder really shows, for pieces that start or end anywhere near the edge of a card. Its rate filter
    rounds a half up; an odd frame of a 60 fps recording lies on a half at 30."""
    from rushes.engines.matte import decode_range
    from rushes.media import fps_rational

    n = 150
    y = np.repeat(np.arange(n, dtype=np.uint8) + 60, 32 * 32).tobytes()
    clip = tmp_path / "count.mkv"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "32x32", "-r", str(fps_rational(rate))]
    subprocess.run([*cmd, "-i", "-", "-c:v", "ffv1", str(clip)], input=y, check=True)
    grey = lambda end, at: [int(f[16, 16, 0]) for f in decode_range(clip, 0, end, at, tail_clone=0)]  # noqa: E731
    number = {code: i for i, code in enumerate(grey(n, rate))}
    assert len(number) == n
    of = [number[code] for code in grey(int(n / rate * fps), fps)]  # the recording's frame behind each output frame
    seen = [{"t": t / 5, "box": [0.4, 0.1, 0.2, 0.3]} for t in range(35)]
    leaks = []
    for card in range(45, 57):  # the first frame of the person, or of the card at the end
        t = round(card / rate, 4)  # as analysis.json keeps it
        for step in range(-6, 13):
            early, frames = step / 2 / rate, round(0.6 * fps)
            for at_start in (True, False):
                src0 = card / rate - early if at_start else card / rate + early - 0.6
                piece = {"src0": round(src0, 4), "src1": round(src0 + 0.6, 4), "f0": 0, "f1": frames}
                gone = [dict(s, box=None) if (s["t"] < t) == at_start else s for s in seen]
                holds.mark_holds([piece], fps, [t], gone)
                first = max(0, round(piece["src0"] * fps))
                shows = [of[min(first + k, len(of) - 1)] for k in holds.donors(frames, piece.get("hold") or [])]
                if any((s < card) == at_start for s in shows):
                    leaks.append((card, at_start, step / 2))
                held = sum(b - a for a, b in piece.get("hold") or [])
                assert held <= max(0, early * fps) + 2, (card, at_start, step / 2)  # and no more is held than needed
                if step == 2 and at_start == bool(card % 2) and piece.get("hold"):  # as the stages read it: with a seek
                    want = holds.donors(frames, piece["hold"])
                    a, b = want[0], want[-1] + 1
                    read = [number[int(f[16, 16, 0])] for f in decode_range(clip, first + a, first + b, fps)]
                    assert all((read[k - a] < card) != at_start for k in want), (card, at_start)
    assert not leaks, (len(leaks), leaks[:10])


def test_split_holds_the_last_frame_before_and_the_first_after_at_the_start():
    assert holds.split(100, 10, [[3, 6]]) == [(0, 100, 3, False), (3, 102, 3, True), (6, 106, 4, False)]
    assert holds.split(100, 10, [[0, 4]]) == [(0, 104, 4, True), (4, 104, 6, False)]


def test_mark_holds_sets_the_hold_and_qa_passes_only_with_it():
    fps = 30.0
    p = {"rush": "main", "src0": 2.0, "src1": 6.0, "out0": 0.0, "out1": 4.0, "f0": 0, "f1": 120}
    fc = faces((5.0, 10.0))
    assert holds.unheld_crossings([dict(p)], fps, [5.0], fc) == [{"piece": 0, "cuts": [5.0], "frames": 30}]
    pieces = [dict(p)]
    made = holds.mark_holds(pieces, fps, [5.0], fc)
    assert pieces[0]["hold"] == [[90, 120]] and made[0]["frames"] == 30 and made[0]["reasons"] == ["no presenter"]
    assert holds.unheld_crossings(pieces, fps, [5.0], fc) == []
    assert from_dicts(pieces, fps)[0].hold == ((90, 120),)


def test_render_window_sources_keep_a_held_still_when_sliced():
    runs = held_runs(10, "m.mkv", 0, 10, ((4, 10),))
    assert [(at, s.start, s.frames, s.hold) for at, s in runs] == [(10, 0, 4, False), (14, 3, 6, True)]
    got = WindowSources.runs(SimpleNamespace(base=runs), "base", 12, 19)  # a window boundary inside the piece
    assert [(s.start, s.frames, s.hold) for s in got] == [(2, 2, False), (3, 5, True)]


def test_run_chain_hold_trims_one_frame_and_clones_it():
    g = run_chain("0:v", 50, 8, 30.0, "o", hold=True)
    assert "trim=start_pts=50:end_pts=51" in g and "tpad=stop_mode=clone:stop=7" in g


def test_fast_path_piece_starts_split_only_the_main_rush():
    p = Piece("main", 1.0, 2.0, 0.0, 1.0, 0, 30, ((10, 30),))
    assert piece_starts([p], 30.0) == [(30, 10, False), (39, 20, True)]
    assert piece_starts([p], 30.0, holds=False) == [(30, 30)]


@ffmpeg_only
def test_cut_chain_shows_a_still_and_no_foreign_frames(tmp_path):
    # a luma ramp (frame n has luma 16 + 4n): piece frames 3-5 are "another shot" and must show frame 2 instead
    src = tmp_path / "ramp.mkv"
    graph = "nullsrc=s=64x36:r=30,geq=lum='min(16+N*4\\,250)':cb=128:cr=128"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", graph, "-t", "2", "-c:v", "ffv1", "-pix_fmt", "yuv420p", str(src)],
        check=True,
    )
    p = Piece("main", 20 / 30, 30 / 30, 0.0, 10 / 30, 0, 10, ((3, 6),))
    g = cut_chain("0:v", piece_starts([p], 30.0), 30.0, "o", "m")
    raw = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(src),
            "-filter_complex",
            g,
            "-map",
            "[o]",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 36, 64).mean(axis=(1, 2))
    assert len(frames) == 10
    src_luma = [(4 * n) * 255 / 219 for n in (20, 21, 22, 22, 22, 22, 26, 27, 28, 29)]  # limited -> full range
    assert np.allclose(frames, src_luma, atol=2)


def test_decisions_record_replaces_by_id(tmp_path):
    decisions.record(tmp_path, {"id": "hold:a", "frames": 1})
    decisions.record(tmp_path, {"id": "hold:b", "frames": 2})
    decisions.record(tmp_path, {"id": "hold:a", "frames": 3})
    doc = json.loads((tmp_path / "decisions.json").read_text())
    assert doc["schema"] == "rushes.decisions/1"
    assert [(d["id"], d["frames"]) for d in doc["decisions"]] == [("hold:b", 2), ("hold:a", 3)]


def test_render_source_default_is_not_held():
    assert Source("x", 0, 1).hold is False


def test_overshoot_survives_edl_round_trip():
    from rushes.stages.captions import output_words

    words = words_of([("Hello.", 1.5, 2.0)])
    pieces = [dict(src0=1.0, src1=1.7, out0=0.0, out1=0.7)]
    env = env_of(3, [(1.5, 1.68)])
    heard = voiced_words(pieces, words, [1.704], env, edges.floor_db(env), 1 / 30)
    assert heard[0]["t1"] == 1.7 and words[0]["t1"] == 2.0
    assert output_words(words, json.loads(json.dumps(pieces))) == [[0.5, 0.7, "Hello."]]


@pytest.mark.parametrize("indexed", [True, False])
def test_overshot_word_survives_output_mapping(indexed):
    from rushes.timeline import words_in_pieces

    words = words_of([("stay", 1.5, 2.0)])
    if not indexed:
        del words[0]["i"]
    env = env_of(4, [(1.5, 1.64)])
    pieces = [dict(src0=1, src1=1.65, out0=0, out1=0.65)]
    heard = voiced_words(pieces, words, [1.66], env, edges.floor_db(env), 1 / 30)
    assert heard[0]["t1"] == 1.65 and words[0]["t1"] == 2
    assert words_in_pieces(words, from_dicts(pieces)) == [[0.5, 0.65, "stay"]]


# ------------------------------------------------------------------ #690: a held picture under speech


def test_frozen_speech_runs_flags_a_still_under_words_and_skips_authored_stills():
    words = [(91.0, 93.5), (95.0, 96.0)]
    freezes = [(91.29, 92.86), (95.2, 95.4), (100.0, 102.0)]
    # a 1.57 s still under speech is reported; 0.2 s is below the limit; 100-102 s has no speech
    assert holds.frozen_speech_runs(freezes, words, [], 0.5) == [(91.29, 92.86)]
    # a freeze a B-roll / end card covers (the edit asked for a picture that stands still) is not a fault
    assert holds.frozen_speech_runs(freezes, words, [(91.0, 93.0)], 0.5) == []
    # the part left outside the exempt span counts
    assert holds.frozen_speech_runs(freezes, words, [(91.0, 92.0)], 0.5) == [(92.0, 92.86)]
    assert holds.frozen_speech_runs(freezes, words, [], 0) == []  # 0 = do not check


def test_qa_frozen_under_speech_gate_fails_the_690_master_and_passes_with_b_roll(monkeypatch):
    # the #690 master: a 49-frame hold from 91.29 s under speech; freezedetect prints it, the gate must fail
    from rushes.stages import qa as qa_mod

    stderr = "freeze_start: 91.2912\nfreeze_duration: 1.568233\nfreeze_end: 92.8594\n"
    monkeypatch.setattr(qa_mod, "detect_runs", lambda *a, **k: stderr)
    monkeypatch.setattr(qa_mod, "_qa_gray_frames", lambda *a, **k: None)
    monkeypatch.setattr(qa_mod, "insert_picture_gates", lambda *a, **k: None)
    broll: dict = {}
    # the camera fills the frame over edit frames 2600-2900 (86.8-96.8 s): a single-camera take, as in #690
    arts = {"work/broll.json": broll, "work/layout.json": {"appearances": [{"body": [2600, 2900]}]}}

    def make():
        return SimpleNamespace(
            Q={"max_black": 0.5, "max_freeze": 0.0, "max_freeze_speech_s": 0.5},
            master="m.mp4",
            duration=499.3,
            fps=29.97,
            edl={"master_offset_s": 0.5},
            master_json={},
            speech_words=[[90.0, 91.5, "a"], [91.6, 93.0, "b"]],
            gates={},
            info={},
            art=lambda path, *a, **k: arts.get(path),
        )

    r = make()
    qa_mod.picture_detector_gates(r)
    assert r.gates["frozen_under_speech"] is False
    assert r.gates["no_black"] is True and "no_freeze" not in r.gates
    assert r.info["frozen_under_speech"][0]["frames"] == 47
    monkeypatch.setattr(qa_mod, "_camera_moves", lambda *args: pytest.fail("decoded an exempt run"))
    broll["spans"] = [{"out0": 90.0, "out1": 94.0}]  # edit time 90-94 s = master 90.5-94.5 s covers it
    r = make()
    qa_mod.picture_detector_gates(r)
    assert r.gates["frozen_under_speech"] is True
    # a screen recording standing still under speech is normal: no camera shot there, nothing to fail
    broll.pop("spans")
    arts["work/layout.json"] = {"appearances": [{"body": [0, 600]}]}
    arts["work/ingest.json"] = {"main": "screen.mp4", "cam": "cam.mp4"}
    r = make()
    qa_mod.picture_detector_gates(r)
    assert r.gates["frozen_under_speech"] is True


def test_a_still_screen_with_a_face_in_its_corner_is_not_a_frozen_camera():
    """One recording of both: a camera shot, then a screen with the speaker small in the corner (a face all along)."""
    from rushes.stages.qa import _camera_picture_spans

    def piece(a: float) -> dict:
        return {"rush": "main", "src0": a, "src1": a + 10, "out0": a, "out1": a + 10, "f0": int(a * 30), "f1": int(a * 30) + 300}

    faces = [{"t": t, "box": [0, 0, 0.2, 0.2]} for t in range(20)]
    arts = {"work/analysis.json": {"rushes": {"main": {"face_engine": "test", "faces": faces}}}}
    r = SimpleNamespace(fps=30.0, edl={"pieces": [piece(0), piece(10)]}, art=lambda path, *a: arts.get(path, {}))
    assert _camera_picture_spans(r, 0.0) == [(0.0, 20.0)]
    arts["work/screen.json"] = {
        "decisions": [{"source": "camera", "f0": 0, "f1": 300}, {"source": "screen", "f0": 300, "f1": 600}]
    }
    assert _camera_picture_spans(r, 0.0) == [(0.0, 10.0)]


def test_frozen_speech_runs_counts_only_the_camera_picture():
    words = [(10.0, 20.0)]
    freezes = [(11.0, 15.0)]
    assert holds.frozen_speech_runs(freezes, words, [], 0.5, within=[]) == []  # all screen: never a fault
    assert holds.frozen_speech_runs(freezes, words, [], 0.5, within=[(14.0, 30.0)]) == [(14.0, 15.0)]
    assert holds.frozen_speech_runs(freezes, words, [], 0.5, within=[(14.8, 30.0)]) == []  # 0.2 s on camera
    assert holds.frozen_speech_runs(freezes, words, [], 0.5, within=[(11.0, 11.4), (11.5, 11.9)]) == []
    assert holds.frozen_speech_runs(freezes, words, [], 0.5) == [(11.0, 15.0)]  # no camera map: whole picture


@ffmpeg_only
@pytest.mark.parametrize("bodies", [[[0, 60]], [[0, 30], [30, 60]]])
def test_frozen_speech_across_camera_pieces(tmp_path, bodies):
    """One continuous camera freeze, even if neither piece alone reaches the speech threshold."""
    from rushes.stages.qa import picture_detector_gates

    master = tmp_path / "freeze.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=30:duration=2",
            "-vf",
            "geq=lum='if(between(N,18,41),90,32+3*N)':cb=128:cr=128",
            "-frames:v",
            "60",
            "-c:v",
            "ffv1",
            str(master),
        ],
        check=True,
    )
    layout = {"appearances": [{"body": body} for body in bodies]}
    r = SimpleNamespace(
        Q={"max_black": 0.5, "max_freeze": 0.0, "max_freeze_speech_s": 0.5},
        master=master,
        duration=2,
        fps=30,
        edl={"runtime": 2},
        master_json={},
        speech_words=[[0.6, 1.4, "speech"]],
        gates={},
        info={},
        art=lambda path, *a: layout if path == "work/layout.json" else {},
    )
    picture_detector_gates(r)
    assert r.gates["frozen_under_speech"] is False
    assert r.info["frozen_under_speech"] == [{"start": 0.6, "end": 1.4, "frames": 24}]


def test_local_motion_ignores_grain_and_compression_steps():
    rng = np.random.default_rng(690)
    frames = rng.integers(105, 136, (10, 540, 960), dtype=np.uint8)
    frames[4:, 80:100, 260:280] += 8
    assert not holds.local_motion(frames)
    frames[::2, 160:180, 460:480] += 18
    assert holds.local_motion(frames)


@ffmpeg_only
@pytest.mark.parametrize("mouth_moves", [False, True])
def test_caption_change_under_speech(tmp_path, mouth_moves):
    from rushes.stages.qa import picture_detector_gates

    # A small changing glyph in a raised caption. Either change is too local for freezedetect.
    master = tmp_path / "caption.mkv"
    frames = np.full((24, 540, 960), 100, np.uint8)
    frames[::2, 120:140, 320:340] = 235
    if mouth_moves:
        frames[::2, 200:220, 440:460] = 125
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-s",
            "960x540",
            "-r",
            "30",
            "-i",
            "-",
            "-c:v",
            "ffv1",
            str(master),
        ],
        input=frames.tobytes(),
        check=True,
    )
    arts = {
        "work/layout.json": {"appearances": [{"body": [0, 24]}]},
        "work/captions.json": {"placement": {"cues": [{"t0": 0, "t1": 0.8, "box": [0.3, 0.2, 0.4, 0.1]}]}},
    }
    r = SimpleNamespace(
        Q={"max_black": 0.5, "max_freeze": 0.5, "max_freeze_speech_s": 0.5},
        master=master,
        duration=0.8,
        fps=30,
        edl={},
        master_json={"captions_burned": True},
        speech_words=[[0, 0.8, "speech"]],
        gates={},
        info={},
        art=lambda path, *a: arts.get(path),
    )
    picture_detector_gates(r)
    assert not r.gates["no_freeze"]
    assert r.gates["frozen_under_speech"] is mouth_moves


def test_edge_pictures_are_read_together_and_fail_apart(monkeypatch, tmp_path):
    """Every edge is read once and at the same time. One that cannot be read keeps the stored times of its piece only."""
    together, asked = threading.Barrier(4, timeout=20), []
    frames = np.full((400, 90, 160), 200, np.uint8)
    frames[103:] = 40

    def read(path, first, end, fps):
        asked.append((first, end))
        together.wait()
        if first > 250:
            raise OSError("No pictures at this cut.")
        return frames[first:end]

    monkeypatch.setattr(holds, "grey_frames", read)
    monkeypatch.setattr(holds, "thread_count", lambda: 4)
    pieces = [dict(src0=a / 30, src1=b / 30, f0=0, f1=b - a) for a, b in ((20, 100), (280, 340))]
    near = holds._edge_pictures(tmp_path / "shot.mkv", pieces, 30.0, 0.0, FACES_ON)
    assert sorted(asked) == [(5, 35), (85, 115), (265, 295), (325, 355)]
    assert holds._edge_cuts(near, 20, 100, 30.0, 0.0, FACES_ON)[0] == [103 / 30]
    with pytest.raises(OSError):
        holds._edge_cuts(near, 280, 340, 30.0, 0.0, FACES_ON)
