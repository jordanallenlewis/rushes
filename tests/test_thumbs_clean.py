"""Thumbnail frames are whole pictures from moments the edit keeps (#1073)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from rushes.artifacts import read_artifact, write_artifact
from rushes.stages import thumbnails as stage
from rushes.thumbs import pick

from .test_thumbs import _picked, _stage_ctx, ffmpeg_only
from .thumb_scenes import H, W, boat, machine, mountains, person

FPS = 25


def _broken(a: np.ndarray, b: np.ndarray, seed: int) -> np.ndarray:
    """A glitch effect between two scenes: slices thrown sideways and black blocks, with a strip of the face left."""
    rng = np.random.default_rng(seed)
    out = np.where(rng.random((H // 30, 1, 1)).repeat(30, 0) < 0.5, a, b).copy()
    for y in range(0, H, 30):
        out[y : y + 30] = np.roll(out[y : y + 30], int(rng.integers(-300, 300)), axis=1)
    for _ in range(9):
        y, x = int(rng.integers(0, H - 180)), int(rng.integers(0, W - 320))
        out[y : y + 180, x : x + 320] = 0
    return out


def _moving(image: Image.Image, n: int) -> list[np.ndarray]:
    """``n`` frames of a hand-held shot: a little drift and fresh grain."""
    base = np.asarray(image, np.int16)
    rng = np.random.default_rng(n)
    return [
        np.clip(np.roll(base, (i // 9, i // 6), (0, 1)) + rng.normal(0, 3, base.shape), 0, 255).astype(np.uint8) for i in range(n)
    ]


def _film(path: Path, frames: list[np.ndarray], fps: int = FPS) -> Path:
    h, w = frames[0].shape[:2]
    raw = b"".join(frame.tobytes() for frame in frames)
    command = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-"]
    subprocess.run([*command, "-crf", "14", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], input=raw, check=True)
    return path


@pytest.fixture(scope="module")
def film(tmp_path_factory) -> Path:
    """2 s boat, 0.4 s glitch, 2 s machine, 1 s cross-fade, 2 s mountains, a cut, 2 s person."""
    a, b, c, d = (_moving(image, 2 * FPS) for image in (boat(), machine(), mountains(), person()))
    glitch = [_broken(a[-1], b[0], i // 2) for i in range(10)]
    fade = [np.uint8(b[-1] * (1 - x) + c[0] * x) for x in np.linspace(0, 1, FPS + 2)[1:-1]]
    return _film(tmp_path_factory.mktemp("film") / "take.mp4", [*a, *glitch, *b, *fade, *c, *d])


@ffmpeg_only
def test_a_made_glitch_is_refused_all_the_way_through(film):
    from rushes.thumbs.clean import frame_fault

    for k in range(10):
        assert frame_fault(film, 2.0 + k / FPS), f"glitch frame {k}"


@ffmpeg_only
@pytest.mark.parametrize("fps", [30, 60])
def test_one_broken_frame_is_checked_at_the_exact_seek(tmp_path, fps):
    still = np.asarray(person().resize((320, 180)))
    broken = still.copy()
    broken[:, :120] = broken[:, 145:] = 0
    frames = [still] * (4 * fps)
    frames[2 * fps] = broken
    path = _film(tmp_path / "one.mp4", frames, fps)
    assert stage.frame_fault(path, 2.0)
    assert stage.frame_fault(path, 2.0 - 0.005)
    assert stage.frame_fault(path, 2.0 + 0.005) is None


@ffmpeg_only
def test_the_middle_of_a_cross_fade_is_refused(film):
    from rushes.thumbs.clean import frame_fault

    for t in (4.7, 4.9, 5.1):
        assert "two pictures" in (frame_fault(film, t) or ""), t


@ffmpeg_only
def test_clean_frames_pass_also_right_beside_a_cut(film):
    from rushes.thumbs.clean import frame_fault

    cut = 2 + 0.4 + 2 + 1 + 2
    for t in (0.0, 1.0, 1.9, 2.6, 3.5, 5.7, 6.5, cut - 0.08, cut + 0.04, cut + 1.0, cut + 1.9):
        assert frame_fault(film, t) is None, t


@ffmpeg_only
def test_a_moving_camera_and_a_dark_scene_are_clean(tmp_path):
    from rushes.thumbs.clean import frame_fault

    wide = np.concatenate([np.asarray(x) for x in (boat(), machine(), mountains())], axis=1)
    pan = [wide[:, 24 * i : 24 * i + W] for i in range(75)]
    path = _film(tmp_path / "pan.mp4", pan)
    assert [frame_fault(path, t) for t in (0.4, 1.0, 1.6, 2.4)] == [None] * 4
    night = np.asarray(person(), np.float32) * 0.5
    night[:, 500:] = 0
    path = _film(tmp_path / "night.mp4", _moving(Image.fromarray(night.astype(np.uint8)), 50))
    assert frame_fault(path, 1.0) is None


@ffmpeg_only
def test_blocks_that_froze_or_went_black_in_one_shot_are_refused(tmp_path):
    from rushes.thumbs.clean import frame_fault

    frames = _moving(boat(), 75)
    for frame in frames[35:39]:
        frame[120:420, 200:640] = 0
    assert "black" in (frame_fault(_film(tmp_path / "black.mp4", frames), 36 / FPS) or "")
    frames = [*_moving(boat(), 40), *_moving(machine(), 40)]
    for frame in frames[40:46]:  # a part of the old scene hangs in the new one
        frame[:300, 300:800] = frames[39][:300, 300:800]
    assert frame_fault(_film(tmp_path / "frozen.mp4", frames), 42 / FPS)


@ffmpeg_only
@pytest.mark.parametrize("held", [0.6, 1.0, 1.6, 2.4])
@pytest.mark.parametrize("kind", ["glitch", "blocks"])
def test_a_broken_picture_that_stands_still_is_refused(tmp_path, held, kind):
    """After a quarter of a second it counted as a scene of its own, and was compared with itself."""
    from rushes.thumbs.clean import frame_fault

    a, b = _moving(boat(), 60), _moving(machine(), 60)
    if kind == "glitch":
        broken = _broken(a[-1], b[0], 3)
    else:
        broken = a[-1].copy()
        broken[120:420, 200:640] = 0
    n = round(held * FPS)
    path = _film(tmp_path / "held.mp4", [*a, *[broken] * n, *b])
    passed = [t for t in np.linspace(2.44, 2.4 + held - 0.08, 5) if not frame_fault(path, float(t))]
    assert passed == []
    assert [frame_fault(path, t) for t in (1.0, 2.2, 2.4 + held + 0.1, 2.4 + held + 1.2)] == [None] * 4


@ffmpeg_only
@pytest.mark.parametrize("held", [0.6, 1.0, 1.6])
def test_a_broken_picture_at_the_start_and_the_end_is_refused(tmp_path, held):
    from rushes.thumbs.clean import frame_fault

    a, b, n = _moving(boat(), 60), _moving(machine(), 60), round(held * FPS)
    blocks = a[-1].copy()
    blocks[120:420, 200:640] = 0
    path = _film(tmp_path / "ends.mp4", [*[_broken(a[-1], b[0], 3)] * n, *a, *b, *[blocks] * n])
    end = 2 * held + 4.8
    broken = [0.0, held / 2, held - 0.1, end - held + 0.06, end - held / 2, end - 0.12]
    assert [t for t in broken if not frame_fault(path, t)] == []
    assert [frame_fault(path, held + t) for t in (0.1, 1.2, 2.2, 3.6, 4.7)] == [None] * 5


@ffmpeg_only
def test_a_face_in_strips_is_refused_where_the_picture_around_it_is_whole(tmp_path):
    from rushes.thumbs.clean import FACE_BROKEN, frame_fault

    shot = _moving(person(), 50)
    x, y, w, h = 0.45, 0.4, 0.1, 0.2
    top, left, tall, wide = round(y * H), round(x * W), round(h * H), round(w * W)
    for frame in shot[25:27]:
        for at in range(top, top + tall, 24):
            frame[at : at + 12, left : left + wide] = 255 - frame[at : at + 12, left : left + wide] // 2
    path = _film(tmp_path / "face.mp4", shot)
    assert frame_fault(path, 1.02) is None and frame_fault(path, 1.02, [x, y, w, h]) == FACE_BROKEN
    assert frame_fault(path, 0.5, [x, y, w, h]) is None


@pytest.mark.parametrize("gate", ["edge_halo", "no_cutout_halo", "subject_vertical_edge"])
def test_a_finished_card_with_a_cut_head_or_a_halo_is_broken(gate):
    card = {"cutout": {"face": 1}, "compositor": {"head_fault": None}, "gates": {gate: True}}
    assert stage._broken(card) is None  # noqa: SLF001
    assert "not clean" in (stage._broken({**card, "gates": {gate: False}}) or "")  # noqa: SLF001
    assert stage._broken({**card, "compositor": {"head_fault": "a part is missing"}}) == "a part is missing"  # noqa: SLF001
    assert stage._broken({**card, "cutout": None, "gates": {gate: False}}) is None  # noqa: SLF001


@ffmpeg_only
@pytest.mark.parametrize("kind", ["boat", "machine", "page", "paper", "window"])
def test_a_cut_away_and_back_is_clean(tmp_path, kind):
    """Two cameras in turn, a page or a sheet of paper that is held up: straight lines alone are no fault."""
    from rushes.thumbs.clean import frame_fault

    shot, n = _moving(mountains(), 125), 35
    if kind in ("boat", "machine"):
        shot[50 : 50 + n] = _moving({"boat": boat, "machine": machine}[kind](), n)
    for frame in shot[50 : 50 + n]:
        if kind == "page":
            frame[:] = 245
            for y in range(60, H - 60, 36):
                frame[y : y + 14, 90 : W - 200] = 40
        if kind == "paper":
            frame[180:600, 400:760] = 236
            frame[240:250, 440:700] = 60
        if kind == "window":
            frame[100:560, 240:1040] = 28
            frame[100:130, 240:1040] = 200
    path = _film(tmp_path / "away.mp4", shot)
    assert [frame_fault(path, 2 + t) for t in (0.2, 0.7, 1.2)] == [None] * 3


@ffmpeg_only
def test_plain_backgrounds_and_a_page_that_scrolls_are_clean(tmp_path):
    """Nothing is missing where a picture is plain: something only moved away from there. (A page that rushes past can still
    count as an effect.)"""
    from rushes.thumbs.clean import BLOCKS_WRONG, frame_fault

    sample = Path(__file__).parents[1] / "examples" / "sample-take" / "take.mp4"
    assert [t for t in (2.5, 8.5, 21.5, 29.5, 35.5, 36.5, 45.5, 46.5) if frame_fault(sample, t)] == []
    page, rng = np.full((3 * H, W, 3), 250, np.uint8), np.random.default_rng(2)
    for y in range(40, 3 * H - 40, 44):
        if y % 308 < 220:  # paragraphs with room between them
            for x in range(80, int(rng.integers(W // 2, W - 80)), 22):
                page[y : y + 18, x : x + int(rng.integers(8, 18))] = 30
    pattern = tmp_path / "stripes.mp4"  # stripes that something crosses now and then
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=960x540:rate=10:duration=6"]
    subprocess.run([*command, "-pix_fmt", "yuv420p", str(pattern)], check=True)
    assert [t for t in (1.0, 2.0, 3.0, 4.0, 4.5) if frame_fault(pattern, t)] == []
    path = _film(tmp_path / "page.mp4", [page[6 * i : 6 * i + H] for i in range(150)])
    assert [t for t in (1.0, 2.0, 3.0, 4.0, 5.0) if frame_fault(path, t) == BLOCKS_WRONG] == []


@ffmpeg_only
@pytest.mark.parametrize("next_scene", ["the same shot", "another scene"])
@pytest.mark.parametrize("kind", ["grey", "green", "shuffled"])
def test_wrong_blocks_that_stand_in_a_shot_for_a_moment_are_refused(tmp_path, kind, next_scene):
    """They are neither black nor strips, and half a second made them a scene of their own."""
    from rushes.thumbs.clean import frame_fault

    shot, other = _moving(boat(), 125), np.asarray(machine())
    rng = np.random.default_rng(5)
    for frame in shot[60:73]:
        if kind == "shuffled":
            for _ in range(90):
                y, x, v, u = (int(rng.integers(0, n)) * 64 for n in (H // 64, W // 64, H // 64, W // 64))
                frame[y : y + 64, x : x + 64] = other[v : v + 64, u : u + 64]
        else:
            frame[H // 2 :] = 128 if kind == "grey" else (0, 135, 0)
    if next_scene == "another scene":
        shot[73:] = _moving(mountains(), 52)
    path = _film(tmp_path / "blocks.mp4", shot)
    assert [t for t in (2.44, 2.6, 2.76, 2.84) if not frame_fault(path, t)] == []
    assert [frame_fault(path, t) for t in (1.0, 2.2, 3.1, 4.2)] == [None] * 4


@ffmpeg_only
@pytest.mark.parametrize("seconds", [2.0, 5.0])
def test_a_slow_cross_fade_is_refused_too(tmp_path, seconds):
    from rushes.thumbs.clean import frame_fault

    a, b = _moving(boat(), 60), _moving(mountains(), 60)
    fade = [np.uint8(a[-1] * (1 - x) + b[0] * x) for x in np.linspace(0, 1, round(seconds * FPS) + 2)[1:-1]]
    path = _film(tmp_path / "fade.mp4", [*a, *fade, *b])
    passed = [share for share in (0.2, 0.3, 0.5, 0.7, 0.8) if not frame_fault(path, 60 / FPS + share * seconds)]
    assert passed == []


@ffmpeg_only
def test_somebody_who_walks_past_and_a_short_dark_shot_are_clean(tmp_path):
    from rushes.thumbs.clean import frame_fault

    for kind in ("a flat shape", "a coat"):  # somebody close to the camera crosses it in one second
        walk, rng = _moving(mountains(), 100), np.random.default_rng(4)
        ys, xs = np.mgrid[0:H, 0:W]
        for i in range(35, 60):
            left = round((i - 35) / 25 * (W + 400)) - 400
            if kind == "a flat shape":
                walk[i][100:, max(0, left) : max(0, left + 400)] = (96, 70, 60)
                continue
            x = left + 200
            folds = (80 + 40 * np.sin((xs - x) / 45 + ys / 90))[..., None] * np.array([1.2, 0.9, 0.8])
            body = (((xs - x) / 200) ** 2 + ((ys - H) / 500) ** 2 <= 1) | (((xs - x) / 90) ** 2 + ((ys - 170) / 120) ** 2 <= 1)
            walk[i][body] = (folds + rng.normal(0, 6, folds.shape)).clip(0, 255).astype(np.uint8)[body]
        path = _film(tmp_path / "walk.mp4", walk)
        assert [frame_fault(path, t / FPS) for t in (38, 47, 55)] == [None] * 3, kind
    y, x = np.mgrid[0:H, 0:W]
    glow = np.clip(1.15 - np.hypot((x - W / 2) / (W / 2.2), (y - H / 2) / (H / 1.7)), 0, 1)[..., None]
    night = Image.fromarray((np.asarray(person(), np.float32) * glow).astype(np.uint8))
    path = _film(tmp_path / "night.mp4", [*_moving(boat(), 50), *_moving(night, 38), *_moving(machine(), 50)])
    assert [frame_fault(path, 2 + t) for t in (0.2, 0.75, 1.3)] == [None] * 3, "a lamp in the dark between two bright shots"


ROOT = Path(__file__).parents[1]
EFFECTS = {
    "slide": 10,
    "slide up": 10,
    "cover": 10,
    "colour bar": 10,
    "wipe": 10,
    "white flash": 10,
    "orange flash": 10,
    "dip to black": 10,
    "fade": 25,
}


def _speaker(name: str, n: int) -> list[np.ndarray]:
    """``n`` frames with fresh grain of one of two shots of the same speaker in the same room."""
    with Image.open(ROOT / "docs" / "assets" / "thumbs-target" / name / "subject.jpg") as image:
        wide = image.convert("RGB").resize((W, round(W * image.height / image.width)), Image.Resampling.BOX)
    base, rng = np.asarray(wide.crop((0, 0, W, H)), np.int16), np.random.default_rng(n)
    return [np.clip(base + rng.normal(0, 2.5, base.shape), 0, 255).astype(np.uint8) for _ in range(n)]


def _middle(a: np.ndarray, b: np.ndarray, effect: str, x: float) -> np.ndarray:
    """The frame of a transition from ``a`` to ``b`` when the share ``x`` of it is done."""
    at, down = round(x * W), round(x * H)
    if effect == "slide":
        return np.concatenate([a[:, at:], b[:, :at]], axis=1)
    if effect == "slide up":
        return np.concatenate([a[down:], b[:down]])
    if effect == "cover":
        return np.concatenate([a[:, : W - at], b[:, :at]], axis=1)
    if effect == "wipe":
        return np.concatenate([b[:, :at], a[:, at:]], axis=1)
    if effect == "colour bar":
        left = round(x * W * 1.18 - 0.18 * W)
        frame = np.concatenate([b[:, : max(0, left)], a[:, max(0, left) :]], axis=1)
        frame[:, max(0, left) : left + round(0.18 * W)] = (240, 90, 40)
        return frame
    if effect == "fade":
        return np.uint8(a * (1 - x) + b * x)
    full, colour = 1 - abs(2 * x - 1), {"white flash": 255, "orange flash": np.array([255, 140, 30]), "dip to black": 0}[effect]
    return np.uint8((a if x < 0.5 else b) * (1 - full) + colour * full)


def _joined(path: Path, effect: str, before: int = 60) -> Path:
    n = EFFECTS[effect]
    a, b = _speaker("nasa-2-degrees", before + n), _speaker("nasa-finding-out", n + 60)
    middle = [_middle(a[before + i], b[i], effect, (i + 1) / (n + 1)) for i in range(n)]
    return _film(path, [*a[:before], *middle, *b[n:]])


@ffmpeg_only
@pytest.mark.parametrize("effect", EFFECTS)
def test_an_effect_between_two_shots_of_the_same_speaker_is_refused(tmp_path, effect):
    """Both pictures look alike, which was taken for one shot in which something passes."""
    from rushes.thumbs.clean import frame_fault

    path, n = _joined(tmp_path / "joined.mp4", effect), EFFECTS[effect]
    # nobody sees the first twenty-sixth of a cross-fade, nor a picture that is a little darker or tinted
    seen = range(1, n - 1) if effect in ("fade", "dip to black", "orange flash") else range(n)
    assert [i for i in seen if not frame_fault(path, (60 + i) / FPS)] == []
    assert [i for i in (20, 45, 57, 59, 60 + n, 63 + n, 80 + n) if frame_fault(path, i / FPS)] == []


@ffmpeg_only
@pytest.mark.parametrize("seconds", [2.0, 5.0, 12.0])
def test_a_slow_cross_fade_between_two_shots_of_the_same_speaker_is_refused(tmp_path, seconds):
    from rushes.thumbs.clean import frame_fault

    n = round(seconds * FPS)
    a, b = _speaker("nasa-2-degrees", 60), _speaker("nasa-finding-out", 60)
    fade = [_middle(a[i % 60], b[i % 60], "fade", (i + 1) / (n + 1)) for i in range(n)]
    path = _film(tmp_path / "fade.mp4", [*a, *fade, *b])
    assert [x for x in (0.2, 0.35, 0.5, 0.65, 0.8) if not frame_fault(path, 60 / FPS + x * seconds)] == []


@ffmpeg_only
def test_a_speaker_who_moves_before_a_still_camera_is_clean(tmp_path):
    """Ten seconds of a real interview: hands, arms and head move all the time."""
    from rushes.thumbs.clean import frame_fault

    pictures, times = [], []
    with Image.open(ROOT / "docs" / "assets" / "demo" / "before-after.webp") as film:
        for i in range(film.n_frames):
            film.seek(i)
            film.load()
            if 13.4 <= sum(times) / 1000 < 23.2:
                pictures.append(np.asarray(film.convert("RGB").crop((0, 0, 800, 440)).resize((W, H))))
            times.append(film.info["duration"])
    path = _film(tmp_path / "speech.mp4", [frame for frame in pictures for _twice in range(2)])  # 12 frames a second
    seconds = 2 * len(pictures) / FPS
    assert seconds > 8 and [t for t in np.linspace(0.2, seconds - 0.2, 20) if frame_fault(path, float(t))] == []


@ffmpeg_only
@pytest.mark.parametrize("move", ["zoom", "tilt", "new framing", "light"])
@pytest.mark.parametrize("scene", [machine, person])
def test_a_small_move_of_the_camera_and_changing_light_are_clean(tmp_path, scene, move):
    """What moved by a hair lies between the pictures beside it as well, like a cross-fade."""
    from rushes.thumbs.clean import frame_fault

    big, rng = scene().resize((2 * W, 2 * H)), np.random.default_rng(3)
    frames = []
    for i in range(100):
        t = i / FPS - 2
        zoom, down, light = 1.25, 0.0, 1.0
        if move == "zoom":
            zoom *= 1.01**t
        elif move == "tilt":
            down = 0.02 * t
        elif move == "new framing":
            down = 0.03 * np.tanh(t / 0.25)
        else:
            light = 0.85 + 0.15 * np.sin(2 * t)
        w, h = 2 * W / zoom, 2 * H / zoom
        left, top = W - w / 2, H - h / 2 + down * 2 * H
        view = np.asarray(big.resize((W, H), Image.Resampling.BILINEAR, (left, top, left + w, top + h)), np.float32)
        frames.append(np.clip(view * light + rng.normal(0, 2.5, view.shape), 0, 255).astype(np.uint8))
    path = _film(tmp_path / "move.mp4", frames)
    assert [t for t in (0.8, 1.3, 1.8, 2.0, 2.4, 2.9) if frame_fault(path, t)] == []


@ffmpeg_only
@pytest.mark.parametrize("what", ["title strip", "side panel", "letterbox", "dimmed", "haze", "pole", "coat"])
def test_a_graphic_that_stands_less_light_and_somebody_who_passes_are_clean(tmp_path, what):
    """For a second or two, in one shot: nothing of it is the middle of an effect."""
    from rushes.thumbs.clean import frame_fault

    shot = _speaker("nasa-2-degrees", 125)
    for i in range(50, 75):
        frame = shot[i]
        if what == "title strip":
            frame[480:] = (30, 40, 90)
        elif what == "side panel":
            frame[:, 640:] = (30, 40, 90)
        elif what == "letterbox":
            frame[:60] = frame[-60:] = 0
        elif what == "dimmed":
            shot[i] = np.uint8(frame * 0.5)
        elif what == "haze":
            shot[i] = np.uint8(frame * 0.8 + 51)
        else:
            left, wide = round((i - 50) / 25 * (W + 200)) - 200, 60 if what == "pole" else 200
            body = np.full((H, wide, 3), 70, np.float32)
            if what == "coat":
                body += 6 * np.sin(np.arange(wide) / 12)[None, :, None]
            part = frame[:, max(0, left) : max(0, left + wide)]
            part[:] = np.uint8(body[:, max(0, -left) : max(0, -left) + part.shape[1]])
    path = _film(tmp_path / "stands.mp4", shot)
    assert [i for i in (40, 50, 52, 56, 62, 68, 72, 74, 85) if frame_fault(path, i / FPS)] == []


@ffmpeg_only
def test_a_camera_that_turns_down_on_a_speaker_is_clean(tmp_path):
    from rushes.thumbs.clean import frame_fault

    with Image.open(ROOT / "docs" / "assets" / "thumbs-target" / "nasa-finding-out" / "subject.jpg") as image:
        tall = np.asarray(image.convert("RGB").resize((W, round(W * image.height / image.width))), np.int16)
    rng, room = np.random.default_rng(6), len(tall) - H
    frames = [tall[round(room * i / 99) :][:H] + rng.normal(0, 2.5, (H, W, 3)) for i in range(100)]
    path = _film(tmp_path / "turns.mp4", [np.clip(frame, 0, 255).astype(np.uint8) for frame in frames])
    assert [t for t in np.linspace(1.0, 3.0, 11) if frame_fault(path, float(t))] == []


def _head(cut: str = "") -> tuple[np.ndarray, list[float]]:
    """The matte of a head and shoulders, and the face box in it."""
    y, x = np.mgrid[0:720, 0:1280]
    head = ((x - 640) / 105) ** 2 + ((y - 250) / 150) ** 2 <= 1
    body = (((x - 640) / 300) ** 2 + ((y - 760) / 370) ** 2 <= 1) & (y > 380)
    alpha = (head | body).astype(np.float32)
    if cut == "strip":
        alpha[:, 660:] = 0
    if cut == "slice":
        alpha[230:270] = 0
    if cut == "crown":
        alpha[:170] = 0
    return alpha, [555.0, 160.0, 170.0, 220.0]


def test_a_cut_out_needs_the_whole_head_with_a_clean_edge():
    from rushes.thumbs.clean import head_fault

    assert head_fault(*_head()) is None
    for cut in ("strip", "slice", "crown"):
        assert head_fault(*_head(cut)), cut
    assert head_fault(np.zeros((720, 1280), np.float32), _head()[1])
    alpha, (x, y, w, h) = _head()
    assert head_fault(alpha[:, 600:], [x - 600, y, w, h]), "the canvas cuts through the face"


def test_a_straight_cut_above_the_face_loses_the_crown():
    for height in range(135, 155):
        alpha, box = _head()
        alpha[:height] = 0
        assert stage.head_fault(alpha, box), height


def test_stray_hairs_do_not_hide_a_straight_cut():
    from rushes.thumbs.clean import HEAD_STRAIGHT

    for x in (600, 620, 635, 655, 675):
        for rows in (3, 4, 5, 8):
            alpha, box = _head()
            alpha[:150] = 0
            alpha[150 - rows : 150, x : x + 10] = 1
            assert stage.head_fault(alpha, box) == HEAD_STRAIGHT, (x, rows)


@pytest.mark.parametrize("finished", [False, True])
@pytest.mark.parametrize(
    "cut, width, rows, centre",
    [(150, 28, 5, 640), (130, 30, 8, 640), (152, 30, 4, 640), (149, 54, 5, 640), (150, 60, 8, 640), (149, 64, 4, 647)],
)
def test_a_tuft_cannot_hide_a_missing_crown(finished, cut, width, rows, centre):
    from rushes.thumbs.clean import HEAD_STRAIGHT
    from rushes.thumbs.staged import Person, compose_scene

    alpha, box = _head()
    alpha[:cut] = 0
    alpha[cut - rows : cut, centre - width // 2 : centre + width // 2] = 1
    if finished:
        cutout = Person(np.asarray(person().resize((1280, 720))), alpha, tuple(box))
        card = compose_scene(boat(), cutout, "", "left", (1280, 720))
        alpha, box = card.masks["subject"], card.metrics["face_box"]
    assert stage.head_fault(alpha, box) == HEAD_STRAIGHT


def _parts(ctx, film: Path, pieces: list[tuple[float, float]], runtime: float) -> None:  # noqa: ANN001
    """The edit is these parts of the made film."""
    (ctx.take / "take.mp4").write_bytes(film.read_bytes())
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = [dict(edl["pieces"][0], src0=a, src1=b) for a, b in pieces]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    write_artifact(ctx.w("ingest.json"), "ingest", {**ingest, "fps": float(FPS), "duration": runtime})


def _doc(ctx) -> dict:  # noqa: ANN001
    return json.loads(ctx.o("thumbnails.json").read_text())


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "poster"])
def test_the_stage_never_uses_a_broken_frame_or_one_outside_the_edit(ctx_factory, tmp_path, film, monkeypatch, style):
    """The picker's favourites are a glitch, a cross-fade and a moment that was cut out: none becomes a thumbnail."""
    ctx = _stage_ctx(
        ctx_factory, tmp_path, face=True, runtime=9.0, **{"thumbnails.style": style, "thumbnails.poster.text": "A TEST"}
    )
    _parts(ctx, film, [(0.0, 7.4)], 9.4)
    pick_scores = stage.pick_frame_scores

    def favourites(analysis, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        good = pick_scores(analysis, *args, **kwargs)
        return [_picked(t, total=99.0) for t in (2.2, 4.9, 8.4)] + good

    monkeypatch.setattr(stage, "pick_frame_scores", favourites)
    stage.thumbnails(ctx)
    times = [card["source_t"] for card in _doc(ctx)["items"]]
    assert times and all(t is not None and t < 7.4 for t in times)
    assert not any(2.0 <= t < 2.4 or 4.5 < t < 5.3 for t in times)


@ffmpeg_only
@pytest.mark.parametrize("effect", ["slide", "fade"])
def test_the_stage_makes_none_from_an_effect_between_two_shots_of_a_speaker(ctx_factory, tmp_path, monkeypatch, effect):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, runtime=5.0, **{"thumbnails.style": "poster"})
    joined, end = _joined(tmp_path / "joined.mp4", effect, 62), 2.48 + EFFECTS[effect] / FPS
    _parts(ctx, joined, [(0.0, 4.8)], 4.8)
    pick_scores = stage.pick_frame_scores

    def favourites(analysis, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        good = pick_scores(analysis, *args, **kwargs)
        return [_picked(t, total=99.0) for t in (2.55, 2.74, end - 0.1)] + good

    monkeypatch.setattr(stage, "pick_frame_scores", favourites)
    stage.thumbnails(ctx)
    doc = _doc(ctx)
    assert doc["items"] and not [t for t in (card["source_t"] for card in doc["items"]) if 2.48 <= t < end]
    assert doc["frames"] and not [row["t"] for row in doc["frames"] if 2.48 <= row["t"] < end]
    write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": {"candidates": [{"candidate": 2, "frame": 2.7}]}})
    stage.thumbnails(ctx)
    card = _doc(ctx)["items"][1]
    assert card["source_t"] == 2.7 and any(stage.OWN_FAULT in why for why in card["needs_a_look_reasons"])


def test_the_portrait_search_stays_inside_the_edit(tmp_path, monkeypatch):
    """Pauses, small steps and the last refinement look beside a frame too: never past the end of a piece."""
    looked = []

    def grabbed(_rush, times, *_a, **_k):  # noqa: ANN001, ANN002, ANN003, ANN202
        for t in times:
            looked.append(t)
            yield [t], np.random.default_rng(int(t * 10)).integers(0, 255, (90, 160, 3), np.uint8)

    monkeypatch.setattr(pick, "grab_many", grabbed)
    faces = [{"t": t / 2, "box": [0.4, 0.3, 0.2, 0.3], "score": 0.9, "yaw": 0.0, "pitch": 0.0} for t in range(60)]
    words = [{"w": "word.", "t0": t, "t1": t + 0.5} for t in range(30)]
    analysis = {"fps": 2, "rushes": {"main": {"rush": "take.mp4", "faces": faces}}}

    def measure(t, _rgb):  # noqa: ANN001, ANN202
        return {"ear": 0.3, "mar": 0.02, "smile": 0.1, "gaze": 0.0}

    rows = pick.pick_frame_scores(analysis, tmp_path / "take.mp4", 6, words, measure, windows=[(4, 9), (15, 20)])
    inside = [any(a <= t <= b for a, b in ((4, 9), (15, 20))) for t in looked]
    assert rows and all(inside)


def _tells_faces(monkeypatch, best_at: float, smile: float):  # noqa: ANN001, ANN202
    """A take whose speaker smiles only around ``best_at``."""
    pictures = np.random.default_rng(1).integers(0, 255, (90, 160, 3), np.uint8)
    monkeypatch.setattr(pick, "grab_many", lambda _rush, times, *_a, **_k: (([t], pictures) for t in times))
    faces = [{"t": t / 2, "box": [0.4, 0.3, 0.2, 0.3], "score": 0.9, "yaw": 0.0, "pitch": 0.0} for t in range(60)]

    def measure(t, _rgb):  # noqa: ANN001, ANN202
        return {"ear": 0.3, "mar": 0.02, "smile": smile if abs(t - best_at) < 1.5 else 0.0, "gaze": 0.0, "jaw_open": 0.0}

    return {"fps": 2, "rushes": {"main": {"rush": "take.mp4", "faces": faces}}}, measure


@pytest.mark.parametrize("smile, told", [(0.9, True), (0.1, False)])
def test_only_a_much_better_portrait_outside_the_edit_is_told(tmp_path, monkeypatch, smile, told):
    analysis, measure = _tells_faces(monkeypatch, 20.0, smile)
    outside = []
    rows = pick.pick_frame_scores(
        analysis, tmp_path / "take.mp4", 3, None, measure, windows=[(4, 9)], outside=outside, excluded=[(0, 1)]
    )
    assert rows and all(4 <= row["t"] <= 9 for row in rows)
    assert bool(outside) is told and all(abs(row["t"] - 20) < 1.5 for row in outside)


def test_half_closed_eyes_never_count_as_open():
    """Eyes were judged against the take's own level only, and that limit was relaxed when frames were few."""
    good = {"t": 1.0, "eye_open": 1.0, "face_sharpness_rel": 1.0, "expression": {"mouth_open": False, "mar": 0.02, "blink": 0.1}}
    assert pick.frame_flattering(good)[0]
    for row in ({**good, "eye_open": 0.87}, {**good, "expression": {**good["expression"], "blink": 0.45}}):
        assert all(not pick.frame_flattering(row, limits)[0] for limits in pick.relax_steps())


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "poster"])
def test_no_speaker_rather_than_one_with_half_closed_eyes(ctx_factory, tmp_path, film, monkeypatch, style):
    ctx = _stage_ctx(
        ctx_factory, tmp_path, face=True, runtime=9.0, **{"thumbnails.style": style, "thumbnails.poster.text": "A TEST"}
    )
    _parts(ctx, film, [(0.0, 2.0), (2.6, 4.2), (5.6, 7.2)], 9.4)
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    for sample in analysis["rushes"]["main"]["faces"]:
        if sample["t"] >= 2:  # the speaker is only in the first part
            sample.update(box=None, score=None, frontal=False, n=0)
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    real = stage.pick_frame_scores

    def scores(analysis, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if any(s["box"] for s in analysis["rushes"]["main"]["faces"]):
            closed = {"eye_open": 0.6, "face_sharpness_rel": 1.0, "expression": {"mouth_open": False, "mar": 0.02}}
            return [{"t": t, "total": 5.0, **closed} for t in (0.5, 1.5)]
        return real(analysis, *args, **kwargs)

    monkeypatch.setattr(stage, "pick_frame_scores", scores)
    stage.thumbnails(ctx)
    cards = _doc(ctx)["items"]
    assert cards and all(card["source_t"] > 2 for card in cards)
    if style == "face":
        assert all(any("no speaker" in text for text in card["notices"]) for card in cards)


@ffmpeg_only
def test_no_speaker_when_the_eyes_cannot_be_checked(ctx_factory, tmp_path, monkeypatch):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, runtime=2.5, **{"thumbnails.style": "poster"})
    image = person()
    draw = ImageDraw.Draw(image)
    for x in (287, 353):
        draw.rectangle((x - 16, 194, x + 16, 213), fill=(228, 175, 145))
        draw.line((x - 15, 204, x + 15, 204), fill=(60, 38, 28), width=3)
    _film(ctx.take / "take.mp4", [np.asarray(image)] * 25, 10)
    monkeypatch.setattr(pick, "default_measure", lambda: None)
    stage.thumbnails(ctx)
    doc = _doc(ctx)
    assert doc["items"][0]["source_t"] is None and not doc["frames"]
    assert any("eyes" in text for text in doc["items"][0]["notices"])


