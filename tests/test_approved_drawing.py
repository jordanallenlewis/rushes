"""The unit of work is one approved drawing, from reading its source to checking its last frame."""

import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from rushes import overlays
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import StageFailed, load_stages, run_stage
from rushes.stages import broll, graphics, render, scenes
from rushes.storyboard import bind, check, follow, pins

from .number_scenes import case, folder, row
from .test_approved_media import clip30  # noqa: F401
from .test_graphics import _ctx, fake_graphics  # noqa: F401
from .test_storyboard_bind import approved, full, part


@pytest.fixture
def take(ctx_factory, clip30):  # noqa: F811
    ctx = _ctx(ctx_factory, runtime=30, **{"render.width": 320, "render.height": 180})
    shutil.copyfile(clip30, ctx.take / "take.mp4")
    return ctx


def _approve(ctx, parts, spec=()):
    board = approved(parts, spec)
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    words = full(spec)
    write_artifact(ctx.w("words.json"), "words", words)
    pins.write(ctx.work, bind.pins_of(board, bind.fit(board, words, ing), ing))
    return board


def _picture(n, name):
    seen = {"kind": "clip", "file": name, "hold": 2, "otherwise": {"kind": "speaker"}}
    return part(n, 4 * (n - 1), 4 * n, seen=seen)


@pytest.mark.parametrize("read", ["probe", "sample_frames", "window_frames", "count_frames"])
@pytest.mark.parametrize("failures", [1, 2])
def test_approved_picture_reads_share_the_retry(take, monkeypatch, read, failures):
    ctx = take
    ctx.stage = "broll"
    shutil.copyfile(ctx.take / "take.mp4", ctx.take / "boat.mp4")
    board = _approve(ctx, [_picture(1, "boat.mp4")])
    calls, original = [], getattr(broll, read)

    def fail_first(path, *args, **kwargs):
        if read != "probe" or isinstance(path, Path) and path.name == "boat.mp4":
            calls.append(read)
            if len(calls) <= failures:
                raise subprocess.CalledProcessError(1, "ffprobe")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(broll, read, fail_first)
    broll.broll(ctx)
    assert len(calls) == 2
    assert bool(check.missing(ctx, "broll", board)) == (failures == 2)
    assert bool(broll.load_spans(ctx)) == (failures == 1)


def test_a_recovered_source_probe_leaves_no_extra_draw_attempt(take, monkeypatch):
    ctx = take
    ctx.stage = "broll"
    shutil.copyfile(ctx.take / "take.mp4", ctx.take / "boat.mp4")
    board = _approve(ctx, [_picture(1, "boat.mp4")])
    calls, probe = [], broll.probe

    def source(path):
        if not calls:
            calls.append("probe")
            raise subprocess.CalledProcessError(1, "ffprobe")
        return probe(path)

    def fail(*args):
        calls.append("draw")
        raise OSError

    monkeypatch.setattr(broll, "probe", source)
    monkeypatch.setattr(broll, "render_clip", fail)
    broll.broll(ctx)
    assert calls == ["probe", "draw"]
    assert check.missing(ctx, "broll", board)


@pytest.mark.parametrize("missing", [1, 4])
def test_a_missing_picture_stops_all_drawing(take, monkeypatch, missing):
    ctx = take
    ctx.stage = "broll"
    shutil.copyfile(ctx.take / "take.mp4", ctx.take / "boat.mp4")
    board = _approve(ctx, [_picture(i, "lake.mp4" if i == missing else "boat.mp4") for i in range(1, 5)])
    monkeypatch.setattr(broll, "render_clip", lambda *_: pytest.fail("another picture was drawn"))
    broll.broll(ctx)
    assert not broll.load_spans(ctx)
    assert any("lake.mp4" in s for s in check.missing(ctx, "broll", board))


@pytest.mark.parametrize("offset", [0.399, 0.4, 0.49, 0.5])
def test_the_whole_source_window_starts_at_zero(take, offset):
    ctx = take
    ctx.stage = "broll"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", ctx.take / "take.mp4", "-r", "25", "-frames:v", "36", "-an", ctx.take / "boat.mp4"],
        check=True,
    )
    picture = _picture(1, "boat.mp4")
    picture.update(t1=1.44, seconds=1.44)
    picture["seen"] |= {"from": offset, "hold": 1.44 - offset}
    board = _approve(ctx, [picture])
    broll.broll(ctx)
    (span,) = broll.load_spans(ctx)
    assert (span["clip_f0"], span["f1"]) == (0, 43)
    assert not check.missing(ctx, "broll", board)
    assert all(follow.clip_start(i / 1000, 43 / 30, 43 / 30) == 0 for i in range(256))


