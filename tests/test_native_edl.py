"""Compare Blood and Python speech proposals, validation and saved edits."""

import os
import random
from copy import deepcopy

import numpy as np
import pytest

from rushes import native
from rushes.native import edl as compiled
from rushes.stages import cut

from . import test_edges as edges
from . import test_select_bridge as selection
from . import test_split_edits as splits
from . import test_trims as trims
from . import test_word_over_scene as across

CASES = (
    "ordinary",
    "fragment",
    "keep",
    "private",
    "restart",
    "selector",
    "scene",
    "ntsc",
    "retry",
    "overlap",
    "pause",
    "fade",
)


def _take(path, case):
    if case in ("selector", "retry"):
        return selection._ctx(path, "earned-value")
    if case == "overlap":
        spec = [("First.", 0.5, 1), ("Overlap.", 1.1, 1.6), ("Retake.", 1.5, 2), ("Last.", 3, 3.5)]
        return edges._cut_ctx(path, spec, [(0.5, 2), (3, 3.5)], 4, edits={"cut": [2]})
    if case == "pause":
        spec = [
            ("Yes,", 0.5, 0.7),
            ("that", 0.72, 0.9),
            ("is", 0.92, 1.1),
            ("all", 1.12, 1.4),
            ("right,", 1.42, 2.0),
            ("um", 2.02, 2.64),
        ]
        spec.extend((w, 5 + k / 4, 5.2 + k / 4) for k, w in enumerate("A lot of people ask.".split()))
        return edges._cut_ctx(path, spec, [(0.5, 2.0), (2.45, 2.64), (5.0, 6.2)], 7.5, aligned=False)
    if case == "fade":
        return edges._cut_ctx(path, edges.TAKE, edges.VOICE, 12.0, scenes=[1.97])
    if case == "restart":
        return trims._ran_on_ctx(path)
    if case == "scene":
        return edges._cut_ctx(path, across.SAID, across.VOICE, 10.0, scenes=[across.SCENE])
    end = 9.02 if case in ("fragment", "keep") else 12.0
    edits = {"keep": [1, 2]} if case in ("private", "keep") else {}
    ctx = edges._cut_ctx(path, edges.TAKE, edges.VOICE, end, edits=edits)
    if case == "ntsc":
        ctx.profile.values.update({"render.fps": 30000 / 1001, "cut.edge_fade": 0.12})
    return ctx


def _run(ctx, case):
    proposals, checks = [], []

    def record(function, calls):
        def recorded(*args, **kwargs):
            # The cut changes trims and pieces in place.
            before = deepcopy((args, kwargs))
            answer = function(*args, **kwargs)
            calls.append((*before, deepcopy(answer)))
            return answer

        return recorded

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cut, "_speech_python", record(cut._speech_python, proposals))
        mp.setattr(cut, "validate", record(cut.validate, checks))
        edl = cut.build_edl(ctx, prohibit={1} if case == "private" else set())
    files = {name: ctx.w(name).read_bytes() for name in ("edl.json", "trims.json", "selection.json") if ctx.w(name).exists()}
    return proposals, checks, edl, files


@pytest.fixture(params=CASES)
def recording(request, tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "off")
    monkeypatch.setattr(cut, "speech_spans", lambda path: None)
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda path: None)
    case = request.param
    if case == "fade":
        monkeypatch.setattr(
            cut.edgelib, "clean_inpoint", lambda start, *a, **kw: (start, "no eyes-open settled face sample", True)
        )
    if case == "retry":
        validate = cut.validate

        def reject_selection(pieces, words, kept, *args, **kwargs):
            rejected, warnings = validate(pieces, words, kept, *args, **kwargs)
            if 1 not in kept:
                rejected.append("sentence 1 is only partly kept (test)")
            return rejected, warnings

        monkeypatch.setattr(cut, "validate", reject_selection)
    ctx = _take(tmp_path, case)
    return ctx, case, _run(ctx, case)


def _same(got, want):
    assert type(got) is type(want)
    if isinstance(got, np.ndarray):
        assert (got.dtype, got.shape, got.tobytes()) == (want.dtype, want.shape, want.tobytes())
    elif isinstance(got, dict):
        assert list(got) == list(want)
        for k in got:
            _same(got[k], want[k])
    elif isinstance(got, (list, tuple)):
        for a, b in zip(got, want, strict=True):
            _same(a, b)
    else:
        assert repr(got) == repr(want)


def test_edl_python_recording_repeats(recording):
    ctx, case, expected = recording
    _same(_run(ctx, case), expected)
    proposals, checks, edl, files = expected
    assert len(proposals) == (2 if case in ("retry", "overlap") else 1)
    assert checks
    if case == "retry":
        assert len(checks) == 2 and "selection.json" not in files
        assert edl["kept_sentences"] == [0, 1, 2, 3]
        assert any("baseline kept" in w for w in edl["warnings"])
    if case == "private":
        assert 1 not in edl["kept_sentences"]


