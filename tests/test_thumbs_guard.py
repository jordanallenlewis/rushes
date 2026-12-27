"""Words that a video says, in full, and clean frames with open eyes, or a plain picture (#1046, #1073)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from rushes.artifacts import read_artifact, write_artifact
from rushes.llm import TierAnswer
from rushes.stages import thumbnails as stage
from rushes.thumbs import concept, context, creative, frame_check, pick, pictures
from rushes.thumbs.band import fallback_headlines, headline_words
from rushes.thumbs.creative import CreativeRequest
from rushes.thumbs.said import cut_fault, fault, own_words_fault

from .test_thumbs import _stage_ctx, ffmpeg_only
from .thumb_scenes import H, W, boat, machine, mountains, person

FPS = 25
REAL = Path(__file__).parent / "fixtures" / "real"
TALK = (
    "The results went in the other direction. We start from a higher baseline than before. The climate warmed a fifth faster. "
    "It is only 10 degrees between us and the last ice age. We can't stop the melting ice. "
    "So the moon mission works, and everybody knows it. Ice is melting. The crew never returned 12 samples from the moon. "
    "Apollo returned 40 rocks in July. Why does the ice melt? Nobody knows why ice melts. If the ice melts, we lose the coast. "
    "Um, the river um rose 2 meters. Some say the earth is flat. There are more than 20 rivers here. Stop burning coal. "
    "Higher baseline. Climate change. It could have warmed 9 degrees."
)


# ---- words


@pytest.mark.parametrize(
    "scrap",
    "other direction|higher baseline|warmed a fifth|melting ice|the moon mission|the results went|results went other direction|"
    "climate change|20 rivers|10 degrees|lose the coast|the ice melts|earth is flat|crew never returned|only 10|ice".split("|"),
)
def test_a_scrap_of_a_sentence_is_refused(scrap):
    """The first two stood on the thumbnails of a finished interview; "20 rivers" and "10 degrees" lost their "only"."""
    assert fault(scrap.upper(), [TALK])


@pytest.mark.parametrize(
    "line",
    "only 10 degrees|moon mission works|the moon mission works|ice is melting|why does ice melt|why ice melts|stop burning coal|"
    "the river rose 2 meters|more than 20 rivers|returned 40 rocks".split("|"),
)
def test_words_that_say_something_pass(line):
    assert fault(line.upper(), [TALK]) is None


@pytest.mark.parametrize(
    "line", ["WE CAN STOP", "ICE WARMED CLIMATE", "ROCKS RETURNED", "RETURNED 12 SAMPLES", "WARMED 9 DEGREES"]
)
def test_words_that_are_not_said_are_refused(line):
    """Every word of "we can stop" was found in "we can't stop", and 12 samples were never returned."""
    assert fault(line, [TALK])


@pytest.mark.parametrize(
    ("talk", "line"),
    [
        ("The bridge did not kill 20 people.", "20 people"),
        ("We don't have 5 cats.", "5 cats"),
        ("Only one in 5 people is ill.", "5 people"),
        ("There are between 5 and 10 rivers.", "10 rivers"),
        ("It is only 10 percent warmer.", "only 10 percent"),
        ("The ice will vanish, if we do nothing.", "ice will vanish"),
        ("It is a rumor that the storm killed 20 people.", "killed 20 people"),
        ("He denied that Apollo returned 12 samples.", "returned 12 samples"),
        ("The moon landing was faked, according to some people.", "moon landing was faked"),
        ("The engine exploded, but only in the simulation.", "engine exploded"),
        ("My daughter asked me, why don't you stop it?", "my daughter asked me"),
        ("It is dangerous to stop taking your medicine.", "stop taking your medicine"),
        ("Why do you build rockets?", "build rockets"),
        ("The crew collected and returned 40 rocks.", "crew collected"),
        ("Ice is melting and cracking.", "ice is melting"),
        ("Many people want and need water.", "many people want"),
        ("We visited the united states, and it rained.", "the united states"),
        ("You need flour, water and salt.", "you need flour water"),
        ("Rent has doubled since 2015.", "rent has doubled since"),
        ("In the 1990s we had 12 stations.", "1990s we had 12 stations"),
        ("The river um lands on a rock.", "lands on a rock"),
        ("The crew quickly returned 12 samples.", "crew returned 12 samples"),
        ("The flour, water works.", "flour water works"),
        ("They say the storm killed 20 people.", "killed 20 people"),
        ("My daughter asked me, and she wanted ice cream.", "my daughter asked me"),
        ("3 trees, if any, survived.", "3 trees"),
        ("The ice is old. It is melting.", "it is melting"),
        ("Why ice melts at sea is known.", "why ice melts"),
        ("Stop burning coal near rivers.", "stop burning coal"),
        ("1969 rocks were found.", "1969 rocks"),
        ("We saw 2 million people.", "million people"),
        ("The climate class change.", "climate class change"),
        ("About 90% of the heat stays.", "90 of the heat"),
        ("The ice will vanish this year, if we do nothing.", "ice will vanish"),
        ("The bridge never collapsed during the night, but in the morning.", "bridge never collapsed"),
        ("The moon landing was faked in 1969, they claim.", "moon landing was faked"),
        ("Nobody works on Sunday.", "nobody works"),
        ("They claim the storm killed 20 people.", "killed 20 people"),
        ("Supposedly the storm killed 20 people.", "killed 20 people"),
        ("The storm killed 20 people, which is a lie.", "killed 20 people"),
        ("The storm killed 20 people, they claim.", "20 people"),
        ("The crew survived and that is a lie.", "crew survived"),
        ("It was -20 degrees.", "20 degrees"),
        ("Did the storm kill 20 people?", "20 people"),
        ("The storm could have killed 20 people.", "20 people"),
        ("We nearly lost 20 people.", "20 people"),
        ("In the film the storm killed 20 people.", "killed 20 people"),
    ],
)
def test_a_line_that_leaves_out_what_changes_it_is_refused(talk, line):
    """Denied, doubted, told by others, bound to a condition, or without its object."""
    assert fault(line, [talk])


@pytest.mark.parametrize(
    ("talk", "line"),
    [
        ("Only 9 trees survived the storm.", "only 9 trees"),
        ("There were only 9 trees left.", "only 9 trees"),
        ("In 1940 the bridge collapsed.", "bridge collapsed"),
        ("The bridge collapsed in 1940.", "bridge collapsed"),
        ("I'll show you how to bake bread.", "how to bake bread"),
        ("You need to stop burning coal.", "stop burning coal"),
        ("The crew collected and returned 40 rocks.", "returned 40 rocks"),
        ("If you look at the ice age, it was only 10 degrees colder than today.", "only 10 degrees colder"),
        ("Rent has doubled since 2015.", "rent has doubled since 2015"),
        ("Nobody believed us at first.", "nobody believed us at first"),
        ("Quit smoking today.", "quit smoking"),
        ("The trip cost $5. We left early.", "trip cost 5 dollars"),
        ("The trip cost $5. Coffee keeps you awake.", "coffee keeps you awake"),
        ("It cost $5 million.", "cost 5 million dollars"),
        ("We saw 10,000 people.", "10000 people"),
    ],
)
def test_a_line_that_only_leaves_out_when_or_who_passes(talk, line):
    assert fault(line, [talk]) is None


def test_in_another_language_only_a_whole_sentence_passes():
    talk = "Das Eis schmilzt schnell. Der Winter kommt wieder zurück und alle frieren sehr. Wir haben das Haus gebaut. " * 3
    assert fault("Das Eis schmilzt schnell", [talk]) is None
    assert fault("der Winter", [talk]) and fault("Eis schmilzt", [talk])


def test_a_part_of_a_title_is_a_phrase_or_nothing():
    assert cut_fault("THE OLDEST BRIDGE", "Used to have the oldest bridge in the valley, now it is gone") is None
    for title in (
        "Higher baseline for all climate models",
        "How we built a treehouse in one day",
        "Climate looks the other direction now",
    ):
        assert fallback_headlines([], title, 3) == [([], set())], title
        assert creative._title_words(title) == [], title


def test_every_word_is_a_whole_word():
    """Letters outside A to Z were dropped: "Café" became "CAF" and "Zürich" "ZRICH"."""
    assert fallback_headlines([], "Café Zürich closes")[0][0] == ["CAFÉ", "ZÜRICH", "CLOSES"]
    assert headline_words([], "Don’t *stop*")[0] == ["DON'T", "STOP"]
    assert creative._title_words("Why the Café can't open") == []
    assert creative._title_words("The Café can't open") == ["THE", "CAFÉ", "CAN'T", "OPEN"]
    # the fonts have no such letters: half of a line is worse than none
    assert fallback_headlines([], "Die Brücke von Київ") == [([], set())]
    # words that a person typed keep all that can be drawn
    assert headline_words([], "Folge 3 → Київ")[0] == ["FOLGE", "3"]


def _request(**changes):
    values = dict(title="What the ice tells us", transcript_excerpt=TALK, onscreen_text=[], frame_notes="", canvas={})
    return CreativeRequest(**{**values, **changes})


def _option(*lines, claim="ice"):
    rows = [{"text": line, "emphasis": i == 0, "color": "white"} for i, line in enumerate(lines)]
    return {"lines": rows, "claim": claim, "subject_side": "left", "mood": "cool"}


def _reply(*options):
    options = [options[i % len(options)] for i in range(6)]
    return {"schema": creative.SCHEMA_ID, "plate_topic": "frozen landscape", "options": options}


def test_a_models_scraps_go_back_to_it_with_the_reason():
    scraps = [_option("OTHER", "DIRECTION"), _option("HIGHER", "BASELINE"), _option("WARMED", "A FIFTH")]
    problems = creative.validate_creative(_reply(*scraps), _request())
    assert "'OTHER DIRECTION' is a scrap of a sentence" in problems[0]
    good = _option("ONLY", "10 DEGREES")
    assert creative.validate_creative(_reply(*scraps, good), _request()) == []
    assert " ".join(x["text"] for x in creative.select_creative(_reply(*scraps, good), _request())["lines"]) == "ONLY 10 DEGREES"


def test_an_excerpt_that_starts_in_mid_sentence_makes_no_sentence():
    whole = "Nobody ever said that ice is melting. Right."
    cut = _request(transcript_excerpt="ice is melting. Right.", spoken=whole)
    assert creative.validate_creative(_reply(_option("ICE IS", "MELTING")), cut)
    assert not creative.validate_creative(_reply(_option("ICE IS", "MELTING")), _request())


def test_a_scene_keeps_its_idea_and_loses_its_scrap():
    base = {"idea": "a melting globe", "claim": "ice", "layout": "scene", "before": "", "person": "left"}
    data = {
        "concepts": [
            {**base, "scene": "a globe of ice cream on a plain orange table", "words": "other direction"},
            {**base, "scene": "a polar bear on a green sofa beside a lamp", "words": "higher baseline"},
            {**base, "scene": "a red clock on a bright yellow wall", "words": "only 10 degrees"},
        ]
    }
    assert [c["words"] for c in concept.valid_concepts(data, _request())] == ["", "", "only 10 degrees"]


# ---- frames


def _moving(image: Image.Image, n: int, seed: int = 0) -> list[np.ndarray]:
    """``n`` frames of a hand-held shot: a little drift and fresh grain."""
    base, rng = np.asarray(image, np.int16), np.random.default_rng(seed)
    return [
        np.clip(np.roll(base, (i // 9, i // 6), (0, 1)) + rng.normal(0, 3, base.shape), 0, 255).astype(np.uint8) for i in range(n)
    ]


def _fade(a: np.ndarray, b: np.ndarray, n: int = FPS) -> list[np.ndarray]:
    return [np.uint8(a * (1 - x) + b * x) for x in np.linspace(0, 1, n + 2)[1:-1]]


def _film(path: Path, frames: list[np.ndarray]) -> Path:
    raw = b"".join(np.ascontiguousarray(frame).tobytes() for frame in frames)
    command = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-"]
    subprocess.run([*command, "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(path)], input=raw, check=True)
    return path


BLACK, WHITE = np.zeros((H, W, 3), np.uint8), np.full((H, W, 3), 255, np.uint8)


def _glitch(a: np.ndarray, b: np.ndarray, seed: int) -> np.ndarray:
    """An effect between two shots: slices thrown sideways, and black blocks."""
    rng = np.random.default_rng(seed)
    out = np.where(rng.random((H // 30, 1, 1)).repeat(30, 0) < 0.5, a, b).copy()
    for y in range(0, H, 30):
        out[y : y + 30] = np.roll(out[y : y + 30], int(rng.integers(-300, 300)), axis=1)
    for _ in range(9):
        y, x = int(rng.integers(0, H - 180)), int(rng.integers(0, W - 320))
        out[y : y + 180, x : x + 320] = 0
    return out


@pytest.fixture(scope="module")
def film(tmp_path_factory) -> Path:
    """0 fade in, 1 boat, 3 cross-fade, 4 machine, 6 fade to white, 7 fade from it, 8 mountains, a cut at 10, 10 person."""
    a, b, c, d = (_moving(image, 2 * FPS, i) for i, image in enumerate((boat(), machine(), mountains(), person())))
    parts = [_fade(BLACK, a[0]), a, _fade(a[-1], b[0]), b, _fade(b[-1], WHITE), _fade(WHITE, c[0]), c, d]
    return _film(tmp_path_factory.mktemp("film") / "film.mp4", [frame for part in parts for frame in part])


@ffmpeg_only
def test_blended_faded_glitched_and_blurred_frames_are_refused(film, tmp_path):
    for t in (0.2, 0.5, 0.8, 3.1, 3.5, 3.9, 6.2, 6.5, 6.8, 7.2, 7.5, 7.8):  # both ends and the middle of every fade
        assert frame_check.picture_fault(film, t) == frame_check.MIXED, t
    a, b = _moving(boat(), 40), _moving(machine(), 40)
    clip = _film(tmp_path / "glitch.mp4", [*a, *[_glitch(a[-1], b[0], i // 2) for i in range(10)], *b])
    assert all(frame_check.picture_fault(clip, (40 + k) / FPS) for k in range(10))
    clip = _film(
        tmp_path / "blend.mp4", [*a, np.uint8(a[-1] * 0.5 + b[0] * 0.5), *b]
    )  # one frame, as a changed frame rate leaves
    assert [bool(frame_check.picture_fault(clip, k / FPS)) for k in (39, 40, 41)] == [False, True, False]
    # both cameras travel on quickly during the fade
    left = np.concatenate([np.asarray(boat()), np.asarray(machine())], axis=1)
    right = np.concatenate([np.asarray(mountains()), np.asarray(person())], axis=1)
    mix = [min(1.0, max(0.0, (i - 17) / 26)) for i in range(60)]
    travel = [left[:, 16 * i :][:, :W] * (1 - x) + right[:, 16 * i :][:, :W] * x for i, x in enumerate(mix)]
    clip = _film(tmp_path / "travel.mp4", [np.uint8(frame) for frame in travel])
    refused = [bool(frame_check.picture_fault(clip, i / FPS)) for i in (5, 10, 24, 30, 36, 50, 55)]
    assert refused == [False, False, True, True, True, False, False]
    # in one shot: a dip to white, as it hides a cut, and one to black
    shot = _moving(person(), 60)
    dip = [max(0.0, 1 - abs(i - 30) / 12) for i in range(60)]
    for name, frames in {
        "white": [np.uint8(f * (1 - x) + 255 * x) for f, x in zip(shot, dip, strict=True)],
        "black": [np.uint8(f * (1 - x)) for f, x in zip(shot, dip, strict=True)],
    }.items():
        clip = _film(tmp_path / f"{name}.mp4", frames)
        assert all(frame_check.picture_fault(clip, i / FPS) for i in (22, 26, 34, 38)), name
    logo = cv2.GaussianBlur(np.asarray(person()), (0, 0), 7)
    cv2.putText(logo, "NEWS", (830, 60), cv2.FONT_HERSHEY_DUPLEX, 1.2, (255, 255, 255), 3)
    clip = _film(tmp_path / "logo.mp4", [logo] * 20)
    assert frame_check.picture_fault(clip, 0.4) == frame_check.BLURRED
    # a slow fade of moving footage: flames, then a tower
    clip = tmp_path / "real.mp4"
    parts = ["-t", "2.4", "-i", str(REAL / "engine.mp4"), "-ss", "3.4", "-t", "4", "-i", str(REAL / "engine.mp4")]
    joined = "[0]fps=25,settb=AVTB[a];[1]fps=25,settb=AVTB[b];[a][b]xfade=transition=fade:duration=2:offset=0.4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *parts, "-filter_complex", joined, "-an", str(clip)], check=True)
    assert [frame_check.picture_fault(clip, t) for t in (0.8, 1.2, 1.4, 1.8, 2.0)] == [frame_check.MIXED] * 5
    soft = [
        cv2.GaussianBlur(f, (0, 0), s) if (s := 8 - abs(i - 25) * 0.8) > 0.3 else f for i, f in enumerate(_moving(person(), 50))
    ]
    clip = _film(tmp_path / "focus.mp4", soft)
    assert frame_check.picture_fault(clip, 1.0) == frame_check.picture_fault(clip, 0.72) == frame_check.BLURRED
    assert frame_check.picture_fault(clip, 0.2) is None
    clip = _film(tmp_path / "soft.mp4", [cv2.GaussianBlur(f, (0, 0), 6) for f in _moving(person(), 30)])
    assert frame_check.picture_fault(clip, 0.5) == frame_check.BLURRED


@ffmpeg_only
def test_clean_frames_pass(film, tmp_path):
    for t in (1.1, 2.0, 2.9, 4.1, 5.0, 5.9, 8.1, 9.0, 9.92, 10.0, 10.04, 11.0, 11.9):  # also right beside a fade and a cut
        assert frame_check.picture_fault(film, t) is None, t
    wide = np.concatenate([np.asarray(x) for x in (boat(), machine(), mountains())], axis=1)
    night = (np.asarray(person()) * 0.5).astype(np.uint8)
    night[:, 500:] = 0
    view = np.asarray(mountains())

    def zoom(i: int) -> np.ndarray:
        w, h = int(W / (1 + i * 0.012)), int(H / (1 + i * 0.012))
        return cv2.resize(view[(H - h) // 2 : (H + h) // 2, (W - w) // 2 : (W + w) // 2], (W, H))

    lamp = [np.uint8(f * (1 - 0.3 * i / 50)) for i, f in enumerate(_moving(person(), 50))]
    sky = np.random.default_rng(3).normal(20, 2, (H, W, 3))
    cv2.circle(sky, (480, 200), 28, (230, 230, 220), -1)
    dim = (np.asarray(machine()) * 0.25).astype(np.uint8)  # a logo is far brighter than the sharp picture
    cv2.putText(dim, "NEWS", (830, 60), cv2.FONT_HERSHEY_DUPLEX, 1.2, (255, 255, 255), 3)
    close = cv2.GaussianBlur(np.asarray(mountains()), (0, 0), 7)  # a small sharp thing before a soft background
    cv2.circle(close, (480, 270), 50, (250, 240, 90), -1)
    clips = {
        "dim": [dim] * 50,
        "close": [close] * 50,
        "lamp": lamp,
        "moon": _moving(Image.fromarray(sky.clip(0, 255).astype(np.uint8)), 50),
        "pan": [wide[:, 24 * i : 24 * i + W] for i in range(50)],
        "night": _moving(Image.fromarray(night), 50),
        "zoom": [zoom(i) for i in range(50)],
    }
    for name, frames in clips.items():
        clip = _film(tmp_path / f"{name}.mp4", frames)
        assert [frame_check.picture_fault(clip, t) for t in (0.0, 0.4, 1.0, 1.6)] == [None] * 4, name


@ffmpeg_only
def test_real_footage_is_clean_but_for_its_cross_fade():
    fades = {
        t: frame_check.picture_fault(REAL / "engine.mp4", t)
        for t in (0.5, 1.4, 1.6, 2.6, 2.8, 2.9, 3.0, 3.1, 3.4, 5.0, 6.1, 6.3, 7.0)
    }
    assert {t for t, why in fades.items() if why} == {2.8, 2.9, 3.0, 3.1}
    for name in (
        "rocket-frost.webm",
        "rocket-stand.webm",
        "spacewalk-120.webm",
        "spacewalk-1800.webm",
        "studio.mp4",
        "weld-90.webm",
    ):
        assert [frame_check.picture_fault(REAL / name, t) for t in (0.2, 0.6)] == [None, None], name


def test_closed_eyes_are_closed_whatever_the_take_is_like():
    assert not frame_check.closed_eyes(None) and not frame_check.closed_eyes({"t": 1.0, "eye_open": None})
    assert not frame_check.closed_eyes({"eye_open": 0.9, "expression": {"blink": 0.1}})
    assert frame_check.closed_eyes({"eye_open": 0.6})
    assert frame_check.closed_eyes({"eye_open": 1.0, "expression": {"blink": 0.6}})  # shut all through the take


def test_the_portrait_search_returns_no_closed_eyes(tmp_path, monkeypatch):
    """With too few good frames it took the best closed mouth, eyes open or not."""
    noise = np.random.default_rng(1).integers(0, 255, (90, 160, 3), np.uint8)
    monkeypatch.setattr(pick, "grab_many", lambda _rush, times, *_a, **_k: (([t], noise) for t in times))
    faces = [{"t": t / 2, "box": [0.4, 0.3, 0.2, 0.3], "score": 0.9, "yaw": 0.0, "pitch": 0.0} for t in range(60)]
    analysis = {"fps": 2, "rushes": {"main": {"rush": "take.mp4", "faces": faces}}}

    def measure(t, _rgb):  # noqa: ANN001, ANN202
        return {"ear": 0.3, "mar": 0.02, "smile": 0.0, "gaze": 0.0, "blink": 0.9 if t > 6 else 0.05}

    rows = pick.pick_frame_scores(analysis, tmp_path / "take.mp4", 12, None, measure, windows=[(0, 30)])
    assert rows and all(row["t"] <= 6 for row in rows)


def test_the_picture_search_sees_shut_eyes(tmp_path, monkeypatch):
    """Somebody in footage that nobody presents: the frames where the landmarks find a blink are no covers."""
    image = np.asarray(person())
    monkeypatch.setattr(pick, "grab_many", lambda _rush, times, *_a, **_k: (([t], np.roll(image, int(t * 9), 1)) for t in times))
    monkeypatch.setattr(pick, "_face_hints", lambda: None)

    def measure(t, _rgb):  # noqa: ANN001, ANN202
        return {"blink": 0.9 if t < 5 else 0.05, "smile": 0.5, "mar": 0.02}

    measure.name = "mediapipe-face-landmarker"
    monkeypatch.setattr(pick, "default_measure", lambda: measure)
    box = [240 / W, 105 / H, 160 / W, 215 / H]
    faces = [{"t": t / 5, "box": box, "score": 0.9, "yaw": 0.0} for t in range(50)]
    monkeypatch.setattr(pictures, "portraits", lambda *_a, **_k: {})
    analysis = {"fps": 5, "rushes": {"main": {"rush": "take.mp4", "faces": faces}}}
    path = tmp_path / "take.mp4"
    rows = pick.pick_frame_scores(analysis, path, 3, windows=[(0, 5), (5, 10)], pictures_only=True)
    assert rows and all(row["t"] >= 5 for row in rows)
    assert pick.pick_frame_scores(analysis, path, 3, windows=[(0, 4)], pictures_only=True) == [], (
        "also when there is nothing else"
    )


def test_a_picture_with_shut_eyes_gives_way_to_another_of_its_shot():
    rng = np.random.default_rng(2)
    looks = {t: rng.integers(0, 255, (14, 24, 3)).astype(np.float32) for t in (1.0, 2.0)}
    rows = [
        {"t": 1.0, "shot": 0, "total": 0.6, "close": False, "eyes_closed": True},
        {"t": 2.0, "shot": 0, "total": 0.3, "close": False},
    ]
    assert [row["t"] for row in pictures.distinct(rows, looks, 3, 10)] == [2.0]
    rows = [{"t": t, "shot": 0, "total": total, "close": False} for t, total in ((1.0, 0.6), (2.0, 0.3))]
    assert [row["t"] for row in pictures.distinct(rows, looks, 3, 10, lambda row: 0.0 if row["t"] == 1.0 else 1.0)] == [2.0]


@ffmpeg_only
def test_an_insert_shows_a_clean_frame_or_none(film):
    def picked(first, last):  # noqa: ANN001, ANN202
        broll = {"inserts": {"a": {"file": str(film)}}, "spans": [{"insert": "a", "clip_f0": first * FPS, "clip_f1": last * FPS}]}
        return [row["t"] for row in context.broll_frames({**broll, "fps": FPS}, fault=frame_check.picture_fault)]

    assert picked(3.05, 3.95) == []
    (t,) = picked(3.0, 6.0)
    assert t > 4


# ---- the stage


def _edit(ctx, film: Path, pieces: list[tuple[float, float]], faces: bool = True) -> None:  # noqa: ANN001
    """The take is the made film, and the edit is these parts of it."""
    (ctx.take / "take.mp4").write_bytes(film.read_bytes())
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = [dict(edl["pieces"][0], src0=a, src1=b) for a, b in pieces]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    write_artifact(ctx.w("ingest.json"), "ingest", {**ingest, "fps": float(FPS), "duration": 12.0})
    if not faces:
        analysis = read_artifact(ctx.w("analysis.json"), "analysis")
        analysis["rushes"]["main"]["faces"] = []
        write_artifact(ctx.w("analysis.json"), "analysis", analysis)


def _doc(ctx) -> dict:  # noqa: ANN001
    return json.loads(ctx.o("thumbnails.json").read_text())


def _title(ctx, title: str, tier: str = "profile") -> None:  # noqa: ANN001
    ctx.o("meta.json").parent.mkdir(parents=True, exist_ok=True)
    ctx.o("meta.json").write_text(json.dumps({"snippet": {"title": title}}))
    ctx.w("copy.json").write_text(json.dumps({"title_source": {"tier": tier, "why": "", "title": title}}))


FADES = ((0, 1), (3, 4), (6, 8))


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "poster", "auto"])
def test_the_stage_never_uses_a_blended_frame_or_closed_eyes(ctx_factory, tmp_path, film, monkeypatch, style):
    """The picker's favourites are a cross-fade, a half fade to white and a blink."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": style, "thumbnails.poster.text": "A TEST"})
    _title(ctx, "Moon rocks up close")
    _edit(ctx, film, [(0.0, 12.0)])
    open_eyes = {"eye_open": 1.0, "face_sharpness_rel": 1.0, "expression": {"mouth_open": False, "mar": 0.02, "blink": 0.1}}
    blink = {**open_eyes, "expression": {**open_eyes["expression"], "blink": 0.8}}
    rows = [{"t": t, "total": 9.0, **open_eyes} for t in (3.5, 6.5)] + [{"t": 9.0, "total": 9.0, **blink}]
    rows += [{"t": t, "total": 1.0, **open_eyes} for t in (2.0, 5.0, 11.0)]
    monkeypatch.setattr(stage, "pick_frame_scores", lambda *_a, **_k: [dict(row) for row in rows])
    stage.thumbnails(ctx)
    assert sorted(card["source_t"] for card in _doc(ctx)["items"]) == [2.0, 5.0, 11.0]