@pytest.mark.parametrize("failures", [1, 2])
@pytest.mark.parametrize("fault", ["transparent", "trim", "look"])
def test_a_title_must_be_visible_after_trimming(take, fake_graphics, monkeypatch, failures, fault):  # noqa: F811
    ctx = take
    ctx.stage = "graphics"
    board = _approve(ctx, [part(1, 0, 30, cards=[{"kind": "title-card", "text": "A river"}])])
    calls, run = [], fake_graphics.run

    def draw(req, eng):
        calls.append(req.params["title"])
        res = run(req, eng)
        if fault == "transparent" and len(calls) <= failures:
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=black@0:s={req.width}x{req.height}:r=30:d=5,format=yuva444p10le",
                    "-c:v",
                    "prores_ks",
                    "-profile:v",
                    "4444",
                    res.clip,
                ],
                check=True,
            )
        return res

    monkeypatch.setattr(fake_graphics, "run", draw)
    if fault == "trim":
        count = graphics.count_frames

        def after_trim(path):
            frames = count(path)
            if frames == 148 and len(calls) <= failures:
                raise subprocess.CalledProcessError(1, "ffprobe")
            return frames

        monkeypatch.setattr(graphics, "_blank_head", lambda *_: 2)
        monkeypatch.setattr(graphics, "count_frames", after_trim)
    if fault == "look":  # what was drawn cannot be looked at, after it was trimmed

        def look(*_):
            if len(calls) <= failures:
                raise subprocess.CalledProcessError(1, "ffmpeg")
            return False

        monkeypatch.setattr(graphics, "_blank_head", lambda *_: 2)
        monkeypatch.setattr(graphics, "_blank", look)
    graphics.graphics(ctx)
    assert calls == ["A river", "A river"]
    assert bool(check.missing(ctx, "graphics", board)) == (failures == 2)
    assert bool(overlays.load(ctx)) == (failures == 1)
    if fault != "transparent" and failures == 1:  # the second try starts from the card's own time, not from the trimmed one
        (cue,) = read_artifact(ctx.w("graphics.json"), "graphics")["cues"]
        assert cue["f0"] == cue["auto_trim"]["head_frames"] == 2


@pytest.mark.parametrize("failures", [1, 2])
@pytest.mark.parametrize("kind", ["corrupt", "bad_count"])
def test_a_chart_probe_retries_the_drawing(take, monkeypatch, failures, kind):
    ctx = take
    ctx.stage = "scenes"
    spoken, data = case("bars")
    data["sha256"] = scenes.numbers.read(folder(ctx.take), data).sha256
    request = row(spoken, data, file="take.mp4")
    board = _approve(ctx, [part(1, 0, 30, numbers=[request])], [(w.text, w.t0, w.t1) for w in spoken])
    calls, count = [], scenes.count_frames

    def probe(path):
        calls.append(path)
        if len(calls) <= failures:
            if kind == "bad_count":
                raise ValueError
            path.write_bytes(b"broken")
        return count(path)

    monkeypatch.setattr(scenes, "count_frames", probe)
    scenes.scenes(ctx)
    assert len(calls) == 2
    assert not list(ctx.w("scenes").glob("*.part.mkv"))
    assert bool(check.missing(ctx, "scenes", board)) == (failures == 2)


@pytest.mark.parametrize("impossible", [0, 9])
def test_a_card_without_a_place_is_asked_about_and_the_others_are_made(take, fake_graphics, monkeypatch, impossible):  # noqa: F811
    ctx = take
    ctx.stage = "graphics"
    cards = [{"kind": "callout", "text": f"Card {n}", "t": n * 3} for n in range(10)]
    board = _approve(ctx, [part(1, 0, 30, cards=cards)])
    place = graphics.place

    def block(c, *args):
        return None if c["params"]["title"] == f"Card {impossible}" else place(c, *args)

    monkeypatch.setattr(graphics, "place", block)
    graphics.graphics(ctx)
    open_ = []
    assert check.missing(ctx, "graphics", board, open_=open_) == []
    assert [(bind.items(board)["graphics"][q["key"]], q["why"]) for q in open_] == [
        (f'Part 1, the card "Card {impossible}"', graphics.NO_PLACE)
    ]
    made = [c["params"]["title"] for c in read_artifact(ctx.w("graphics.json"), "graphics")["cues"]]
    assert made == [f"Card {n}" for n in range(10) if n != impossible]