@ffmpeg_only
def test_a_sharper_picture_without_a_face_outside_the_edit_is_only_offered(tmp_path):
    import cv2

    sharp = np.asarray(boat().resize((320, 180)))
    soft = cv2.GaussianBlur(sharp, (0, 0), 1.2)
    path = _film(tmp_path / "boat.mp4", [soft] * 50 + [sharp] * 50, 10)
    for excluded in ([], [(5, 10)]):
        outside = []
        rows = pick.pick_frame_scores(
            {}, path, 3, pictures_only=True, windows=[(0, 5)], excluded=excluded, outside=outside, max_candidates=8
        )
        assert rows and all(0 < row["t"] < 5 for row in rows)
        if excluded:
            assert not outside
        else:
            assert len(outside) == 1 and 5 < outside[0]["t"] < 10 and not outside[0]["in_edit"]


@ffmpeg_only
@pytest.mark.parametrize("start, end", [(5.5, 10), (5.6, 10), (5.6, 8.7)])
def test_no_private_picture_is_offered_even_at_an_earlier_time(ctx_factory, tmp_path, start, end):
    import cv2

    sharp = np.asarray(boat().resize((320, 180)))
    soft = cv2.GaussianBlur(sharp, (0, 0), 1.2)
    film = _film(tmp_path / "boat.mp4", [soft] * 11 + [sharp] * 9, 2)
    ctx = _stage_ctx(
        ctx_factory, tmp_path, face=False, runtime=10, **{"thumbnails.style": "poster", "thumbnails.max_candidates": 8}
    )
    _parts(ctx, film, [(0, 5)], 10)
    scan = {"enabled": True, "hits": [], "review": [], "prohibited": [[start, end, "scan"]]}
    ctx.w("scan.json").write_text(json.dumps(scan))
    stage.thumbnails(ctx)
    doc = _doc(ctx)
    assert doc["frames"] and "outside" not in doc
    assert all(stage.moment_fault(ctx, row["t"]) is None for row in doc["frames"])
    assert "private" in stage.moment_fault(ctx, 5.25)
    assert stage.moment_fault(ctx, 9.107) == stage.PRIVATE_MOMENT
    _film(ctx.take / "take.mp4", [soft] * 11 + [np.zeros_like(sharp)] * 9, 2)
    scan["prohibited"] = [[6.5, 7.5, "scan"]]
    ctx.w("scan.json").write_text(json.dumps(scan))
    for at in (6, 8):
        assert "private" in stage.moment_fault(ctx, at)
    assert stage.moment_fault(ctx, 5) is None