@ffmpeg_only
def test_pictures_of_the_edit_are_never_in_a_fade(ctx_factory, tmp_path, film):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "poster", "thumbnails.poster.text": "A TEST"})
    _edit(
        ctx, film, [(0.1, 0.9), (3.1, 4.6), (6.1, 6.9), (7.2, 8.9)], faces=False
    )  # main took the cross-fade, and both half fades
    stage.thumbnails(ctx)
    times = [card["source_t"] for card in _doc(ctx)["items"]]
    assert times and not any(a < t < b - 0.04 for t in times for a, b in FADES)


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "band", "auto"])
def test_nothing_good_left_gives_the_best_clean_frame_without_words(ctx_factory, tmp_path, film, monkeypatch, style):
    """Every portrait has closed eyes: one clean frame of the edit, whole, and no word on it."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": style})
    _title(ctx, "Moon rocks up close")
    _edit(ctx, film, [(3.0, 5.0)])
    search = stage.pick_frame_scores

    def closed(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        if kwargs["pictures_only"]:
            return search(*args, **kwargs)
        return [{"t": t, "total": 5.0, "eye_open": 0.4, "expression": {"mouth_open": False, "mar": 0.02}} for t in (3.5, 4.5)]

    monkeypatch.setattr(stage, "pick_frame_scores", closed)
    stage.thumbnails(ctx)
    doc = _doc(ctx)
    (card,) = doc["items"]
    assert 4.0 <= card["source_t"] <= 5.0 and card["text"] == "" and card["cutout"] is None
    assert card["plates"][0]["kind"] == "presenter" and stage.ONLY_CLEAN in card["notices"]
    assert not any("package.title" in text for text in card["notices"])
    assert len(doc["missing"]) == 2


@ffmpeg_only
def test_a_weak_clean_picture_goes_before_a_drawn_background(ctx_factory, tmp_path, film, monkeypatch):
    """The only shot has a picture that is too weak to choose, and it is real."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "band"})
    _title(ctx, "Moon rocks up close")
    _edit(ctx, film, [(4.0, 6.0)], faces=False)
    monkeypatch.setattr(pictures, "MIN_TOTAL", 9.0)
    stage.thumbnails(ctx)
    (card,) = _doc(ctx)["items"]
    assert 4.0 <= card["source_t"] < 6.0 and card["text"] == ""


