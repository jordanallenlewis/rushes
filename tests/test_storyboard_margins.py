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

from .conftest import atomic_ffmpeg, has_ffmpeg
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


def test_a_plain_picture_is_compared_by_its_light(tmp_path):
    def still(src, *vf):
        f = tmp_path / "plain.png"
        chain = ["-vf", ",".join(vf)] if vf else []
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, *chain, "-frames:v", "1", f], check=True)
        return check._still(f, None, None)

    grey = still("gradients=s=640x360:c0=navy:c1=orange:x0=0:y0=0:x1=640:y1=360")
    assert check.picture_match(still("gradients=s=640x360:c0=navy:c1=orange:x0=0:y0=0:x1=640:y1=360", "eq=contrast=1.1"), grey) == (True, None)  # fmt: skip
    assert check.picture_match(still("color=c=green:s=640x360"), grey) == (False, None)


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
    cases = {
        "as recorded": (voice, voice),
        "music 12 dB under the voice": (voice, voice + bed * 0.25),
        "music 6 dB under the voice": (voice, voice + bed * 0.5),
        "music as loud as the voice": (voice, voice + bed),
        "noise 12 dB under the voice, removed": (noisy, _af(noisy, "afftdn=nr=40:nf=-25")),
        "noise 3 dB under the voice, removed": (very, _af(very, "afftdn=nr=60:nf=-20")),
        "noise removed, music": (noisy, _af(noisy, "afftdn=nr=40:nf=-25") + bed * 0.25),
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
        docs["moves"] = {"moves": [{"f0": 0, "f1": 120, "scale0": 1.0, "scale1": 1 + size}]}
        for name, moved, ok in (("moves", size, True), ("still", 0.0, False)):
            film = tmp_path / f"{name}.mp4"
            grade = ",eq=contrast=1.2:saturation=0.4,drawbox=x=100:y=290:w=440:h=50:c=white:t=fill"
            atomic_ffmpeg(film, "-i", still, "-vf", big(moved) + grade, "-pix_fmt", "yuv420p")
            clock = check.follow.Clock(pieces, [], 30.0)
            look = check._Look(clock, docs, check.Film(film, 30.0, 0, (640, 360)), {}, {}, {"cut": []}, "")
            said = look._moves(ask, "followed")
            assert look.count["cameras"] == 1 and (said == "") is ok, (size, name, said)


# ------------------------------------------------------------------------------------------- whole made-up videos
LOOKS = {
    # an upright video in 24 frames a second from noisy sound, with music, strong colours, captions over the pictures
    "upright": [
        "render.width=360",
        "render.height=640",
        "render.fps=24",
        "picture.fit=crop",
        "captions.burn=true",
        "picture.eq=contrast=1.35:saturation=1.7:brightness=0.05",
    ],  # fmt: skip
    # quick black and white pictures in 60 frames a second, with bars
    "quick": ["render.fps=60", "picture.fit=pad", "picture.eq=saturation=0:contrast=1.2", "captions.burn=true"],
}


@pytest.mark.e2e
@pytest.mark.parametrize("look", LOOKS)
def test_a_whole_video_passes_and_every_planted_fault_is_found(sample_run, capsys, look):
    import soundfile as sf

    take, sets = sample_run.take, [x for s in LOOKS[look] for x in ("--set", s)]
    noise = "[1:a]volume=0.02[n];[0:a][n]amix=inputs=2:duration=first:normalize=0[a]"
    was = ["-i", take / "take.mp4", "-f", "lavfi", "-i", "anoisesrc=r=48000:a=1:c=pink", "-stream_loop", "-1"]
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
    sets += [
        "--set",
        'qa.warn_only=["edges_clean", "true_peak", "pause_floor"]',
    ]  # the noise is meant; what is judged here is the storyboard
    sets += ["--set", f"audio.music={sample_run.base / 'bed.wav'}", "--set", "audio.music_duck_db=9"]
    board(sample_run, capsys)
    for n in ("1200", "1800"):
        loop = ["-stream_loop", "7", "-i", REAL / f"spacewalk-{n}.webm", "-vf", "fps=30,scale=640:360", "-an"]
        atomic_ffmpeg(take / f"walk-{n}.mp4", *loop, "-pix_fmt", "yuv420p")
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
    assert rc == 0, (out.get("error"), {k: got["info"].get(k) for k, v in got["gates"].items() if not v}, got["gates"])
    overrides = [s for s in sets if s != "--set"]

    ok, res = judge(sample_run, *overrides)
    print(look, json.dumps({k: res[k] for k in ("looked_at", "nearest", "how", "text")}, indent=1))
    assert ok and res["as_approved"] == res["parts"], res["text"]
    assert res["looked_at"]["sounds"] >= 4 and res["looked_at"]["pictures"] == 2 and res["looked_at"]["captions"] >= 3
    assert res["nearest"]["sound"]["value"] >= 1.3 * check.SAME_SOUND and res["nearest"]["picture"]["value"] >= 2 * check.SPOTS

    edl = read_artifact(sample_run.out / "work/edl.json", "edl")
    lead = qa.master_offset_s(edl, read_artifact(sample_run.out / "out/master.json", "master"))
    spans = {s["insert"]: s for s in read_artifact(sample_run.out / "work/broll.json", "broll")["spans"]}
    w, h = (360, 640) if look == "upright" else (640, 360)
    # the other of the two similar views
    s = spans["walk-1200.mp4"]
    fit = f"[1:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}[c]"
    lay = f"{fit};[0:v][c]overlay=enable='between(t,{s['out0'] + lead - 0.01},{s['out1'] + lead + 0.01})':shortest=0[o]"
    more = [
        "-stream_loop",
        "20",
        "-i",
        take / "walk-1800.mp4",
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
    # the halves of the sound the other way round
    cut = next(p["out0"] for p in edl["pieces"] if p["out0"] > edl["runtime"] / 3) + lead
    swap = f"[0:a]atrim={cut},asetpts=N/SR/TB[b];[0:a]atrim=0:{cut},asetpts=N/SR/TB[a];[b][a]concat=v=0:a=1[o]"
    over(sample_run, "-filter_complex", swap, "-map", "0:v", "-map", "[o]")
    ok, res = judge(sample_run, *overrides)
    assert not ok and any("is heard there instead" in d["why"] for d in faults(res)), res["text"]
    # no captions
    over(sample_run, "-vf", "drawbox=y=ih*0.5:h=ih*0.5:c=0x305070:t=fill", "-c:a", "copy")
    ok, res = judge(sample_run, *overrides)
    assert not ok and any("captions are not in the finished picture" in d["why"] for d in faults(res)), res["text"]
