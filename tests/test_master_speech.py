"""master_speech (#561): the finished master is transcribed again and compared with the plan. A clipped or doubled
word at a join and words the plan removed that are still heard fail; caption words that no longer match the speech
and words that moved more than ``qa.max_word_shift_frames`` are reported (a warning)."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from rushes import speech_check as S
from rushes.artifacts import write_artifact
from rushes.stages import qa

FPS = 30.0
# The take: "so we we were going to the shop today and then home". The plan keeps "so" + "were going to the shop"
# (piece 1: source 0.0-0.4 and 1.2-3.0) and "and then home" (piece 2: source 4.0-5.5): "we we" is a removed false
# start and "today" a cut between the pieces.
SOURCE = [
    ("so", 0.0, 0.3), ("we", 0.45, 0.7), ("we", 0.8, 1.05), ("were", 1.2, 1.5), ("going", 1.55, 1.9),
    ("to", 1.95, 2.05), ("the", 2.1, 2.2), ("shop", 2.25, 2.7), ("today", 3.1, 3.6), ("and", 4.0, 4.2),
    ("then", 4.3, 4.6), ("home", 4.7, 5.2),
]  # fmt: skip
WORDS = [{"w": w, "t0": a, "t1": b, "i": i} for i, (w, a, b) in enumerate(SOURCE)]
PIECES = [
    {"rush": "main", "src0": 0.0, "src1": 0.4, "out0": 0.0, "out1": 0.4},
    {"rush": "main", "src0": 1.2, "src1": 3.0, "out0": 0.4, "out1": 2.2},
    {"rush": "main", "src0": 4.0, "src1": 5.5, "out0": 2.2, "out1": 3.7},
]


def plan():
    return S.planned_words(WORDS, PIECES, set())


def heard_as_planned():
    return [[p["t0"], p["t1"], p["w"]] for p in plan()]


def check(heard, captions=None, shift=6):
    planned = plan()
    return S.compare(
        heard, planned, S.removed_words(WORDS, planned), S.joins(PIECES), captions or [], fps=FPS, max_shift_frames=shift
    )


def test_the_plan_is_the_kept_words_in_output_time():
    assert [p["w"] for p in plan()] == "so were going to the shop and then home".split()
    assert S.joins(PIECES) == [0.4, 2.2]
    assert [w["w"] for w in S.removed_words(WORDS, plan())] == ["we", "we", "today"]


def test_a_clean_master_passes():
    res = check(heard_as_planned())
    assert not res["joins"] and not res["kept_removed"] and not res["shifted"] and res["lines"] == []


def test_a_clipped_first_word_after_a_join_is_flagged():
    heard = [w for w in heard_as_planned() if w[2] != "and"]  # the first word of piece 3 is not heard
    res = check(heard)
    assert [(j["kind"], j["word"]) for j in res["joins"]] == [("missing", "and")]
    assert res["joins"][0]["t"] == pytest.approx(2.2)
    assert res["lines"] == ["2.20 s join: 'and' is missing (a clipped word)"]


def test_a_doubled_word_at_a_join_is_flagged():
    heard = heard_as_planned()
    k = next(i for i, w in enumerate(heard) if w[2] == "shop")
    heard.insert(k + 1, [2.15, 2.2, "shop"])  # the end of piece 2 plays twice
    res = check(heard)
    assert [(j["kind"], j["word"]) for j in res["joins"]] == [("doubled", "shop")]


def test_a_kept_false_start_is_flagged():
    heard = heard_as_planned()
    heard[1:1] = [[0.3, 0.35, "we"], [0.36, 0.4, "we"]]  # the false start the plan removed is still heard
    res = check(heard)
    assert res["kept_removed"] and res["kept_removed"][0]["words"] == "we we"
    assert any("the plan removed" in line for line in res["lines"])


def test_moved_words_and_caption_mismatch_are_reported():
    heard = [[t0 + (0.4 if w == "home" else 0.0), t1, w] for t0, t1, w in heard_as_planned()]
    caps = [[p["t0"], p["t1"], "house" if p["w"] == "home" else p["w"]] for p in plan()]
    res = check(heard, caps)
    assert [(s["word"], s["frames"]) for s in res["shifted"]] == [("home", 12)]
    assert [c["word"] for c in res["caption_mismatch"]] == ["house"]
    assert not res["joins"] and not res["kept_removed"]  # a warning, not a failure


# ------------------------------------------------------------------------------------------------ the qa family


def _run(ctx_factory, heard, monkeypatch, engine="faster-whisper", cues=()):
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    write_artifact(ctx.w("words.json"), "words", WORDS)
    edl = {"engine": "t", "fps": FPS, "out_fps": FPS, "source": "main.mkv", "runtime": 3.7, "pieces": PIECES}
    ctx.w("edl.json").write_text(__import__("json").dumps(edl))
    monkeypatch.setattr(S, "speech_engine", lambda _ctx: engine)
    monkeypatch.setattr(S, "transcribe_master", lambda _ctx, _master, _eng: heard)
    sheets = []
    monkeypatch.setattr(qa, "join_sheet", lambda master, t, dst: sheets.append((t, Path(dst).name)))
    r = qa.QARun(ctx=ctx, Q={"retranscribe": True, "max_word_shift_frames": 6}, master=Path("unused.mp4"), probe={})
    r._arts["work/edl.json"] = edl
    r._arts["work/captions.json"] = {"cues": cues}
    qa.master_speech_family(r)
    return r, sheets


def test_the_gate_fails_on_a_clipped_join_and_draws_both_sides(ctx_factory, monkeypatch):
    heard = [w for w in heard_as_planned() if w[2] != "and"]
    r, sheets = _run(ctx_factory, heard, monkeypatch)
    assert r.gates["master_speech"] is False and r.gates["master_speech_timing"] is True
    assert r.info["master_speech"]["lines"] == ["2.20 s join: 'and' is missing (a clipped word)"]
    assert sheets == [(pytest.approx(2.2), "join_01.jpg")]
    assert r.info["master_speech"]["sheets"] == ["out/qa_joins/join_01.jpg"]


def test_the_gate_passes_a_clean_master(ctx_factory, monkeypatch):
    r, sheets = _run(ctx_factory, heard_as_planned(), monkeypatch)
    assert r.gates["master_speech"] is True and sheets == []
    assert "master_speech_timing" in r.warn_only


def test_the_gate_is_skipped_with_a_note_without_a_speech_engine(ctx_factory, monkeypatch):
    r, _ = _run(ctx_factory, [], monkeypatch, engine=None)
    assert "master_speech" not in r.gates and r.info["master_speech"]["state"] == "skipped"
    assert any("master_speech" in n and "speech engine" in n for n in r.notices)


def test_the_gate_is_off_by_default(ctx_factory):
    r = qa.QARun(ctx=ctx_factory(), Q={}, master=Path("unused.mp4"), probe={})
    qa.master_speech_family(r)
    assert not r.gates and "master_speech" not in r.info


@pytest.mark.parametrize("engine", ["whisper.cpp", "faster-whisper"])
def test_selected_but_missing_engine_skips(ctx_factory, monkeypatch, engine):
    import importlib.util

    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    monkeypatch.delenv("RUSHES_WHISPER_MODEL", raising=False)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    monkeypatch.delitem(sys.modules, "faster_whisper", raising=False)  # another test may have loaded it
    ctx = ctx_factory(**{"transcribe.engine": engine})
    r = qa.QARun(ctx=ctx, Q={"retranscribe": True}, master=Path("unused.mp4"), probe={})
    qa.master_speech_family(r)
    assert not r.gates and r.info["master_speech"]["state"] == "skipped" and r.notices


@pytest.mark.parametrize(
    ("gate", "field"),
    [
        ("master_speech", "joins"),
        ("master_speech", "kept_removed"),
        ("master_speech_timing", "caption_mismatch"),
        ("master_speech_timing", "shifted"),
    ],
)
def test_failed_speech_check_points_to_first_master_time(gate, field):
    from rushes.failed_checks import failed_checks

    fields = ("joins", "kept_removed") if gate == "master_speech" else ("shifted", "caption_mismatch")
    info = {"master_speech": {k: [{"t": 0.0 if k == field else 2.2}] for k in fields}}
    (check,) = failed_checks([gate], info, offset=0.5)
    assert check["time"] == 0.5


def test_both_clipped_edges_share_one_line():
    res = check([w for w in heard_as_planned() if w[2] not in ("shop", "and")])
    assert len(res["joins"]) == 2
    assert len(res["lines"]) == 1 and all(w in res["lines"][0] for w in ("shop", "and"))


@pytest.mark.budget
@pytest.mark.e2e
@pytest.mark.skipif(
    not os.getenv("RUSHES_WHISPER_MODEL") and os.getenv("RUSHES_ASR_SMOKE") != "1",
    reason="needs whisper-cli with RUSHES_WHISPER_MODEL or faster-whisper with RUSHES_ASR_SMOKE=1",
)
def test_real_master_speech_budget(sample_run):
    """Time the extra gate alone against the clean sample edit's wall time, including audio extraction and model load."""
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    from .conftest import SAMPLE_SET

    assert sample_run.rc == 0
    engine = "whisper.cpp" if os.getenv("RUSHES_WHISPER_MODEL") else "faster-whisper"
    settings = [*SAMPLE_SET, f"transcribe.engine={engine}", "transcribe.model=tiny", "qa.retranscribe=true"]
    profile = load("talking-head", hardware="cpu", overrides=settings)
    ctx = Ctx(take=sample_run.take, outdir=sample_run.out, profile=profile, stage="qa")
    r = qa.QARun(ctx=ctx, Q=profile.section("qa"), master=ctx.o("master.mp4"), probe={})
    start = time.perf_counter()
    qa.master_speech_family(r)
    elapsed = time.perf_counter() - start
    assert r.info["master_speech"]["heard"] > 0 and r.gates["master_speech"], r.info["master_speech"]
    assert elapsed < 0.10 * sample_run.seconds, (elapsed, sample_run.seconds)


