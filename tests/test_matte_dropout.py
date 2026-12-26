"""Subject dropouts (`rushes.picture.dropout`): a part of the subject that leaves the matte while the camera shows it."""

from __future__ import annotations

import numpy as np
import pytest

from rushes.engines.matte import MatteReq, decode_range, read_alpha, run_matte, write_rgb
from rushes.picture import dropout

H, W, N, FPS = 180, 320, 40, 30.0
LOST = (20, 21)
SKIN, SHIRT = (200, 140, 110), (70, 80, 120)


def _room(shift: int = 0) -> np.ndarray:
    """A textured room: a bright window, a dark frame, a wall, and speckle."""
    y, x = np.mgrid[:H, :W]
    x = x + shift
    room = np.stack([170 + 20 * np.sin(x / 9), 175 + 15 * np.sin(y / 7), 185 + 10 * np.cos((x + y) / 11)], -1)
    room[(x % 110) < 8] = (60, 50, 45)
    return room


def _shot(hand=True, camera=0, behind=(), speed=9):
    """``N`` pictures and true mattes: a seated body, and a hand that sweeps down the picture by about half its own
    size per frame. On ``behind`` frames the hand is out of sight. ``camera``: pixels the camera pans per frame."""
    y, x = np.mgrid[:H, :W]
    body = ((x - 120) / 55) ** 2 + ((y - 190) / 120) ** 2 <= 1
    noise = np.random.default_rng(0)
    pictures, mattes = [], []
    for i in range(N):
        picture = _room(camera * i)
        picture[body] = SHIRT
        subject = body.copy()
        if hand and i not in behind:
            cy = np.clip(40 + speed * (i - 16), 40, 130)
            arm = (np.abs(y - cy - 4) <= 7) & (x >= 120) & (x <= 215)
            palm = ((x - 222) / 17) ** 2 + ((y - cy) / 20) ** 2 <= 1
            picture[arm & ~body] = SHIRT
            picture[palm] = SKIN
            subject |= arm | palm
        pictures.append(np.clip(picture + noise.normal(0, 2, picture.shape), 0, 255).astype(np.uint8))
        mattes.append(subject.astype(np.float32))
    return pictures, mattes


def _drop_hand(mattes, frames=LOST):
    """The mattes as a network that rejects the moving hand gives them on ``frames``."""
    x = np.mgrid[:H, :W][1]
    return [np.where(x > 190, 0.0, m).astype(np.float32) if i in frames else m for i, m in enumerate(mattes)]


def _scan(mattes, pictures):
    asked = []

    def get(a, b):
        asked.append((a, b))
        return pictures[a:b]

    return (*dropout.scan(mattes, get), asked)


@pytest.mark.parametrize("frames", [(20,), (20, 21), (19, 20, 21)])
def test_a_fast_hand_dropped_for_a_few_frames_is_found_on_exactly_those_frames(frames):
    pictures, mattes = _shot()
    found, unmeasured, _ = _scan(_drop_hand(mattes, frames), pictures)
    assert [d["frame"] for d in found] == list(frames) and unmeasured == 0


def test_a_large_doubted_patch_does_not_hide_a_lost_hand():
    pictures, mattes = _shot()
    lost = _drop_hand(mattes)
    patch = np.s_[105:160, 96:144]
    for i, alpha in enumerate(lost):
        alpha[patch] = 0.39 if i in LOST else 0.65
    repairs = {}
    dropout.scan(lost, lambda a, b: pictures[a:b], repairs)
    assert sorted(repairs) == list(LOST)
    for i in LOST:
        assert not repairs[i][patch].any()
        assert repairs[i][:, 200:].max() == 1


def test_the_same_motion_with_a_correct_matte_is_clean_and_decodes_nothing():
    pictures, mattes = _shot()
    assert _scan(mattes, pictures) == ([], 0, [])


def test_a_hand_that_really_goes_away_for_two_frames_is_not_a_dropout():
    """The subject shrinks and grows back exactly as in a dropout, but the camera shows the room where the hand was."""
    pictures, mattes = _shot(behind=LOST)
    found, unmeasured, asked = _scan(mattes, pictures)
    assert asked and found == [] and unmeasured == 0


