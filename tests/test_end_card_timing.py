"""The end card waits for the last word, sounds stay off the dialogue, a sting is measured in master time (#198, #90)."""

from __future__ import annotations

import subprocess

import numpy as np
import pytest

from rushes.audio import soundscape as ss
from rushes.render.windows import split_range, split_windows
from rushes.stages.graphics import END_RELEASE_S, end_card_window
from rushes.stages.qa import end_card_speech_check, sfx_speech_check

from .test_edges import _cut_ctx


def has_ffmpeg() -> bool:
    try:
        return subprocess.run(["ffmpeg", "-version"], capture_output=True).returncode == 0
    except OSError:
        return False


# the NASA benchmark's ending: the last sentence runs to 54.685 s, the edit ends 0.24 s later at a scene change
LAST = [[51.845, 52.0, "that"], [52.045, 52.15, "are"], [54.025, 54.3, "climate"], [54.405, 54.685, "change."]]


def test_the_end_card_starts_after_the_tail_beat_and_runs_over_the_held_picture():
    edl = {"runtime": 54.9213, "tail_pad_s": 3.4701, "end_card_at": 55.3853}
    end, start = end_card_window(edl, LAST)
    assert start == pytest.approx(55.3853) and end == pytest.approx(58.3914)
    ok, info = end_card_speech_check([{"kind": "end-card", "out0": start, "out1": end}], LAST)
    assert ok and info["gap_ms"] == pytest.approx(700.3, abs=0.1)
    # without the cut's tail beat: a short release after the last word
    end, start = end_card_window({"runtime": 60.0}, LAST)
    assert (start, end) == (pytest.approx(54.685 + END_RELEASE_S), 60.0)


def test_the_gate_fails_an_end_card_over_the_last_sentence():
    # the 4/10 master: a 3 s card from 51.92 s, with the speaker's last nine words under it
    ok, info = end_card_speech_check([{"kind": "end-card", "out0": 51.9185, "out1": 54.9215}], LAST)
    assert ok is False and [w["text"] for w in info["under"]] == ["that", "are", "climate", "change."]
    # starting within the release after the last word also fails; no end card or no words: no gate
    assert end_card_speech_check([{"kind": "end-card", "out0": 54.7, "out1": 57.0}], LAST)[0] is False
    assert end_card_speech_check([{"kind": "stat-card", "out0": 1.0, "out1": 2.0}], LAST) == (None, {})
    assert end_card_speech_check([{"kind": "end-card", "out0": 1.0, "out1": 2.0}], []) == (None, {})


def test_the_cut_reserves_the_end_cards_hold_after_the_tail_beat(tmp_path):
    from rushes.stages.cut import build_edl, end_card_hold

    spec = [("Hello", 2.0, 2.4), ("there", 2.5, 2.9), ("everyone.", 3.0, 3.6), ("We're", 3.64, 3.9), ("seeing", 4.0, 4.4)]
    ctx = _cut_ctx(tmp_path, spec, [(2.0, 4.4)], 10.0)
    assert end_card_hold(ctx) == 0.0  # graphics off: nothing reserved
    plain = build_edl(ctx)
    assert "end_card_at" not in plain
    ctx.profile.values["graphics.enabled"] = True
    ctx.profile.values["graphics.end_card"] = {"template": "end-card/clean", "title": "Thanks", "subtitle": ""}
    assert end_card_hold(ctx) == 3.0  # end-card/clean hold.min
    edl = build_edl(ctx)
    tail_beat = float(ctx.p("cut.tail"))
    last_out = edl["runtime"] - edl["tail_s"]
    assert edl["end_card_at"] == pytest.approx(last_out + tail_beat, abs=1e-3)
    end, start = end_card_window(edl, [[last_out - 0.3, last_out, "everyone."]])
    assert end - start >= 3.0 - 1e-6  # the card holds hold.min, all of it after the tail beat
    assert edl["tail_pad_s"] > plain["tail_pad_s"] and edl["master_tail_s"] == pytest.approx(edl["tail_pad_s"])