def test_running_caption_uses_displayed_text_at_cue_start(ctx_factory, monkeypatch):
    cues = [{"t0": 2.2, "t1": 3.7, "text": "and then\nhouse.", "w0": 9, "w1": 11}]
    r, _ = _run(ctx_factory, heard_as_planned(), monkeypatch, cues=cues)
    assert not r.gates["master_speech_timing"]
    assert r.info["master_speech"]["caption_mismatch"] == [{"t": 2.2, "word": "house."}]


def test_installing_whisper_invalidates_skipped_qa(ctx_factory, monkeypatch, tmp_path):
    from rushes.pipeline import REGISTRY

    model = tmp_path / "ggml-small.bin"
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(model))
    monkeypatch.setenv("RUSHES_WHISPER_BIN", sys.executable)
    ctx = ctx_factory(**{"qa.retranscribe": True, "transcribe.engine": "whisper.cpp"})
    key = REGISTRY["qa"].key_values
    before = key(ctx, {})
    model.touch()
    assert key(ctx, {}) != before


def test_full_speech_report_over_fifty(ctx_factory, monkeypatch):
    cues = [{"t0": 0, "t1": 3, "text": " ".join(f"wrong{i}" for i in range(61))}]
    r, _ = _run(ctx_factory, heard_as_planned(), monkeypatch, cues=cues)
    info = r.info["master_speech"]
    assert info["counts"]["caption_mismatch"] == len(info["caption_mismatch"]) == 61
    assert info["caption_mismatch"][-1]["word"] == "wrong60"


