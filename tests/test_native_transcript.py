"""Frozen words and arrays at the two transcribe boundaries. No recogniser or aligner model runs here."""

import json
import random
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import align, native
from rushes.artifacts import write_artifact
from rushes.native import exact
from rushes.native import transcript as compiled
from rushes.stages import qa
from rushes.stages import transcribe as stage

from .conftest import heard_voice
from .test_align import fake_emitter, planted
from .test_align_quality import restart_take
from .test_native_exact import _Refuses, built, same


@pytest.fixture(autouse=True)
def _fresh_transcript(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    native.differences.clear()


@built
def test_transcript_corrections_separators_and_open_tail():
    rows = [
        {"w": s, "t0": a, "t1": b, "_probability": 0.4, "file": "one", "aligned": False, "i": 90}
        for s, a, b in [("«Façade!»", -0.0, 0.25), ("a.b", 1, 2), ("uh...", 2, 2.75), ("ab", 3, 4), ("last", 4.5, 5)]
    ]
    args = rows, {"façade": "FAÇADE", "ab": "AB"}, 1.6, 5.0, "en"
    got = compiled.transcript(*args)
    same(got, stage._transcript_python(*args))
    assert got[2].endswith("[1] 4.5-5.0 last")
    assert got[0][1]["w"] == "a.b" and rows[0]["i"] == 90


@built
def test_transcript_random_decisions():
    r = random.Random(22001)
    for _ in range(1200):
        lang = r.choice(["en", "fr", "hi", "ja", "zh", "ar", ""])
        words = []
        t = r.choice([0, -0.0, 1.25])
        for _ in range(r.randrange(35)):
            s = r.choice(
                [
                    "",
                    "go",
                    "uh.",
                    "uh",
                    "go.",
                    "um",
                    "İ",
                    "‘Word!’",
                    "wo-rd",
                    "end!",
                    "日本",
                    "語。",
                    "क्",
                    "है",
                    "نعم؟",
                    "é",
                    "a\n",
                ]
            )
            a = t + r.choice([0, 0.5, 1.6, 1.60001, 1001 / 30000])
            t = a + r.choice([0, 0.25, 0.75, 1001 / 24000, 1])
            row = {"t0": a, "w": s, "t1": t, "_probability": None}
            row.update(
                r.choice([{}, {"sep": "-"}, {"cue": True}, {"file": None}, {"file": "two"}, {"sep": ""}, {"unheard": True}])
            )
            words.append(row)
        args = (
            words,
            {"word": "Word", "go": "GO", "i̇": "i"} if lang == "en" else {},
            r.choice([0, 0.5, 1.6]),
            r.choice([t, None, t + 0.15]),
            lang,
        )
        same(compiled.transcript(*args), stage._transcript_python(*args))


def _compare_path(words, lp, samples=None, check=True):
    if samples is None:
        samples = np.zeros(len(lp) * align.HOP, np.float32)
    want = align.align_words(samples, words, lambda _: lp, check_fillers=check)
    got = compiled.align_words(samples, words, lp, check)
    same(got, want)
    return got


@built
def test_alignment_stays_on_ties_and_repeated_labels():
    words = [{"w": "ee", "t0": 0, "t1": 0.75}]
    got, n = _compare_path(words, np.zeros((25, 32)))
    assert n == 1 and got[0]["t1"] == 0.04
    _compare_path(words, np.zeros((1, 32)))
    _compare_path([], np.zeros((0, 32)))
    _compare_path(words, np.zeros((0, 32)))


@built
def test_alignment_unheard_energy_and_chunk_tails():
    _, words, lp, _ = restart_take()
    _compare_path(words, lp)
    lp[1100:] = planted(len(lp) - 1100, {})
    _compare_path(words, lp)
    truth = [("one", 5.8), ("one", 6.1), ("three", 7.3), ("one", 7.6)]
    words = [dict(w=w, t0=a, t1=a + 0.5) for w, a in zip(["one", "three", "one", "one"], [6.1, 6.3, 6.5, 7.6], strict=True)]
    lp = fake_emitter(truth, 550)(None)
    assert _compare_path(words, lp)[0][2]["unheard"]
    samples = np.zeros(550 * align.HOP, np.float32)
    samples[104000:112000] = 0.01
    assert not _compare_path(words, lp, samples)[0][2].get("unheard")


@built
def test_alignment_random_emissions():
    rng = random.Random(22002)
    random_array = np.random.default_rng(22002)
    for trial in range(320):
        words, spikes = [], {}
        f = 1
        for _ in range(rng.randrange(1, 12 if trial > 12 else 50)):
            s = rng.choice(["a", "a", "see", "two", "2023", "écho", "—", "uh", "um", "日本", "wow", "loop"])
            start = f * 0.02 + rng.choice([0, 1001 / 30000, 0.25])
            words.append(dict(w=s, t0=start, t1=start + 0.25, file="one"))
            if rng.random() < 0.8:
                for j, token in enumerate(align.tokens_of(s)):
                    spikes[f + j] = token
            f += rng.randrange(20, 46)
        lp = planted(f + 25, spikes)
        if trial % 3 == 0:
            lp = align.log_softmax(lp + random_array.normal(0, 1.2, lp.shape))
        if trial % 7 == 0:
            lp[::10, 4] = 0
        _compare_path(words, lp, check=bool(trial % 2))


@built
def test_transcript_and_search_declines_and_buffer(monkeypatch):
    assert native.text("transcript", b'["en",1.6,null,[],[]]', room=1) == b"[[],[],[]]"
    for raw in (b"[]", b'["en",1.6,null,[],[["hi",0,1,2]]]', b'["en",1,null,[],[]]0'):
        assert native.text("transcript", raw) is None
    row = {"w": "hi", "t0": 0.0, "t1": 1.0}
    for change in ({"w": "\ud800"}, {"w": "\u1c89"}, {"t1": float("nan")}, {"t0": 2**54}, {"t1": 1.1e9}, {"sep": None}):
        assert compiled.transcript([row | change], {}, 1.6, None, "fr") is None
    lp = np.zeros((50, 32))
    x = np.zeros(16000, np.float32)
    for bad in (lp.astype(np.float32), lp[:, :31], lp + np.nan, lp - 10001):
        assert compiled.align_words(x, [row], bad, False) is None
    broken = [row | {"w": "fi-"}]
    assert compiled.align_words(x, broken, lp, False) is None
    with pytest.raises(native.RushesError, match="align_words"):
        stage._align_emissions(x, broken, lp, False)
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    same(stage._align_emissions(x, broken, lp, False), align.align_words(x, broken, lambda _: lp))


@built
def test_transcribe_stage_exact_bytes_and_one_emission(ctx_factory, monkeypatch):
    ctx = ctx_factory(
        **{"transcribe.align": "none", "transcribe.engine": "sidecar", "transcribe.language": "en", "lint.proper": {"go": "GO"}}
    )
    words = [dict(w="go", t0=0.1, t1=0.3), dict(w="now.", t0=0.5, t1=0.9)]
    write_artifact(ctx.take / "words.json", "words", words)
    write_artifact(
        ctx.w("ingest.json"), "ingest", {"main": "picture", "fps": 30000 / 1001, "width": 120, "height": 100, "duration": 1}
    )
    wav = ctx.w("voice.wav")
    heard_voice(wav)
    seen = []

    def emit(_):
        seen.append("model")
        return fake_emitter([("go", 0.1), ("now", 0.5)], 50)(None)

    results = []
    for mode in ("off", "shadow", "auto", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        if mode in ("auto", "only"):
            monkeypatch.setattr(stage, "_transcript_python", lambda *_: pytest.fail("transcript fallback"))
            monkeypatch.setattr(align, "_align_python", lambda *_: pytest.fail("alignment fallback"))
        aligned = stage.align_ctc(ctx, wav, words, emit)
        stage.transcribe(ctx)
        results.append((repr(aligned), *[ctx.w(p).read_bytes() for p in ("words.json", "sentences.json", "transcript.txt")]))
    assert all(row == results[0] for row in results)
    assert len(seen) == 4 and native.differences == {"transcript": 0.0, "align_words": 0.0}
    assert json.loads(results[0][1])


def test_transcribe_qa_uses_own_alignment_and_sentences(monkeypatch):
    monkeypatch.setattr(native, "_load", lambda *_: pytest.fail("QA loaded the library"))
    words = [{"i": 0, "w": "go", "t0": 0.1, "t1": 0.3, "aligned": True}]
    assert stage.sentences_from_words(words)[0]["text"] == "go"
    assert align.align_words(np.zeros(16000), words, fake_emitter([("go", 0.1)], 50))[1] == 1
    run = SimpleNamespace(
        art=lambda _, kind, default: words if kind == "words" else {"timing": "aligned"}, Q={}, info={}, gates={}
    )
    qa.align_family(run)
    assert run.gates["align_coverage"]


def test_transcript_search_cache_imports(monkeypatch):
    from rushes.cache import _CODE_FINGERPRINT_EXCLUDE, fingerprint_modules

    assert "rushes.native.transcript" in _CODE_FINGERPRINT_EXCLUDE
    from rushes import cache

    # Remote recognition already reaches the matte loader through the worker. These two imports add nothing.
    actual = fingerprint_modules("rushes.stages.transcribe")
    assert "rushes.native.transcript" not in actual and "rushes.native.exact" not in actual
    read = cache._read_source

    def without_exact(path, module):
        sha, imports = read(path, module)
        if module == "rushes.stages.transcribe":
            imports = [i for i in imports if not i.startswith("rushes.native")]
        return sha, imports

    monkeypatch.setattr(cache, "_read_source", without_exact)
    assert fingerprint_modules("rushes.stages.transcribe") == actual


@pytest.mark.parametrize("name", ["transcript", "align_words"])
def test_transcript_unavailable_or_trapped(monkeypatch, name, tmp_path):
    def call():
        if name == "transcript":
            return exact.pick(name, lambda: compiled.transcript([], {}, 1, None, "en"), lambda: "python")
        return stage._align_emissions(np.zeros(0), [], np.zeros((0, 32)), False)

    monkeypatch.setenv("RUSHES_NATIVE", "off")
    want = call()
    monkeypatch.setattr(native.ctypes, "CDLL", lambda _: SimpleNamespace(rushes_abi=lambda: native.ABI - 1))
    for path, why in (("", "not set"), (str(tmp_path / "wrong"), "interface"), ("trap", "code 7")):
        if path == "trap":
            monkeypatch.setattr(native, "_load", lambda _: _Refuses())
        monkeypatch.setenv("RUSHES_NATIVE_LIB", path)
        monkeypatch.setenv("RUSHES_NATIVE", "auto")
        same(call(), want)
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        with pytest.raises(native.RushesError, match=why):
            call()