@ffmpeg_only
def test_a_private_picture_cannot_be_chosen_when_it_returns(ctx_factory, tmp_path):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, runtime=6)
    frames = [np.full((180, 320, 3), n, np.uint8) for n in (20, 80, 140, 200)]
    _film(ctx.take / "take.mp4", [frames[i] for i in (0, 1, 2, 0, 1, 3, 0, 2, 0, 1, 3, 0)], 2)
    scan = {"enabled": True, "hits": [], "review": [], "prohibited": [[2.1, 3.2, "scan"], [4, 4.1, "scan"]]}
    ctx.w("scan.json").write_text(json.dumps(scan))
    for at in (0.5, 4.5, 5):
        assert stage.moment_fault(ctx, at) == stage.PRIVATE_MOMENT
    assert stage.moment_fault(ctx, 3.5) is None


@ffmpeg_only
def test_a_picture_that_reappears_just_inside_a_private_stretch(ctx_factory, tmp_path):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, runtime=4)
    dark = np.zeros((180, 320, 3), np.uint8)
    light = np.full_like(dark, 210)
    _film(ctx.take / "take.mp4", [light, dark, dark, dark, light, dark, dark, dark], 2)
    scan = {"enabled": True, "hits": [], "review": [], "prohibited": [[2.2, 3.1, "scan"]]}
    ctx.w("scan.json").write_text(json.dumps(scan))
    assert stage.moment_fault(ctx, 1.5) == stage.PRIVATE_MOMENT
    assert stage.moment_fault(ctx, 2) == stage.PRIVATE_MOMENT


