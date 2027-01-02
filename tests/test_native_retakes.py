"""Retake flags, attempts and the script stored with the edit."""

import random

import numpy as np
import pytest

from rushes import native, protected_speech, script_takes, trims
from rushes.cache import fingerprint_modules
from rushes.native import retakes
from rushes.stages.retakes import flag_sentences
from tests.native_decisions import built, modes, same
from tests.test_protected_speech import CHARGE, PRICES, RECIPE, recording_ctx, run
from tests.test_retake_corpus import corpus
from tests.test_retakes_split import EDITOR, FILLER, SPLIT
from tests.test_script_takes import LINES, ctx_of, recording, run_stage

VOCAB = "a b c so and um uh it's 日本 語 ΚΟΣ é élève İ _ mirror- spin spin. 42".split()


@built
def test_retake_flag_positions(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(2101)
    for i in range(501):
        lines = SPLIT if not i else [" ".join(rng.choices(VOCAB, k=rng.randrange(9))) for _ in range(rng.randrange(21))]
        sents = [{"id": 10 + 3 * j, "text": s} for j, s in enumerate(lines)]
        args = (sents, FILLER, [*EDITOR, "mirror"], rng.randrange(5), bool(i % 2))
        same(retakes.flags(*args), flag_sentences(*args))


@built
def test_script_attempts_all_fields(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(2102)
    noise = np.random.default_rng(21)
    for i in range(301):
        if not i:
            words, sents, clips, _ = recording()
            lines = LINES
        else:
            lines = [" ".join(rng.choices(VOCAB, k=rng.randrange(1, 9))) for _ in range(rng.randrange(6))]
            pool = lines + ["a c b a", "a b c", "um", "uh uh", "a b c a b c"]
            said = []
            for _ in range(rng.randrange(12)):
                line = rng.choice(pool)
                said.append(
                    [
                        rng.choice(
                            [
                                line,
                                line + " " + rng.choice(pool),
                                line + " uh",
                                " ".join(line.split()[:2]),
                                line.replace("a", "b"),
                            ]
                        )
                    ]
                )
            words, sents, clips, _ = recording({"a": said})
        if words:
            words[-1]["t0"] += 1001 / 30000
        args = (lines, words, sents, clips)
        opts = {
            "mode": rng.choice(["last", "best"]),
            "takes": [{"line": 1, "t": rng.choice([0.45, 999.0])}, {"line": 1, "t": 1.0}],
            "env": noise.normal(-20, 10, 8000) if i % 3 else None,
            "lang": rng.choice(["en", "en", "fr", "ja"]),
        }
        labels = {s["id"]: ["retake", "aside"] for s in sents}
        got = retakes.match(*args, **opts, labels=labels)
        want = script_takes.match(*args, **opts)
        script_takes.apply(labels, want)
        same(got, (want, labels))
        assert script_takes.table(got[0]) == script_takes.table(want)


@built
def test_script_matching_long_repetitions(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    line = " ".join(["a", "b"] * 125)
    other = "here is another script line"
    words, sents, clips, _ = recording({"x": [[line + " " + other], [line], [line]]})
    env = np.random.default_rng(43).uniform(-50, -20, 40000)
    args = ([line, other, line], words, sents, clips)
    same(retakes.match(*args, env=env), script_takes.match(*args, env=env))


@built
def test_retakes_switch_and_file(monkeypatch, tmp_path):
    ctx, _ = ctx_of(tmp_path, **{"retakes.script_pick": "best"})
    # Leave the mirror line unscripted so both matchers have work to do.
    (tmp_path / "script.txt").write_text("\n".join([LINES[0], *LINES[2:]]))
    monkeypatch.setenv("RUSHES_NATIVE", "off")
    native.differences.clear()
    run_stage(ctx)
    data = ctx.w("flags.json").read_bytes()
    calls = []

    def send(name, ask, **kw):
        calls.append(name)
        return native.text(name, ask, 1, **kw)

    monkeypatch.setattr(retakes, "text", send)
    for mode in ("shadow", "auto", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        run_stage(ctx)
        assert ctx.w("flags.json").read_bytes() == data
    assert calls == ["retake_flags", "script_attempts", "speech_conflicts"] * 3
    assert native.differences == {"retake_flags": 0, "script_attempts": 0, "speech_conflicts": 0}
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    assert retakes.flags([{"id": 1, "text": "\u1c89"}], FILLER, EDITOR) is None
    assert retakes.match(["x"], [], [{"w0": 0, "w1": 0, "t0": 0, "t1": 1}]) is None
    assert retakes.match([], [], [], env=np.array([np.nan])) is None


def test_retakes_use_independent_checks(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda _: pytest.fail("loaded during verification"))
    assert script_takes.match([], [], [])["in_order"]
    assert flag_sentences([], FILLER, EDITOR) == {}
    assert trims.leftovers([{"i": 0, "w": "uh", "t0": 0.0, "t1": 0.3}])["fillers"]
    assert not [m for m in fingerprint_modules("rushes.stages.retakes") if m.startswith("rushes.native")]


def test_retakes_library_modes(monkeypatch):
    modes(monkeypatch, "retake_flags", lambda: retakes.flags([], FILLER, EDITOR))
    modes(monkeypatch, "script_attempts", lambda: retakes.match([], [], []))
    modes(monkeypatch, "speech_conflicts", lambda: retakes.speech_conflicts([]))


@built
def test_protected_speech(monkeypatch, tmp_path):
    ctx = recording_ctx(tmp_path, PRICES + RECIPE + CHARGE + ["It costs $8 per year.", "It costs $9 per year."], script=CHARGE[0])
    monkeypatch.setenv("RUSHES_NATIVE", "off")
    expected = run(ctx)
    assert expected["flags"] == {"6": ["other_take"], "7": ["retake"]}
    assert len(expected["protected"]) == 2 and expected["script"]["lines"][0]["chosen"] == 0
    assert expected["corrections"] == [{"sids": [7], "against": [8], "uncertain": True, "reasons": ["number"]}]
    native.differences.clear()
    for mode in ("shadow", "auto", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        same(run(ctx), expected)
    assert native.differences["speech_conflicts"] == 0
    rng = random.Random(2103)
    words = VOCAB + "−1.5 £5 20% first then step two monday if unless not can't never".split()
    pairs = [(rng.choices(words, k=rng.randrange(15)), rng.choices(words, k=rng.randrange(15))) for _ in range(500)]
    pairs.extend((protected_speech.tokens(a), protected_speech.tokens(b)) for _, a, b in corpus())
    same(retakes.speech_conflicts(pairs), protected_speech.conflicts(pairs))


@built
def test_retake_model_between_calls(monkeypatch, tmp_path):
    from rushes.stages import retakes as stage

    ctx, _ = ctx_of(tmp_path, **{"retakes.llm": True})

    class Proposal:
        def __init__(self, cfg):
            self.cfg = cfg
            self.enabled = True

        def choice(self, *args):
            return {"chosen_by": "model"}

    monkeypatch.setattr(stage, "Provider", Proposal)
    monkeypatch.setattr(stage, "ask_json", lambda *args, **kw: {"1": ["tangent"]})
    monkeypatch.setenv("RUSHES_NATIVE", "off")
    assert "tangent" in run_stage(ctx)[0]["1"]
    data = ctx.w("flags.json").read_bytes()
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    run_stage(ctx)
    assert ctx.w("flags.json").read_bytes() == data
