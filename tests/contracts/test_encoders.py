"""Layer-1 contract: every delivery encoder gets the codec arguments components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

import pytest

from rushes import contracts, hardware

CONTRACT = contracts.invocation("ffmpeg")["encoders"]


def _want(key: str, q: int) -> dict:
    return contracts.filled(CONTRACT[key], q=q, q10=q + 10, vt=max(1, 100 - q * 2))


@pytest.mark.parametrize("key", sorted(CONTRACT))
@pytest.mark.parametrize("q", [18, 20, 28])
def test_the_codec_arguments_honour_the_contract(key, q, monkeypatch):
    monkeypatch.setattr(hardware, "render_node", lambda: "/dev/dri/renderD128")
    accel, enc = key.split("/")
    _, _, cargs = hardware.encoder_args(accel, enc, q)
    assert contracts.argv_mismatches(cargs, _want(key, q)) == []
    assert len(cargs) == 2 * len(CONTRACT[key])  # nothing the contract does not state


@pytest.mark.parametrize("key", sorted(CONTRACT))
def test_a_mutated_argument_fails_the_contract(key):
    accel, enc = key.split("/")
    _, _, cargs = hardware.encoder_args(accel, enc, 20)
    want = _want(key, 20)
    flag = next(f for f in want if f != "-c:v")
    i = cargs.index(flag)
    mutated = cargs[: i + 1] + ["999"] + cargs[i + 2 :]
    assert contracts.argv_mismatches(mutated, want) == [f"{flag}: '999' (contract: {want[flag]!r})"]


def test_every_known_encoder_has_a_contract():
    """hardware.ENCODERS (h264, hevc and av1 per accelerator) is what the registry's covered_by claims to cover."""
    known = {f"{accel}/{enc}" for accel, by_codec in hardware.ENCODERS.items() for enc in by_codec.values()}
    assert known <= set(CONTRACT), sorted(known - set(CONTRACT))


def test_every_contract_has_its_test():
    """The coverage table starts here: each component with a contract names a test file that exists."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    names = {"ffmpeg": "encoders", "whisper-cpp": "whisper_cpp", "faster-whisper": "faster_whisper", "birefnet": "birefnet"}
    names |= dict.fromkeys(("claude-code-cli", "codex-cli", "local-llm-via-llama-cpp-server"), "llm")  # one file per family
    names["google-api-python-client"] = "publish"
    names |= dict.fromkeys(("deepfilternet3", "ffmpeg-normalize", "ffmpeg-voice-chain"), "audio")
    names |= dict.fromkeys(("libass", "pysubs2-libass"), "captions")
    names["ffprobe-start-time-offsets-ffmpeg-axcorr"] = "ingest"
    names["auto-editor"] = "cut"
    names["opentimelineio"] = "timeline"
    names["ctranslate2"] = "transcribe"
    names["playwright"] = "cards"
    names["earshot"] = "sfx"
    names |= dict.fromkeys(("cinetic", "hyperframes", "lumen", "node"), "graphics")
    for cid in contracts.covered():
        assert (root / "tests" / "contracts" / f"test_{names.get(cid, cid.replace('-', '_'))}.py").exists(), cid
    assert set(names) <= set(contracts.covered())