@ffmpeg_only
def test_privacy_between_two_pictures_of_a_variable_rate_recording(ctx_factory, tmp_path):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, runtime=4)
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10:duration=4"]
    # The picture at 2 seconds stays on screen until 3.8 seconds.
    video = ["-vf", "select='not(between(n,21,37))'", "-fps_mode", "vfr", "-bf", "0"]
    subprocess.run([*command, *video, ctx.take / "take.mp4"], check=True)
    scan = {"enabled": True, "hits": [], "review": [], "prohibited": [[3.55, 3.61, "scan"]]}
    ctx.w("scan.json").write_text(json.dumps(scan))
    assert stage.moment_fault(ctx, 1.99) == stage.PRIVATE_MOMENT
    assert stage.moment_fault(ctx, 1) is None
    assert stage.moment_fault(ctx, 3.8) is None


@ffmpeg_only
def test_a_much_better_frame_outside_the_edit_is_only_offered(ctx_factory, tmp_path, film, monkeypatch):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, runtime=9.0)
    _parts(ctx, film, [(0.0, 2.0), (2.6, 4.2)], 9.4)

    def scores(*_a, outside, **_k):  # noqa: ANN002, ANN003, ANN202
        outside.append(_picked(8.5, total=9.0))
        return [_picked(t, total=1.0) for t in (1.0, 3.5)]

    monkeypatch.setattr(stage, "pick_frame_scores", scores)
    stage.thumbnails(ctx)
    doc = _doc(ctx)
    assert {card["source_t"] for card in doc["items"]} <= {1.0, 3.5}
    assert doc["outside"]["t"] == 8.5 and "not in the video" in doc["outside"]["why"]
    assert (ctx.outdir / doc["outside"]["picture"]).is_file()