@ffmpeg_only
@pytest.mark.parametrize(
    ("style", "creative_provider"), [("face", "none"), ("face", "auto"), ("poster", "auto"), ("band", "none")]
)
@pytest.mark.parametrize(("title", "tier"), [("Higher baseline for all climate models", "rules"), ("Higher baseline", "local")])
def test_a_scrap_never_reaches_a_thumbnail(ctx_factory, tmp_path, film, monkeypatch, style, creative_provider, title, tier):
    """A title that a rule or a model took from the talk, and a writer that only has scraps: pictures without words."""
    values = {"thumbnails.style": style, "thumbnails.creative.provider": creative_provider}
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **values)
    _title(ctx, title, tier)
    _edit(ctx, film, [(0.0, 12.0)])
    said = TALK.split()
    write_artifact(ctx.w("words.json"), "words", [{"w": w, "t0": i / 10, "t1": i / 10 + 0.08} for i, w in enumerate(said)])
    asked = []

    def scraps(cfg, system, user, schema, check, **kwargs):  # noqa: ANN001, ANN003, ANN202
        asked.append(user)
        reply = _reply(_option("OTHER", "DIRECTION"), _option("HIGHER", "BASELINE"))
        assert any("scrap" in problem or "nobody says" in problem for problem in check(reply))
        return TierAnswer(None, None, "refused", [{"tier": "local", "ok": False, "error": "refused"}])

    monkeypatch.setattr(creative, "ask_tiers", scraps)
    stage.thumbnails(ctx)
    cards = _doc(ctx)["items"]
    assert cards and bool(asked) is (creative_provider == "auto")
    for card in cards:
        assert card["text"] == ""
        assert Image.open(card["file"]).size == (1280, 720) and card["source_t"] is not None


