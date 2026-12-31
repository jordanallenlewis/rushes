"""#696: black and banded source frames are found, and no picture of them reaches the edit or a statistic."""

from __future__ import annotations

import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from rushes import damage, holds
from rushes.artifacts import read_artifact, write_artifact
from rushes.engines.face import FACE, fake_engine
from rushes.pipeline import load_stages, run_stage
from rushes.timeline import from_dicts

from .conftest import became

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
FPS = 30
W, H = 160, 180
BOX = [0.4, 0.2, 0.2, 0.3]


def shot(n: int, seed: int = 0, gain: float = 1.0) -> np.ndarray:
    """A presenter (a moving bright shape) before a room with furniture edges and sensor noise."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[:H, :W]
    room = 70 + 40 * np.sin(x / 23 + seed) + 30 * np.cos(y / 31 + 2 * seed)
    room[120:] -= 30  # a desk edge across the whole picture
    out = np.empty((n, H, W), np.uint8)
    for i in range(n):
        f = room.copy()
        f[(x - 80 - 8 * np.sin(i / 9)) ** 2 + (y - 90) ** 2 < 900] = 180
        out[i] = np.clip(f * gain + rng.normal(0, 2, f.shape), 0, 255)
    return out


def garble(frame: np.ndarray, seed: int) -> np.ndarray:
    """Bands of the picture smeared sideways and shifted in level, as a broken recording shows them."""
    rng = np.random.default_rng(seed)
    out = frame.copy()
    edges = [0, *sorted(rng.choice(np.arange(10, H - 10, 6), 8, replace=False)), H]
    for k, (a, b) in enumerate(zip(edges, edges[1:])):
        band = np.roll(frame[a:b].astype(int), int(rng.integers(20, 140)), axis=1)
        out[a:b] = np.clip(band + (45 if k % 2 else -45), 0, 255)
    return out


def broken(n: int = 150) -> np.ndarray:
    """Frame 20 is black alone, 60-99 are black, then garbled."""
    f = shot(n)
    f[20] = 2
    f[60:75] = 1
    for i in range(75, 100):
        f[i] = garble(f[i], i)
    return f


def tiny(frames: np.ndarray) -> np.ndarray:
    return frames.reshape(len(frames), H, damage.WIDTH, -1).mean(axis=3).astype(np.uint8)


def spans(found: list[dict]) -> list[tuple[int, int]]:
    return [(s["frame"], s["frame"] + s["frames"]) for s in found]


def video(path: Path, frames: np.ndarray, *extra: str) -> Path:
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-"]
    cmd += [*extra, "-vf", "scale=out_range=tv,format=yuv420p", "-c:v", "ffv1", str(path)]
    subprocess.run(cmd, input=frames.tobytes(), check=True)
    return path


# ------------------------------------------------------------------ finding them


def test_black_and_banded_frames_are_found():
    found = damage.detect(tiny(broken()), FPS)
    assert spans(found) == [(20, 21), (60, 100)]
    assert [s["kinds"] for s in found] == [["black"], ["banded", "black"]]


def test_the_light_may_change_over_the_damage():
    f = np.concatenate([shot(60), shot(60, gain=1.45)])
    f[50:60] = 0
    assert spans(damage.detect(tiny(f), FPS)) == [(50, 60)]


def test_a_bright_subject_that_moves_over_a_plain_backdrop_is_still_one_view():
    y, x = np.mgrid[:H, :W]
    f = np.repeat((35 + x / 10)[None], 120, axis=0)
    for i in range(120):
        f[i][40:80, 20 + i : 45 + i] = 200
    f = f.astype(np.uint8)
    f[50:60] = 0
    f[60:85] = np.stack([garble(f[i], i) for i in range(60, 85)])
    assert spans(damage.detect(tiny(f), FPS)) == [(50, 85)]


def authored() -> dict[str, np.ndarray]:
    a, b = shot(90), shot(90, seed=5)
    fade = a.copy()
    level = np.r_[np.ones(20), np.linspace(1, 0, 20), np.zeros(10), np.linspace(0, 1, 20), np.ones(20)]
    fade = (fade * level[:, None, None]).astype(np.uint8)
    card = a.copy()
    card[40:] = np.where(np.arange(H)[:, None] // 9 % 2, 230, 10)  # full-width rows to the end
    question = a.copy()  # white lines of text on black, then the same shot again (a real interview, #696)
    question[30:60] = 0
    for top in (70, 84, 98):
        question[30:60, top : top + 5, W // 8 : -W // 8] = 200
    through_black = np.concatenate([a, np.zeros((10, H, W), np.uint8), b])
    ends = a.copy()
    ends[:10] = ends[-10:] = 0
    shaky = np.stack([np.roll(f, (12 if i % 7 == 3 else 0), axis=0) for i, f in enumerate(a)])
    lit = np.concatenate([shot(40), shot(20, gain=1.4), shot(40)])
    return {"fade": fade, "card": card, "question": question, "through black": through_black, "ends": ends, "cut": np.concatenate([a, b]),
            "shake": shaky, "exposure": lit, "steady": a}  # fmt: skip


@pytest.mark.parametrize("name", ["fade", "card", "question", "through black", "ends", "cut", "shake", "exposure", "steady"])
def test_authored_pictures_are_not_damage(name):
    assert damage.detect(tiny(authored()[name]), FPS) == []


def test_a_screen_may_open_and_close_a_page_of_rows_or_go_dark():
    f = shot(120)
    f[40:70] = np.where(np.arange(H)[:, None] // 9 % 2, 230, 10)
    assert damage.detect(tiny(f), FPS, camera=False) == []
    f = shot(120)
    f[40:70] = 0
    f[90:92] = 0
    assert spans(damage.detect(tiny(f), FPS, camera=False)) == [(90, 92)]  # only a flash is a fault


@ffmpeg_only
@pytest.mark.parametrize(("src", "dst"), [("30", "5"), ("30000/1001", "5"), ("24000/1001", "30"), ("30", "60000/1001")])
def test_on_grid_matches_the_fps_filter(src, dst):
    graph = f"nullsrc=s=16x16:r={src}:d=4,format=gray,geq=lum=N,fps={dst}"  # each frame's level is its number
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", graph, "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    shown = np.frombuffer(raw, np.uint8).reshape(-1, 256)[:, 0]
    rates = float(Fraction(src)), float(Fraction(dst))
    for n in range(90):
        assert list(range(*damage.on_grid(n, n + 1, *rates))) == np.flatnonzero(shown == n).tolist()


@ffmpeg_only
def test_analyze_records_black_and_banded_frames(ctx_factory, tmp_path):
    eng = fake_engine(BOX)
    FACE.register(eng)
    try:
        main = video(tmp_path / "take.mkv", broken())
        ctx = ctx_factory(**{"analyze.fps": 5, "analyze.width": W, "face.engine": "face/fake", "stages.skip": []})
        ing = {"main": str(main), "cam": None, "duration": 5.0, "fps": 30.0, "width": W, "height": H, "offsets": {"main": 0.5}}
        write_artifact(ctx.w("ingest.json"), "ingest", ing)
        assert run_stage(ctx, load_stages()["analyze"])
    finally:
        FACE._engines.pop("face/fake", None)
    rush = read_artifact(ctx.w("analysis.json"), "analysis")["rushes"]["main"]
    assert [(s["frame"], s["frames"], s["kinds"]) for s in rush["damaged"]] == [
        (20, 1, ["black"]),
        (60, 40, ["banded", "black"]),
    ]
    assert rush["damaged"][1]["t0"] == pytest.approx(1.5) and rush["damaged"][1]["t1"] == pytest.approx(100 / 30 - 0.5)
    assert rush["scenes"] == []  # the same shot goes on behind the damage
    assert max(a["value"] for a in rush["activity"]) < 0.05
    assert rush["light"] and not any(1.45 < s[0] < 2.85 for s in rush["light"])
    assert not (ctx.w("analyze")).exists()


# ------------------------------------------------------------------ keeping them off the screen

CUT_FPS = 30.0


def cut_with_damage(
    tmp_path, bad: list[tuple[int, int]], edits: dict | None = None, offset: float = 0.0, role: str = "main", **values
) -> dict:
    from rushes.stages.cut import build_edl

    from .test_edges import TAKE, VOICE, _cut_ctx

    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0, edits=edits)
    ctx.profile.values.update(values)
    rows = [
        {"t0": a / CUT_FPS - offset, "t1": b / CUT_FPS - offset, "frame": a, "frames": b - a, "fps": CUT_FPS, "kinds": ["black"]}
        for a, b in bad
    ]
    rushes = {role: {"scenes": [], "faces": [], "activity": [], "damaged": rows}}
    ctx.w("analysis.json").write_text(json.dumps({"schema": "rushes.analysis/1", "rushes": rushes}))
    ing = json.loads(ctx.w("ingest.json").read_text()) | {"offsets": {role: offset}}
    ctx.w("ingest.json").write_text(json.dumps(ing))
    return build_edl(ctx)


def shown(edl: dict, offset: float = 0.0, role: str = "main") -> set[int]:
    """The source frames the render shows."""
    out: set[int] = set()
    for p in from_dicts(edl["pieces"], CUT_FPS):
        for _k, a, n, held in holds.split(max(0, round((p.src0 + offset) * CUT_FPS)), p.frames, p.held(role)):
            out |= {a} if held else set(range(a, a + n))
    return out


@pytest.mark.parametrize("offset", [0.0, 0.05, -0.137])
@pytest.mark.parametrize(
    "bad",
    [
        [(165, 190)],  # under the second sentence
        [(112, 120)],  # in the pause after the first one
        [(118, 146)],
        [(70, 71), (80, 83)],  # a flash under speech
        [(40, 62)],  # up to the first word
        [(210, 230)],  # in the tail of the last kept word
    ],
)
@pytest.mark.parametrize("engine", ["words", "silence", "none"])
def test_no_damaged_frame_is_on_screen(tmp_path, bad, engine, offset):
    edl = cut_with_damage(tmp_path, bad, offset=offset, **{"cut.engine": engine})
    broken_frames = {k for a, b in bad for k in range(a, b)}
    assert edl["pieces"] and not edl["reject"]
    assert not shown(edl, offset) & broken_frames


def test_long_damage_drops_its_sentence_and_a_flash_does_not(tmp_path):
    edl = cut_with_damage(tmp_path, [(165, 190)])
    assert 1 not in edl["kept_sentences"] and 0 in edl["kept_sentences"]
    assert any("dropped sentence 1" in w and "damaged" in w for w in edl["warnings"])
    (tmp_path / "flash").mkdir()
    edl = cut_with_damage(tmp_path / "flash", [(165, 168)])
    assert 1 in edl["kept_sentences"]
    assert sum(b - a for p in edl["pieces"] for a, b in p.get("hold") or ()) == 3


@pytest.mark.parametrize("engine", ["words", "silence", "none"])
def test_a_black_stretch_under_speech_never_freezes_the_picture(tmp_path, engine):
    """#690: 1.57 s of black frames inside an answer (47 frames, the stretch the 8:19 interview froze over). Before
    damage was known, the cut held the last good picture over it while the voice ran on. Now no held stretch is longer
    than qa's frozen_under_speech limit (max_freeze_speech_s): the picture advances wherever a kept word is heard."""
    from rushes.profiles import load

    edl = cut_with_damage(tmp_path, [(150, 197)], **{"cut.engine": engine})
    limit = float(load("talking-head").values["qa.max_freeze_speech_s"]) * CUT_FPS
    assert edl["pieces"] and limit > 0
    assert all(b - a <= limit for p in edl["pieces"] for a, b in p.get("hold") or ())
    assert not shown(edl) & set(range(150, 197))


