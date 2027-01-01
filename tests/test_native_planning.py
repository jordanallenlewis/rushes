"""The two planning passes, package titles and both transcript searches for the opening."""

import random

import pytest

from rushes import cold_open, native, phrases, salience
from rushes.cache import fingerprint_modules
from rushes.copytext import Said
from rushes.llm import TierAnswer
from rushes.native import planning as compiled
from rushes.stages import package, plan
from tests.native_decisions import built, modes, same
from tests.test_cold_open import LINES, take
from tests.test_plan_package_text import SENTS, _ctx, _sentences

WORDS = """today early after 2023 1980s 12th room rooms tool's room’s and the a is waves
fastest latest most one good dogs cats work working used to nearly family summer sun coffee
rain but so uh grow growing é Ère σίγμα ΟΣ Σ 日本語 हिन्दी العربية İİ ٣١ 99% 4K 9.3 a-b""".split()


@built
def test_planning_random_phrases_and_shifts(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(2103)
    for n in range(360):
        lines = [
            rng.choice([" ", ", ", ". ", " ", " – ", "! ", " ... "]).join(
                " ".join(rng.choices(WORDS, k=rng.randrange(1, 10))) for _ in range(rng.randrange(4))
            )
            for _ in range(rng.randrange(13))
        ]
        if n == 0:
            lines = SENTS
        if n == 1:
            lines = ["Rain snow", "Snow rain", "Heat rain", "Rain heat"] * 8
        if n == 2:
            lines = [
                "But 4,000 years. Actually a third, 3 degrees!",
                "What matters is the strongest sunlight.",
                "The point is, the fastest wins!",
            ]
        kept = [
            {"id": i * 2, "text": s, "t0": i * 6, "t1": i * 6 + rng.choice([0, 5, 5.0000001, 120 * 1001 / 24000])}
            for i, s in enumerate(lines)
        ]
        args = (
            kept,
            rng.choice([0, 3, 10, 15.000001, 30]),
            rng.choice([0, 2.0, 10.0]),
            None if n % 5 else [{"id": 4, "title": "edits"}],
        )
        states = []
        got = compiled.rules(*args, states)
        want = plan._rules_python(*args)
        same(got, want)
        same(compiled.package_phrase(lines), phrases.rules_title(lines))
        starts = {s["id"] for s in kept[::3]}
        proposals = [{"id": i, "score": rng.choice([-0.0, 0.1495, 0.275, 1, 2]), "reason": "number"} for i in (0, 4, 9, 4)]
        picks, _ = salience.checked_picks(want[3], proposals)
        scores = salience.rules_salience(kept, starts, want[2])
        same(compiled.proposal(kept, starts, states, picks, "local"), salience.merge_model(scores, proposals, "local")[0])


@built
def test_planning_cold_and_packaging(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(2104)
    for _ in range(250):
        lines = rng.choices(
            [*LINES, "Earlier in the week.", "What’s that?", "This one.", "Like I said.", "Été 日本語.", "Not finished"],
            k=rng.randrange(1, 18),
        )
        words, sents = take(lines)
        kept = {s["id"] for s in sents if rng.random() > 0.1}
        at = {i: i * 7.0 for i in kept}
        length = {i: rng.choice([2.0, 4.0, 6.0, 70 * 1001 / 30000]) for i in kept}
        scores = {"sentences": [{"id": i, "score": rng.choice([0.1, 0.35, 0.35, 0.8])} for i in kept]}
        args = (sents, kept, at, 99.0, length, scores, 10.0)
        same(compiled.opening(*args), cold_open.pick(*args))
        phrase = rng.choice(["earlier", "one", "日本語", "the team", "not said", ""])
        same(compiled.named(phrase, words, sents, kept), (cold_open.find_phrase(phrase, words, sents, kept),))
        cands = [{"title": s, "n": i} for i, s in enumerate([*lines, "TUTORIAL UPDATE 2026?", "ÉTÉ ÉTÉ!", "X" * 99])]
        keys = ["that", "team"]
        tags = ["air", "air", "rain", "é" * 478, "x"]
        lead = rng.choice(["", "The lead"])
        want = sorted(
            ({**c, **dict(zip(("score", "why"), package.score_title(c["title"], keys, 70), strict=True))} for c in cands),
            key=lambda c: -c["score"],
        )
        same(compiled.packaging(cands, keys, 70, lead, lines, tags), (want, lead or " ".join(lines[:2])[:300], ["air", "rain"]))


@built
@pytest.mark.parametrize("reply", ["off", "rejected", "accepted"])
def test_planning_checked_artifacts(tmp_path, monkeypatch, reply):
    ctx = _ctx(tmp_path, **{"plan.llm": reply != "off"})
    _sentences(ctx)
    data = {
        "chapters": [
            {"id": 0, "title": "Ocean temperatures"},
            {"id": 2, "title": "Weather observations"},
            {"id": 4, "title": "Temperature anomalies"},
        ],
        "salient": [{"id": 1, "score": 0.875, "reason": "number"}, {"id": 200, "score": 2, "reason": "turn"}],
    }

    def ask(*args, **kwargs):
        if reply == "rejected":
            assert args[4]({"chapters": [{"id": 99, "title": "bad"}]})
            return TierAnswer(None, None, "rejected")
        assert not args[4](data)
        return TierAnswer(data, "local", "accepted")

    monkeypatch.setattr(plan, "ask_tiers", ask)
    calls = []

    def send(name, request):
        calls.append(name)
        return native.text(name, request, 1)

    monkeypatch.setattr(compiled, "text", send)
    native.differences.clear()
    docs = []
    for mode in ("off", "shadow", "only", "auto"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        plan.plan(ctx)
        docs.append([ctx.w(n).read_bytes() for n in ("plan.json", "salience.json", "plan_llm.json") if ctx.w(n).exists()])
    assert all(d == docs[0] for d in docs)
    assert calls == (["plan_rules", "plan_proposal"] if reply == "accepted" else ["plan_rules"]) * 3
    assert native.differences == dict.fromkeys(calls, 0.0)


def test_planning_checks_stay_python(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda _: pytest.fail("verification loaded a library"))
    assert cold_open.gate({"cold_open": {}, "pieces": []}, [], [], 1 / 30)[0] is False
    assert (
        package.checked_copy(
            {"titles": ["New ocean temperatures"], "lead": "", "tags": []}, Said("ocean temperatures"), lambda _: False
        )["titles"]
        == []
    )
    for module in ("plan", "package", "cut"):
        assert "rushes.native.planning" not in fingerprint_modules("rushes.stages." + module)


def test_planning_modes(monkeypatch):
    modes(monkeypatch, "plan_rules", lambda: compiled.rules([], 1, 1, None, []))
    modes(monkeypatch, "plan_proposal", lambda: compiled.proposal([], set(), [], {}, "local"))
    modes(monkeypatch, "package_phrase", lambda: compiled.package_phrase([]))
    modes(monkeypatch, "package_copy", lambda: compiled.packaging([], [], 70, "", [], []))
    modes(monkeypatch, "opening", lambda: compiled.opening([], set(), {}, 0, {}, None, 10))


@built
def test_planning_declines_inexact_input(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for name in ("plan_rules", "plan_proposal", "package_phrase", "package_copy", "opening"):
        assert native.text(name, b"[]") is None
    assert compiled.package_phrase([None]) is None
    assert compiled.rules([{"text": "hi", "id": 0, "t0": 0, "t1": 1e20}], 10, 1, None, []) is None


@built
@pytest.mark.parametrize("reply", ["off", "rejected", "accepted"])
def test_package_variants_keep_checks(tmp_path, monkeypatch, reply):
    from rushes.artifacts import write_artifact

    ctx = _ctx(tmp_path, **{"package.llm": reply != "off"})
    _sentences(ctx)
    write_artifact(
        ctx.w("edl.json"),
        "edl",
        dict(
            engine="words",
            fps=30,
            out_fps=30,
            source="take.mp4",
            runtime=60,
            source_duration=60,
            cut_sentences=[],
            kept_sentences=[0],
            pieces=[dict(rush="main", src0=0, src1=60, out0=0, out1=60, f0=0, f1=1800)],
            chapters=[],
            reject=[],
            warnings=[],
        ),
    )
    monkeypatch.setattr(package, "caption_stream", lambda *a: ([[0, 1, w] for w in " ".join(SENTS).split()], [], []))
    data = {
        "titles": ["Temperature anomalies in weather stations", "Nowhereville temperature anomalies"],
        "names": ["Nowhereville"],
        "tags": ["weather", "Nowhereville"],
        "lead": "Weather stations track temperatures.",
    }

    def ask(*args, **kwargs):
        if reply == "rejected":
            assert args[4]({**data, "titles": ["the"]})
            return TierAnswer(None, None, "rejected")
        assert not args[4](data)
        return TierAnswer(data, "local", "accepted")

    monkeypatch.setattr(package, "ask_tiers", ask)
    native.differences.clear()
    docs = []
    for mode in ("off", "shadow", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        package.package(ctx)
        docs.append(
            [p.read_bytes() for p in (ctx.o("meta.json"), ctx.w("titles.json"), ctx.w("copy.json"), ctx.o("description.txt"))]
        )
    assert docs[0] == docs[1] == docs[2]
    assert b"Nowhereville" not in docs[0][0]
    assert native.differences == {"package_phrase": 0.0}
