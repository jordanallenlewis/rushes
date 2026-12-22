"""The trim that takes blank frames off a rendered card: every length keeps its exact frame count."""

import subprocess

import pytest

from rushes.media import count_frames
from rushes.stages.graphics import _blank_head, _trim_clip

ENC = ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"]


def _clip(path, frames, rate, vf="null"):
    src = f"testsrc=s=64x64:r={rate}"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-vf", vf, "-frames:v", str(frames), *ENC, path], check=True
    )
    return path


@pytest.mark.parametrize("rate,fps", [("30000/1001", 30000 / 1001), ("30", 30.0), ("25", 25.0), ("24000/1001", 24000 / 1001)])
@pytest.mark.parametrize("frames", [29, 35, 60, 95])
def test_a_trimmed_card_keeps_every_other_frame(tmp_path, rate, fps, frames):
    # 95 frames at 29.97 less 4 read as 90: the container ended where its last frame starts
    clip = _clip(tmp_path / "c.mov", frames, rate)
    assert _trim_clip(clip, 4, 0, frames, fps) == count_frames(clip) == frames - 4
    assert _trim_clip(clip, 0, 3, frames - 4, fps) == count_frames(clip) == frames - 7


def _decoded(path) -> list[bytes]:
    """Every frame as ffmpeg decodes it, at ProRes 4444's own depth (12-bit 4:4:4 with alpha)."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "yuva444p12le", "-"],
        capture_output=True,
        check=True,
    ).stdout
    size = 64 * 64 * 4 * 2
    return [raw[i : i + size] for i in range(0, len(raw), size)]


def test_a_trim_adds_no_generation_the_kept_frames_are_bit_exact(tmp_path):
    """#386: the stage's own passes on a rendered card are lossless; the engine's render is its only lossy encode."""
    clip = _clip(tmp_path / "c.mov", 40, "30")
    before = _decoded(clip)
    assert _trim_clip(clip, 4, 3, 40, 30.0) == 33
    assert _decoded(clip) == before[4:37]
    assert _trim_clip(clip, 2, 0, 33, 30.0) == 31  # a second pass on the lossless clip: still exact
    assert _decoded(clip) == before[6:37]


def test_the_backdrop_pass_is_lossless_and_a_trim_after_it_keeps_its_frames(tmp_path):
    from rushes.media import probe, video_stream
    from rushes.stages.graphics import _over_backdrop

    clip = _clip(tmp_path / "c.mov", 30, "30", "format=yuva444p10le,colorchannelmixer=aa=0.5")
    loop = _clip(tmp_path / "loop.mov", 10, "30", "hue=h=90")
    _over_backdrop(clip, loop, 30, 30.0, 64, 64)
    assert video_stream(probe(clip))["codec_name"] == "ffv1" and count_frames(clip) == 30
    composited = _decoded(clip)
    assert _trim_clip(clip, 5, 0, 30, 30.0) == 25
    assert _decoded(clip) == composited[5:]


def test_conform_pads_without_touching_the_rendered_frames(tmp_path):
    from rushes.engines.graphics import conform

    clip = _clip(tmp_path / "c.mov", 29, "30", "format=yuva444p10le")
    before = _decoded(clip)
    assert conform(clip, 30, 30.0) == 29 and count_frames(clip) == 30
    after = _decoded(clip)
    assert after[:29] == before  # no lossy generation, and no 8-bit round trip
    alpha = after[29][3 * 64 * 64 * 2 :]
    assert alpha == bytes(len(alpha))  # the added frame is fully transparent


def test_a_panel_before_its_content_is_found_before_the_render(tmp_path):
    flat = "drawbox=c=0x202020:t=fill:enable='lt(n,5)'"
    assert _blank_head(_clip(tmp_path / "late.mov", 60, "30", flat), 60, 30.0, 20.0, 0.004) == 5
    assert _blank_head(_clip(tmp_path / "ok.mov", 60, "30"), 60, 30.0, 20.0, 0.004) == 0
    always = _clip(tmp_path / "never.mov", 60, "30", "drawbox=c=0x202020:t=fill")
    assert _blank_head(always, 60, 30.0, 20.0, 0.004) == 0  # left for QA to judge


# ------------------------------------------------------------------------------------------------- one lossy encode (#386)
LOSSLESS = {"ffv1", "rawvideo", "png", "qtrle", "utvideo"}


def _codec(clip):
    probe = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,pix_fmt"]
    out = subprocess.run([*probe, "-of", "csv=p=0", clip], capture_output=True, text=True, check=True).stdout.strip()
    return out.split(",")


