"""rushes select compare: a blinded A/B pair of cut proxies and a key, without touching the run."""

import json
import random
import subprocess

import pytest

from rushes.cli import main
from rushes.contract import RushesError
from rushes.select_compare import build_cuts, compare

from .conftest import has_ffmpeg
from .test_edges import _cut_ctx
from .test_select_bridge import TAKE, VOICE


def _take(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 14.0)
    ctx.profile.values["cut.selector_density"] = 0.05
    return ctx


def _duration(p):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                         capture_output=True, text=True, check=True).stdout  # fmt: skip
    return float(out)


def test_both_cuts_are_built_beside_the_run_and_differ(tmp_path):
    ctx = _take(tmp_path)
    edls = build_cuts(ctx)
    assert edls["baseline"]["kept_sentences"] == [0, 1, 2, 3] and edls["selector"]["kept_sentences"] == [0, 2, 3]
    assert not ctx.w("edl.json").exists()  # the run's own cut is untouched
    assert (ctx.w("compare") / "selector" / "work" / "selection.json").exists()


def test_a_run_without_a_transcript_is_a_usage_error(tmp_path, ctx_factory):
    with pytest.raises(RushesError) as e:
        build_cuts(ctx_factory())
    assert e.value.kind == "usage" and "--to cut" in e.value.fix


def test_identical_cuts_render_nothing(tmp_path):
    ctx = _take(tmp_path)
    ctx.profile.values["cut.selector_density"] = 0.0  # nothing costs screen time: the selector keeps everything
    assert compare(ctx)["identical"] is True
    assert not (ctx.w("compare") / "A.mp4").exists()


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_compare_writes_blinded_proxies_and_a_key(tmp_path):
    ctx = _take(tmp_path)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=14",
         "-f", "lavfi", "-i", "sine=frequency=220:duration=14", "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
         "-c:a", "aac", str(tmp_path / "take.mp4")], check=True,
    )  # fmt: skip
    data = compare(ctx, height=360, rng=random.Random(1))
    key = json.loads((ctx.w("compare") / "key.json").read_text())
    assert {key["A"], key["B"]} == {"baseline", "selector"} and "baseline" not in json.dumps(data)
    runtime = {label: _duration(data[label]) for label in "AB"}
    for label in "AB":
        assert runtime[label] == pytest.approx(key["runtime_s"][key[label]], abs=0.25)
    assert not list((ctx.w("compare")).glob("*/0000.mp4"))  # segment files are cleaned up


def test_the_cli_names_a_and_b_and_the_key(tmp_path, capsys, monkeypatch):
    _take(tmp_path)
    seen = {}

    def fake(ctx, height):
        seen.update(outdir=ctx.outdir, height=height, density=ctx.p("cut.selector_density"))
        return {"identical": False, "A": "a.mp4", "B": "b.mp4", "key": "key.json"}

    monkeypatch.setattr("rushes.select_compare.compare", fake)
    args = ["select", "compare", str(tmp_path), "--out", str(tmp_path / "run"), "--set", "cut.selector_density=0.05"]
    assert main([*args, "--height", "480"]) == 0
    out = capsys.readouterr().out
    assert "A: a.mp4" in out and "key.json" in out and seen["height"] == 480 and seen["density"] == 0.05


# ------------------------------------------------------------------------------- privacy: same scan as the master