def test_a_keep_holds_the_last_good_picture_over_damage(tmp_path):
    edl = cut_with_damage(tmp_path, [(165, 190)], edits={"keep": [1]})
    assert 1 in edl["kept_sentences"] and not shown(edl) & set(range(165, 190))


def test_damage_of_a_faster_camera_is_avoided_where_it_is(monkeypatch):
    """One bad frame of a 60 fps camera can vanish at 30 fps; the long span after it still counts, and only that one."""
    from rushes.stages import cut

    rows = [(301, 302), (601, 661)]
    rows = [{"t0": a / 60, "t1": b / 60, "frame": a, "frames": b - a, "fps": 60.0, "kinds": ["black"]} for a, b in rows]
    monkeypatch.setattr(cut, "damaged_rushes", lambda ctx: {"cam": {"damaged": rows}})
    assert damage.on_grid(301, 302, 60.0, 30.0) == (151, 151)
    spans_ = cut.damage_to_avoid(None, {"offsets": {"cam": 0.0}}, 30.0)
    assert spans_ == [(pytest.approx(301 / 30), pytest.approx(331 / 30))]


@pytest.mark.parametrize("offset", [0.0, 0.05, -0.137])
@pytest.mark.parametrize("engine", ["words", "silence", "none"])
def test_a_flash_in_a_separate_camera_is_reported(tmp_path, engine, offset):
    """The camera shows its last good picture over it, wherever it lies in the piece, and the edit says so (#705)."""
    bad = [(70, 71), (165, 168), (214, 219), (300, 302)]
    edl = cut_with_damage(tmp_path, bad, role="cam", offset=offset, **{"cut.engine": engine})
    broken_frames = {k for a, b in bad for k in range(a, b)}
    assert 1 in edl["kept_sentences"] and any(p.get("cam_hold") for p in edl["pieces"])
    assert not shown(edl, offset, "cam") & broken_frames
    assert shown(edl) == shown(
        {"pieces": [{k: v for k, v in p.items() if k != "hold"} for p in edl["pieces"]]}
    )  # the main file runs on
    assert not [w for w in edl["warnings"] if "camera" in w]
    logged = json.loads((tmp_path / "run" / "work" / "decisions.json").read_text(encoding="utf-8"))["decisions"]
    assert any(d["kind"] == "hold" and d["rush"] == "cam" and "in the camera file" in d["reason"] for d in logged)