@ffmpeg_only
def test_a_long_line_of_a_model_is_not_cut_to_its_loudest_word(ctx_factory, tmp_path, film, monkeypatch):
    """A poster holds three words: of "ICE IS / MELTING FAST" only "MELTING FAST" was left."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "poster", "thumbnails.creative.provider": "auto"})
    _title(ctx, "What the ice tells us")
    _edit(ctx, film, [(0.0, 12.0)])
    said = "The ice is melting fast. We looked at it for years.".split()
    write_artifact(ctx.w("words.json"), "words", [{"w": w, "t0": i / 3 + 1, "t1": i / 3 + 1.2} for i, w in enumerate(said)])

    def ask(cfg, system, user, schema, check, **kwargs):  # noqa: ANN001, ANN003, ANN202
        reply = _reply(_option("MELTING FAST", "ICE IS") | {"lines": [*reversed(_option("MELTING FAST", "ICE IS")["lines"])]})
        assert check(reply) == []
        return TierAnswer(reply, "local", "ok", [{"tier": "local", "ok": True}])

    monkeypatch.setattr(creative, "ask_tiers", ask)
    stage.thumbnails(ctx)
    assert {card["text"] for card in _doc(ctx)["items"]} == {""}


@ffmpeg_only
def test_a_persons_own_words_and_frame_stay_as_they_are(ctx_factory, tmp_path, film):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "poster", "thumbnails.count": 1})
    _title(ctx, "Moon rocks up close")
    _edit(ctx, film, [(0.0, 12.0)])
    write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": {"text": "other direction", "frame": 3.5}})
    stage.thumbnails(ctx)
    (card,) = _doc(ctx)["items"]
    assert card["text"] == "OTHER DIRECTION" and card["source_t"] == 3.5


def _says(ctx, text: str, every: float = 0.1) -> None:  # noqa: ANN001
    rows = [{"w": w, "t0": i * every, "t1": (i + 0.8) * every} for i, w in enumerate(text.split())]
    write_artifact(ctx.w("words.json"), "words", rows)


@pytest.mark.parametrize(
    ("title", "works"),
    [
        ("Why ice melts", True),
        ("The ice is melting", True),
        ("Higher baseline", False),
        ("Ice cream melts", False),
        ("Melting ice", False),
    ],
)
def test_a_title_that_a_model_wrote_is_complete_and_in_the_words_of_the_talk(ctx_factory, title, works):
    ctx = ctx_factory()
    _title(ctx, title, "local")
    _says(ctx, TALK)
    assert (stage._title_needs_context(ctx, title) is None) is works


@pytest.mark.parametrize(
    ("title", "talk", "works"),
    [
        ("We Can Stop the Ice", "We can't stop the ice.", False),
        ("We Can't Stop the Ice", "We can't stop the ice.", True),
        ("Ice Is Not Melting", "The ice is melting.", False),
        ("The Storm Killed 20 People", "It is a myth that the storm killed 20 people.", False),
        ("Rocks Returned Apollo", "Apollo returned rocks.", False),
        ("The Bridge Collapsed", "The bridge stood. But the bridge never collapsed.", False),
        ("Why Bridges Collapse", "The bridge collapsed.", True),
        ("The Bridge Collapsed", "The bridge almost collapsed.", False),
        ("The Bridge Is Safe", "Is the bridge safe?", False),
        ("Why I Quit My Job", "Last year I quit my job. My mother said I was crazy to quit my job.", True),
        ("How to Bake Bread", "I show you how we bake bread. You don't need a machine to bake bread.", True),
        ("I Survived 7 Days Alone", "I was alone for 7 days, and I survived.", True),
    ],
)
def test_a_title_that_a_model_wrote_is_true_to_the_talk(title, talk, works):
    assert (own_words_fault(title, talk) is None) is works


def test_a_folders_name_that_a_person_gave_only_has_to_be_clear(ctx_factory):
    ctx = ctx_factory()
    _says(ctx, TALK)
    _title(ctx, "Iceland Road Trip", "folder")
    assert stage._title_needs_context(ctx, "Iceland Road Trip") is None


@ffmpeg_only
@pytest.mark.parametrize("style", ["face", "poster"])
def test_the_writer_is_held_to_whole_sentences_also_where_its_excerpt_ends(ctx_factory, tmp_path, film, monkeypatch, style):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": style, "thumbnails.creative.provider": "auto"})
    _title(ctx, "Moon rocks up close")
    _edit(ctx, film, [(0.0, 12.0)])
    start = "We talk about it. " * 200
    start = start[: 2400 - len("The ice is melting")].rsplit(". ", 1)[0] + "."
    start += "x" * (2400 - len(" The ice is melting") - len(start))
    _says(ctx, f"{start}. The ice is melting in films only", 0.01)
    answers = []

    def ask(cfg, system, user, schema, check, **kwargs):  # noqa: ANN001, ANN003, ANN202
        answers.append(check(_reply(_option("ICE IS", "MELTING"))))
        return TierAnswer(None, None, "refused", [])

    monkeypatch.setattr(creative, "ask_tiers", ask)
    stage.thumbnails(ctx)
    assert answers and all(any("scrap" in problem for problem in problems) for problems in answers)


@ffmpeg_only
def test_the_face_design_without_a_line_shows_the_whole_frame(ctx_factory, tmp_path, film, monkeypatch):
    """The title is too long for its short lines, and the writer has only scraps."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "face", "thumbnails.creative.provider": "auto"})
    _title(ctx, "How we built a treehouse in one day")
    _edit(ctx, film, [(0.0, 12.0)])
    monkeypatch.setattr(creative, "ask_tiers", lambda *_a, **_k: TierAnswer(None, None, "refused", []))
    stage.thumbnails(ctx)
    cards = _doc(ctx)["items"]
    assert len(cards) == 3
    for card in cards:
        assert card["text"] == "" and card["layout"] == "band" and stage.NO_LINE in card["notices"]
        assert card["source_t"] is not None and card["gates"]["readable_at_168"] and card["score"]["rank"]