built = pytest.mark.skipif(not os.environ.get("RUSHES_NATIVE_LIB"), reason="build with blood/build.sh")


def test_edl_cache_ignores_exact_answers():
    from rushes.cache import _CODE_FINGERPRINT_EXCLUDE, fingerprint_modules

    assert "rushes.native.edl" in _CODE_FINGERPRINT_EXCLUDE
    assert not [n for n in fingerprint_modules("rushes.stages.cut") if n.startswith("rushes.native")]


@built
def test_edl_recorded_speech(recording, monkeypatch):
    _, _, (proposals, _, _, _) = recording
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for args, kwargs, answer in proposals:
        _same(compiled.speech_pieces(*args, **kwargs), answer)


@built
def test_edl_speech_switch(recording, monkeypatch):
    ctx, case, (proposals, checks, edl, files) = recording
    native.differences.clear()
    asked = []

    def record(name, data, **kwargs):
        asked.append(name)
        return native.text(name, data, **kwargs)

    monkeypatch.setattr(compiled, "text", record)
    for mode in ("shadow", "only", "auto"):
        asked.clear()
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        observed, attempts, got, written = _run(ctx, case)
        assert asked == ["speech_pieces"] * len(proposals)
        assert len(observed) == (len(proposals) if mode == "shadow" else 0)
        _same(attempts, checks)
        _same(got, edl)
        assert written == files
        assert native.differences["speech_pieces"] == 0.0


def _speech_input(spec, duration, voiced, *, fps=30.0, **options):
    words = edges.words_of(spec)
    sents = edges.sentences_from_words(words, end_t=duration)
    env = edges.env_of(duration, voiced)
    return (
        dict(
            words=words,
            sents=sents,
            kept={s["id"] for s in sents},
            E=dict(edges.E),
            found=[],
            removed=set(),
            unmatched=[],
            duration=duration,
            fps=fps,
            env=env,
            floor=edges.edges.speech_relative_floor(env),
            scenes=[],
            lead_in=0.25,
            tail=0.45,
            min_lead_s=0.1,
            face_samples=[],
            voice=None,
            frame_drops=[],
            avoid=[],
            protected=set(),
            gap=0.15,
            reorder=False,
            lang="en",
        )
        | options
    )


def _long_speech(n):
    # A five-second sentence with ten words and a pause. Drop every eighth sentence.
    spec, voiced = [], []
    for i in range(n):
        a = 5 * i + 0.5
        for k, word in enumerate("We set the time to match the words we heard.".split()):
            spec.append((word, a + k * 0.33, a + k * 0.33 + 0.28))
        voiced.append((a, spec[-1][2]))
    return _speech_input(spec, n * 5.0, voiced, fps=30000 / 1001, kept=set(range(n)) - set(range(4, n, 8)))


