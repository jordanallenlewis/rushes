"""What happens to a recording is said in plain words before the long work starts, with a way out (#1006, #1008, #1009)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from rushes import recordings as R
from rushes.pipeline import Ctx
from rushes.profiles import load

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
HLG = ["-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_trc", "arib-std-b67"]


def film(path: Path, size: str = "320x180", *more: str) -> Path:
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=25:d=1", "-f", "lavfi", "-i", "sine=300:d=1"]
    subprocess.run([*cmd, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", *more, str(path)], check=True)
    return path


def upright_by_a_flag(path: Path) -> Path:
    """As a phone writes it: the picture lies, and the file says to turn it."""
    lying = film(path.with_name(f"lying{path.suffix}"), "640x360")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-display_rotation", "90", "-i", str(lying), "-c", "copy", str(path)], check=True
    )
    lying.unlink()
    return path


def of(style: str, **values: object):  # noqa: ANN201
    prof = load(style)
    return lambda key: {"picture.fit": prof.get("picture.fit")}.get(key, prof.get(key)) if key not in values else values[key]


# ------------------------------------------------------------------------------------------------------------- the shape
@pytest.mark.parametrize(
    ("size", "style", "gone", "words"),
    [
        ((360, 640), "talking-head", 68, "is upright and this style makes a wide video"),
        ((1080, 1920), "talking-head", 68, "is upright and this style makes a wide video"),
        ((480, 480), "talking-head", 44, "is square and this style makes a wide video"),
        ((1280, 360), "talking-head", 50, "is wider than the video this style makes"),
        ((1440, 1080), "talking-head", 25, "is narrower than the video this style makes"),
        ((1920, 1080), "short-vertical", 68, "is wide and this style makes an upright video"),
    ],
)
def test_a_large_part_that_is_cut_away_is_said_with_its_share(size, style, gone, words):
    note = R.shape("take.mp4", size, of(style))
    assert note is not None and note.text.startswith(f"take.mp4 {words}: {gone}% of the picture is cut away, ")
    assert (
        "left and right of"
        if size[0] * load(style).get("render.height") > size[1] * load(style).get("render.width")
        else "above and below"
    ) in note.text
    assert "--set picture.fit=blur" in note.way
    assert ("short-vertical" in note.way) == (size[1] > size[0]) and ("talking-head" in note.way) == (style == "short-vertical")


@pytest.mark.parametrize(
    ("size", "style", "values"),
    [
        ((1920, 1080), "talking-head", {}),
        ((1920, 1200), "talking-head", {}),  # a tenth
        ((1080, 1920), "short-vertical", {}),
        ((1080, 1920), "screen-tutorial", {}),  # its borders keep all of it
        ((1080, 1920), "talking-head", {"picture.fit": "blur"}),
        ((0, 0), "talking-head", {}),
    ],
)  # fmt: skip
def test_nothing_is_said_when_little_or_nothing_is_lost(size, style, values):
    assert R.shape("take.mp4", size, of(style, **values)) is None


def test_the_share_and_the_enlargement_are_those_of_the_picture_made():
    from rushes.canvas import capped_size

    W, H = capped_size(1920, 1080, 360, 640)
    note = R.shape("take.mov", (360, 640), {"picture.fit": "crop", "render.width": W, "render.height": H}.get)
    assert (W, H) == (1138, 640) and "enlarged 3.2 times" in note.text
    assert (
        "enlarged"
        not in R.shape("take.mov", (1280, 360), {"picture.fit": "crop", "render.width": 640, "render.height": 360}.get).text
    )


# ------------------------------------------------------------------------------------------------------------- the file
def test_an_ordinary_recording_is_not_talked_about(tmp_path):
    assert R.of_file(film(tmp_path / "take.mp4")) == []
    assert R.of_file(film(tmp_path / "old.avi", "320x180", "-c:v", "mjpeg", "-pix_fmt", "yuvj420p")) == []
    (tmp_path / "broken.mp4").write_bytes(b"no film")
    assert R.of_file(tmp_path / "broken.mp4") == R.of_file(tmp_path / "gone.mp4") == []


def test_hdr_avi_and_a_cut_off_file_are_said_in_plain_words(tmp_path):
    hdr = R.of_file(film(tmp_path / "phone.mp4", "320x180", *HLG))
    whole = film(tmp_path / "cam.avi", "320x180", "-c:a", "pcm_s16le")
    cut = tmp_path / "cut.avi"
    cut.write_bytes(whole.read_bytes()[: whole.stat().st_size * 6 // 10])
    assert [n.text for n in hdr] == [
        "phone.mp4 was recorded in HDR, with extra bright colours. The video is made in ordinary colours, which look right on "
        "every screen. Very bright places lose a little detail."
    ]
    assert len(R.of_file(whole)) == 1 and R.of_file(whole)[0].text.startswith("cam.avi is a kind of file in which lips and voice")
    assert [n.text.partition(":")[0] for n in R.of_file(cut)][0] == "cut.avi is not complete" and len(R.of_file(cut)) == 2
    for note in [*hdr, *R.of_file(cut)]:
        assert note.way and not any(x in str(note) for x in ("BT.", "tone", "PTS", "codec", "ffmpeg", "stream"))


def _ctx(take: Path, style: str = "talking-head") -> Ctx:
    return Ctx(take=take, outdir=take.parent / "run", profile=load(style, hardware="cpu"))


def test_several_files_with_the_same_thing_are_named_once(tmp_path):
    take = tmp_path / "take"
    take.mkdir()
    for k in range(3):
        film(take / f"line{k}.mp4", "320x180", *HLG)
    ctx = _ctx(take)
    ctx.profile.values["ingest.clips"] = "line*"
    (note,) = R.told(ctx)
    assert note.text.startswith("line0.mp4 (and 2 more like it) was recorded in HDR, with")


def test_a_camera_of_another_shape_is_said_where_the_style_shows_it_in_the_whole_picture(tmp_path):
    take = tmp_path / "take"
    take.mkdir()
    film(take / "screen.mp4", "640x360")
    film(take / "cam.mp4", "180x320")
    ctx = _ctx(take, "screen-tutorial")
    ctx.profile.values |= {"ingest.cam": "cam*", "layout.enabled": True}
    assert R.told(ctx) == []
    ctx.profile.values["layout.min_s"] = 1.0
    (note,) = R.told(ctx)
    assert note.text == "If cam.mp4 appears full screen, 68% of its picture will be cut away."
    ctx.profile.values["layout.enabled"] = False
    assert R.told(ctx) == []


@pytest.mark.parametrize(
    ("style", "settings", "possible"),
    [
        ("news-explainer", {}, False),
        ("screen-tutorial", {"layout.first_beat_s": 15}, False),
        ("news-explainer", {"layout.mode": "face"}, True),
        ("screen-tutorial", {"layout.first_beat_s": 6, "layout.min_s": 0.5}, False),
        ("screen-tutorial", {"layout.first_beat_s": 3.02, "render.fps": 30}, False),
        ("screen-tutorial", {"layout.first_beat_s": 3.02, "render.fps": 24}, True),
        ("screen-tutorial", {"layout.min_s": 6.1}, False),
        ("screen-tutorial", {"layout.min_s": 6}, True),
    ],
)
def test_camera_warning_needs_room_for_a_whole_appearance(tmp_path, style, settings, possible):
    take = tmp_path / "take"
    take.mkdir()
    for file, size in (("screen.mp4", "320x180"), ("cam.mp4", "180x320")):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=s={size}:r=30:d=6", str(take / file)], check=True)
    ctx = _ctx(take, style)
    ctx.profile.values.update(settings)
    assert any("68% of its picture" in note.text for note in R.told(ctx)) == possible


@pytest.mark.parametrize("settings", [{"layout.mode": "screen"}, {"stages.skip": ["layout"]}])
def test_a_screen_only_layout_never_warns_about_a_full_screen_camera(tmp_path, settings):
    from rushes.stages.qa import QARun, shape_notice

    take = tmp_path / "take"
    take.mkdir()
    main = film(take / "screen.mp4")
    cam = upright_by_a_flag(take / "cam.mp4")
    ctx = _ctx(take, "screen-tutorial")
    ctx.profile.values.update(settings)
    r = QARun(ctx=ctx, Q={}, master=tmp_path / "master.mp4", probe={})
    r._arts["work/ingest.json"] = {"main": str(main), "cam": str(cam)}
    shape_notice(r)
    assert (R.told(ctx), r.notices, r.info) == ([], [], {})


def test_an_agents_linked_file_is_not_opened(tmp_path, monkeypatch):
    take = tmp_path / "take"
    take.mkdir()
    (take / "take.mp4").symlink_to(film(tmp_path / "private.mp4", "360x640"))
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    monkeypatch.setattr(R, "probe", lambda *_a: pytest.fail("a file outside the take was opened"))
    assert R.told(_ctx(take)) == []


# -------------------------------------------------------------------------------------------------- when and where it is said
def _said(run: Path) -> list[dict]:
    return [json.loads(line) for line in (run / "work/events.ndjson").read_text(encoding="utf-8").splitlines()]


def test_a_run_says_it_with_its_first_step(tmp_path):
    from rushes.cli import call

    take = tmp_path / "take"
    take.mkdir()
    upright_by_a_flag(take / "take.mp4")
    args = [
        "run",
        str(take),
        "--profile",
        "talking-head",
        "--hardware",
        "cpu",
        "--no-report",
        "--out",
        str(tmp_path / "run"),
        "--to",
        "ingest",
    ]
    env, _ = call(args)
    assert env["ok"], env["error"]
    events = _said(tmp_path / "run")
    told = [e for e in events if e["type"] == "notice" and "cut away" in e["message"]]
    assert len(told) == 1 and "68% of the picture is cut away" in told[0]["message"] and "picture.fit=blur" in told[0]["message"]
    before = events[: events.index(told[0])]
    assert not [e for e in before if e["type"] in ("done", "progress")]
    assert [e["stage"] for e in before if e["type"] == "start"] == ["ingest"]
    call([*args, "--set", "picture.fit=blur"])  # the way out it names
    assert not [e for e in _said(tmp_path / "run") if e["type"] == "notice" and "cut away" in e["message"]]


def test_a_run_that_makes_no_picture_does_not_say_it_again(tmp_path):
    from rushes.cli import call

    take = tmp_path / "take"
    take.mkdir()
    film(take / "take.mp4", "360x640")
    args = [
        "run",
        str(take),
        "--profile",
        "talking-head",
        "--hardware",
        "cpu",
        "--no-report",
        "--out",
        str(tmp_path / "run"),
        "--to",
        "ingest",
    ]
    call(args)
    call(args)  # everything is there already
    assert not [e for e in _said(tmp_path / "run") if e["type"] == "notice"]


def test_the_storyboard_says_it_before_anything_is_approved(tmp_path):
    from rushes.storyboard.read import Reader

    take = tmp_path / "take"
    take.mkdir()
    film(take / "take.mp4", "360x640", *HLG)
    heard = []
    ctx = _ctx(take)
    Reader(ctx, lambda kind, **data: heard.append((kind, data)), threads=2).read()
    said = [d["message"] for k, d in heard if k == "problem" and d["file"] == "take.mp4"]
    assert any("was recorded in HDR" in m for m in said) and any("68% of the picture is cut away" in m for m in said)


def test_the_final_check_says_what_was_cut_away(tmp_path):
    from types import SimpleNamespace

    from rushes.stages.qa import GATE_FAMILIES, shape_notice

    assert shape_notice in GATE_FAMILIES

    take = tmp_path / "take"
    take.mkdir()
    f = upright_by_a_flag(take / "take.mov")
    ctx = _ctx(take)
    r = SimpleNamespace(ctx=ctx, info={}, notices=[], art=lambda *_a: {"main": str(f)})
    shape_notice(r)
    assert "68% of the picture is cut away" in r.notices[0] and r.info["cut_away"] == r.notices[0]


def test_the_final_check_only_reports_a_camera_crop_for_a_real_appearance(tmp_path):
    from rushes.stages.qa import QARun, shape_notice

    ctx = _ctx(tmp_path, "screen-tutorial")
    r = QARun(ctx=ctx, Q={}, master=tmp_path / "master.mp4", probe={})
    r._arts["work/ingest.json"] = {
        "main": str(film(tmp_path / "screen.mp4")),
        "cam": str(film(tmp_path / "cam.mp4", "180x320")),
    }
    r._arts["work/layout.json"] = {"appearances": []}
    shape_notice(r)
    assert not r.notices
    r._arts["work/layout.json"]["appearances"].append({"f0": 0, "f1": 25})
    shape_notice(r)
    assert "68% of it" in r.info["cut_away"]
