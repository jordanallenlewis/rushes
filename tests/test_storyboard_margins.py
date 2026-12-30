"""How near the check of the storyboard comes to a false alarm, and to missing a fault (#849).

Real public footage (tests/fixtures/real) and the sample voice, changed the way a finished video changes them: every right
part has to pass with room to spare, every wrong one has to be found. The numbers behind the limits in
``rushes.storyboard.check`` come from here: ``pytest -s`` prints them."""

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.stages import qa
from rushes.storyboard import check

from .conftest import SMALL_SET, SampleRun, atomic_ffmpeg, has_ffmpeg
from .test_storyboard_approve import approve_cli, board, edit, go
from .test_storyboard_check import faults, judge, over

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
REAL = Path(__file__).parent / "fixtures/real"
SAMPLE = Path(__file__).parents[1] / "examples/sample-take"
# the last two are two views of one place: alike, and not the same
SCENES = ["rocket-frost.webm", "rocket-stand.webm", "spacewalk-120.webm", "studio.mp4", "spacewalk-600.webm",
          "spacewalk-1200.webm", "spacewalk-1800.webm"]  # fmt: skip


# --------------------------------------------------------------------------------------------------------- pictures
def _crop(im, zoom, ax, ay, ratio=16 / 9):
    import cv2

    h, w = im.shape[:2]
    cw, ch = min(w, h * ratio) / zoom, min(h, w / ratio) / zoom
    x, y = (w - cw) * ax, (h - ch) * ay
    size = (960, round(960 / ratio)) if ratio >= 1 else (540, 960)
    return cv2.resize(im[round(y) : round(y + ch), round(x) : round(x + cw)], size, interpolation=cv2.INTER_AREA)


def _grade(im, how):
    x = im / 255.0
    light = x.mean(axis=2, keepdims=True)
    x = {
        "black and white": lambda: np.repeat(light, 3, axis=2),
        "teal and orange": lambda: x + (light - 0.5) * np.array([0.5, 0.05, -0.45]),
        "hard": lambda: 1 / (1 + np.exp(-(x - 0.5) * 9)),
        "faded": lambda: 0.18 + x * 0.6,
        "dark": lambda: x**1.9 * 0.8,
    }[how]()
    return (x.clip(0, 1) * 255).astype(np.uint8)


def _written(im, rows):
    import cv2

    im, (h, w) = im.copy(), im.shape[:2]
    for i in range(rows):
        cv2.putText(im, "WORDS OF A CAPTION", (int(w * 0.05), int(h * (0.86 - 0.14 * i))), 2, w / 500, (255, 255, 255), 6)
    return im


def _corner(im, small):
    import cv2

    im, (h, w) = im.copy(), im.shape[:2]
    bw, bh = int(w * 0.27), int(h * 0.3)
    im[h - bh - 20 : h - 20, w - bw - 20 : w - 20] = cv2.resize(small, (bw, bh))
    return im


def _bars(im, size, blur):
    import cv2

    w, h = size
    k = min(w / im.shape[1], h / im.shape[0])
    inner = cv2.resize(im, (round(im.shape[1] * k), round(im.shape[0] * k)))
    out = cv2.GaussianBlur(cv2.resize(im, size), (0, 0), 25) // 2 if blur else np.zeros((h, w, 3), np.uint8)
    y, x = (h - inner.shape[0]) // 2, (w - inner.shape[1]) // 2
    out[y : y + inner.shape[0], x : x + inner.shape[1]] = inner
    return out


def _squeezed(im):
    """As a small, hard compressed video shows it."""
    import cv2

    ok, raw = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 25])
    return cv2.imdecode(raw, 1)