def _frames(clip):
    import numpy as np

    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clip), "-f", "rawvideo", "-pix_fmt", "rgba64le", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, np.uint16).reshape(-1, 64, 64, 4)


def test_trimming_a_card_is_lossless(tmp_path):
    src = _clip(tmp_path / "src.mov", 40, "30")
    clip = tmp_path / "c.mov"
    clip.write_bytes(src.read_bytes())
    assert _trim_clip(clip, 4, 2, 40, 30.0) == 34
    assert _codec(clip)[0] in LOSSLESS and "a" in _codec(clip)[1]
    assert (_frames(clip) == _frames(src)[4:38]).all()  # every kept frame exactly as the engine drew it


def test_a_card_over_its_backdrop_takes_no_second_lossy_encode(tmp_path):
    from rushes.stages.graphics import _over_backdrop

    loop = tmp_path / "loop.mov"
    blue = ["-f", "lavfi", "-i", "color=c=blue:s=64x64:r=30", "-frames:v", "10"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *blue, *ENC, loop], check=True)
    clip = _clip(tmp_path / "c.mov", 30, "30")
    _over_backdrop(clip, loop, 30, 30.0, 64, 64)
    assert _codec(clip)[0] in LOSSLESS and count_frames(clip) == 30


def test_padding_a_short_render_is_lossless(tmp_path):
    from rushes.engines.graphics import conform

    src = _clip(tmp_path / "src.mov", 29, "30")
    clip = tmp_path / "c.mov"
    clip.write_bytes(src.read_bytes())
    assert conform(clip, 30, 30.0) == 29 and count_frames(clip) == 30
    assert _codec(clip)[0] in LOSSLESS
    got = _frames(clip)
    assert (got[:29] == _frames(src)).all() and (got[29][..., 3] == 0).all()


def test_a_backdrop_and_trimmed_card_takes_one_lossy_encode(ctx_factory, monkeypatch):
    """Count every encode from the engine's render to the clip the render composites: the engine's is the only lossy one."""
    import json

    from rushes.artifacts import read_artifact
    from rushes.engines import graphics as eg
    from rushes.engines.graphics import GRAPHICS, fake_engine
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages import graphics as gs

    from .test_graphics import _ctx

    seen: list[list[str]] = []
    real_run, real_pipe = gs.run, eg.Pipe

    def spy_run(cmd, *a, **kw):
        seen.append([str(c) for c in cmd])
        return real_run(cmd, *a, **kw)

    class SpyPipe(real_pipe):
        def __init__(self, cmd, *a, **kw):
            seen.append([str(c) for c in cmd])
            super().__init__(cmd, *a, **kw)

    monkeypatch.setattr(gs, "run", spy_run)
    monkeypatch.setattr(eg, "Pipe", SpyPipe)
    end = {"template": "end-card/clean", "title": "Thanks for watching", "subtitle": "Credits"}
    sents = [{"id": 0, "t0": 1.0, "t1": 3.0, "text": "Hello."}]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, **{"graphics.end_card": end, "graphics.backdrop": "lumen"})
    loop = ctx.take / "loop.mov"
    blue = ["-f", "lavfi", "-i", "color=c=blue:s=128x72:r=30", "-frames:v", "10"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *blue, *ENC, loop], check=True)
    rec = dict.fromkeys(("provider", "model", "upstream", "licence", "style", "cache_key"), "x")
    rec |= {"seed": 1, "loop_s": 1.0, "frames": 10}
    monkeypatch.setattr(gs, "_backdrop", lambda *a, **k: (loop, rec))
    ctx.w("qa-heal.json").write_text(json.dumps({"overlays": {"gfx-000-end-card": {"tail_frames": 3}}}))
    eng = fake_engine()
    GRAPHICS.register(eng)
    try:
        assert run_stage(ctx, load_stages()["graphics"])
    finally:
        GRAPHICS._engines.pop(eng.manifest.id, None)  # noqa: SLF001
    (cue,) = read_artifact(ctx.w("graphics.json"), "graphics")["cues"]
    assert cue["backdrop"] and cue["auto_trim"]["tail_frames"] == 3
    encodes = [c[c.index("-c:v") + 1] for c in seen if "-c:v" in c]
    assert len(encodes) == 3, seen  # the engine's render, the backdrop, the trim
    assert [e for e in encodes if e not in LOSSLESS] == ["prores_ks"]  # one lossy encode: the engine's
    assert _codec(cue["clip"])[0] in LOSSLESS