@pytest.mark.parametrize("fps", [30.01, 29.99, 23.976, 59.94, 25.0])
@pytest.mark.parametrize("offset", [0, 0.05, -0.137, 0.125])
def test_camera_holds_cover_the_frames_the_render_reads(fps, offset):
    from rushes.media import cfr_filter
    from rushes.range_cache import piece_range
    from rushes.render.fastpath import piece_starts

    p = {"src0": 59.98, "src1": 60.98, "out0": 0, "out1": 1, "f0": 0, "f1": 30}
    rate = Fraction(str(fps))
    assert Fraction(cfr_filter(fps).partition("fps=")[2].partition(":")[0]) == rate
    first = round((Fraction("59.98") + Fraction(str(offset))) * rate)
    bad = [damage.on_grid(1810, 1814, 30, fps)]
    a, b = bad[0]
    assert (a, b) == tuple(damage.near(frame * rate / 30) for frame in (1810, 1814))
    i, j = a - first, min(30, b - first)
    holds.hold_camera([p], fps, bad, offset)
    pieces = from_dicts([p], fps)
    runs = piece_starts(pieces, fps, offset, role="cam")
    expected = [(first, i, False), (first + i - 1, j - i, True)]
    if j < 30:
        expected.append((first + j, 30 - j, False))
    assert runs == expected
    assert piece_range(pieces[0], fps, fps, offset) == (first, first + 30)
    p["cam_hold"] = [[i - 1, j - 1]]
    assert holds.unheld_crossings([p], fps, [], [], (), bad, offset, "cam_hold")[0]["frames"] == 1