def test_a_missing_cached_drawing_runs_the_step_again(take, fake_graphics, monkeypatch):  # noqa: F811
    ctx = take
    cards = [{"kind": "callout", "text": word, "t": t} for t, word in ((4.22, "Today"), (14.46, "Lake"))]
    board = _approve(ctx, [part(1, 0, 30, cards=cards)])
    stage = load_stages()["graphics"]
    calls, run = [], fake_graphics.run

    def draw(req, eng):
        calls.append(req.params["title"])
        return run(req, eng)

    monkeypatch.setattr(fake_graphics, "run", draw)
    assert run_stage(ctx, stage)
    first, second = read_artifact(ctx.w("graphics.json"), "graphics")["cues"]
    assert calls == ["Today", "Lake"] and not check.missing(ctx, "graphics", board)
    Path(second["clip"]).unlink()
    assert run_stage(ctx, stage)
    assert calls == ["Today", "Lake"] * 2 and not check.missing(ctx, "graphics", board)
    assert {o["id"] for o in overlays.load(ctx)} == {first["id"], second["id"]}
    assert run_stage(ctx, stage) and len(calls) == 4  # nothing is missing: nothing is drawn


def test_a_drawing_taken_away_before_the_render_is_named(take, fake_graphics):  # noqa: F811
    ctx = take
    _approve(ctx, [part(1, 0, 30, cards=[{"kind": "callout", "text": "Lake", "t": 4.22}])])
    assert run_stage(ctx, load_stages()["graphics"])
    ctx.stage = "render"
    items = render.load_overlays(ctx)
    render._drawings(ctx, items)
    Path(read_artifact(ctx.w("graphics.json"), "graphics")["cues"][0]["clip"]).unlink()
    with pytest.raises(StageFailed, match="Part 1.*Lake") as problem:
        render._drawings(ctx, items)
    assert "Try again" in problem.value.fix


@pytest.mark.parametrize("impossible", [0, 1])
def test_a_chart_that_cannot_be_laid_out_is_asked_about_and_the_other_is_made(take, monkeypatch, impossible):
    ctx = take
    ctx.stage = "scenes"
    spoken, data = case("averages")
    data["sha256"] = scenes.numbers.read(folder(ctx.take), data).sha256
    half = 15.0
    requests, spec = [], []
    for n in range(2):
        moved = [replace(w, t0=w.t0 + n * half, t1=w.t1 + n * half) for w in spoken]
        own = data | {"groups": [g | {"t": g["t"] + n * half} for g in data["groups"]]}
        requests.append(row(moved, own, file="take.mp4"))
        spec += [(w.text, w.t0, w.t1) for w in moved]
    assert spec[-1][2] < 30 and spoken[-1].t1 < half
    board = _approve(ctx, [part(n + 1, n * half, (n + 1) * half, numbers=[requests[n]]) for n in range(2)], spec)
    make = scenes.M.make

    def lay_out(s, *args):
        if s.t0 >= half if impossible else s.t0 < half:
            raise scenes.M.Refused("the numbers begin too late")
        return make(s, *args)

    monkeypatch.setattr(scenes.M, "make", lay_out)
    scenes.scenes(ctx)
    open_ = []
    assert check.missing(ctx, "scenes", board, open_=open_) == []
    assert [(q["id"], q["why"]) for q in open_] == [(board["parts"][impossible]["id"], "the numbers begin too late")]
    assert len(read_artifact(ctx.w("scenes.json"), "scenes")["scenes"]) == 1


@pytest.mark.parametrize("failures", [1, 2])
@pytest.mark.parametrize("fault", [OSError("cannot open resource"), UnicodeDecodeError("utf-8", b"x", 0, 1, "damaged")])
def test_a_crash_while_a_chart_is_laid_out_is_a_fault_after_a_second_try(take, monkeypatch, failures, fault):
    ctx = take
    ctx.stage = "scenes"
    spoken, data = case("averages")
    data["sha256"] = scenes.numbers.read(folder(ctx.take), data).sha256
    spec = [(w.text, w.t0, w.t1) for w in spoken]
    board = _approve(ctx, [part(1, 0, 30, numbers=[row(spoken, data, file="take.mp4")])], spec)
    calls, build = [], scenes.numbers.build

    def lay_out(*args):
        calls.append("laid out")
        if len(calls) <= failures:
            raise fault
        return build(*args)

    monkeypatch.setattr(scenes.numbers, "build", lay_out)
    scenes.scenes(ctx)
    open_ = []
    problems = check.missing(ctx, "scenes", board, open_=open_)
    assert open_ == [] and bool(problems) == (failures == 2), problems
    if failures == 2:
        assert len(calls) == 2 and "Part 1, the averages from" in problems[0]