@ffmpeg_only
@pytest.mark.parametrize("seen", ["in the cut-out", "in the finished picture"])
def test_a_card_whose_head_is_cut_takes_the_next_best_frame(ctx_factory, tmp_path, monkeypatch, seen):
    """The finished picture is checked again: a matte that lost half of the head is never shown."""
    from rushes.engines.matte import MATTE, fake_engine

    engine = fake_engine("disc", id="matte/fake-clean")
    MATTE.register(engine)
    picks = [_picked(t, total=9 - t) for t in (1.0, 5.0, 9.0)]
    monkeypatch.setattr(stage, "pick_frame_scores", lambda *_a, **_k: picks)
    real = stage.cached_cutouts

    def half_a_head(frames, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        out = real(frames, *args, **kwargs)
        for frame, (png, _info), (x, y, w, h) in zip(frames, out, kwargs["face_boxes"], strict=True):
            rgba = np.asarray(Image.open(png)).copy()
            rows, cols = np.mgrid[0 : rgba.shape[0], 0 : rgba.shape[1]]
            head = ((cols - x - w / 2) / (0.62 * w)) ** 2 + ((rows - y - 0.4 * h) / (0.72 * h)) ** 2 <= 1
            body = (((cols - x - w / 2) / (1.6 * w)) ** 2 + ((rows - y - 2.2 * h) / h) ** 2) <= 1
            rgba[..., 3] = 255 * (head | body | (rows > y + 2.2 * h) & (abs(cols - x - w / 2) < 1.6 * w))
            if "-1.000" in frame.name and seen == "in the cut-out":
                rgba[:, int(x + 0.6 * w) :, 3] = 0
            Image.fromarray(rgba).save(png)
        return out

    monkeypatch.setattr(stage, "cached_cutouts", half_a_head)
    if seen == "in the finished picture":
        checked, finished = stage._gate_results, []  # noqa: SLF001

        def halo_once(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            finished.append(1)
            return {**checked(*args, **kwargs), **({"edge_halo": False} if len(finished) == 1 else {})}

        monkeypatch.setattr(stage, "_gate_results", halo_once)
    try:
        ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"matte.engine": "matte/fake-clean", "thumbnails.count": 1})
        stage.thumbnails(ctx)
    finally:
        MATTE._engines.pop(engine.manifest.id, None)  # noqa: SLF001
    card = _doc(ctx)["items"][0]
    assert card["source_t"] == 5.0
    assert card["cutout"] and any("next best frame" in text for text in card["notices"])


@ffmpeg_only
@pytest.mark.parametrize("at, state", [(1.0, "followed"), (2.2, "not_possible")])
def test_an_approved_idea_is_followed_unless_its_frame_is_broken(ctx_factory, tmp_path, film, at, state):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, runtime=9.0)
    _parts(ctx, film, [(0.0, 9.4)], 9.4)
    (ctx.work / "pins").mkdir()
    ask = {"key": "thumbnail", "id": "", "at": at, "file": "take.mp4"}
    write_artifact(ctx.work / "pins" / "thumbnails.json", "pins", {"step": "thumbnails", "asks": [ask]})
    stage.thumbnails(ctx)
    (row,) = json.loads((ctx.work / "followed" / "thumbnails.json").read_text())["rows"]
    assert row["state"] == state and ("clean picture" in row["why"]) is (state != "followed")
    assert (_doc(ctx)["items"][0]["source_t"] == at) is (state == "followed")