def test_a_resting_hand_that_drops_out_is_found_without_any_view_of_the_background_behind_it():
    pictures, mattes = _shot(speed=0)
    found, _, _ = _scan(_drop_hand(mattes), pictures)
    assert [d["frame"] for d in found] == list(LOST)


def test_on_a_moving_camera_a_fast_hand_is_reported_as_not_judged():
    pictures, mattes = _shot(camera=12)
    repairs = {}
    found, unmeasured = dropout.scan(_drop_hand(mattes), lambda a, b: pictures[a:b], repairs)
    assert found == [] and unmeasured == len(LOST)
    assert repairs == {}


def test_recovered_puts_the_hand_back_and_leaves_every_other_frame_alone():
    pictures, mattes = _shot()
    lost = _drop_hand(mattes)
    low = [np.rint(m * 65535).astype("<u2") for m in lost]
    noted, alive, most = [], 0, 0

    def source():
        nonlocal alive, most
        for item in zip(low, pictures):
            alive += 1
            most = max(most, alive)
            yield item

    out = []
    for alpha, picture in dropout.recovered(source(), lambda i, d: noted.append(i)):
        assert picture is pictures[len(out)]
        alive -= 1
        out.append(alpha)
    assert tuple(noted) == LOST and len(out) == N
    assert most <= dropout.REACH + 1  # the full-size frames that wait for the check
    for i, (got, truth) in enumerate(zip(out, mattes)):
        if i not in LOST:
            assert got is low[i]
            continue
        on, true = got >= 32768, truth >= 0.5
        hand = true & (lost[i] < 0.5)
        assert np.count_nonzero(on & hand) >= 0.95 * np.count_nonzero(hand)
        assert np.count_nonzero(on & ~true) <= 0.1 * np.count_nonzero(hand)
    assert _scan([a.astype(np.float32) / 65535 for a in out], pictures)[0] == []


@pytest.mark.parametrize("stride", [1, 2])
def test_the_matte_pipeline_restores_a_hand_the_model_rejects_at_every_stride(tmp_path, stride):
    """The model is asked for the lost frames and gets them wrong, so inferring every frame would not help."""
    if stride > 1:
        pytest.importorskip("cv2")
    from rushes.engines import EngineCtx

    pictures, mattes = _shot()
    lost = _drop_hand(mattes)
    clip = tmp_path / "hand.mkv"
    write_rgb(clip, pictures, FPS)
    decoded = list(decode_range(clip, 0, N, FPS))

    def infer(rgb):
        return lost[int(np.argmin([np.abs(rgb[::4, ::4].astype(int) - d[::4, ::4]).sum() for d in decoded]))]

    logs = []
    ctx = EngineCtx("cpu", tmp_path, {"temporal": 0.6}, logs.append)
    res = run_matte(MatteReq(clip, 0, N, FPS, stride=stride), ctx, infer, work_width=W)
    out = list(read_alpha(res.alpha))
    assert len(out) == N and any("restored a part of the subject" in s for s in logs)
    for i in LOST:
        hand = (mattes[i] >= 0.5) & (lost[i] < 0.5)
        assert np.count_nonzero((out[i] >= 0.5) & hand) >= 0.9 * np.count_nonzero(hand)


