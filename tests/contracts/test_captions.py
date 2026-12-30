"""Layer-1 contracts of the captions family (DESIGN 8.3): pysubs2 writes the subtitle files as components/registry.yaml
states, and every path that burns them hands FFmpeg's ass filter (libass) the file and the fonts stated there."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pysubs2
import pytest

from rushes import contracts, overlays
from rushes.fonts import INTER_DIR
from rushes.render import fastpath
from rushes.render.compose import ass_filter
from rushes.stages import captions
from rushes.stages import shorts as shorts_stage
from tests.conftest import has_ffmpeg
from tests.test_shorts import _take_ctx

SUBS = contracts.invocation("pysubs2-libass")
LIBASS = contracts.invocation("libass")
ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


# pysubs2

CAPTIONS = {"style": "clean", "max_chars": 18, "lines": 2, "size": 0.05, "position": 0.9, "outline": 0.035}


def _info(path: Path) -> dict[str, str]:
    head = path.read_text().split("[V4+ Styles]")[0].split("[Script Info]")[1]
    return dict(line.split(": ", 1) for line in head.strip().splitlines() if ": " in line and not line.startswith(";"))


@pytest.mark.parametrize("build", ["captions", "emphasis"])
def test_the_ass_file_honours_the_contract(tmp_path, build):
    words = [[0.0, 0.4, "one"], [0.5, 0.9, "two"]]
    cfg = {"captions": CAPTIONS, "brand": {}}
    if build == "captions":
        subs = captions.build_subs([words], cfg, 1920, 1080)
    else:
        subs = captions.build_emphasis_subs([{"t0": 0.0, "t1": 1.0, "words": words}], cfg, 1920, 1080)
    ass = tmp_path / "c.ass"
    subs.save(str(ass))
    want = contracts.filled(SUBS["script_info"], width=1920, height=1080)
    got = _info(ass)
    assert contracts.kwarg_mismatches(got, want) == []
    for key in want:
        assert contracts.kwarg_mismatches({k: v for k, v in got.items() if k != key}, want), f"dropping {key} passed"
        assert contracts.kwarg_mismatches(got | {key: "0"}, want), f"changing {key} passed"


def test_the_platform_tracks_are_saved_as_the_contract_states(ctx_factory, monkeypatch):
    ctx = ctx_factory(**{"transcribe.language": "en"})
    ctx.outdir.mkdir(parents=True, exist_ok=True)
    seen: dict[str, dict] = {}
    save = pysubs2.SSAFile.save

    def record_save(self, path, **kw):
        seen[Path(path).name] = kw
        return save(self, path, **kw)

    monkeypatch.setattr(pysubs2.SSAFile, "save", record_save)
    captions._plain_tracks(ctx, [{"t0": 0.0, "t1": 1.0, "text": "one"}], {})
    assert seen == SUBS["save"]
    for suffix in ("srt", "vtt"):
        assert ctx.o(f"captions.en.{suffix}").read_bytes() == ctx.o(f"captions.{suffix}").read_bytes()


# libass


def ass_options(graph: str) -> dict[str, str]:
    """The options of the one ``ass`` filter in ``graph``, as quoted there."""
    found = re.findall(r"(?<![a-z_])ass='([^']*)'(?::fontsdir='([^']*)')?", graph)
    assert len(found) == 1, f"one ass filter expected: {graph}"
    ass, fonts = (option.replace("\\:", ":") for option in found[0])  # the colon of a Windows drive
    return {"ass": ass} | ({"fontsdir": fonts} if fonts else {})


def assert_burn(graph: str, ass: Path, brand_face: str, folder: Path) -> None:
    """``graph`` burns ``ass`` with a font folder that holds the brand's face and the bundled Inter."""
    got = ass_options(graph)
    want = contracts.filled(LIBASS["options"], ass=ass.as_posix(), fonts=got.get("fontsdir", ""))
    assert contracts.kwarg_mismatches(got, want) == []
    for option in want:
        assert contracts.kwarg_mismatches({k: v for k, v in got.items() if k != option}, want), f"dropping {option} passed"
    assert_fonts(folder, brand_face)


def assert_fonts(folder: Path, brand_face: str) -> None:
    missing = [f for f in [brand_face, *LIBASS["fonts"]] if not (folder / f).is_file()]
    assert missing == [], f"{folder} lacks {missing}"