def test_the_cut_reserves_the_end_screens_hold_and_graphics_uses_it(tmp_path):
    """#273 on #254: a YouTube end screen gets the same reserved window as the end card, for its own ``hold`` (clamped
    to YouTube's 5-20 s), so it starts after the tail beat and runs on over the held last picture."""
    from rushes.stages.cut import build_edl, end_card_hold

    spec = [("Hello", 2.0, 2.4), ("there", 2.5, 2.9), ("everyone.", 3.0, 3.6), ("We're", 3.64, 3.9), ("seeing", 4.0, 4.4)]
    ctx = _cut_ctx(tmp_path, spec, [(2.0, 4.4)], 10.0)
    ctx.profile.values["graphics.enabled"] = True
    screen = {"layout": "video+subscribe", "side": "auto", "hold": 8.0, "title": "", "subtitle": "", "background": "auto"}
    ctx.profile.values["graphics.end_screen"] = screen
    assert end_card_hold(ctx) == 8.0
    ctx.profile.values["graphics.end_screen"] = screen | {"hold": 30.0}
    assert end_card_hold(ctx) == 20.0  # YouTube's longest end screen
    ctx.profile.values["graphics.end_screen"] = screen | {"hold": 1.0}
    assert end_card_hold(ctx) == 5.0  # and its shortest
    ctx.profile.values["graphics.end_screen"] = screen
    edl = build_edl(ctx)
    last_out = edl["runtime"] - edl["tail_s"]
    end, start = end_card_window(edl, [[last_out - 0.3, last_out, "everyone."]])
    assert start == pytest.approx(edl["end_card_at"]) and end - start >= 8.0 - 1e-6


@pytest.mark.parametrize("lead_pad", [True, False])
def test_a_signed_off_edit_without_lead_pad_still_holds_the_end_card_after_the_speech(tmp_path, lead_pad):
    """Review F1 (#254): with review.signoff on and cut.lead_pad off the cut still reserves the end card's hold.min,
    so graphics starts the 3 s card at end_card_at instead of moving it back over the last words."""
    from rushes.stages.cut import build_edl
    from rushes.stages.graphics import _cues

    spec = [("Hello", 2.0, 2.4), ("there", 2.5, 2.9), ("everyone.", 3.0, 3.6), ("We're", 3.64, 3.9), ("seeing", 4.0, 4.4)]
    ctx = _cut_ctx(tmp_path, spec, [(2.0, 4.4)], 10.0)
    ctx.profile.values |= {
        "graphics.enabled": True,
        "graphics.end_card": {"template": "end-card/clean", "title": "Thanks", "subtitle": ""},
        "review.signoff": True,
        "cut.lead_pad": lead_pad,
    }
    edl = build_edl(ctx)
    end, start = end_card_window(edl, [])
    assert start == pytest.approx(edl["end_card_at"]) and end - start >= 3.0 - 1e-6, edl
    cues, skipped = _cues(ctx)
    [card] = [c for c in cues if c["kind"] == "end-card"]
    assert card["out0"] >= edl["end_card_at"] - 1e-3 and card["out1"] - card["out0"] >= 3.0 - 1e-3, (card, skipped)
    last_out = edl["runtime"] - edl["tail_s"]
    ok, info = end_card_speech_check([card], [[last_out - 0.4, last_out, "seeing"]])
    assert ok, info


def test_split_range_covers_only_the_held_tail():
    card = {"id": "end", "out0": 9.5, "out1": 12.0, "z": 20}
    gone = {"id": "early", "out0": 1.0, "out1": 2.0}
    ws = split_range(300, 360, 30.0, [card, gone])
    assert [(w.f0, w.f1, w.overlays) for w in ws] == [(300, 360, ("end",))]
    late = {**card, "out0": 10.5}  # a card that starts inside the hold
    assert [(w.f0, w.f1, w.overlays) for w in split_range(300, 360, 30.0, [late])] == [(300, 315, ()), (315, 360, ("end",))]
    assert split_range(10, 10, 30.0, [card]) == []
    assert [(w.f0, w.f1) for w in split_windows(10.0, 30.0, [card])] == [(0, 285), (285, 300)]  # unchanged inside the edit


def _sweep(sr: int = 48000) -> np.ndarray:
    n = round(0.45 * sr)
    y = np.sin(np.linspace(0, 400, n)) * np.hanning(n)  # a 0.45 s whoosh peaking in its middle
    return y.astype(np.float32)


