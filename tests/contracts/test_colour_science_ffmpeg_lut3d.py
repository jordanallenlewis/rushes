"""Layer-1 contract: the grade filters picture plans (ffmpeg lut3d among them) are the ones components/registry.yaml
states (DESIGN 8.3), and ffmpeg reads the LUT path back whole."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rushes import contracts
from rushes.artifacts import read_artifact
from rushes.stages.picture import picture

CONTRACT = contracts.invocation("colour-science-ffmpeg-lut3d")
CUBE = "LUT_3D_SIZE 2\n" + "".join(f"{r} {g} {b}\n" for b in (0, 1) for g in (0, 1) for r in (0, 1))
# every character that means something to an option value or to a filtergraph
AWKWARD = ["plain.cube", "with space.cube", "it's warm.cube", "a,b;c.cube", "[1] look.cube"]
if sys.platform != "win32":  # not legal in a Windows file name; there the drive letter brings the colon
    AWKWARD += ["a:b.cube", "back\\slash.cube"]


@pytest.fixture
def planned(tmp_path, ctx_factory, monkeypatch):
    """``planned(name, denoise)``: the filters the picture stage plans with a LUT called ``name``, and that name."""
    monkeypatch.chdir(tmp_path)  # a relative name keeps the expected filter the same on every system

    def run(name: str, denoise: str = "light") -> tuple[list[str], str]:
        lut = Path(name)
        lut.write_text(CUBE)
        ctx = ctx_factory(
            **{
                "picture.layout": "single",
                "picture.fit": "pad",
                "picture.denoise": denoise,
                "picture.exposure": "off",
                "picture.lut": str(lut),
                "picture.eq": "contrast=1.01",
                "render.width": 64,
                "render.height": 36,
            }
        )
        ctx.work.mkdir(parents=True, exist_ok=True)
        ctx.w("ingest.json").touch()
        inputs = {"ingest": {"main": "a.mp4", "duration": 1, "fps": 25}}
        monkeypatch.setattr("rushes.stages.picture.read_artifact", lambda path, kind: inputs[kind])
        picture(ctx)
        return read_artifact(ctx.w("picture.json"), "picture")["pre"], str(lut)

    return run


def _expected(denoise: str, path: str) -> list[str]:
    values = {"denoise": CONTRACT["denoise"][denoise], "lut": CONTRACT["lut"], "eq": CONTRACT["eq"]}
    return [values[step].format(path=path, eq="contrast=1.01") for step in CONTRACT["order"]]


@pytest.mark.parametrize("denoise", ["light", "strong"])
def test_the_planned_filters_honour_the_contract(planned, denoise):
    pre, lut = planned("plain.cube", denoise)
    assert pre == _expected(denoise, lut)  # a plain path needs no escaping


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize("name", AWKWARD)
def test_ffmpeg_opens_the_lut_by_its_own_name(planned, name):
    pre, _ = planned(name)
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=16x16:d=0.04", "-vf", ",".join(pre)]
    done = subprocess.run([*cmd, "-f", "null", "-"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_a_dropped_or_reordered_filter_fails_the_contract(planned):
    pre, lut = planned("plain.cube")
    want = _expected("light", lut)
    for k in range(len(pre)):
        assert pre[:k] + pre[k + 1 :] != want
    assert [pre[1], pre[0], pre[2]] != want