@ffmpeg_only
def test_frames_of_other_shots_are_held_to_the_same(ctx_factory, tmp_path, film, monkeypatch):
    """Without a good portrait the covers come from shots that show no face: here one of them lies in a fade."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "poster", "thumbnails.poster.text": "A TEST"})
    _edit(ctx, film, [(3.1, 3.9), (4.1, 5.9), (10.1, 11.9)])
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    for sample in analysis["rushes"]["main"]["faces"]:
        if sample["t"] < 9:
            sample.update(box=None, score=None, frontal=False, n=0)
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    search = stage.pick_frame_scores

    def closed(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return search(*args, **kwargs) if kwargs["pictures_only"] else [{"t": 11.0, "total": 5.0, "eye_open": 0.4}]

    monkeypatch.setattr(stage, "pick_frame_scores", closed)
    monkeypatch.setattr(pick.frame_check, "picture_fault", lambda _src, t: "a fade" if 3 < t < 4 else None)
    stage.thumbnails(ctx)
    times = [card["source_t"] for card in _doc(ctx)["items"]]
    assert times and all(4 < t < 6 for t in times)


def test_a_title_keeps_its_signs():
    assert fallback_headlines([], "Why 3×3 wins")[0][0] == ["WHY", "3×3", "WINS"]
    assert fallback_headlines([], "C# for $100")[0][0] == ["C#", "FOR", "$100"]
    assert headline_words([], "5 µm accuracy")[0] == ["5", "µM", "ACCURACY"]
    for title in ("Why 3×3 wins", "50% off", "Living at -40 degrees", "10,000 people came", "5:30 morning routine"):
        assert not creative.fits_plain(title), title  # its lines have no signs