@pytest.fixture
def brand(tmp_path) -> Path:
    """A brand font folder holding one face of its own and no Inter."""
    d = tmp_path / "brand"
    d.mkdir()
    shutil.copyfile(INTER_DIR.parent / "Anton-Regular.ttf", d / "brand.ttf")
    return d


class Captured(Exception):
    pass


@ffmpeg_only
def test_the_master_graph_burns_as_the_contract_states(tmp_path):
    ass, fonts = tmp_path / "captions.ass", tmp_path / "fonts"
    ctx = _take_ctx(tmp_path, fit="pad")
    from rushes.artifacts import read_artifact
    from rushes.timeline import from_dicts

    pieces = from_dicts(read_artifact(ctx.w("edl.json"), "edl")["pieces"], 30.0)
    plan = read_artifact(ctx.w("picture.json"), "picture")
    graph = fastpath.video_graph(pieces, 30.0, plan, ass, str(fonts), False, 0.0, None, {}, {})
    assert ass_filter(ass, str(fonts)) in graph
    assert ass_options(graph) == contracts.filled(LIBASS["options"], ass=ass.as_posix(), fonts=fonts.as_posix())


@ffmpeg_only
@pytest.mark.parametrize("fit", ["pad", "reframe"])
def test_a_short_burns_with_the_brand_face_and_inter(tmp_path, brand, monkeypatch, fit):
    ctx = _take_ctx(tmp_path, fit=fit)
    ctx.profile.values["brand_values.font_dir"] = str(brand)

    def encode(_ctx, graph, *_args):  # the fitted Short: one graph
        assert_burn(graph, ctx.w("short1.ass"), "brand.ttf", Path(ass_options(graph)["fontsdir"]))
        raise Captured

    def compose_window(_window, sources, ass, _enc, _dst):  # the reframed Short: the master's window path burns these
        assert_burn(ass_filter(ass, sources.fontsdir), ctx.w("short1.ass"), "brand.ttf", Path(sources.fontsdir))
        raise Captured

    monkeypatch.setattr(shorts_stage, "encode", encode)
    monkeypatch.setattr(shorts_stage, "compose_window", compose_window)
    with pytest.raises(Captured):
        shorts_stage.shorts(ctx)


@ffmpeg_only
def test_a_draft_burns_with_the_brand_face_and_inter(tmp_path, brand, monkeypatch):
    from rushes.draft import render_draft

    ctx = _take_ctx(tmp_path, fit="pad")
    ctx.profile.values["brand_values.font_dir"] = str(brand)
    for owner in ("camoverlay", "graphics", "chapterstrip"):
        overlays.clear(ctx, owner)
    ctx.w("captions.ass").write_text("")

    def encode(_dctx, graph, *_args):  # checked here: the draft removes its scratch folder afterwards
        assert_burn(graph, ctx.w("captions.ass"), "brand.ttf", Path(ass_options(graph)["fontsdir"]))
        raise Captured

    monkeypatch.setattr(fastpath, "encode", encode)
    with pytest.raises(Captured):
        render_draft(ctx)


@ffmpeg_only
@pytest.mark.parametrize("name", ["plain", "it's a take", "a, [c]; d" if os.name == "nt" else "a: b, [c]; d"])
def test_ffmpeg_opens_the_ass_file_and_fonts_at_any_folder_name(tmp_path, name):
    folder = tmp_path / name
    fonts = folder / "fonts"
    fonts.mkdir(parents=True)
    shutil.copyfile(INTER_DIR / "Inter-700.ttf", fonts / "Inter-700.ttf")
    subs = pysubs2.SSAFile()
    subs.info.update({"PlayResX": "320", "PlayResY": "180"})
    subs.styles["Default"] = pysubs2.SSAStyle(fontname="Inter", fontsize=60, bold=True)
    subs.append(pysubs2.SSAEvent(start=0, end=1000, text="HELLO"))
    subs.save(str(folder / "c.ass"))
    run = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=25:d=1"]
        + ["-vf", ass_filter(folder / "c.ass", str(fonts)), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
    )
    assert run.returncode == 0, run.stderr.decode()[-600:]
    assert np.frombuffer(run.stdout, np.uint8).max() > 200  # the words are on the picture