@pytest.mark.e2e
@pytest.mark.skipif(
    not os.getenv("RUSHES_WHISPER_MODEL") and os.getenv("RUSHES_ASR_SMOKE") != "1",
    reason="needs whisper-cli with RUSHES_WHISPER_MODEL or faster-whisper with RUSHES_ASR_SMOKE=1",
)
def test_damaged_master_and_join_pictures(tmp_path):
    import json

    from PIL import Image

    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.util import run

    from .conftest import SAMPLE

    engine = "whisper.cpp" if os.getenv("RUSHES_WHISPER_MODEL") else "faster-whisper"
    profile = load(
        "talking-head", hardware="cpu", overrides=[f"transcribe.engine={engine}", "transcribe.language=en"]
    )  # the English model: tiny and the multilingual one hear the doubled word once
    ctx = Ctx(take=SAMPLE, outdir=tmp_path, profile=profile, stage="qa")
    if not S.speech_engine(ctx):
        pytest.skip("speech engine unavailable")
    ctx.work.mkdir(exist_ok=True)
    master = ctx.o("master.mp4")
    master.parent.mkdir(exist_ok=True)
    # Replay "Welcome" across the first join and cut "Today" off the next sentence.
    # Black/white transitions at the planned joins identify both frames of each sheet.
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            SAMPLE / "take.mp4",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=320x180:r=30:d=9",
            "-filter_complex",
            "[0:a]atrim=end=1.3[a];[0:a]atrim=start=0.2:end=2.9,asetpts=PTS-STARTPTS[b];"
            "[0:a]atrim=start=4.67:end=9,asetpts=PTS-STARTPTS[c];[a][b][c]concat=n=3:v=0:a=1[audio];"
            "[1:v]drawbox=color=white:t=fill:enable='between(t,1.3,4)'[video]",
            "-map",
            "[video]",
            "-map",
            "[audio]",
            master,
        ]
    )
    words = json.loads((SAMPLE / "transcript.json").read_text())["words"][:20]
    # Align the first word to the sound (the sidecar's first few timestamps overlap).
    words[0].update(t0=0.88, t1=1.27)
    words[1].update(t0=1.31, t1=1.4)
    words[2].update(t0=1.4, t1=1.42)
    pieces = [
        {"rush": "main", "src0": a, "src1": b, "out0": start, "out1": start + b - a}
        for a, b, start in [(0, 1.3, 0), (1.3, 4, 1.3), (4, 9, 4)]
    ]
    words[6].update(t0=4.2, t1=4.63)
    words[7].update(t0=4.68, t1=4.77)
    words[8].update(t0=4.78, t1=4.93)
    words[9].update(t0=4.94, t1=5.0)
    write_artifact(ctx.w("words.json"), "words", words)
    r = qa.QARun(ctx=ctx, Q={"retranscribe": True}, master=master, probe={})
    r._arts["work/edl.json"] = {"out_fps": FPS, "fps": FPS, "pieces": pieces}
    qa.master_speech_family(r)
    info = r.info["master_speech"]
    assert not r.gates["master_speech"]
    findings = {(j["t"], S.token(j["word"])): j["kind"] for j in info["joins"]}
    assert findings[1.3, "welcome"] == "doubled", info
    assert findings[4, "today"] in ("missing", "changed"), info  # a model may hear the clipped end as another word
    assert len(info["sheets"]) == 2
    for index, path in enumerate(info["sheets"]):
        with Image.open(tmp_path / path) as sheet:
            assert sheet.size == (960, 270)
            gray = sheet.convert("L")
            assert (gray.getpixel((240, 135)) > 128) == bool(index)
            assert (gray.getpixel((720, 135)) > 128) != bool(index)


def test_the_master_is_read_in_the_language_found_in_the_take(ctx_factory, tmp_path, monkeypatch):
    """Not guessed again: without the language there is no prompt, and the wrong joiner for words without spaces."""
    from rushes.stages import transcribe as T

    seen = []

    def hear(ctx, _wav, _prompt=None, *, context=None):
        seen.append((ctx.p("transcribe.language"), context))
        return [{"w": w, "t0": i / 2, "t1": i / 2 + 0.4} for i, w in enumerate(words)]

    monkeypatch.setattr(T, "faster_whisper", hear)
    monkeypatch.setattr("rushes.util.run", lambda *_a, **_k: None)
    for language, words in [("en", ["Hello", "there."]), ("ja", ["今日", "は"])]:  # noqa: B007 - `hear` reads `words`
        ctx = ctx_factory(**{"transcribe.language": "auto"})
        write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "faster-whisper", "confirmed": language})
        assert [w for *_, w in S.transcribe_master(ctx, tmp_path / "m.mp4", "faster-whisper")] == words
        assert ctx.p("transcribe.language") == "auto"
    assert [language for language, _ in seen] == ["en", "ja"]
    assert seen[0][1] == T.STYLE_PROMPTS["en"]