def _changed(im, other, small):
    import cv2

    rng = np.random.default_rng(3)
    place = lambda: (rng.random(), rng.random())  # noqa: E731
    out = {f"colour: {k}": _grade(im, k) for k in ("black and white", "teal and orange", "hard", "faded", "dark")}
    out |= {"caption": _written(im, 1), "caption of two lines": _written(im, 2), "camera picture": _corner(im, small)}
    out |= {f"moved in {z}x": _crop(im, z, *place()) for z in (1.1, 1.4, 1.9)}
    out |= {"upright": _crop(im, 1.0, 0.4, 0.5, 9 / 16), "upright, moved in 1.3x": _crop(im, 1.3, 0.4, 0.5, 9 / 16)}
    out |= {"bars": _bars(im, (540, 960), False), "blurred bars": _bars(im, (540, 960), True)}
    out["dissolve, a third of another picture"] = cv2.addWeighted(im, 0.67, cv2.resize(other, im.shape[1::-1]), 0.33, 0)
    out["moved in, coloured, caption, camera picture"] = _corner(
        _written(_grade(_crop(im, 1.35, *place()), "teal and orange"), 1), small
    )
    return {k: _squeezed(v).astype(np.float32) for k, v in out.items()}


def test_the_right_picture_and_a_wrong_one_are_far_apart():
    stills = {n: check._still(REAL / n, 0.5, (960, 540)).astype(np.uint8) for n in SCENES}
    small = check._still(REAL / "weld-90.webm", 0.5, (960, 540)).astype(np.uint8)
    points = {n: check.details(im) for n, im in stills.items()}
    right: dict[str, list[int]] = {}
    wrong: dict[str, list[int]] = {}
    for i, (name, im) in enumerate(stills.items()):
        mixed = SCENES[i - 2]
        for how, seen in _changed(im, stills[mixed], small).items():
            p = check.details(seen)
            right.setdefault(how, []).append(check.spots(p, points[name])[0])
            others = [n for n in SCENES if n != name and not (n == mixed and how.startswith("dissolve"))]
            wrong.setdefault(how, []).extend(check.spots(p, points[n])[0] for n in others)
    for how in right:
        print(f"{how:46s} right {min(right[how]):4d} at least   wrong {max(wrong[how])} at most")
    assert min(min(v) for v in right.values()) >= 2 * check.SPOTS
    assert max(max(v) for v in wrong.values()) <= check.SPOTS - 2


def test_a_plain_picture_is_never_judged(tmp_path):
    """On finished edits a comparison by light and colour took three of 62 wrong clips for the right one."""
    film = tmp_path / "film.mp4"
    grey = "gradients=s=640x360:r=30:d=3:c0=navy:c1=orange:x0=0:y0=0:x1=640:y1=360:seed=1"
    atomic_ffmpeg(film, "-f", "lavfi", "-i", grey, "-pix_fmt", "yuv420p")
    look, _ = _look([_piece(0.0, 0, 90)], [], check.Film(film, 30.0, 0, (640, 360)), film)
    ask = {"key": "beat:00/picture", "id": "beat:00", "show": {"file": "plain.mp4", "from": 0.0, "still": False}}
    assert look._shown(ask, {"f0": 0, "f1": 90, "clip_f0": 0}, "plain.mp4", film) == ""
    assert "too little detail" in look.unsure[0]["why"]


# ----------------------------------------------------------------------------------------------------------- sounds
def _af(x, chain):
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "f32le",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-i",
        "-",
        "-af",
        chain,
        "-ac",
        "1",
        "-ar",
        "16000",
    ]
    raw = subprocess.run([*cmd, "-f", "f32le", "-"], input=x.astype(np.float32).tobytes(), capture_output=True, check=True).stdout
    y = np.frombuffer(raw, np.float32)
    return np.pad(y, (0, max(0, len(x) - len(y))))[: len(x)]