@ffmpeg_only
def test_camera_flash_is_absent_from_the_render():
    from rushes.render.fastpath import video_graph

    p = {"src0": 59.98, "src1": 60.98, "out0": 0, "out1": 1, "f0": 0, "f1": 30}
    holds.hold_camera([p], 30.01, [damage.on_grid(1810, 1814, 30, 30.01)])
    pip = {"size": 0.5, "margin": 0, "corner": "top-left", "offset": 0}
    plan = {"width": 96, "height": 64, "pre": [], "fit": "crop", "pip": pip}
    graph = video_graph(from_dicts([p], 30.01), 30.01, plan, None, None, True)
    cam = "color=white:s=96x64:r=30:d=62,drawbox=color=black:t=fill:enable='between(n,1810,1813)'"
    cmd = [
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=gray:s=96x64:r=3001/100:d=62", "-f", "lavfi", "-i", cam,
        "-filter_complex", graph, "-map", "[v]", "-fps_mode", "passthrough", "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ]  # fmt: skip
    frames = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.uint8).reshape(30, 64, 96)
    assert np.all(frames[:, 10, 10] > 220)


@pytest.mark.parametrize("where", ["layout", "camoverlay"])
def test_qa_counts_only_visible_camera_frames(tmp_path, where):
    from types import SimpleNamespace

    from rushes.stages.qa import scene_cut_in_piece_gate

    edl = cut_with_damage(tmp_path, [(132, 234)], edits={"keep": [1]}, role="cam", **{"cut.engine": "words"})
    docs = {"analysis": json.loads((tmp_path / "run/work/analysis.json").read_text())}
    r = SimpleNamespace(art=lambda path, name, default=None: docs.get(name, default), edl=edl, fps=30, gates={}, info={})
    docs[where] = {"appearances": [{"f0": 0}]} if where == "layout" else {"role": "cam", "overlays": [{"id": "cam-0000"}]}
    r.notices = []
    scene_cut_in_piece_gate(r)
    assert not r.gates and len(r.notices) == 1
    start = edl["pieces"][1]["f0"]
    for n in range(20):
        end = start + n
        docs["layout"] = {"appearances": [{"f0": 0, "f1": end}]} if where == "layout" else {}
        docs["camoverlay"] = {"role": "cam", "overlays": [{"out0": 0, "out1": end / 30}]} if where == "camoverlay" else {}
        scene_cut_in_piece_gate(r)
        assert r.gates["scene_cut_in_piece"] == (n == 0)
        assert [x["frames"] for x in r.info["scene_cut_in_piece"]] == ([n] if n else [])