@built
def test_edl_random_speech(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(2348)
    for seed in range(500):
        _, spec, voiced, cuts, _, end = splits.random_edit(seed)
        spec = [
            (rng.choice(["日本語", "İ", "e\u0301", "ΟΣ", "um", "so", "and", w]), a, b) if not w.endswith(".") else (w, a, b)
            for w, a, b in spec
        ]
        fps = rng.choice([25.0, 30.0, 24000 / 1001, 30000 / 1001, 60000 / 1001])
        args = _speech_input(spec, end, voiced, fps=fps)
        ids = sorted(args["kept"])
        if len(ids) >= 3:
            drop = rng.choice(ids[1:-1])
            args["kept"].remove(drop)
            s = args["sents"][drop]
            args["frame_drops"] = [(s["t0"], s["t1"])]
        if seed % 2:
            args["scenes"] = [rng.choice(cuts)[1]]
        if seed % 3 == 0:
            args["env"] = None
        if seed % 5 == 0:
            args["face_samples"] = [{"t": 0.8, "box": [1], "blink": seed % 2}]
        args["E"].update(
            max_pause=rng.choice([0.1, 0.7, 1.0]),
            key_pause=1.2,
            key_post=0.5,
            key_sids={0},
            min_piece=rng.choice([0.12, 0.6, 1.2]),
        )
        want = cut._speech_python(**deepcopy(args))
        got = compiled.speech_pieces(**args)
        assert got is not None, seed
        _same(got, want)


@built
def test_edl_speech_thirty_minutes(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    args = _long_speech(360)
    _same(compiled.speech_pieces(**args), cut._speech_python(**args))


@built
def test_edl_speech_unsupported_and_retry(monkeypatch):
    args = _long_speech(3)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    requests = []

    def tiny(name, data, **kwargs):
        requests.append((data, kwargs["samples"]))
        return native.text(name, data, room=1, **kwargs)

    monkeypatch.setattr(compiled, "text", tiny)
    _same(compiled.speech_pieces(**args), cut._speech_python(**args))
    [(data, levels)] = requests
    for bad in (b"[]", b"\xff", data[:-1], data + b" []", data.replace(b"[29.", b"[99999.", 1)):
        assert native.text("speech_pieces", bad, samples=levels) is None
    for wrong in (dict(duration=float("nan")), dict(fps=1 << 60), dict(words=iter(args["words"])), dict(env=np.array([np.inf]))):
        assert compiled.speech_pieces(**(args | wrong)) is None
    # Truncated sample observations and an out-of-range position both invalidate the entire proposal.
    assert native.text("speech_pieces", data, samples=np.empty(0)) is None
    args["words"][0]["i"] = 1 << 65
    assert compiled.speech_pieces(**args) is None


def test_edl_loader_failures(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from rushes.native.exact import pick

    args = _long_speech(2)

    def run():
        return pick("speech_pieces", lambda: compiled.speech_pieces(**args), lambda: "python", strict=True)

    monkeypatch.setattr(native.ctypes, "CDLL", lambda path: SimpleNamespace(rushes_abi=lambda: native.ABI - 1))
    for path, message in (("", "not set"), (str(tmp_path / "old"), "interface")):
        monkeypatch.setenv("RUSHES_NATIVE_LIB", path)
        monkeypatch.setenv("RUSHES_NATIVE", "auto")
        assert run() == "python"
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        with pytest.raises(native.RushesError, match=message):
            run()
    trap = SimpleNamespace(blood_last_trap_code=lambda: 6, rushes_speech_pieces=lambda *a: 0)
    monkeypatch.setattr(native, "_load", lambda path: trap)
    with pytest.raises(native.RushesError, match="code 6"):
        run()
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    assert run() == "python"
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("loaded with switch off"))
    monkeypatch.delenv("RUSHES_NATIVE")
    assert run() == "python"


def test_edl_checks_stay_independent(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("check loaded a library"))
    words = edges.words_of(edges.TAKE[:3])
    sents = edges.sentences_from_words(words)
    pieces = cut.build_pieces(words, {0}, sents, edges.E)
    assert cut.validate(pieces, words, {0}, sents, edges.E)[0] == []
    pieces[0]["src1"] = 3.3
    assert cut.validate(pieces, words, {0}, sents, edges.E)[0]
    assert cut._word_conflicts(pieces, words, {0}, dict.fromkeys(range(3), 0), set(), 0.01)
    assert cut.edgelib.edges_gate(edges._edl(), edges._env(), min_tail_s=0.3, master_s=11.0, last_word_out_s=10.3)[0]
    assert not cut.trimlib.leftovers(words)["fillers"]


@built
def test_edl_rejected_proposal_rebuilds_the_baseline(tmp_path, monkeypatch):
    monkeypatch.setattr(cut, "speech_spans", lambda path: None)
    monkeypatch.setenv("RUSHES_NATIVE", "off")
    ctx = selection._ctx(tmp_path, "earned-value")
    expected = cut.build_edl(ctx, _selector=False)
    run = compiled.speech_pieces
    calls = []

    def corrupt(*args, **kwargs):
        proposal = run(*args, **kwargs)
        calls.append(args[1].copy())
        if len(calls) == 1:
            proposal[0][0]["src1"] = 1.42  # inside the second kept word
        return proposal

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(compiled, "speech_pieces", corrupt)
    result = cut.build_edl(ctx)
    assert calls == [{0, 2, 3}, {0, 1, 2, 3}]
    assert not ctx.w("selection.json").exists()
    assert any("baseline kept" in w for w in result["warnings"])
    expected["warnings"].append("earned-value selection rejected by the validator: baseline kept")
    _same(result, expected)


@built
def test_edl_trim_repairs(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for aligned in (True, False):
        words, duration = trims._doubled_connector_take([("Okay.", 1.0, 1.1)])
        args = _speech_input([(w["w"], w["t0"], w["t1"]) for w in words], duration, [], env=None)
        args["E"].update(max_pause=0.75, pre_roll=0.25, post_roll=0.32)
        for w in args["words"]:
            w["aligned"] = aligned
        item = cut.trimlib._cand(words, "repeat", 1, 2)
        cut.trimlib.annotate([item], "main")
        item.update(moved="connector", cut0=1.20, cut1=1.71)
        args.update(found=[item], removed={1, 2})
        want = cut._speech_python(**deepcopy(args))
        if aligned:
            assert want[2][0]["moved"] == "min_piece"
        else:
            assert want[2][0]["why"] == "min_piece"
        _same(compiled.speech_pieces(**args), want)


@built
def test_edl_integer_source_end(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    args = _speech_input([("One.", 0.5, 1)], 1, [(0.5, 1)])
    args["words"][0]["t1"] = 1
    expected = cut._speech_python(**deepcopy(args))
    assert type(expected[0][0]["src1"]) is float and type(expected[1]["source_end_s"]) is int
    _same(compiled.speech_pieces(**args), expected)
    args["words"][0]["t0"] = 0
    expected = cut._speech_python(**deepcopy(args))
    assert type(expected[1]["onset"]) is int
    _same(compiled.speech_pieces(**args), expected)