def music(n, rate=16000, seed=2):
    t, y, rng = np.arange(n) / rate, np.zeros(n), np.random.default_rng(seed)
    for k, f in enumerate((110, 165, 220, 277, 330, 660)):
        y += np.sin(2 * np.pi * f * t + k) * (0.6 + 0.4 * np.sin(2 * np.pi * t * 0.46 + k)) / 5
    for i in range(0, n, int(0.545 * rate)):
        m = min(n - i, rate // 5)
        y[i : i + m] += rng.standard_normal(m) * np.exp(-np.arange(m) / (rate * 0.04)) * 0.8
    return y.astype(np.float32)


def _loud(x):
    return float(np.sqrt((x[np.abs(x) > 1e-3] ** 2).mean()))


def test_the_right_words_and_other_words_are_far_apart():
    voice = check.Film(SAMPLE / "take.mp4", 30.0, 0, (1, 1))._wave("film") / 32768.0
    words = json.loads((SAMPLE / "transcript.json").read_text())["words"]
    rng = np.random.default_rng(1)
    noise = rng.standard_normal(len(voice)).astype(np.float32) * _loud(voice)
    bed, finish = music(len(voice)), "highpass=f=90,equalizer=f=3000:t=q:w=1:g=6,acompressor=threshold=0.05:ratio=8:attack=5:release=80:makeup=4,alimiter=limit=0.5"  # fmt: skip
    bed *= _loud(voice) / _loud(bed)
    noisy, very = voice + noise * 0.25, voice + noise * 0.7
    cleaned = _af(noisy, "afftdn=nr=40:nf=-25")
    cases = {
        "as recorded": (voice, voice),
        "music 12 dB under the voice": (voice, voice + bed * 0.25),
        "music 6 dB under the voice": (voice, voice + bed * 0.5),
        "music as loud as the voice": (voice, voice + bed),
        "noise 12 dB under the voice, removed": (noisy, cleaned),
        "noise 3 dB under the voice, removed": (very, _af(very, "afftdn=nr=60:nf=-20")),
        "noise removed, music": (noisy, cleaned + bed * 0.25),
        "a strong voice finish, music": (voice, _af(voice, finish) + bed * 0.3),
        "40 ms late": (voice, np.roll(voice, 640)),
    }
    spans, at = [], 0
    while at < len(words):  # stretches of speech between one and six seconds
        end = min(len(words) - 1, at + int(rng.integers(3, 16)))
        spans.append(
            (float(words[at]["t0" if "t0" in words[at] else "start"]), float(words[end]["t1" if "t1" in words[end] else "end"]))
        )
        at = end + 1
    pcm = lambda x: (x.clip(-1, 1) * 32767).astype(np.int16)  # noqa: E731
    least, most = 1.0, 0.0
    for name, (recorded, finished) in cases.items():
        film = check.Film(
            Path("film"), 100.0, 0, (1, 1), voice=Path("voice"), _waves={"film": pcm(finished), "voice": pcm(recorded)}
        )
        right, wrong = [], []
        for a, b in spans:
            n = round((b - a) * 100)
            if (own := film.sounds_like(round(a * 100), round(a * 100) + n, a)) is None:
                continue
            right.append(own)
            others = [
                film.sounds_like(round(a * 100), round(a * 100) + min(n, round((y - x) * 100)), x) for x, y in spans if x != a
            ]
            wrong += [o for o in others if o is not None]
        print(f"{name:40s} right {min(right):.2f} at least   wrong {max(wrong):.2f} at most   {len(right)} stretches")
        least, most = min(least, *right), max(most, *wrong)
    assert least >= check.SAME_SOUND + 0.05 and most <= check.SAME_SOUND - 0.04, (least, most)


# ------------------------------------------------------------------------------------------------------- the camera
def test_a_camera_move_is_measured_in_the_finished_picture(tmp_path):
    still = tmp_path / "main.mp4"
    src = ["-stream_loop", "4", "-i", REAL / "rocket-frost.webm", "-vf", "fps=30,scale=1280:720", "-t", "4", "-an"]
    atomic_ffmpeg(still, *src, "-pix_fmt", "yuv420p")
    big = lambda s: f"scale=w='2*trunc(640*(1+{s}*t/4)/2)':h=-2:eval=frame:flags=bicubic,crop=640:360"  # noqa: E731
    pieces = [{"src0": 0.0, "src1": 4.0, "f0": 0, "f1": 120, "out0": 0.0, "out1": 4.0}]
    docs = {"words": [], "ingest": {"main": str(still), "duration": 4.0, "offsets": {}}, "edl": {"pieces": pieces}}
    ask = {"key": "beat:00/camera", "id": "beat:00", "words": [], "spans": [[0.0, 4.0]]}
    for size in (0.06, 0.1):
        docs["moves"] = {"moves": [{"ask": ask["key"], "f0": 0, "f1": 120, "scale0": 1.0, "scale1": 1 + size}]}
        for name, moved, ok in (("moves", size, True), ("still", 0.0, False)):
            film = tmp_path / f"{name}.mp4"
            grade = ",eq=contrast=1.2:saturation=0.4,drawbox=x=100:y=290:w=440:h=50:c=white:t=fill"
            if moved or not film.exists():  # the no-movement control is identical at both requested zooms
                atomic_ffmpeg(film, "-i", still, "-vf", big(moved) + grade, "-pix_fmt", "yuv420p")
            clock = check.follow.Clock(pieces, [], 30.0)
            look = check._Look(
                clock, docs, check.Film(film, 30.0, 0, (640, 360)), {}, {"parts": []}, {"cut": [], "moves": [ask]}, ""
            )
            said = look._moves(ask)
            assert look.count["cameras"] == 1 and (said == "") is ok, (size, name, said)


def test_a_move_in_a_part_held_still_is_reported():
    pieces = [{"src0": 0.0, "src1": 4.0, "f0": 0, "f1": 120, "out0": 0.0, "out1": 4.0}]
    ask = {"key": "beat:00/still", "id": "beat:00", "words": [], "spans": [[0.0, 4.0]]}
    row = {"kind": "push-in", "f0": 0, "f1": 120, "scale0": 1.0, "scale1": 1.05}
    for move, ok in (
        (row, False),
        (row | {"kind": "cut-cover"}, True),
        (row | {"scale1": 1.0}, True),
        (row | {"f0": 200, "f1": 300}, True),
    ):
        docs = {"words": [], "ingest": {}, "edl": {"pieces": pieces}, "moves": {"moves": [move]}}
        look = check._Look(check.follow.Clock(pieces, [], 30.0), docs, None, {}, {"parts": []}, {"cut": [], "moves": [ask]}, "")
        assert (look._moves(ask) == "") is ok, move


# ------------------------------------------------------------------------------------------- whole made-up videos
LOOKS = {
    # an upright video in 24 frames a second from noisy sound, with music, strong colours, captions over the pictures
    "upright": [
        "render.width=216",
        "render.height=384",
        "render.fps=24",
        "picture.fit=crop",
        "captions.burn=true",
        "picture.eq=contrast=1.35:saturation=1.7:brightness=0.05",
    ],  # fmt: skip
    # quick black and white pictures in 60 frames a second, with bars
    # Keep 640x360 here. Smaller captions on the busy cutaway fail the legibility gate.
    "quick": ["render.fps=60", "picture.fit=pad", "picture.eq=saturation=0:contrast=1.2", "captions.burn=true"],
}


def _noisy_board(sample_run, capsys):
    """Both formats start with exactly the same noisy footage, bed, sketch and cutaways."""
    import soundfile as sf

    take = sample_run.take
    noise = "[1:a]volume=0.02[n];[0:a][n]amix=inputs=2:duration=first:normalize=0[a]"
    was = ["-i", take / "take.mp4", "-f", "lavfi", "-i", "anoisesrc=r=48000:a=1:c=pink:seed=849", "-stream_loop", "-1"]
    picture = [
        "-i",
        REAL / "rocket-frost.webm",
        "-filter_complex",
        noise,
        "-map",
        "2:v",
        "-map",
        "[a]",
        "-vf",
        "fps=30,scale=640:360",
    ]
    atomic_ffmpeg(take / "new.mp4", *was, *picture, "-t", "51", "-preset", "ultrafast", "-pix_fmt", "yuv420p")
    (take / "new.mp4").replace(take / "take.mp4")
    y = music(48000 * 40, 48000)
    sf.write(sample_run.base / "bed.wav", np.stack([y, y], 1) * 0.2, 48000)
    lic = {"id": "bed", "title": "bed", "kind": "music", "licence": "CC0-1.0", "source": "made by the test", "author": "test"}
    (sample_run.base / "bed.licence.json").write_text(json.dumps(lic))
    board(sample_run, capsys)
    for n in ("1200", "1800"):
        loop = ["-stream_loop", "7", "-i", REAL / f"spacewalk-{n}.webm", "-vf", "fps=30,scale=640:360", "-an"]
        atomic_ffmpeg(take / f"walk-{n}.mp4", *loop, "-pix_fmt", "yuv420p")


@pytest.mark.e2e
@pytest.mark.parametrize("look", LOOKS)
def test_a_whole_video_passes_and_every_planted_fault_is_found(tmp_path, sample_take, capsys, look, share_run, monkeypatch):
    # The original edit is discarded when we replace its footage. Start with just the recording and transcript.
    base = tmp_path / "noisy"
    base.mkdir()
    take = sample_take.rename(base / "take")
    sample_run = SampleRun(take, base / "out", 0, {}, [], base=base)

    # The reference shots never change. Read every version of the finished master afresh.
    still = check._still
    reference = {}

    def frame(path, t, size):
        if path.parent != take:
            return still(path, t, size)
        key = path, t, size
        if key not in reference:
            reference[key] = still(path, t, size)
        return reference[key]

    monkeypatch.setattr(check, "_still", frame)
    share_run("noisy-board", sample_run, lambda: _noisy_board(sample_run, capsys))
    sizes = [s for s in SMALL_SET if not s.startswith("render.")]
    sets = [x for s in sizes + LOOKS[look] for x in ("--set", s)]
    sets += [
        "--set",
        'qa.warn_only=["edges_clean", "true_peak", "pause_floor"]',
    ]  # the noise is meant; what is judged here is the storyboard
    sets += ["--set", f"audio.music={sample_run.base / 'bed.wav'}", "--set", "audio.music_duck_db=9"]
    f = sample_run.out / "work/storyboard/proposal.json"
    doc = json.loads(f.read_text())
    kept = sorted((b for b in doc["beats"] if b["keep"]), key=lambda b: b["at"]["t0"] - b["at"]["t1"])
    clip = lambda n, b, hold: {"kind": "clip", "file": f"walk-{n}.mp4", "from": 1.0, "hold": hold, "why": "it shows it", "otherwise": b["seen"]}  # noqa: E731, E501 # fmt: skip
    one, two = kept[:2]
    one["seen"], two["seen"] = clip("1200", one, 2.0), clip("1800", two, 1.0 if look == "quick" else 2.5)
    one["next"] = {"join": "dissolve", "why": "time passes"}
    write_artifact(f, "storyboard", doc)
    edit(sample_run, f"order/{kept[2]['id']}", {"rank": -1.0}, "first")
    assert approve_cli(sample_run) == 0
    rc, out = go(sample_run, capsys, *sets)
    got = json.loads((sample_run.out / "out/qa.json").read_text())
    failed = {k: got["info"].get(k) for k, v in got["gates"].items() if not v}
    assert rc == 0, (out.get("error"), failed, got["info"].get("loudness"), got["gates"])
    overrides = [s for s in sets if s != "--set"]

    # QA already judged this clean master. Re-run the same gate below after each fault.
    ok, res = got["gates"]["storyboard_match"], got["info"]["storyboard_match"]
    print(look, json.dumps({k: res[k] for k in ("looked_at", "nearest", "how", "text")}, indent=1))
    assert ok and res["as_approved"] == res["parts"], res["text"]
    assert res["looked_at"]["sounds"] >= 4 and res["looked_at"]["pictures"] == 2 and res["looked_at"]["captions"] >= 3
    assert res["nearest"]["sound"]["value"] >= 1.3 * check.SAME_SOUND and res["nearest"]["picture"]["value"] >= 2 * check.SPOTS

    edl = read_artifact(sample_run.out / "work/edl.json", "edl")
    master = read_artifact(sample_run.out / "out/master.json", "master")
    lead = qa.master_offset_s(edl, master)
    spans = {s["insert"]: s for s in read_artifact(sample_run.out / "work/broll.json", "broll")["spans"]}
    w, h = master["width"], master["height"]
    # the other of the two similar views
    s = spans["walk-1200.mp4"]
    fit = f"[1:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}[c]"
    lay = f"{fit};[0:v][c]overlay=enable='between(t,{s['out0'] + lead - 0.01},{s['out1'] + lead + 0.01})':shortest=0[o]"
    more = [
        "-stream_loop",
        "20",
        "-i",
        sample_run.take / "walk-1800.mp4",
        "-filter_complex",
        lay,
        "-map",
        "[o]",
        "-map",
        "0:a",
        "-c:a",
        "copy",
    ]
    over(sample_run, *more, "-t", str(edl["runtime"] + lead))
    ok, res = judge(sample_run, *overrides)
    assert not ok and any(d["id"] == one["id"] and "does not show walk-1200.mp4" in d["why"] for d in faults(res)), res["text"]
    # the halves of the sound the other way round; the quiet before the first part stays, so the other part starts where its picture does
    cut = next(p["out0"] for p in edl["pieces"] if p["out0"] > edl["runtime"] / 3) + lead
    cuts = [("l", f"0:{lead}"), ("b", f"{cut}"), ("a", f"{lead}:{cut}")]
    swap = ";".join(f"[0:a]atrim={at},asetpts=N/SR/TB[{n}]" for n, at in cuts) + ";[l][b][a]concat=n=3:v=0:a=1[o]"
    over(sample_run, "-filter_complex", swap, "-map", "0:v", "-map", "[o]", audio_only=True)
    ok, res = judge(sample_run, *overrides)
    assert not ok and any("is heard there instead" in d["why"] for d in faults(res)), res["text"]
    # no captions
    over(sample_run, "-vf", "drawbox=y=ih*0.5:h=ih*0.5:c=0x305070:t=fill", "-c:a", "copy")
    ok, res = judge(sample_run, *overrides)
    seen = [u for u in res["unsure"] if u["what"] == "The captions"]
    assert ok and any("could not be seen" in u["why"] for u in seen), res  # shown, and never a reason to stop


# ----------------------------------------------------------------------------- what finished edits of real footage taught
def _look(pieces, words, film, main, **docs):
    clock = check.follow.Clock(pieces, words, 30.0)
    docs = {
        "words": words,
        "ingest": {"main": str(main), "duration": 60.0, "offsets": {}},
        "edl": {"pieces": pieces, "fps": 30},
    } | docs
    parts = [{"id": f"beat:0{k}", "n": k + 1, "title": ""} for k in range(len(pieces))]
    asks = [
        {"key": f"beat:0{k}/words", "id": f"beat:0{k}", "words": [], "sure": [], "spans": [[p["src0"], p["src1"]]]}
        for k, p in enumerate(pieces)
    ]
    return check._Look(clock, docs, film, {}, {"parts": parts}, {"cut": asks}, ""), asks


def _piece(src0, f0, n, **more):
    at = {"src0": src0, "src1": src0 + n / 30, "f0": f0, "f1": f0 + n, "out0": f0 / 30, "out1": (f0 + n) / 30}
    return at | more


@pytest.fixture(scope="module")
def scenes(tmp_path_factory):
    """Four seconds each of three places, as one recording."""
    f = tmp_path_factory.mktemp("scenes") / "main.mp4"
    names = [n for n in SCENES if n.endswith(".webm")][:3]
    files = [x for n in names for x in ("-stream_loop", "9", "-t", "4", "-i", REAL / n)]
    fit = ";".join(f"[{k}:v]fps=30,scale=640:360,setsar=1,trim=duration=4[v{k}]" for k in range(3))
    atomic_ffmpeg(f, *files, "-filter_complex", f"{fit};[v0][v1][v2]concat=n=3[o]", "-map", "[o]", "-pix_fmt", "yuv420p")
    return f


def test_a_held_stretch_is_compared_with_the_frame_it_holds(scenes):
    """The recording cuts away inside the part; the finished video holds the frame before that."""
    piece = _piece(3.0, 0, 90, hold=[[30, 90]])  # its second and third second show another place in the recording
    assert check.source_s(piece, 10, 30.0) == pytest.approx(3.0 + 10 / 30)
    assert check.source_s(piece, 60, 30.0) == pytest.approx(3.0 + 29 / 30)
    film = check.Film(scenes, 30.0, 119 - 45, (640, 360))  # the middle of the part shows frame 119, the last of its place
    look, asks = _look([piece], [], film, scenes)
    assert look._cut(asks[0]) == "" and look.count["pictures"] == 1 and not look.unsure


def test_another_part_is_known_by_the_picture_that_fits_best(scenes):
    pieces = [_piece(0.5, 0, 60), _piece(4.5, 60, 60)]
    right, wrong = check.Film(scenes, 30.0, 15, (640, 360)), check.Film(scenes, 30.0, 135, (640, 360))
    look, asks = _look(pieces, [], right, scenes)
    assert look._cut(asks[0]) == "" and not look.unsure
    look, asks = _look(pieces, [], wrong, scenes)
    assert look._cut(asks[0]) == "part 2 is seen there instead"


def test_two_parts_that_look_alike_are_no_fault(scenes, monkeypatch):
    look, asks = _look([_piece(0.5, 0, 60), _piece(4.5, 60, 60)], [], check.Film(scenes, 30.0, 15, (640, 360)), scenes)
    points = iter([80, 100])  # the other part fits a little better: nobody can say which one it is
    monkeypatch.setattr(check, "spots", lambda *_: (next(points), 1.0))
    assert look._cut(asks[0]) == "" and "too much like part 2" in look.unsure[0]["why"]


def test_a_short_or_silent_stretch_never_stops_a_video():
    rng = np.random.default_rng(5)
    said = (rng.standard_normal(check.RATE * 8) * 6000).astype(np.int16) * (np.arange(check.RATE * 8) // 1600 % 3 > 0)
    other = (rng.standard_normal(check.RATE * 8) * 6000).astype(np.int16)
    for length, why in ((1.2, ""), (3.0, "something else is heard there than was recorded")):
        n = round(length * 30)
        words = [{"i": 0, "w": "word", "t0": 0.0, "t1": length}]
        film = check.Film(
            Path("film"), 30.0, 0, (1, 1), voice=Path("voice"), _waves={"film": other, "voice": said.astype(np.int16)}
        )
        look, asks = _look([_piece(0.0, 0, n)], words, film, "none")
        asks[0] |= {"words": [0]}
        assert look._heard(asks[0], [(0.0, length, 0, n)]) == why and bool(look.unsure) is not bool(why)
    film._waves["voice"] = np.zeros(check.RATE * 8, np.int16)
    assert look._heard(asks[0], [(0.0, 3.0, 0, 90)]) == "" and "could" not in look.unsure[-1]["why"]


def test_a_tiny_camera_move_is_not_measured(scenes):
    pieces = [_piece(0.0, 0, 90)]
    move = {"moves": [{"ask": "beat:00/camera", "f0": 0, "f1": 3, "scale0": 1.0, "scale1": 1.0002}]}
    look, _ = _look(pieces, [], check.Film(scenes, 30.0, 0, (640, 360)), scenes, moves=move)
    ask = {"key": "beat:00/camera", "id": "beat:00", "words": [], "spans": [[0.0, 3.0]]}
    look.asks["moves"] = [ask]
    assert look._moves(ask) == "" and look.count["cameras"] == 0