def test_the_stage_measures_finished_mattes_and_the_gate_fails_on_a_dropout(tmp_path):
    from rushes.stages.matte import _dropouts, matte_gates

    pictures, mattes = _shot()
    clip = tmp_path / "hand.mkv"
    write_rgb(clip, pictures, FPS)
    base = {"engine": "matte/fake", "backend": "cpu", "fps": FPS, "stability": 0.0, "area": 0.3}
    s0 = 5  # the piece starts inside the rush
    bad = _dropouts(_drop_hand(mattes)[s0:], clip, s0, FPS, 2)
    assert [d["frame"] for d in bad["dropouts"]] == [i - s0 for i in LOST]
    gates, info = matte_gates({"pieces": {"0000": {**base, "frames": N - s0, **bad}}}, 0.01, 0.02)
    assert gates["matte_dropout"] is False
    assert [(d["piece"], d["frame"]) for d in info["matte"]["dropouts"]] == [("0000", i - s0) for i in LOST]
    good = _dropouts(mattes[s0:], clip, s0, FPS, 2)
    assert good == {"dropouts": []}
    assert matte_gates({"pieces": {"0000": {**base, "frames": N - s0, **good}}}, 0.01, 0.02)[0]["matte_dropout"] is True


def test_dropout_follows_face_and_cutout_crops_within_one_piece(tmp_path):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.matte import _dropouts, matte_gates
    from rushes.stages.qa import _matte_visibility

    pictures, mattes = _shot()
    clip = tmp_path / "hand.mkv"
    write_rgb(clip, pictures, FPS)
    rec = _dropouts(_drop_hand(mattes)[5:], clip, 5, FPS, 2)
    rec.update(piece=2, out=[100, 135], consumers=["bokeh", "camoverlay"], fps=FPS)
    layout = {"crop": [0, 0, 180, H], "appearances": [{"body": [100, 116]}]}
    cam = {
        "framing": {"cutout": [180, 0, 140, H]},
        "overlays": [{"style": "cutout", "pieces": [2], "out0": 116 / FPS, "out1": 135 / FPS}],
    }
    rec.update(frames=N - 5, engine="matte/fake", backend="cpu", area=0.3, stability=0.0)
    doc = {"role": "cam", "pieces": {"0002": rec}, "reason": None, "rush": clip.name, "engine": "matte/fake"}
    write_artifact(tmp_path / "matte.json", "matte", doc)
    doc = read_artifact(tmp_path / "matte.json", "matte")
    visible = _matte_visibility(doc, layout, cam, {}, [])
    gates, info = matte_gates(doc, 0.01, 0.02, visible)
    assert not gates["matte_dropout"]
    assert [d["frame"] for d in info["matte"]["dropouts"]] == [16]
    assert [d["frame"] for d in info["matte"]["outside_crop"]] == [15]
    cam["framing"]["cutout"] = [0, 0, 180, H]
    assert matte_gates(doc, 0.01, 0.02, _matte_visibility(doc, layout, cam, {}, []))[0]["matte_dropout"]


def test_recovery_matches_gate_just_above_loss_limit():
    # Opening leaves 26 of 30 pixels, just above the 25.75-pixel gate floor on a 29% subject.
    body = np.zeros((100, 103), np.float32)
    body[20:80, 20:70] = 1
    whole = body.copy()
    whole[45:50, 70:76] = 1
    picture = np.zeros((100, 103, 3), np.uint8)
    picture[whole > 0] = SHIRT
    mattes = [whole, body, whole]
    pictures = [picture] * 3
    found, _, _ = _scan(mattes, pictures)
    assert [d["frame"] for d in found] == [1]
    low = [(a * 65535).astype("<u2") for a in mattes]
    out = list(dropout.recovered(zip(low, pictures)))
    assert out[1][0][47, 72] == 65535


def test_windowed_scan_preserves_repair_indices_across_windows(monkeypatch):
    from pathlib import Path

    from rushes.stages import matte

    pictures, mattes = _shot(speed=0)
    boundary = 2 * dropout.HISTORY
    frames = (boundary - 1, boundary, 4 * dropout.HISTORY + 1)
    alphas = _drop_hand([mattes[0]] * (frames[-1] + 4), frames)
    monkeypatch.setattr(matte, "decode_range", lambda path, a, b, *args, **kwargs: [pictures[0]] * (b - a))
    scan = matte._DropoutWindow(Path("clip"), 5, FPS, 2)
    for alpha in alphas:
        scan.append(alpha)
    assert [d["frame"] for d in scan.finish()["dropouts"]] == list(frames)
    assert list(scan.repairs) == list(frames)
