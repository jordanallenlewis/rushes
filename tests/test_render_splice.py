"""One change makes only its own seconds of the master again, the rest is copied (rushes.render.splice, #850)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes.artifacts import write_artifact
from rushes.media import count_frames, fps_of, probe, video_stream
from rushes.pipeline import Ctx, StageFailed
from rushes.profiles import load
from rushes.render import ff, splice
from rushes.stages.cut import timeline
from rushes.stages.render import render

from .conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
SECONDS = 48
W, H = 160, 90
STYLE = (
    f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\n\n[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
    "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
    "MarginR, MarginV, Encoding\n"
    "Style: D,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1\n\n"
    "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
)


def _ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, capture_output=True)


@pytest.fixture(scope="session")
def recording(tmp_path_factory) -> Path:
    f = tmp_path_factory.mktemp("splice") / "take.mp4"
    _ff(
        *("-f", "lavfi", "-i", f"testsrc=size={W}x{H}:rate=30000/1001", "-t", SECONDS + 1),
        *("-c:v", "libx264", "-preset", "ultrafast", "-g", "30", f),
    )
    return f


class Project:
    """A run folder at the render, written by hand."""

    def __init__(self, folder: Path, recording: Path, **values):
        self.folder, self.recording = folder, recording
        take = folder / "take"
        take.mkdir(parents=True)
        shutil.copy2(recording, take / "take.mp4")
        prof = load("talking-head", hardware="cpu", overrides=[f"render.width={W}", f"render.height={H}"])
        off = {"matte.enabled": False, "skin.enabled": False, "bokeh.enabled": False, "graphics.enabled": True}
        prof.values.update(off | values)
        self.ctx = Ctx(take=take, outdir=folder / "run", profile=prof)
        self.fps = fps_of(video_stream(probe(take / "take.mp4")))
        ing = {"main": str(take / "take.mp4"), "cam": None, "duration": SECONDS + 1.0, "fps": self.fps, "offsets": {}}
        ing |= {"warnings": [], "width": W, "height": H, "codec": "h264", "rotation": 0, "audio_streams": 0, "audio_file": None}
        write_artifact(self.ctx.w("ingest.json"), "ingest", ing)
        plan = {"layout": "single", "fit": "pad", "pre": [], "width": W, "height": H, "pip": None, "plugins_skipped": []}
        write_artifact(self.ctx.w("picture.json"), "picture", plan)
        write_artifact(self.ctx.w("words_out.json"), "words_out", [[0.1, 0.5, "hello"]])
        self.edl: dict = {}
        self.cut([(0.0, 12.0), (12.5, 30.0), (30.5, float(SECONDS))])
        self.captions()

    def cut(self, spans, **more) -> None:
        pieces = [{"src0": a, "src1": b, "sids": [k]} for k, (a, b) in enumerate(spans)]
        runtime = timeline(pieces, self.fps)
        edl = {"engine": "words", "fps": self.fps, "out_fps": self.fps, "source": "take.mp4", "pieces": pieces}
        edl |= {"runtime": runtime, "source_duration": SECONDS + 1.0, "cut_sentences": [], "chapters": [], "reject": []}
        edl |= {"kept_sentences": list(range(len(pieces))), "warnings": []}
        self.edl = edl | more
        write_artifact(self.ctx.w("edl.json"), "edl", self.edl)
        self.sound()

    def sound(self, pitch: int = 220) -> None:
        _ff(
            "-f",
            "lavfi",
            "-i",
            f"sine=f={pitch}:sample_rate=48000:d={self.edl['runtime']}",
            "-c:a",
            "pcm_f32le",
            self.ctx.w("mix.wav"),
        )

    def captions(self, **moved) -> None:
        """A white square for two seconds in every four; ``c5=70`` moves the one at 20 s to the right."""
        lines = []
        for k in range(12):
            x, a, b = moved.get(f"c{k}", 20), 4 * k, 4 * k + 2
            lines.append(
                f"Dialogue: 0,0:00:{a:02d}.00,0:00:{b:02d}.00,D,,0,0,0,,{{\\pos({x},50)\\p1}}m 0 0 l 24 0 24 24 0 24{{\\p0}}\n"
            )
        self.ctx.w("captions.ass").write_text(STYLE + "".join(lines))

    def clips(self, *spans, color="blue") -> None:
        clip = self.ctx.w(f"{color}.mkv")
        if not clip.exists():
            _ff("-f", "lavfi", "-i", f"color=c={color}:s=64x36:r=30000/1001:d=6", "-vf", "format=yuva420p", "-c:v", "ffv1", clip)
        box = {"x": 0.5, "y": 0.1, "w": 0.4, "h": 0.4}
        rows = [{"id": f"g{a}", "kind": "graphic", "out0": a, "out1": b, "box": box, "clip": str(clip), "z": 0} for a, b in spans]
        write_artifact(self.ctx.w("overlays") / "graphics.json", "overlays", {"owner": "graphics", "overlays": rows})

    def dissolves(self, *cuts: int) -> None:
        at = {k: self.edl["pieces"][k]["f0"] for k in cuts}
        same = {"kind": "dissolve", "frames": 8, "reason": "a test"}
        rows = [same | {"id": f"cover:{k:010x}", "piece": k, "f": f} for k, f in at.items()]
        doc = {"style": "subtle", "over_headroom": "cap", "max_upscale": 1.0, "headroom": 1.0, "fps": self.fps}
        doc |= {"frames": self.edl["pieces"][-1]["f1"], "moves": [], "cuts": [], "warnings": [], "dissolves": rows}
        write_artifact(self.ctx.w("moves.json"), "moves", doc)

    @property
    def master(self) -> Path:
        return self.ctx.o("master.mp4")

    def render(self) -> dict:
        render(self.ctx)
        return json.loads(self.ctx.o("master.json").read_text())

    def first(self, name: str) -> dict:
        """The first, whole render; projects built the same way under one ``name`` share it."""
        kept = self.recording.parent / name
        files = [self.master, self.ctx.o("master.json"), self.ctx.w(splice.NOTE)]
        if not kept.exists():
            info = self.render()
            kept.mkdir()
            for f in files:
                shutil.copy2(f, kept / f.name)
            return info
        for f in files:
            shutil.copy2(kept / f.name, f)
        return json.loads(files[1].read_text())

    def whole(self) -> tuple[Path, dict]:
        """The same project rendered with nothing there from before."""
        kept = self.folder / "kept.mp4"
        shutil.copy2(self.master, kept)
        note = self.ctx.w(splice.NOTE)
        said = note.read_text()
        note.unlink()
        info = self.render()
        whole = self.folder / "whole.mp4"
        shutil.move(self.master, whole)
        shutil.move(kept, self.master)
        note.write_text(said)
        return whole, info


@pytest.fixture
def project(tmp_path, recording):
    return lambda name="p", **values: Project(tmp_path / name, recording, **values)


def frames(video: Path) -> list[str]:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-map", "0:v", "-f", "framemd5", "-"],
        capture_output=True,
        check=True,
        text=True,
    )
    assert not raw.stderr
    return [tuple(x.strip() for x in line.split(","))[1::4] for line in raw.stdout.splitlines() if not line.startswith("#")]


def pictures(video: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True
    )
    return np.frombuffer(raw.stdout, np.uint8).reshape(-1, H, W).astype(np.int16)


def sound_md5(video: Path) -> str:
    cmd = ["ffmpeg", "-v", "error", "-i", str(video), "-map", "0:a", "-c", "copy", "-f", "md5", "-"]
    return subprocess.run(cmd, capture_output=True, check=True, text=True).stdout


def looks_alike(a: Path, b: Path) -> None:
    x, y = pictures(a), pictures(b)
    assert x.shape == y.shape
    psnr = 10 * np.log10(255**2 / np.maximum(((x - y) ** 2).mean(axis=(1, 2)), 1e-9))
    assert psnr.min() > 30, (int(psnr.argmin()), float(psnr.min()))


CHANGES = {
    "caption": (lambda p: p.captions(c5=100), (20, 22)),
    "first caption": (lambda p: p.captions(c0=100), (0, 2)),
    "last caption": (lambda p: p.captions(c11=100), (44, 46)),
    "clip taken out": (lambda p: p.clips((5, 8)), (25, 28)),
    "clip moved": (lambda p: p.clips((5, 8), (26, 29)), (25, 29)),
    "clip put in": (lambda p: p.clips((5, 8), (25, 28), (36, 37)), (36, 37)),
    "clip of the same name, other picture": (lambda p: _repaint(p, 0), (5, 28)),
    "join": (lambda p: p.dissolves(1, 2), (29, 30)),
}


def _repaint(p: Project, _):
    p.ctx.w("blue.mkv").unlink()
    _ff(
        "-f", "lavfi", "-i", "color=c=red:s=64x36:r=30000/1001:d=6", "-vf", "format=yuva420p", "-c:v", "ffv1", p.ctx.w("blue.mkv")
    )


@pytest.mark.parametrize(("name", "pads"), [*((n, True) for n in CHANGES), ("caption", False), ("last caption", False)])
def test_one_change_makes_only_its_seconds_again(project, name, pads):
    p = project()
    if pads:  # a held first picture and a held last one, with a fade at both ends
        spans = [(0.0, 12.0), (12.5, 30.0), (30.5, float(SECONDS))]
        p.cut(spans, lead_pad_s=0.5, tail_pad_s=1.0, fade_in_s=0.3, fade_out_s=0.3)
    p.clips((5, 8), (25, 28))
    p.dissolves(1)
    first = p.first(f"changes-{pads}")
    assert "made_again" not in first
    was, sound = frames(p.master), sound_md5(p.master)
    change, (t0, t1) = CHANGES[name]
    change(p)
    calls = []
    real, ff.ffmpeg = ff.ffmpeg, lambda cmd, **k: (calls.append([str(c) for c in cmd]), real(cmd, **k))[1]
    try:
        info = p.render()
    finally:
        ff.ffmpeg = real
    made = info["made_again"]
    head = 0.5 if pads else 0
    assert made["ranges"][0][0] <= t0 + head and made["ranges"][-1][1] >= t1 + head and not made["sound"]
    stretch = 250 / p.fps
    assert made["frames"] / p.fps <= (t1 - t0) + 2 * stretch + 0.1, "no more than the stretches the change meets"
    now = frames(p.master)
    again = {n for a, b in made["ranges"] for n in range(round(a * p.fps), round(b * p.fps))}
    assert len(now) == len(was) == first["frames"] == info["frames"]
    assert [x for n, x in enumerate(now) if n not in again] == [x for n, x in enumerate(was) if n not in again]
    assert sound_md5(p.master) == sound
    drawn = [int(c[c.index("-frames:v") + 1]) for c in calls if "ffv1" in c]
    assert sum(drawn) <= made["frames"] + 40, "nothing outside is drawn"
    encoded = [int(c[c.index("-frames:v") + 1]) for c in calls if "libx264" in c]
    assert sum(encoded) == made["frames"], "nothing outside is encoded"
    whole, told = p.whole()
    looks_alike(p.master, whole)
    skip = {"made_again", "runtime", "windows"}
    assert {k: v for k, v in info.items() if k not in skip} == {k: v for k, v in told.items() if k not in skip}


def test_the_joined_master_looks_like_a_whole_render(project):
    """Change upon change on the same master, each joined into the one before."""
    p = project()
    p.clips((5, 8))
    p.first("one clip")
    for change in (
        lambda: p.captions(c5=100),
        lambda: p.clips((5, 8), (33, 35)),
        lambda: p.captions(c5=100, c2=60),
        lambda: p.captions(),
    ):
        change()
        assert p.render()["made_again"]["frames"] < 0.6 * p.edl["runtime"] * p.fps
    whole, _ = p.whole()
    looks_alike(p.master, whole)
    a, b = (
        json.loads(
            subprocess.run(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(f)], capture_output=True, check=True
            ).stdout
        )["streams"]
        for f in (p.master, whole)
    )
    say = ("codec_name", "profile", "level", "pix_fmt", "time_base", "start_pts", "duration_ts", "nb_frames", "color_space", "color_primaries", "color_transfer", "color_range", "r_frame_rate", "avg_frame_rate")  # fmt: skip
    assert [{k: s.get(k) for k in say} for s in a] == [{k: s.get(k) for k in say} for s in b]


def test_only_the_sound_changed(project):
    p = project()
    p.first("plain")
    was = frames(p.master), sound_md5(p.master)
    p.sound(330)
    made = p.render()["made_again"]
    assert made == {"frames": 0, "ranges": [], "sound": True}
    assert frames(p.master) == was[0] and sound_md5(p.master) != was[1]


def test_a_cut_near_the_end_keeps_what_comes_before(project):
    p = project()
    p.first("plain")
    was = frames(p.master)
    p.cut([(0.0, 12.0), (12.5, 30.0), (30.5, 44.0)])
    info = p.render()
    first = round(info["made_again"]["ranges"][0][0] * p.fps)
    assert info["frames"] == p.edl["pieces"][-1]["f1"] == count_frames(p.master) and first > 1000
    assert frames(p.master)[:first] == was[:first]
    looks_alike(p.master, p.whole()[0])
    p.cut([(0.0, 12.0), (12.5, 30.0), (30.5, float(SECONDS))])  # and longer again
    assert p.render()["made_again"]["sound"]
    looks_alike(p.master, p.whole()[0])


def test_an_intro_and_an_outro_are_never_touched(project, tmp_path):
    sting = tmp_path / "sting.mp4"
    _ff("-f", "lavfi", "-i", "testsrc=size=160x120:rate=25:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", sting)
    p = project(**{"render.intro": str(sting), "render.outro": str(sting)})
    p.clips((5, 8))
    p.render()
    p.captions(c5=100)
    info = p.render()
    assert 0 < info["made_again"]["frames"] < 600 and info["bumper_frames"] == 60
    whole, told = p.whole()
    looks_alike(p.master, whole)
    assert {k: info[k] for k in ("frames", "intro_frames", "insert_edges")} == {
        k: told[k] for k in ("frames", "intro_frames", "insert_edges")
    }
    p.sound(330)
    assert p.render()["made_again"] == {"frames": 0, "ranges": [], "sound": True}
    p.captions(c5=100, c0=100)  # beside the intro
    assert "made_again" not in p.render()


UNCERTAIN = {
    "another quality": lambda p: p.ctx.profile.values.update({"hardware.quality": 25}),
    "the master was touched": lambda p: _append(p.master),
    "most of it changed": lambda p: p.captions(**{f"c{k}": 100 for k in range(12)}),
    "the look of every caption": lambda p: _replace(p.ctx.w("captions.ass"), "Arial,20", "Arial,21"),
    "a mark on the picture": lambda p: p.ctx.profile.values.update({"render.watermark": True, "render.watermark_image": str(_dot(p))}),
    "the note is damaged": lambda p: p.ctx.w(splice.NOTE).write_text('{"format": 1, "every'),
    "the note is of an older form": lambda p: p.ctx.w(splice.NOTE).write_text('{"format": 0}'),
}  # fmt: skip


def _append(f: Path) -> None:
    with open(f, "ab") as o:
        o.write(b"\0" * 16)


def _replace(f: Path, a: str, b: str) -> None:
    f.write_text(f.read_text().replace(a, b))


def _dot(p: Project) -> Path:
    _ff("-f", "lavfi", "-i", "color=c=red:s=16x16", "-frames:v", "1", p.folder / "dot.png")
    return p.folder / "dot.png"


@pytest.mark.parametrize("why", UNCERTAIN)
def test_uncertain_means_a_whole_render(project, why):
    p = project()
    p.first("plain")
    p.captions(c5=100)
    UNCERTAIN[why](p)
    info = p.render()
    assert "made_again" not in info and count_frames(p.master) == info["frames"]
    p.captions(c2=100)
    if why != "most of it changed":
        assert "made_again" in p.render() or why == "the look of every caption", "and the next one is quick again"


@pytest.mark.parametrize("breaks", ["_make", "_join"])
def test_a_fault_on_the_way_renders_everything(project, monkeypatch, breaks):
    p = project()
    p.first("plain")
    p.captions(c5=100)

    def fail(*a, **k):
        raise StageFailed("no")

    monkeypatch.setattr(splice, breaks, fail)
    assert "made_again" not in p.render()
    assert not list(p.ctx.out.glob("*.part*"))
    looks_alike(p.master, p.whole()[0])


def test_the_time_said_before_a_change_is_its_share_of_a_whole_render(ctx_factory):
    ctx = ctx_factory()
    assert splice.expected(ctx, 1) is None, "no whole render was measured"
    parts = [[n, n + 250, "x"] for n in range(0, 17500, 250)]
    ctx.w(splice.NOTE).write_text(json.dumps({"whole_s": 300.0, "parts": parts}))
    assert 8 < splice.expected(ctx, 1) < splice.expected(ctx, 5) < 60
    assert splice.expected(ctx, None) == splice.expected(ctx, 40) == 300.0


def test_the_time_of_a_caption_and_of_a_cut_after_a_quick_render(ctx_factory):
    """The last render made a few seconds only: a cut still says how long the whole video takes."""
    from rushes import edit_effects as fx
    from rushes.pipeline import STAGE_NAMES, STATE_SCHEMA

    ctx = ctx_factory()
    done = {n: {"status": "done", "key": n, "secs": 9.0 if n == "render" else 0.1} for n in STAGE_NAMES}
    doc = {"schema": STATE_SCHEMA, "stages": done, "files": {}, "history": [], "notes": []}
    assert ctx.work.is_dir()
    (ctx.outdir / "state.json").write_text(json.dumps(doc))
    parts = [[n, n + 250, "x"] for n in range(0, 17500, 250)]
    ctx.w(splice.NOTE).write_text(json.dumps({"whole_s": 300.0, "parts": parts}))
    caption = fx.effect(ctx, {}, {"captions": [{"t": 1.0, "text": "Hi"}]})
    cut = fx.effect(ctx, {}, {"cut": [1]})
    assert caption["seconds"] < 15 and cut["seconds"] >= 300