def test_a_piece_with_no_good_camera_picture_is_named(tmp_path):
    from rushes.stages.cut import hold_camera_flashes

    ctx = _camera_ctx(tmp_path, [(40, 45)])
    pieces = [{"src0": 40 / 30, "src1": 45 / 30, "f0": 0, "f1": 5}, {"src0": 2.0, "src1": 3.0, "f0": 5, "f1": 35}]
    assert hold_camera_flashes(ctx, pieces, 30.0, 0.0) == [pytest.approx(40 / 30)]
    assert "cam_hold" not in pieces[0] and "cam_hold" not in pieces[1]


def _camera_ctx(tmp_path, bad):
    from .test_edges import TAKE, VOICE, _cut_ctx

    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    rows = [{"t0": a / 30, "t1": b / 30, "frame": a, "frames": b - a, "fps": 30.0, "kinds": ["black"]} for a, b in bad]
    ctx.w("analysis.json").write_text(json.dumps({"schema": "rushes.analysis/1", "rushes": {"cam": {"damaged": rows}}}))
    return ctx


@pytest.mark.parametrize("where", ["pip", "beat", "card", None])
def test_qa_fails_a_flash_of_the_camera_without_a_hold(tmp_path, where):
    from types import SimpleNamespace

    from rushes.stages.qa import scene_cut_in_piece_gate

    ctx = _camera_ctx(tmp_path, [(40, 43)])
    docs = {
        "picture": {"pip": {"corner": "bottom-right"} if where == "pip" else None},
        "layout": {"appearances": [{"f0": 0, "f1": 9}] if where == "beat" else []},
        "camoverlay": {"role": "cam" if where == "card" else "main", "overlays": [{"id": "cam-0000", "out0": 0, "out1": 1}]},
        "analysis": json.loads(ctx.w("analysis.json").read_text()),
        "ingest": {"offsets": {"cam": 0.1}},
    }
    piece = {"src0": 1.0, "src1": 2.0, "f0": 0, "f1": 30}
    r = SimpleNamespace(
        art=lambda path, name, default=None: docs.get(name, default), edl={"out_fps": 30.0, "pieces": [piece]}, fps=30.0
    )
    r.info, r.gates = {}, {}
    scene_cut_in_piece_gate(r)
    if where is None:  # nothing shows the camera
        assert not r.gates
        return
    assert r.gates["scene_cut_in_piece"] is False
    count = 2 if where == "beat" else 3  # the beat ends before frame 9
    assert r.info["scene_cut_in_piece"] == [{"piece": 0, "cuts": [], "frames": count, "rush": "cam"}]
    holds.hold_camera([piece], 30.0, [(40, 43)], 0.1)
    assert piece["cam_hold"] == [[7, 10]]
    scene_cut_in_piece_gate(r)
    assert r.gates["scene_cut_in_piece"] is True


def test_qa_finds_damage_without_a_hold():
    piece = {"src0": 1.0, "src1": 2.0, "f0": 0, "f1": 30}
    assert holds.unheld_crossings([piece], 30.0, [], [], (), [(40, 43)])[0]["frames"] == 3
    holds.mark_holds([piece], 30.0, [], [], (), [(40, 43)])
    assert piece["hold"] == [[10, 13]]
    assert holds.unheld_crossings([piece], 30.0, [], [], (), [(40, 43)]) == []


# ------------------------------------------------------------------ keeping them out of the statistics


