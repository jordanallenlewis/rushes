"""A missing duration names the recording and leaves its folder out of the message."""

from __future__ import annotations

import pytest

from rushes import media
from rushes.contract import RushesError


@pytest.mark.parametrize("pr", [{"format": {}}, {}, {"format": {"duration": None}}, {"format": {"duration": "N/A"}}])
def test_format_duration_without_a_duration_names_the_file(pr, tmp_path):
    f = tmp_path / "half-written.mp4"
    with pytest.raises(RushesError) as e:
        media.format_duration(pr, f)
    assert e.value.kind == "bad_input" and e.value.file == str(f)
    assert f.name in e.value.message and str(tmp_path) not in e.value.message


def test_format_duration_reads_the_container_duration(tmp_path):
    assert media.format_duration({"format": {"duration": "12.5"}}, tmp_path / "a.mp4") == 12.5


@pytest.mark.parametrize("last", ["0.023220", "0.003084"], ids=["full", "already shortened"])
def test_aac_padding_is_discarded_once(tmp_path, monkeypatch, last):
    """FFprobe 9.1 marks 888 unused samples on both versions of the last 44.1 kHz packet."""
    from contextlib import nullcontext
    from types import SimpleNamespace

    audio = {"index": 1, "codec_type": "audio", "sample_rate": "44100", "duration": "2.000000"}
    packet = f"audio,1,1.996916,1.996916,{last},K__,888"
    monkeypatch.setattr(media.subprocess, "Popen", lambda *a, **kw: nullcontext(SimpleNamespace(stdout=[packet])))
    assert media.real_duration({"streams": [audio], "format": {"duration": "2"}}, tmp_path / "a.mp4") == (2.0, False)


def test_ingest_raises_a_rushes_error_not_a_key_error(tmp_path, monkeypatch, ctx_factory):
    from rushes.stages import ingest as ingest_mod

    ctx = ctx_factory(**{"ingest.main": "cam*"})
    (ctx.take / "cam.mp4").write_bytes(b"\0" * 64)
    monkeypatch.setattr(
        ingest_mod, "open_recording", lambda p: {"streams": [{"codec_type": "video", "width": 8, "height": 8}], "format": {}}
    )
    monkeypatch.setattr(ingest_mod, "one_picture", lambda _: False)
    monkeypatch.setattr(media, "_last_packet", lambda *args: (None, False))
    with pytest.raises(RushesError, match=r"cam\.mp4.*duration"):
        ingest_mod.ingest(ctx)
