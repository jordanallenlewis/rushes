"""B-roll stills for spoken ideas that have no footage: ``broll.inserts.<name>.generate_as = "still"`` (#86)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from PIL import Image

from rushes.generate import providers as GP

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


class FakeIllustrator(GP.Provider):
    name = "fake-illustrator"
    kind = GP.ProviderKind.LOCAL
    capabilities = frozenset({GP.Capability.IMAGE})
    limits = GP.Limits()
    quality_rank = 10_000
    calls: list[str] = []

    def available(self, settings=None):
        return True

    def generate(self, request):
        self.calls.append(request.prompt)
        request.output.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", request.size, (200, 40, 40)).save(request.output, format="PNG")
        return GP.Generated(request.output, model="fake-model")


@pytest.fixture
def illustrator():
    FakeIllustrator.calls = []
    provider = GP.register(FakeIllustrator(), replace=True)
    yield provider
    GP.unregister(provider.id)


def _profile(tmp_path: Path, *, enabled: bool = True) -> Path:
    from tests.test_broll_stage import H_, W_

    p = tmp_path / "still.toml"
    p.write_text(
        f"""extends = "talking-head"
[ingest]
main = "cam*"
[render]
width = {W_}
height = {H_}
[cut]
fillers = "keep"
false_starts = "keep"
[moves]
style = "off"
[broll]
transition_s = 0.2
[broll.inserts.sky]
generate = "a red evening sky over hills"
generate_as = "still"
generate_s = 2.0
phrases = ["warming"]
[generate]
enabled = {str(enabled).lower()}
"""
    )
    return p


def _run(tmp_path: Path, profile: Path) -> Path:
    from rushes.cli import main
    from tests.test_generate_wangp import _gen_take

    take = _gen_take(tmp_path)
    out = tmp_path / "out"
    args = ["run", str(take), "--profile", str(profile), "--hardware", "cpu", "--out", str(out), "--to", "broll"]
    for s in ("cut.lead_in=0", "cut.tail=0", "qa.min_lead_s=0", "qa.min_tail_s=0"):
        args += ["--set", s]
    assert main(args) == 0
    return out / "work"


@ffmpeg_only
def test_a_spoken_idea_gets_a_generated_still(tmp_path, illustrator):
    from rushes.artifacts import read_artifact
    from rushes.made_facts import look
    from rushes.media import probe, video_stream

    work = _run(tmp_path, _profile(tmp_path))
    ing = read_artifact(work / "ingest.json", "ingest")
    rec = ing["broll"]["sky"]
    made = rec["generated"]
    assert made["provider"] == "local:fake-illustrator" and made["capability"] == "image"
    assert made["asset"].startswith("generate/") and (work / made["asset"]).is_file()
    assert (work / made["image"]).is_file() and made["image"].endswith(".png")
    assert 1.9 <= rec["duration"] <= 2.1
    assert video_stream(probe(work / made["asset"])) is not None
    alone = tmp_path / "sky.mp4"
    alone.write_bytes((work / made["asset"]).read_bytes())
    assert look(alone).found == {"sky.mp4": "picture"}  # its mark says so where somebody copies it
    assert FakeIllustrator.calls and "red evening sky" in FakeIllustrator.calls[0]
    spans = read_artifact(work / "broll.json", "broll")["spans"]
    assert len(spans) == 1 and spans[0]["generated"]["capability"] == "image"
    assert spans[0]["layout"] == "screen+cam"  # generated media never takes the speaker off screen
    decisions = json.loads((work / "decisions.json").read_text())["decisions"]
    assert any(d.get("generated") and d["capability"] == "image" for d in decisions)


@ffmpeg_only
def test_no_prompt_following_provider_leaves_the_still_out(tmp_path):
    """The deterministic gradient is not an illustration of the idea: the insert is left out, with a warning."""
    from rushes.artifacts import read_artifact

    work = _run(tmp_path, _profile(tmp_path, enabled=False))
    ing = read_artifact(work / "ingest.json", "ingest")
    assert "sky" not in (ing.get("broll") or {})
    assert any("sky" in w for w in ing["warnings"])
    assert read_artifact(work / "broll.json", "broll")["spans"] == []