@ffmpeg_only
def test_the_bokeh_plate_ignores_damaged_frames(ctx_factory, tmp_path):
    """Black frames have an empty matte, so a plate made from them shows a dark silhouette of the subject (#689). With
    the damage known, the shot keeps one clean plate, equal to that of the undamaged recording where it was read."""
    from . import test_bokeh as tb

    def run(name: str, damaged: bool) -> tuple[dict, np.ndarray]:
        main = tb._clip(tmp_path / f"{name}.mkv", 40)
        if damaged:
            dark = tmp_path / f"{name}-dark.mkv"
            tb._ff("-i", main, "-vf", "lutyuv=y=16:u=128:v=128:enable='between(n,12,17)'", "-c:v", "ffv1", dark)
            main = dark
        ctx, _ = tb._ctx(lambda **v: ctx_factory(**v), main, 1.3, [(0.1, 1.2)])
        if damaged:
            doc = read_artifact(ctx.w("analysis.json"), "analysis")
            fps = float(tb.FPS)
            row = {"t0": 12 / fps, "t1": 18 / fps, "frame": 12, "frames": 6, "fps": fps, "kinds": ["black"]}
            doc["rushes"]["main"]["damaged"] = [row]
            write_artifact(ctx.w("analysis.json"), "analysis", doc)
        assert run_stage(ctx, load_stages()["bokeh"], force=True)
        rec = read_artifact(ctx.w("bokeh.json"), "bokeh")["pieces"]["0000"]
        return rec, tb._yuv(ctx.w("mezz") / "0000.mkv", 1, start=30)[0][0].astype(float)

    rec, out = run("bad", True)
    good_rec, good = run("good", False)
    assert rec["plate"] == good_rec["plate"] == "median"
    assert np.abs(out - good).mean() < 1.5


@ffmpeg_only
def test_thumbnail_candidates_leave_damaged_times_out(ctx_factory, tmp_path):
    from rushes.stages.thumbnails import candidate_analysis

    from . import test_bokeh as tb

    ctx, edl = tb._ctx(ctx_factory, tb._clip(tmp_path / "take.mkv", 4), 10.0, [(0.0, 10.0)], matte=False)
    doc = read_artifact(ctx.w("analysis.json"), "analysis")
    rush = doc["rushes"]["main"]
    rush["activity"] = [{"t": float(t), "value": 0.1} for t in range(10)]
    rush["damaged"] = [{"t0": 4.0, "t1": 5.5, "frame": 120, "frames": 45, "fps": 30.0, "kinds": ["black"]}]
    write_artifact(ctx.w("analysis.json"), "analysis", doc)
    got = candidate_analysis(ctx, edl, {"main": "take.mkv"}, [], whole_take=True)
    for key in ("faces", "activity"):
        times = [row["t"] for row in got["rushes"]["main"][key]]
        assert times and not any(3.9 < t < 5.6 for t in times)


@ffmpeg_only
@pytest.mark.parametrize("pick", ["manual", "pin", "legacy"])
def test_thumbnail_cannot_reinsert_a_damaged_frame(ctx_factory, tmp_path, monkeypatch, pick):
    """The chosen picture and a refined face pick both land inside the garbled stretch. Use the next clean picture."""
    from rushes.stages import thumbnails
    from rushes.storyboard import pins

    from .test_thumbs import _small_ctx

    ctx = _small_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "band", "thumbnails.count": 1})
    main = video(tmp_path / "camera.mkv", broken(240))
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    ingest.update(main=str(main), offsets={"main": 0.5}, fps=FPS)
    write_artifact(ctx.w("ingest.json"), "ingest", ingest)
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    rush = analysis["rushes"]["main"]
    rush.update(rush=main.name, offset=0.5)
    if pick != "legacy":
        rush["damaged"] = [
            {"t0": 1.5, "t1": 100 / FPS - 0.5, "frame": 60, "frames": 40, "fps": FPS, "kinds": ["black", "banded"]}
        ]
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    if pick == "pin":
        pins.write(ctx.work, {"thumbnails": [{"key": "thumbnail", "id": "", "file": main.name, "at": 2.4}]})
    else:
        (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "thumbnail": {"frame": 2.4}}))

    def picks(*args, excluded, **kwargs):
        assert any(a < 2.4 < b for a, b in excluded)
        return [{"t": 2.9}, {"t": 4.1}]  # the picker's times include the camera offset

    monkeypatch.setattr(thumbnails, "pick_frame_scores", picks)
    monkeypatch.setattr(thumbnails, "_screen_pieces", lambda *_args: [])
    notices = []
    ctx.events.notice = lambda level, text, **_k: notices.append(text)
    thumbnails.thumbnails(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert [card["source_t"] for card in cards] == [4.1]
    assert any("damaged" in text for text in notices)
    if pick == "pin":
        [answer] = read_artifact(ctx.w("followed/thumbnails.json"), "followed")["rows"]
        assert became(answer) == "not_possible" and "damaged" in answer["why"]