EMAIL_TAKE = [w if w[0] != "twice" else ("alice@example.com", 9.1, 9.4) for w in TAKE]  # sentence 2 shows an address
CENTRE = {"rush": "main", "t0": 0.0, "t1": 14.0, "x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5}


def _private_take(tmp_path):
    ctx = _cut_ctx(tmp_path, EMAIL_TAKE, VOICE, 14.0, edits={"redact": [CENTRE]})
    ctx.profile.values.update(
        {"cut.selector_density": 0.05, "scan.pii": True, "scan.on_hit": "cut", "scan.ocr": False, "scan.enabled": True}
    )
    return ctx


def test_both_cuts_drop_what_the_scan_drops_and_carry_the_redaction(tmp_path):
    edls = build_cuts(_private_take(tmp_path))
    for name in ("baseline", "selector"):
        assert 2 not in edls[name]["kept_sentences"], name  # the address never comes back in a compare proxy
        assert edls[name]["redact"] and all(b["origin"] == "edits" for b in edls[name]["redact"]), name


def test_a_scan_failure_stops_the_compare_with_the_scans_fix(tmp_path):
    ctx = _private_take(tmp_path)
    ctx.profile.values["scan.on_hit"] = "fail"
    with pytest.raises(RushesError) as e:
        build_cuts(ctx)
    assert e.value.kind == "usage" and e.value.stage == "scan" and "edits.json" in e.value.fix


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_redacted_region_is_blurred_in_both_proxies(tmp_path):
    import numpy as np

    ctx = _private_take(tmp_path)
    checker = "geq=lum='if(mod(floor(X/4)+floor(Y/4)\\,2)\\,235\\,16)':cb=128:cr=128"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"nullsrc=s=320x180:r=30:d=14,format=yuv420p,{checker}",
         "-f", "lavfi", "-i", "sine=frequency=220:duration=14", "-shortest", "-c:v", "libx264", "-crf", "10",
         "-preset", "ultrafast", "-c:a", "aac", str(tmp_path / "take.mp4")], check=True,
    )  # fmt: skip
    data = compare(ctx, height=180, rng=random.Random(1))
    for label in "AB":
        for t in (0.5, 4.0):  # inside the first piece and a later one
            raw = subprocess.run(
                ["ffmpeg", "-v", "error", "-ss", str(t), "-i", data[label], "-frames:v", "1", "-f", "rawvideo",
                 "-pix_fmt", "gray", "-"], capture_output=True, check=True,
            ).stdout  # fmt: skip
            img = np.frombuffer(raw, np.uint8).reshape(180, -1).astype(float)
            h, w = img.shape
            inside = img[int(h * 0.35) : int(h * 0.65), int(w * 0.35) : int(w * 0.65)]
            outside = img[: int(h * 0.2), :]
            assert inside.std() < 0.2 * outside.std(), (label, t, inside.std(), outside.std())


@pytest.mark.parametrize("stream", ["video", "audio"])
def test_compare_seeks_picture_and_scanned_voice_on_their_own_clocks(tmp_path, monkeypatch, stream):
    ctx = _take(tmp_path)
    ing = json.loads(ctx.w("ingest.json").read_text())
    ing.update(offsets={"main": 1.0}, video_delays={"main": {"video_delay_ms": 250}})
    ctx.w("ingest.json").write_text(json.dumps(ing))
    calls = []
    monkeypatch.setattr("rushes.select_compare.run", calls.append)
    compare(ctx, rng=random.Random(1))
    key = json.loads((ctx.w("compare") / "key.json").read_text())
    pieces = json.loads((ctx.w("compare") / key["A"] / "work/edl.json").read_text())["pieces"]
    for cmd, piece in zip(calls, pieces):
        inputs = [i for i, arg in enumerate(cmd) if arg == "-i"]
        if stream == "audio":
            assert len(inputs) == 2 and str(cmd[inputs[1] + 1]) == str(ctx.w("voice.wav"))
            assert [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-map"] == ["[v]", "1:a:0"]
        i = inputs[stream == "audio"]
        offset = 1.25 if stream == "video" else 0.0
        assert float(cmd[i - 3]) == pytest.approx(piece["src0"] + offset, abs=0.0005)
        assert float(cmd[i - 1]) == pytest.approx(piece["src1"] + offset, abs=0.0005)


@pytest.mark.parametrize("failed", [False, True])
def test_compare_refuses_unresolved_ocr(tmp_path, monkeypatch, failed):
    ctx = _private_take(tmp_path)
    ctx.profile.values["scan.ocr"] = True
    hit = dict(kind="word", rule="word", match="sample", source="ocr", src_t=1.0)
    result = ([], {"main": "failed"}) if failed else ([hit], {"main": "sampled"})
    monkeypatch.setattr("rushes.stages.scan.ocr_frames", lambda *_: result)
    with pytest.raises(RushesError) as err:
        build_cuts(ctx)
    assert err.value.stage == "scan"