def test_a_sound_moves_into_a_nearby_pause_or_is_dropped():
    sr, y = 48000, _sweep()
    sounds = {"w": y}
    words = [(1.0, 2.0), (2.9, 4.0), (4.2, 5.0)]  # pauses 2.0-2.9 and 4.0-4.2
    e = {"kind": "graphic", "t": 2.3, "ref": "a", "asset": "w"}
    kept, dropped = ss.clear_of_speech([e], sounds, sr, words, 10.0)
    a, b = ss.sfx_span(kept[0]["t"], y, sr)
    assert not dropped and a >= 2.0 + ss.SFX_SPEECH_GUARD_S - 1e-9 and b <= 2.9 - ss.SFX_SPEECH_GUARD_S + 1e-9
    assert abs(kept[0]["t"] - 2.3) <= ss.SFX_SLIDE_S + 1e-9
    on = {**e, "t": 4.1, "ref": "b"}  # a 0.2 s pause cannot hold a 0.45 s sound
    far = {**e, "t": 6.0, "ref": "c"}  # after the speech: stays where it is
    edge = {**e, "t": 0.0, "ref": "d"}  # its pre-roll would start before the edit
    kept, dropped = ss.clear_of_speech([on, far, edge], sounds, sr, words, 10.0)
    assert [k["ref"] for k in kept] == ["c"] and "moved_s" not in kept[0]
    reasons = {d["ref"]: d["reason"] for d in dropped}
    assert "speech" in reasons["b"] and "outside the edit" in reasons["d"]
    ok, info = sfx_speech_check([{**e, "span": [3.5, 3.9]}, {**far, "span": list(ss.sfx_span(6.0, y, sr))}], [[2.9, 4.0, "word"]])
    assert ok is False and info["on_speech"][0]["word"] == "word"
    assert sfx_speech_check([{**far, "span": [6.0, 6.4]}], [[2.9, 4.0, "word"]])[0] is True
    assert sfx_speech_check([{**far}], [[2.9, 4.0, "word"]]) == (None, {})


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_an_end_card_keeps_playing_over_the_held_last_picture(tmp_path):
    from rushes.hardware import mezzanine_encoder
    from rushes.media import count_frames
    from rushes.render.compose import Source, WindowSources
    from rushes.render.windows import Window
    from rushes.stages.render import _tail_pad

    def ff(*a):
        subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, a)], check=True, capture_output=True)

    base, card = tmp_path / "base.mkv", tmp_path / "card.mov"
    ff("-f", "lavfi", "-i", "color=c=gray:s=320x180:r=30:d=2", "-c:v", "ffv1", base)
    # the card: white, 30 frames, starting in the last 10 frames of the edit and running 20 frames into the hold
    ff("-f", "lavfi", "-i", "color=c=white:s=320x180:r=30:d=1", "-c:v", "ffv1", card)
    ov = {
        "id": "end",
        "kind": "graphic",
        "out0": 50 / 30,
        "out1": 80 / 30,
        "box": {"x": 0, "y": 0, "w": 1, "h": 1},
        "clip": str(card),
        "z": 20,
    }
    src = WindowSources(30.0, "30", 320, 180, "yuv420p", [(0, Source(str(base), 0, 60))], {"end": ov})
    enc = mezzanine_encoder("ffv1", "yuv420p")
    wl = Window(50 / 30, 2.0, 50, 60, ("end",))
    parts, seen = _tail_pad(wl, 30, src, [ov], enc, tmp_path / "one.mkv", tmp_path / "hold.mkv")
    assert seen == {"end"}
    assert [n for _p, n in parts] == [20, 10]  # the card's 20 frames over the hold, then the held picture alone
    assert all(count_frames(p) == n for p, n in parts)

    def mean(p):
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(p), "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True
        ).stdout
        return np.frombuffer(raw, np.uint8).reshape(-1, 180, 320).mean(axis=(1, 2))

    assert mean(parts[0][0]).min() > 230  # the card, on every frame of its part of the hold
    assert mean(parts[1][0]).max() < 150  # the held last picture, without the card baked in
    # no overlay runs past the edit: one held frame, as before
    plain, seen = _tail_pad(wl, 30, src, [{**ov, "out1": 2.0}], enc, tmp_path / "one2.mkv", tmp_path / "hold2.mkv")
    assert [(p.name, n) for p, n in plain] == [("hold2.mkv", 30)] and not seen
