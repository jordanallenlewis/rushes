"""The compiled functions that have to give Python's own answers (rushes.native.exact), against that Python."""

import itertools
import json
import math
import os
import random
import unicodedata
from dataclasses import replace

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from rushes import native
from rushes import timeline as T
from rushes.native import exact
from rushes.stages import transcribe as S
from tests.test_captions_edited_words import caption_take  # noqa: F401 - fixture

LIB = os.environ.get("RUSHES_NATIVE_LIB", "")
built = pytest.mark.skipif(not LIB, reason="RUSHES_NATIVE_LIB is not set (blood/build.sh makes the library)")
FPS = [24000 / 1001, 23.976, 24, 25, 30000 / 1001, 29.97, 30, 30.0, 48, 50, 60000 / 1001, 59.94, 60, 119.88, 1e-3]
SAID = ["", "a", 'q"\\/', "größer", "日本語", "🎬👩‍👩‍👧", "e\u0301", "עברית", "\u2028", "\x00\x1f\x7f", "x" * 40, "\ufeffa\uffff"]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv("RUSHES_NATIVE", raising=False)
    native.differences.clear()


def compiled(call):
    """What the library answers. None when it leaves the input to Python."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("RUSHES_NATIVE", "only")
        return call()


def _framed(spans, fps, rush):
    """The library's pieces. None where it leaves them to Python."""
    if (got := exact.frame_pieces(spans, fps)) is None:
        return None
    ends, f = got
    starts = [0.0, *ends]
    return [T.Piece(rush, a, b, starts[i], ends[i], f[2 * i], f[2 * i + 1]) for i, (a, b) in enumerate(spans)]


def same(got, want):
    assert got is not None, "left to Python"
    assert repr(got) == repr(want)  # the bits of every number, the sign of a zero, int or float


@built
def test_example_words_are_pythons(monkeypatch):
    from rushes.examples_check import _example_words_python, _word_values

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(25)
    vocab = ["one", "one-two", "東京", "大阪", "a", "\u0430", "दिन", "दीन", "Café", "cafe\u0301", "it's", "..."]

    def rows():
        return _word_values(
            [
                [i / 3, (i + 1) / 3, w] if rng.randrange(4) else {"text": w}
                for i, w in enumerate(rng.choices(vocab, k=rng.randrange(30)))
            ]
        )

    for _ in range(100):
        a, b = rows(), rows()
        same(exact.example_words(a, b), _example_words_python(a, b))
    repeated = _word_values([[i / 30, (i + 1) / 30, "echo"] for i in range(250)])
    for b in ([], repeated, repeated[::-1], repeated[1:]):
        same(exact.example_words(repeated, b), _example_words_python(repeated, b))


@built
def test_example_words_switch(monkeypatch, tmp_path):
    from rushes import examples_check

    expected, run = tmp_path / "expected", tmp_path / "run"
    expected.mkdir()
    run.mkdir()
    (expected / "words_out.json").write_text(json.dumps([[0, 1, "a"], [1, 2, "東京"], [2, 3, "b"]]))
    (run / "words_out.json").write_text(json.dumps([[1, 2, "東京"], [0, 1, "a"], [2, 3.1, "b"]]))
    calls = []

    def record(name, data):
        calls.append(name)
        return native.text(name, data)

    monkeypatch.setattr(exact, "text", record)
    results = []
    for mode in ("off", "shadow", "only", "auto"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        if mode in ("only", "auto"):
            monkeypatch.setattr(examples_check, "_example_words_python", lambda *_: pytest.fail("fell back"))
        results.append(examples_check.compare(expected, run))
    assert all(result == results[0] for result in results)
    assert calls == ["example_words"] * 3 and native.differences["example_words"] == 0.0


seconds = st.one_of(
    st.floats(0, 4000, allow_nan=False),
    st.integers(0, 4_000_000).map(lambda n: n / 1000),
    st.integers(0, 8_000_000_000).map(lambda n: n / 2_000_000),  # next to a tie at six digits
    st.integers(0, 200_000).map(lambda n: n * 1001 / 30000),
    st.integers(0, 500_000).map(lambda n: n / 128),  # exact in binary: every second one is a tie at six digits
)
offsets = st.sampled_from([0.0, 0.0, 0.0, -0.0, 0.125, -0.125, 0.1, -1 / 3])


@st.composite
def layouts(draw):
    """Pieces as an edit has them: in order, touching or apart, some with a split join, a corrected end or a copy."""
    t, spans = draw(seconds), []
    for _ in range(draw(st.integers(0, 8))):
        a = t + draw(st.sampled_from([0.0, 0.25, 1 / 3, 2.0]))
        t = a + draw(st.one_of(st.floats(1e-4, 5), st.just(0.5)))
        if t > a:
            spans.append((a, t))
    if spans and draw(st.booleans()):
        spans.insert(0, spans[draw(st.integers(0, len(spans) - 1))])
    pieces = T.frame_pieces(spans, draw(st.sampled_from(FPS)), "main")
    ends = st.lists(st.tuples(seconds, seconds, seconds), max_size=2).map(tuple)
    return [
        replace(p, copy=draw(st.integers(0, 4)) == 0, sound0=draw(offsets), sound1=draw(offsets), word_ends=draw(ends))
        for p in pieces
    ]


@st.composite
def takes(draw):
    """Pieces and words, most of them near the pieces, some with the very times of an edge."""
    pieces = draw(layouts())
    edges = [t for p in pieces for t in (p.src0, p.src1)] or [1.0]
    near = st.tuples(st.sampled_from(edges), st.floats(-2, 2)).map(lambda x: x[0] + x[1])
    time = st.one_of(st.sampled_from(edges), near, seconds)
    text = st.one_of(st.sampled_from(SAID), st.text(st.characters(exclude_categories=["Cs"]), max_size=12))
    words = []
    for _ in range(draw(st.integers(0, 12))):
        a = draw(time)
        words.append(
            {"w": draw(text), "t0": a, "t1": draw(st.one_of(time, st.just(a), st.floats(0, 1).map(lambda d, a=a: a + d)))}
        )
    marks = [(a, b, end) for p in pieces for a, b, end in p.word_ends]
    words += [{"w": "end", "t0": a, "t1": b} for a, b, _ in marks]
    return pieces, words


@built
@settings(max_examples=400, deadline=None)
@given(st.lists(st.tuples(seconds, st.one_of(st.floats(1e-6, 100), seconds)), max_size=30), st.sampled_from(FPS))
@example([], 25)
@example([(0.0, 0.25), (0.25, 0.1)], 50)
def test_pieces_are_pythons(parts, fps):
    spans = [(a, a + d) for a, d in parts if a + d > a]
    same(compiled(lambda: _framed(spans, fps, "cam")), T.frame_pieces(spans, fps, "cam"))


@built
@settings(max_examples=400, deadline=None)
@given(layouts(), st.data())
def test_times_are_pythons(pieces, data):
    edges = [t for p in pieces for t in (p.src0, p.src1, p.out0, p.out1)] or [0.0]
    edge = st.tuples(st.sampled_from(edges), st.sampled_from([0.0, 1e-6, -1e-6, 5e-7, 0.01])).map(sum)
    t = float(data.draw(st.one_of(edge, seconds, st.floats(-1e6, 1e6))))
    same(compiled(lambda: exact.to_output(pieces, t)), (T.to_output(pieces, t),))
    same(compiled(lambda: exact.to_take(pieces, t)), (T.to_take(pieces, t),))


@built
@settings(max_examples=600, deadline=None)
@given(takes(), st.sampled_from([0.5, 0.0, 1.0, 1 / 3]))
def test_words_are_pythons(take, share):
    pieces, words = take
    same(compiled(lambda: exact.words_in_pieces(words, pieces, share)), T.words_in_pieces(words, pieces, share))


@built
@settings(max_examples=300, deadline=None)
@given(st.floats(allow_nan=False, allow_infinity=False))
@example(-0.0)
@example(-1e-9)
@example(1 / 128)
@example(3 / 128)
@example(5e-324)
@example(0.5000005)
@example(2.0**52 + 0.5)
@example(1.7976931348623157e308)
def test_any_number_crosses_and_rounds_as_in_python(x):
    """A word without length at the start of a piece: its time goes in as JSON, is rounded and comes back as JSON."""
    pieces = [T.Piece("main", x, x, x, x, 0, 0)]
    words = [{"w": "a", "t0": x, "t1": x}]
    want = T.words_in_pieces(words, pieces, 0.5)
    assert want
    same(compiled(lambda: exact.words_in_pieces(words, pieces, 0.5)), want)


@built
def test_of_two_equal_times_python_takes_the_first():
    """0.0 and -0.0 are equal, so which one comes out shows which argument ``min`` and ``max`` took."""
    zeros = [0.0, -0.0]
    for a, b, c, d, t, by in itertools.product(zeros, [*zeros, 1.0], zeros, [*zeros, 1.0], zeros, [*zeros, 0.25]):
        pieces = [T.Piece("main", a, b, c, d, 0, 30, sound1=by)]
        same(compiled(lambda p=pieces, t=t: exact.to_output(p, t)), (T.to_output(pieces, t),))
        same(compiled(lambda p=pieces, t=t: exact.to_take(p, t)), (T.to_take(pieces, t),))
        words = [{"w": "a", "t0": t, "t1": end} for end in (0.0, 0.5, 1.0)]
        want = T.words_in_pieces(words, pieces, 0.5)
        same(compiled(lambda p=pieces, w=words: exact.words_in_pieces(w, p, 0.5)), want)


@built
def test_the_kept_part_is_added_as_this_python_adds():
    """From Python 3.12 on ``sum`` keeps what 2**53 + 1.0 loses, and here that decides whether the word is kept."""
    big = 2.0**53
    pieces = [T.Piece("main", 0.0, end, 0.0, end, 0, 30) for end in (big, 1.0, 1.0)]
    words = [{"w": "a", "t0": 0.0, "t1": big + 2}]
    want = T.words_in_pieces(words, pieces, 1.0)
    assert bool(want) is exact.CARRY
    same(compiled(lambda: exact.words_in_pieces(words, pieces, 1.0)), want)


@built
def test_a_word_counts_from_half_of_it_with_pythons_tolerance():
    pieces = [T.Piece("main", 0.0, 1.0, 0.0, 1.0, 0, 30)]
    words = [{"w": str(d), "t0": 0.0, "t1": 2.0 + d} for d in (0.0, 1.9e-9, 2.1e-9, 1e-6)]
    want = T.words_in_pieces(words, pieces, 0.5)
    assert len(want) == 2
    same(compiled(lambda: exact.words_in_pieces(words, pieces, 0.5)), want)


@built
def test_the_last_corrected_end_of_a_word_counts():
    marks = ((0.5, 1.0, 0.7), (0.5, 1.0, 0.8)), ((0.5, 1.0, 0.9),)
    pieces = [T.Piece("main", 0.0, 2.0, 0.0, 2.0, 0, 60, word_ends=m) for m in marks]
    words = [{"w": "a", "t0": 0.5, "t1": 1.0}]
    for some, end in ((pieces, 0.9), (pieces[:1], 0.8), (pieces[::-1], 0.8)):
        want = T.words_in_pieces(words, some, 0.5)
        assert want == [[0.5, end, "a"]]
        same(compiled(lambda some=some: exact.words_in_pieces(words, some, 0.5)), want)


def _long(n, seed=5):
    rng = random.Random(seed)
    spans, words, t = [], [], 0.0
    for i in range(n):
        d = rng.uniform(0.05, 0.6)
        words.append({"w": rng.choice(SAID), "t0": t, "t1": t + d})
        t += d + rng.choice([0.0, 0.0, 0.3])
        if i % 50 == 49:
            spans.append((t - rng.uniform(4, 9), t))
            t += 0.5
    return words, T.frame_pieces(spans, 30000 / 1001, "main")


@built
def test_a_very_long_take():
    words, pieces = _long(20_000)
    same(compiled(lambda: exact.words_in_pieces(words, pieces, 0.5)), T.words_in_pieces(words, pieces, 0.5))
    spans = [(i * 1.1, i * 1.1 + 1.0) for i in range(100_000)]
    same(compiled(lambda: _framed(spans, 60000 / 1001, "main")), T.frame_pieces(spans, 60000 / 1001, "main"))


@built
def test_one_word_of_a_megabyte():
    words = [{"w": "日本\n" * 150_000, "t0": 0.0, "t1": 1.0}]
    pieces = T.frame_pieces([(0.0, 1.0)], 25, "main")
    same(compiled(lambda: exact.words_in_pieces(words, pieces, 0.5)), T.words_in_pieces(words, pieces, 0.5))


@built
def test_a_long_answer_is_asked_for_again(monkeypatch):
    words, pieces = _long(200)
    row = [[p.src0, p.src1, p.out0, p.out1, p.sound0, p.sound1, p.copy, []] for p in pieces]
    ask = json.dumps([row, [[w["t0"], w["t1"], w["w"]] for w in words], 0.5, exact.CARRY], ensure_ascii=False).encode()
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    whole = native.text("words_in_pieces", ask)
    assert whole and len(whole) > 100
    assert {native.text("words_in_pieces", ask, room) for room in (1, len(whole) - 1, len(whole), len(whole) + 1)} == {whole}


@built
def test_what_the_library_leaves_to_python(monkeypatch):
    """Errors, and answers in types only Python has: each is Python's own, also when only the library may answer."""
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    pieces = T.frame_pieces([(0.0, 1.0), (2.0, 3.0)], 30, "main")
    word = {"w": "a", "t0": 0.0, "t1": 1.0}
    for spans, fps, why in (([(1.0, 1.0)], 30, "empty or reversed"), ([(0.0, 1.0)], 0, "must be positive")):
        assert _framed(spans, fps, "main") is None
        with pytest.raises(ValueError, match=why):
            T.frame_pieces(spans, fps)
    with pytest.raises(OverflowError):
        T.frame_pieces([(0.0, 1e308), (0.0, 1e308)], 30)
    assert T.frame_pieces([(0.0, 1e17)], 30)[0].f1 == 3 * 10**18  # a frame number past 2^53
    whole = [T.Piece("main", 0, 2, 0, 2, 0, 60)]
    assert exact.to_output(whole, 1.0) is None and exact.to_take(whole, 1.0) is None  # Python answers with their type
    assert exact.to_output(pieces, 1) is None and exact.to_take(pieces, 1) is None
    assert exact.to_output(pieces, math.nan) == exact.to_take(pieces, math.nan) == (None,)
    for w in (7, None, "half a pair \ud83c"):  # rushes.pauses places numbers in place of text
        assert exact.words_in_pieces([word | {"w": w}], pieces, 0.5) is None
        assert T.words_in_pieces([word | {"w": w}], pieces) == [[0.0, 1.0, w]]
    assert T.words_in_pieces([{"t0": 1.2, "t1": 1.4}], pieces) == []  # cut, so nobody asks for its text
    with pytest.raises(KeyError):
        T.words_in_pieces([{"t0": 0.2, "t1": 0.4}], pieces)
    assert T.words_in_pieces(iter([word]), pieces) == [[0.0, 1.0, "a"]]
    assert native.text("words_in_pieces", b"\xff") is None and native.text("words_in_pieces", b"[]") is None


@built
def test_many_calls_keep_the_memory_flat(monkeypatch):
    resource = pytest.importorskip("resource")
    words, pieces = _long(100)
    monkeypatch.setenv("RUSHES_NATIVE", "only")

    def peak(calls):
        for _ in range(calls):
            exact.words_in_pieces(words, pieces, 0.5)
            exact.to_output(pieces, 1.0)
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    before = peak(200)
    assert peak(4_000) - before < 8 * (1 << 20 if os.uname().sysname == "Darwin" else 1 << 10)  # 8 MiB


def _sentences(words, gap=1.6, end_t=None, lang="en"):
    """The library's sentences and Python's; the first is None where the library leaves them to Python."""
    got = compiled(lambda: exact.sentences(words, gap, end_t, S.languages.base(lang)))
    return got, S.sentences_from_words(words, gap, end_t, lang)


def _take(texts, step=0.5):
    return [{"i": k, "w": w, "t0": k * step, "t1": (k + 1) * step} for k, w in enumerate(texts)]


PIECES = [
    "uh",
    "Um,",
    "uh...",
    "Er…",
    "hmmm",
    "mm-hm",
    "ÜH",
    "'uh'",
    "so",
    "So",
    "so.",
    "data",
    "Data,",
    "it's",
    "’",
    "",
    " ",
    "a b",
    "\n",
]
PIECES += [
    "end.",
    "end?",
    'end."',
    "end.')",
    "end.\n",
    "end.\n\n",
    "end...",
    "uh...\n",
    "3.5",
    "...",
    "ça!",
    "«Oui»",
    "¿Qué",
    "l'",
    "’s",
]
PIECES += [
    "今日",
    "は。",
    "は。」",
    "한국어",
    "क्",
    "ष",
    "नमस्ते।",
    "؟",
    "سلام؟",
    "\u0301",
    "\u200d",
    "e\u0301",
    "\u3000",
    "ａ",
    "İl",
    "ǅ",
    "ß",
    "🎬",
    "…",
]
spoken = st.one_of(
    st.sampled_from(PIECES), st.text(st.sampled_from("uhm.?!…\"')」。 aAéß日क\u094d\n"), max_size=5), st.sampled_from(SAID)
)


@st.composite
def speeches(draw, lang):
    t, words = draw(st.sampled_from([0, 0.0, 3.25])), []
    for k in range(draw(st.integers(0, 24))):
        t0 = t + draw(st.sampled_from([0, 0.0, 0.1, 0.5, 0.75, 1.6, 2, 1 / 3]))
        t = t0 + draw(st.sampled_from([0.25, 1, 0.3, 0.0, -0.5]))
        words.append({"i": k, "w": draw(spoken), "t0": t0, "t1": t})
        if lang != "en" and draw(st.integers(0, 3)) == 0:
            extra = [{"cue": True}, {"cue": 0}, {"file": "a.mp4"}, {"file": None}, {"sep": ""}, {"sep": " \u3000"}, {"sep": "-"}]
            words[-1] |= draw(st.sampled_from(extra))
    end = draw(st.sampled_from([None, t, t + 0.15, t + 0.1500001, t + 1, 0]))
    return words, draw(st.sampled_from([1.6, 0.5, 2, 0])), end


@built
@pytest.mark.parametrize("lang", ["en", "en-US", "fr", "de", "ja", "zh-CN", "hi", "", None])
@settings(max_examples=250, deadline=None)
@given(data=st.data())
def test_sentences_are_pythons(lang, data):
    words, gap, end_t = data.draw(speeches("en" if (lang or "").startswith("en") else "other"))
    got, want = _sentences(words, gap, end_t, lang)
    # English only: whether a letter without a capital of one letter is a small one is Python's to say ("uh... 日本", "ß")
    if got is None and any(c.isalpha() and (c.upper() == c.lower() or len(c.upper()) > 1) for c in (w["w"][:1] for w in words)):
        assert S.languages.base(lang) == "en"
        return
    same(got, want)


def _letters():
    """Every character but the insides of the great blocks, whose ends stand for them."""
    great = [(0x3400, 0x9FFF), (0xAC00, 0xD7A3), (0xD800, 0xDFFF), (0xE000, 0xF8FF), (0x17000, 0x18CFF), (0x20000, 0x10FFFF)]
    inside = {c for a, b in great for c in range(a + 40, b - 40)} | set(range(0xD800, 0xE000))
    return [chr(c) for c in range(0x110000) if c not in inside]


def _left_open(chars, words, lang):
    """The characters whose sentences the library leaves to Python. Every other answer has to be Python's."""
    got, want = _sentences(_take([w for c in chars for w in words(c)]), lang=lang)
    if got is not None:
        same(got, want)
        return []
    if len(chars) == 1:
        return chars
    half = len(chars) // 2
    return _left_open(chars[:half], words, lang) + _left_open(chars[half:], words, lang)


@built
@pytest.mark.parametrize(
    ("words", "lang"),
    [
        (lambda c: (c + "a", "uh.", "a."), "en"),  # is it a letter
        (lambda c: (c + "a", "uh.", c.lower() + "a."), "en"),  # its small letter
        (lambda c: ("a", c, "a", "b" + c, "a."), "fr"),  # a space beside it, and whether it ends a sentence
        (lambda c: ("a", c, "a", "b" + c, "a."), "ja"),
    ],
)
def test_every_character_is_read_as_python_reads_it(words, lang):
    """The library's Unicode is newer than Python's: what came after Python 3.11's is left to Python, and nothing else."""
    letters = _letters()
    left = {c for k in range(0, len(letters), 1024) for c in _left_open(letters[k : k + 1024], words, lang)}
    left -= {"Σ"} if lang == "en" else set()
    assert len([c for c in left if ord(c) < 0x3000]) < 60  # all of them rare: no letter of a living script's everyday text
    assert not [c for c in left if unicodedata.ucd_3_2_0.category(c) != "Cn"]


@built
def test_a_small_letter_after_a_hesitation():
    cased = [c for c in _letters() if c.lower() != c or c.upper() != c or c.isascii()]
    left = [
        c for k in range(0, len(cased), 512) for c in _left_open(cased[k : k + 512], lambda c: ("so", "uh...", c + "b."), "en")
    ]
    known = [c for c in left if unicodedata.ucd_3_2_0.category(c) != "Cn"]
    assert all(c == "Σ" or (c.islower() and len(c.upper()) > 1) for c in known), known  # "ß": its capital is two letters


@built
def test_a_sentence_ends_at_pythons_limits():
    def paused(before, pause):
        words = _take(["a"] * 6)
        for w in words[before:]:
            w["t0"] += pause
            w["t1"] += pause
        return words

    for before, pause, n in ((3, 9.0, 1), (4, 9.0, 2), (4, 1.6, 1), (4, 1.6000001, 2)):
        got, want = _sentences(paused(before, pause))
        assert len(want) == n
        same(got, want)
    for before, pause, late, n in ((3, 0.5, 0, 2), (2, 0.5, 0, 1), (3, 0.4999, 0, 1), (5, 0.5, 0.125, 2), (5, 0.5, 0.1501, 1)):
        words = paused(before, pause)
        got, want = _sentences(words, 1.6, words[-1]["t1"] + late)
        assert len(want) == n
        same(got, want)


@built
def test_a_filler_is_pythons_filler():
    from rushes.trims import _LEX

    for w in sorted(set().union(*_LEX.values())) + ["uhhh", "uuhm", "u-h", "uh huh", "err", "mmhmm", "_uh", "uh2"]:
        got, want = _sentences(_take(["Other", w + ".", "other."]))
        same(got, want)


@built
def test_a_word_comes_back_after_a_hesitation_only_when_it_is_the_same_word():
    for before, after, n in (("it's", "its.", 2), ("it's", "IT'S.", 1), ("'data'", "data.", 1), ("e\u0301a", "ea.", 1)):
        got, want = _sentences(_take([before, "uh.", after]))
        assert len(want) == n
        same(got, want)
    # "data… uh so": the word that trails off is no filler, so the pause after it ends the sentence
    words = _take(["a", "b", "c", "data…", "uh", "so"])
    for w in words[4:]:
        w["t0"] += 2
        w["t1"] += 2
    got, want = _sentences(words)
    assert len(want) == 2
    same(got, want)
    # Python writes the last sigma of a word otherwise, which the library leaves to it
    got, want = _sentences(_take(["ΟΔΟΣ", "uh.", "οδος."]))
    assert got is None and len(want) == 1


@built
def test_whole_seconds_stay_whole():
    words = [{"i": 0, "w": "a", "t0": 0, "t1": 1}, {"i": 1, "w": "b", "t0": 1.0, "t1": 2}]
    got, want = _sentences(words, 1)
    assert repr(want[0]["t0"]) == "0" and repr(want[0]["t1"]) == "2"
    same(got, want)


@built
def test_sentences_the_library_leaves_to_python(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    a, b = _take(["a", "b."])
    huge = 1 << 53
    for words, end in (
        ([a, b | {"t0": huge}], None),
        ([a, b | {"t1": math.inf}], None),
        ([a, b | {"i": 7, "w": "b\u1c89"}], None),
    ):
        assert exact.sentences(words, 1.6, end, "en") is None
        assert S.sentences_from_words(words, end_t=end)
    assert exact.sentences([a | {"i": 1}, b | {"i": 0}], 1.6, 1.0, "en") is None  # numbered otherwise, and Python looks them up
    assert S.sentences_from_words([a | {"i": 5}, b | {"i": 6}])[0]["w1"] == 6
    for wrong, error in (({"i": 0, "w": "a"}, KeyError), (a | {"w": 7}, TypeError), (a | {"t1": "1"}, TypeError)):
        assert exact.sentences([wrong, b], 1.6, None, "en") is None
        with pytest.raises(error):
            S.sentences_from_words([wrong, b])
    assert exact.sentences([a, b | {"sep": None}], 1.6, None, "fr") is None
    with pytest.raises(TypeError):
        S.sentences_from_words([a, b | {"sep": None}], lang="fr")


@built
def test_the_sentences_of_a_very_long_take():
    rng = random.Random(3)
    for lang, other in (("en", "ça"), ("fr", "日本")):
        words = _take([rng.choice(["uh...", "uh", "data", "end.", "größer", other, "it's"]) for _ in range(30_000)])
        got, want = _sentences(words, 1.6, words[-1]["t1"], lang)
        assert len(want) > 1_000
        same(got, want)
    same(*_sentences(_take(["uh"] * 2_000)))
    same(*_sentences(_take(["日本\n" * 100_000, "b"]), lang="ja"))


class _Refuses:
    """A library whose calls all stop early."""

    @staticmethod
    def blood_last_trap_code():
        return 7

    def __getattr__(self, name):
        return lambda *_: 0


def _use_every_one():
    """As a caller of the library does it: ask for its answer, with Python's as the spare."""
    spans, fps = [(0.0, 1.0), (2.0, 3.0)], 30000 / 1001
    pieces = exact.pick("frame_pieces", lambda: _framed(spans, fps, "main"), lambda: T.frame_pieces(spans, fps))
    words = [{"w": "größer", "t0": 0.8, "t1": 1.1}, {"w": "日本", "t0": 2.0, "t1": 2.5}]
    return pieces, exact.pick(
        "words_in_pieces", lambda: exact.words_in_pieces(words, pieces, 0.5), lambda: T.words_in_pieces(words, pieces)
    )


def test_a_failed_call_falls_back_to_python(monkeypatch):
    want = _use_every_one()
    monkeypatch.setattr(native, "_load", lambda path: _Refuses())
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    assert _use_every_one() == want
    assert exact.to_output(want[0], 1.0) is None and exact.to_take(want[0], 1.0) is None
    assert exact.sentences(_take(["a", "b."]), 1.6, None, "en") is None
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(native.RushesError, match="code 7"):
        _use_every_one()


def test_the_timeline_stays_in_python(monkeypatch):
    """An edit asks for one instant or one word at a time, and a call into the library costs more than Python's whole
    answer. So these functions move with their callers."""
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("loaded a library"))
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    pieces = T.frame_pieces([(0.0, 1.0), (2.0, 3.0)], 30, "main")
    assert T.words_in_pieces([{"w": "日本", "t0": 2.0, "t1": 2.5}], pieces) == [[1.0, 1.5, "日本"]]
    assert (T.to_output(pieces, 2.5), T.to_output(pieces, 1.5), T.to_take(pieces, 1.5)) == (1.5, None, 2.5)


def test_words_to_sentences_stays_in_python(monkeypatch):
    """The words cross as text, which costs more than Python needs to group them, so this moves with its callers."""
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("loaded a library"))
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    assert [s["text"] for s in S.sentences_from_words(_take(["Größer.", "日本"]))] == ["Größer.", "日本"]


def test_a_library_that_never_has_room_is_not_an_answer(monkeypatch):
    class Greedy(_Refuses):
        @staticmethod
        def rushes_words_in_pieces(_data, _n, _out, size, need):
            need._obj.value = size + 1
            return native.SMALL

    monkeypatch.setattr(native, "_load", lambda path: Greedy())
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    assert native.text("words_in_pieces", b"[]") is None


@built
def test_shadow_answers_with_python_and_notes_a_difference(monkeypatch):
    want = _use_every_one()
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    assert _use_every_one() == want
    assert native.differences == dict.fromkeys(("frame_pieces", "words_in_pieces"), 0.0)
    assert exact.pick("x", lambda: [0.0], lambda: [-0.0]) == [0.0] and native.differences["x"] == 1


def test_off_asks_no_library(monkeypatch):
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("loaded a library"))
    assert _use_every_one()[1] == [[0.8, 1.0, "größer"], [1.0, 1.5, "日本"]]


@built
def test_the_tolerance_is_pythons():
    pieces = [T.Piece("main", 1.0, 2.0, 0.0, 1.0, 0, 30)]
    for t in (1.0 - T._EPS, 1.0 - 1.01 * T._EPS, 2.0 + T._EPS, 2.0 + 1.01 * T._EPS):
        same(compiled(lambda t=t: exact.to_output(pieces, t)), (T.to_output(pieces, t),))


def test_no_key_names_the_exact_functions():
    from rushes.cache import _CODE_FINGERPRINT_EXCLUDE, fingerprint_modules

    assert "rushes.native.exact" in _CODE_FINGERPRINT_EXCLUDE
    names = fingerprint_modules("rushes.stages.cut")
    assert "rushes.timeline" in names and not [n for n in names if n.startswith("rushes.native")]
    assert "rushes.native.exact" not in fingerprint_modules("rushes.stages.transcribe")
    assert not [n for n in fingerprint_modules("rushes.layout") if n.startswith("rushes.native")]
    assert "rushes.native.exact" not in fingerprint_modules("rushes.stages.shorts")
    assert "rushes.native.exact" not in fingerprint_modules("rushes.stages.captions")


def _layout_case(lengths, fps, config, cues=None, bad=(), pins=()):
    from rushes import layout as L

    units, start = [], 0
    for i, length in enumerate(lengths):
        end = start + length
        u = L.Unit(i, start / fps, end / fps, start / fps, end / fps, "日本", [], start, end)
        u.cue_int = cues[i] if cues else 0
        u.forbidden = "画面" if i in bad else None
        u.pinned = i in pins
        units.append(u)
        start = end
    return units, fps, L.config(config), start


def _compare_layout(case, *, enumerate_plans=False):
    from rushes import layout as L

    got = exact.layout_auto(*case)
    same(got, L._layout_auto_python(*case))
    plan, pins, ignored = got
    assert type(ignored) is bool and all(type(x) is bool for x in pins)
    assert all(type(i) is type(j) is int and type(kind) is str for i, j, kind in plan)
    if enumerate_plans:
        from .test_layout import _assert_four_ranks, exhaustive_plans

        units, fps, c, total = case
        units = [replace(u, pinned=p) for u, p in zip(units, pins, strict=True)]
        _assert_four_ranks(plan, exhaustive_plans(units, fps, c, total), units)


@built
def test_layout_auto_small(monkeypatch):
    """Exhaust all short plans, including impossible pins, no separating frame, equal scores and share-band edges."""
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    cfg = dict(min_s=1, max_s=2, min_screen_s=0, max_screen_s=2, share=0.5, share_band=0.1)
    for states in itertools.product(range(3), repeat=4):
        bad = [k for k, x in enumerate(states) if x == 1]
        pins = [k for k, x in enumerate(states) if x == 2]
        case = _layout_case([1, 1, 2, 1], 1, cfg, bad=bad, pins=pins)
        _compare_layout(case, enumerate_plans=True)

    rng = random.Random(1602)
    for _ in range(1000):
        n = rng.randint(1, 10)
        fps = rng.choice(FPS[:-1])
        lengths = [rng.choice([0, 1, 63, 64, 65, rng.randint(2, 256)]) for _ in range(n)]
        lengths[0] = max(1, lengths[0])
        cfg = dict(
            min_s=rng.choice([0, 0.5, 1.5, 63.5, 64, 64.5]) / fps,
            max_s=rng.choice([1, 64, 128, 200, sum(lengths)]) / fps,
            min_screen_s=rng.choice([0, 0.49, 0.51, 60, 200]) / fps,
            max_screen_s=rng.choice([0, 127, 500, sum(lengths)]) / fps,
            share=rng.choice([0.0, 1 / 3, 0.5, 1.0, rng.random()]),
            share_band=rng.choice([0.0, 0.03, 0.5, 0.5 / sum(lengths)]),
            spread=rng.choice([0.0, 1.0, 10.0]),
            target_gap_s=rng.choice([0, 1, 30]),
        )
        cues = rng.choices([-1600, 100, 200, 500], k=n) if rng.randrange(2) else None
        bad = [k for k in range(n) if rng.random() < 0.15]
        pins = [k for k in range(n) if rng.random() < 0.2]
        case = _layout_case(lengths, fps, cfg, cues, bad, pins)
        _compare_layout(case, enumerate_plans=n <= 7)


@built
def test_layout_auto_budget(monkeypatch):
    """Move one boundary by one frame. The last pin leaves that boundary just one outgoing edge."""
    import numpy as np

    from rushes import layout as L

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(L, "BUCKETS", 1)
    cfg = dict(min_s=0, max_s=10000, min_screen_s=0, max_screen_s=10000, share=0.3, share_band=0.1)
    for delta in (-1, 0, 1):
        lengths = [1558] * 9 + [1607 + delta, 1509 - delta]
        case = _layout_case(lengths, 30000 / 1001, cfg, pins=[10])
        units, fps, c, _ = case
        assert L._exact_work_estimate(units, np.array([0, *np.cumsum(lengths)]), c, fps) == L.EXACT_WORK_BUDGET + delta
        want = L._layout_auto_python(*case)
        assert len(want[0]) == (2 if delta <= 0 else 4)
        same(exact.layout_auto(*case, 1), want)


@built
def test_layout_auto_powers():
    """Check the assumptions behind layout.edge and the screen_row interval on the running NumPy build."""
    import numpy as np

    x = np.random.default_rng(1616).uniform(0, 4_000_000, 20_000)
    x = np.concatenate((x, np.geomspace(1e-14, 4e9, 20_000)))
    for power in (2, 4):
        scalar = np.array([math.pow(v, power) for v in x])
        assert np.array_equal([v**power for v in x], scalar)
        if power == 2:
            assert np.array_equal(x**2, x * x)
        else:
            margin = 16 * np.finfo(np.float64).eps * scalar
            assert (np.abs(x**4 - scalar) <= margin).all()


@built
def test_layout_auto_large(monkeypatch):
    """Compare the bucket order, float32 stores and exact-total rescue against NumPy."""
    import numpy as np

    from rushes import layout as L

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(1603)
    for k in range(120):
        n = rng.randint(45, 150)
        fps = rng.choice([24000 / 1001, 30000 / 1001, 60000 / 1001, 30, 50, 60])
        lengths = [rng.randint(10, 210) for _ in range(n)] if k % 5 else [rng.randint(65, 140)] * n
        cfg = dict(
            min_s=rng.choice([0, 1, 2]),
            max_s=rng.uniform(5, 20),
            min_screen_s=rng.choice([0.0, 1.0, 4.0]),
            max_screen_s=rng.uniform(10, 110),
            target_gap_s=rng.uniform(1, 30),
            share=rng.choice([0.11, 0.5, 1 / 3, rng.random()]),
            share_band=rng.choice([0, 0.03, 0.1, 0.5, 1.0]),
            spread=rng.choice([0.0, 1.0, 10.0]),
        )
        cues = rng.choices([-1000, 0, 1000], k=n) if k % 3 else None
        bad = [i for i in range(n) if rng.random() < 0.06]
        pins = [0, n - 1] if k % 4 == 0 else []
        case = _layout_case(lengths, fps, cfg, cues, bad, pins)
        monkeypatch.setattr(L, "BUCKETS", rng.choice([30, 200, 4000, 4000]))
        units, fps, c, _ = case
        assert L._exact_work_estimate(units, np.array([0, *np.cumsum(lengths)]), c, fps) > L.EXACT_WORK_BUDGET
        same(exact.layout_auto(*case, min(L.BUCKETS, L.FAST_BUCKETS)), L._layout_auto_python(*case))


def _automatic(mode="auto"):
    from rushes import layout as L

    from .test_layout import take

    words, sentences, _, runtime = take([("日本語で。", 4), ("سلام", 4), ("धन्यवाद", 4), ("עוד", 4)], pause=0)
    fps = 30000 / 1001
    cfg = dict(mode=mode, first_beat_s=0, min_s=3, max_s=5, min_screen_s=6, share=0.5)
    return L.solve(words, sentences, T.frame_pieces([(0.0, runtime)], fps), [], runtime, fps, cfg, pins=[{"t0": 0, "t1": 12}])


@built
def test_layout_auto_switch_and_retries(monkeypatch):
    from rushes import layout as L

    want = _automatic()
    assert any("pins ignored" in note for note in want.notes)
    assert [u.pinned for u in want.units] == [True, False, False, False]
    assert sum(s["f1"] - s["f0"] for s in want.timeline) == round(16 * 30000 / 1001)
    calls = []
    send = exact.text

    def counted(name, data):
        assert name == "layout_auto" and "日本".encode() not in data
        calls.append(data)
        return send(name, data)

    monkeypatch.setattr(exact, "text", counted)
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    same(_automatic(), want)
    assert native.differences == {"layout_auto": 0.0}
    monkeypatch.setattr(L, "_layout_auto_python", lambda *_: pytest.fail("fell back to Python"))
    for mode in ("auto", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        same(_automatic(), want)
        _automatic("face")
        _automatic("screen")
    assert len(calls) == 3 and len(set(calls)) == 1
    assert send("layout_auto", calls[0], room=1) == send("layout_auto", calls[0])


def test_layout_auto_failures(monkeypatch):
    want = _automatic()
    with monkeypatch.context() as mp:
        mp.setattr(native, "_load", lambda _: pytest.fail("loaded while off"))
        same(_automatic(), want)

    class Foreign:
        @staticmethod
        def rushes_abi():
            return native.ABI + 1

    monkeypatch.setattr(native.ctypes, "CDLL", lambda _: Foreign())
    for path, why in (("", "not set"), ("wrong-abi", "interface")):
        monkeypatch.setenv("RUSHES_NATIVE_LIB", path)
        monkeypatch.setenv("RUSHES_NATIVE", "auto")
        same(_automatic(), want)
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        with pytest.raises(native.RushesError, match=why):
            _automatic()

    with monkeypatch.context() as mp:
        mp.setattr(native, "_load", lambda _: _Refuses())
        mp.setenv("RUSHES_NATIVE", "auto")
        same(_automatic(), want)
        mp.setenv("RUSHES_NATIVE", "only")
        with pytest.raises(native.RushesError, match="code 7"):
            _automatic()


def test_layout_oracle_and_qa_stay_in_python(monkeypatch):
    from rushes import layout as L
    from rushes.stages import qa

    from .test_layout import _assert_four_ranks, exhaustive_plans

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda _: pytest.fail("oracle loaded the library"))
    monkeypatch.setattr(exact, "layout_auto", lambda *_: pytest.fail("oracle used the replacement"))
    case = _layout_case([180, 180, 180], 30, dict(share=1 / 3), pins=[0])
    plan, _, _ = L._layout_auto_python(*case)
    _assert_four_ranks(plan, exhaustive_plans(*case), case[0])
    assert plan[0] == (0, 1, "face")
    layout = {"appearances": [{"body": [0, 180]}]}
    edl = {"pieces": [{"src0": 0.0, "src1": 18.0, "out0": 0.0, "out1": 18.0, "f0": 0, "f1": 540}]}
    assert qa.lip_sync_windows(layout, edl, 30, 0.0) == [(0.0, 6.0, 0.0)]


@built
def test_layout_auto_leaves_unsupported_input_to_python(monkeypatch):
    from rushes import layout as L

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    # Bad documents, noncontiguous frames, out-of-range frame or cue counts and extra fields.
    ask = b"[30,30,1000,false,[1,1,1,1,1,1,0,0],[[0,30,0,false,false]]]"
    for data in (
        b"[]",
        b"\xff",
        ask + b"[]",
        ask.replace(b"0,30,0", b"1,30,0"),
        ask.replace(b"0,30,0", b"0,30,1000000001"),
        ask.replace(b"30,30,", b"30,4000001,"),
        ask.replace(b"false]]", b"false,true]]"),
    ):
        assert native.text("layout_auto", data) is None
    case = _layout_case([30] * 4097, 30, {})
    assert exact.layout_auto(*case) is None
    assert exact.layout_auto(*_layout_case([30], 30, {"share": math.nan})) is None
    # At this gap the screen score straddles a float32 midpoint across possible vector fourth powers.
    cfg = dict(min_s=100, max_s=100, min_screen_s=100, max_screen_s=200, spread=0, target_gap_s=70.71071054775845)
    case = _layout_case([100] * 50, 1, cfg)
    assert exact.layout_auto(*case) is None
    same(
        exact.pick("layout_auto", lambda: exact.layout_auto(*case), lambda: L._layout_auto_python(*case)),
        L._layout_auto_python(*case),
    )


@built
def test_layout_auto_artifact_bytes(ctx_factory, tmp_path, monkeypatch):
    from .test_layout_stage import _ctx, _run_layout, has_ffmpeg

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    ctx, _ = _ctx(ctx_factory, tmp_path, sents=[("سلام، 日本語。", 4)] * 11)
    monkeypatch.setattr("rushes.stages.layout.render_face", lambda *_: None)
    want = _run_layout(ctx)
    data = ctx.w("layout.json").read_bytes()
    assert want["appearances"]
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr("rushes.layout._layout_auto_python", lambda *_: pytest.fail("fell back to Python"))
    same(_run_layout(ctx), want)
    assert ctx.w("layout.json").read_bytes() == data


def _random_section(rng):
    from rushes.direct.select import Evidence, Redundant, Requires, Section, TakeGroup, Unit

    n = rng.randrange(10)
    names = [f"節{i}" for i in range(n)]
    units = tuple(
        Unit(name, i // 2, (i,), rng.randrange(4), rng.randrange(-3, 4), rng.choice([None] * 5 + ["drop", "keep"]))
        for i, name in enumerate(names)
    )
    rels = []
    if n > 1:
        for _ in range(rng.randrange(7)):
            a, b = rng.sample(names, 2)
            rels.append(rng.choice([Requires(a, b), Redundant(a, b, rng.randint(1, 6)), Evidence(a, b, rng.randrange(4))]))
        if rng.randrange(2):
            order = rng.sample(names, n)
            rels.append(
                TakeGroup(tuple(tuple(order[i : i + 2]) for i in range(0, n, 2)) if n > 2 else ((order[0],), (order[1],)))
            )
    lo = rng.choice([None, rng.randrange(15)])
    return Section(units, tuple(rels), lo, rng.choice([None, rng.randrange(lo or 0, 18)]))


@built
def test_select_sections_matches_every_label_and_the_oracle(monkeypatch):
    from rushes.direct.select import MAX_LABELS, check, rank, select
    from rushes.direct.select.oracle import brute_force

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(151)
    left = exhausted = 0
    for _ in range(600):
        section = _random_section(rng)
        oracle = brute_force(section)
        for limit in (1, 2, MAX_LABELS):
            want = select([section], max_labels=limit)
            got = exact.select_sections([section], max_labels=limit)
            if oracle.status == "infeasible":
                assert got is None and want.choices[0].status == "infeasible"
                left += 1
                continue
            same(got, want)
            choice = got.choices[0]
            assert not check(section, choice.keep)
            if choice.status == "optimal":
                assert choice.keep == oracle.keep
            else:
                assert limit < MAX_LABELS and rank(section, choice.keep) <= rank(section, oracle.keep)
                exhausted += 1
    assert 0 < left < 300 and exhausted > 500


@built
def test_select_sections_full_size(monkeypatch):
    from rushes.direct.select import select

    from .test_select_oracle import _named_20
    from .test_select_search import realistic

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for sections in ([], [_named_20()], *(realistic(seed) for seed in range(3))):
        same(exact.select_sections(sections), select(sections))


@built
def test_select_sections_cp_sat(monkeypatch):
    pytest.importorskip("ortools")
    from .select_cpsat import best
    from .test_select_search import realistic

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for seed in range(3):
        sections = realistic(seed)
        got = exact.select_sections(sections)
        assert got is not None
        for sec, c in zip(sections, got.choices, strict=True):
            assert (c.distance, c.objective) == best(sec)


@built
def test_select_sections_wide_ties_and_cross_section_drops(monkeypatch):
    from rushes.direct.select import Evidence, Redundant, Requires, Section, Unit, select

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for n in (63, 64, 65, 128, 129, 511, 512):
        units = tuple(Unit(str(i), i, (i,), 1, 0) for i in range(n))
        rels = (Requires(str(n - 1), "0"), Evidence("1", str(n - 1), 0), Redundant("0", str(n - 2), 3))
        sec = Section(units, rels, 3, 3)
        for limit in (1, 2, 200_000):
            same(exact.select_sections([sec], max_labels=limit), select([sec], max_labels=limit))
        assert exact.select_sections([sec]).choices[0].keep == (True,) * 3 + (False,) * (n - 3)
    # The surviving label must remember positions on both sides of each 64-bit boundary.
    for i in range(64, 512, 64):
        units = tuple(Unit(str(k), k, (), 1, -1, "keep" if k == i + 1 else None) for k in range(i + 2))
        sec = Section(units, (Requires(str(i + 1), str(i)), Requires(str(i), str(i - 1))))
        got = exact.select_sections([sec], max_labels=1)
        same(got, select([sec], max_labels=1))
        assert got.choices[0].keep == (False,) * (i - 1) + (True,) * 3
    a = Section((Unit("α", 8, (7, 2), 0, -1), Unit("β", 1, (3,), 1, -1)))
    b = Section((Unit("γ", 8, (2,), 0, -1), Unit("δ", 8, (), 1, 1)))
    got = exact.select_sections([a, b])
    same(got, select([a, b]))
    assert got.drop_words == (2, 2, 7) and got.drop_sentences == (1,)


@built
def test_select_sections_bounds_and_retry(monkeypatch):
    from rushes.direct.select import Requires, Section, Unit, select

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    a = Unit("a", 0, (), 0, 0, "keep")
    b = Unit("b", 1, (), 0, 0, "drop")
    for sec in (
        Section(tuple(Unit(str(i), i, (), 1, 0) for i in range(513))),
        Section((replace(a, value=10**12 + 1),)),
        Section((replace(a, ticks=1 << 80),)),
        Section((a, b), (Requires("a", "b"),)),
    ):
        assert exact.select_sections([sec]) is None
        same(
            exact.pick("select_sections", lambda sec=sec: exact.select_sections([sec]), lambda sec=sec: select([sec])),
            select([sec]),
        )
    assert exact.select_sections([Section(())], max_labels=0) is None
    # The first pass prunes at the ceiling. The second loses the feasible prefix to the budget.
    # The third has to restore it even though it overruns the window.
    sec = Section((replace(a, fixed=None, value=-2, ticks=1), replace(b, fixed="keep", ticks=2)), (Requires("b", "a"),), 0, 1)
    got = exact.select_sections([sec], max_labels=1)
    same(got, select([sec], max_labels=1))
    assert (got.choices[0].status, got.choices[0].labels) == ("exhausted", 10)
    assert native.text("select_sections", b"[1,[[null,null,[],[]]]]", 1) == b'[[["",false,0,0,0,1]],[],[]]'


def test_selector_oracle_and_checks_never_load_the_library(monkeypatch):
    from rushes.direct.select import Section, Unit, check, select
    from rushes.direct.select.oracle import brute_force

    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("loaded a library"))
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    sec = Section((Unit("a", 0, (), 1, 0),))
    assert brute_force(sec).keep == select([sec]).choices[0].keep == (True,)
    assert check(sec, (True,)) == []


@built
def test_select_sections_in_the_cut(monkeypatch, tmp_path):
    from rushes import selector
    from rushes.stages.cut import build_edl

    from .test_select_bridge import _ctx

    calls = []

    def record(name, data):
        calls.append(name)
        return native.text(name, data)

    monkeypatch.setattr(exact, "text", record)
    answers = []
    for mode in ("off", "shadow", "auto", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        if mode in ("auto", "only"):
            monkeypatch.setattr(selector, "select", lambda _: pytest.fail("fell back"))
        ctx = _ctx(tmp_path / mode, "earned-value")
        edl = build_edl(ctx)
        assert not edl["reject"]
        answers.append((edl["kept_sentences"], ctx.w("selection.json").read_bytes()))
    assert all(a == answers[0] for a in answers)
    assert calls.count("select_sections") == 3 and native.differences["select_sections"] == 0.0


@pytest.mark.parametrize("name", ["select_sections", "short_windows"])
def test_decision_library_failures(monkeypatch, tmp_path, name):
    class WrongVersion:
        @staticmethod
        def rushes_abi():
            return native.ABI - 1

    def call():
        def compiled_call():
            if name == "select_sections":
                return exact.select_sections([])
            return exact.short_windows(*_short_take(["Hello."]), 1, 3, 1)

        return exact.pick(name, compiled_call, lambda: "python")

    monkeypatch.setattr(native.ctypes, "CDLL", lambda path: WrongVersion())
    for path, why in (("", "not set"), (str(tmp_path / "old"), "interface")):
        monkeypatch.setenv("RUSHES_NATIVE_LIB", path)
        monkeypatch.setenv("RUSHES_NATIVE", "auto")
        assert call() == "python"
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        with pytest.raises(native.RushesError, match=why):
            call()
    monkeypatch.setattr(native, "_load", lambda path: _Refuses())
    with pytest.raises(native.RushesError, match="code 7"):
        call()
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    assert call() == "python"


def _short_take(lines, *, step=3.0):
    end = len(lines) * step
    piece = {"src0": 0.0, "src1": end, "out0": 0.0, "out1": end}
    sents = [{"id": i, "t0": i * step, "t1": (i + 1) * step} for i in range(len(lines))]
    words = [[s["t0"], s["t1"], w] for s, w in zip(sents, lines, strict=True)]
    return {"pieces": [piece], "kept_sentences": list(range(len(lines)))}, sents, words


def _compare_windows(*args):
    from rushes.stages.shorts import _short_windows_python

    want = _short_windows_python(*args)
    got = exact.short_windows(*args)
    same(got, want)
    return got


@built
def test_short_windows_all_spans_and_winners(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(153)
    tokens = [
        "the",
        "my",
        "I'm",
        "I've",
        "here's",
        "you",
        "what",
        "why",
        "how",
        "ı",
        "İt",
        "THİS",
        "ſo",
        "Kind of",
        "these",
        "that one",
        "like",
        "I mentioned",
        "as I said",
        "earlier",
        "those",
        "sort of",
        "kind  of",
        "um",
        "uh",
        "here",
        "٢",
        "𝟘",
        "三",
        "²",
        "1_2",
        "I_a",
        "aİa",
        "ΣΟΣ",
        "3.14",
        "“yes?!”",
        "a\x1c",
        *SAID,
        *PIECES,
    ]
    wins = 0
    for _ in range(800):
        n = rng.randrange(16)
        step = rng.choice([3.0, 2.675, 1.0625, 1.1875, 1.0, 0.01, 91 * 1001 / rng.choice([24000, 30000, 60000])])
        lines = [
            " ".join(rng.choices(tokens, k=rng.randrange(7))) + rng.choice([".", "!", "?", "", ".\n", "!\u3000", '."'])
            for _ in range(n)
        ]
        doc, sents, words = _short_take(lines, step=step)
        doc["kept_sentences"] = [i for i in range(n) if rng.randrange(5)]
        if n:
            end = n * step
            split = step * rng.randrange(n)
            if rng.randrange(2):
                doc["pieces"] = [
                    {"src0": 0, "src1": split, "out0": 0, "out1": split},
                    {"src0": split, "src1": end, "out0": split, "out1": end, "split": {"s": rng.choice([0.125, -0.1, 0])}},
                ]
            if rng.randrange(2):
                doc["pieces"].insert(0, {"src0": 0, "src1": end, "out0": end, "out1": 2 * end, "cold_open": True})
            if rng.randrange(2):
                rng.shuffle(sents)
            if rng.randrange(2):
                words.insert(rng.randrange(n), rng.choice(words))
            for s in sents:
                s["t1"] += rng.choice([0.0, 0.0, step, 1e-6, -0.5 * step])
        _, picked = _compare_windows(doc, sents, words, rng.choice([0, 1, 2 * step]), 6 * step, rng.randrange(1, 6))
        wins += len(picked)
    assert wins > 500


@built
def test_short_windows_titles_and_scoring(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for line in (
        "“node.js works?!” Ask again.",
        ".NET is alive.",
        "... Then again!",
        "3.14 and .5.",
        "Do (this one.) Now.",
        "What's ٣?!’»] Next.",
        "日" * 89 + "!”] Next.",
        "😀" * 89 + "  test.",
        "My Straße.\nNext.",
        "İa like İ mentioned earlier, uh.",
        "Ö.Σ",
        "שלום…",
        "!!!",
        "  ",
        "Why?",
        "３ minutes!",
        "३a minutes!",
        "² minutes!",
        "𝟙 minute!",
        "שuh",
        "ſo what!",
        "Į",
        "Kind of.\n",
    ):
        _compare_windows(*_short_take([line]), 0, 4, 1)
    for words in (["Why like", "I mentioned."], ["Kind", "of um."], ["Kind", "", "of um."], ["as", "ı", "ſaid."]):
        _compare_windows(*_short_take(words), 3 * len(words), 3 * len(words), 1)
    _, wins = _compare_windows(*_short_take(["Why."] * 6), 6, 9, 3)
    assert [(w["from"], w["to"]) for w in wins] == [(0, 1), (2, 3), (4, 5)]


@built
def test_short_windows_use_the_heard_body_and_half_open_midpoints(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    doc, sents, _ = _short_take(["first", "last"], step=1.0)
    doc["pieces"] = [
        {"src0": 0, "src1": 1, "out0": 0, "out1": 1, "cold_open": True},
        {"src0": 0, "src1": 1, "out0": 1, "out1": 2},
        {"src0": 1, "src1": 2, "out0": 4, "out1": 5, "split": {"s": 0.25}},
    ]
    words = [[0, 1, "copy"], [0.5, 1.5, "First"], [2, 2, "between"], [1.5, 1.5, "First."], [4, 4, "Last!"], [5, 5, "outside"]]
    spans, wins = _compare_windows(doc, sents, words, 1, 4, 2)
    assert spans[0]["text"] == "First First." and spans[1]["t0"] == 2.0 and wins[0]["title"] == "First First"
    doc["pieces"][2]["split"]["s"] = -0.25
    spans, _ = _compare_windows(doc, sents, words, 1, 4, 2)
    assert spans[1]["t0"] == 4.0
    doc["pieces"] = [{"src0": 0, "src1": 2, "out0": -0.0, "out1": 2}]
    spans, _ = _compare_windows(doc, sents, [], 0, 3, 1)
    assert repr(spans[0]["t0"]) == "-0.0"


@built
def test_short_windows_long_take(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    _compare_windows(
        *_short_take(["How about that?", "Like I mentioned before.", "The answer is ٣!"] * 300, step=90 * 1001 / 30000),
        15,
        45,
        10,
    )


@built
def test_short_windows_declines_and_retry(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for w in ("\ud800", "\u1c89", 5, None):
        assert exact.short_windows(*_short_take([w]), 0, 5, 1) is None
    for value in (1e10, math.inf, 2**55, "1"):
        doc, sents, words = _short_take(["Here."])
        sents[0]["t0"] = value
        assert exact.short_windows(doc, sents, words, 0, 5, 1) is None
    assert native.text("short_windows", b"[1,2,1,[],[],[],[]]", 1) == b"[[],[]]"
    assert native.text("short_windows", b"[1,2,1,[],[],[],[]]x") is None


def _short_context(ctx_factory, monkeypatch):
    from rushes.artifacts import write_artifact
    from rushes.stages import shorts

    ctx = ctx_factory(
        **{
            "shorts.min_s": 2,
            "shorts.max_s": 4,
            "shorts.count": 1,
            "shorts.fit": "crop",
            "shorts.target_lufs": -14,
            "shorts.true_peak": -1,
        }
    )
    edl, sents, words = _short_take(["How ٣ works.", "This one!", "Why now!"])
    edl["pieces"][0].update(rush="main", f0=0, f1=270)
    edl.update(
        engine="words",
        fps=30,
        out_fps=30,
        source="take.mp4",
        runtime=9,
        source_duration=9,
        cut_sentences=[],
        chapters=[],
        reject=[],
        warnings=[],
    )
    write_artifact(ctx.w("ingest.json"), "ingest", {"main": "take.mp4", "duration": 9, "width": 640, "height": 360, "fps": 30})
    write_artifact(ctx.w("edl.json"), "edl", edl)
    write_artifact(ctx.w("sentences.json"), "sentences", [s | {"text": "unedited"} for s in sents])
    write_artifact(ctx.w("words.json"), "words", [{"t0": a, "t1": b, "w": w} for a, b, w in words])

    def render(ctx, k, *_):
        shorts._new(ctx, k).write_bytes(b"clip")
        return {"file": f"short_{k}.mp4"}

    monkeypatch.setattr(shorts, "short_audio", lambda *_: {"target": -14, "gain_db": 0, "lufs": -14, "true_peak": -1})
    monkeypatch.setattr(shorts, "render_fit", render)
    return ctx


@built
def test_short_windows_in_the_stage(monkeypatch, ctx_factory):
    from rushes import shorts_choice
    from rushes.artifacts import read_artifact
    from rushes.stages import shorts

    ctx = _short_context(ctx_factory, monkeypatch)
    calls = []

    def record(name, data):
        calls.append(name)
        return native.text(name, data)

    monkeypatch.setattr(exact, "text", record)
    docs = []
    for mode in ("off", "shadow", "only", "auto"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        if mode in ("auto", "only"):
            monkeypatch.setattr(shorts, "_short_windows_python", lambda *_: pytest.fail("fell back"))
        shorts.shorts(ctx)
        docs.append(ctx.o("shorts.json").read_bytes())
    assert all(d == docs[0] for d in docs)
    assert calls == ["short_windows"] * 3 and native.differences["short_windows"] == 0.0
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("loaded a library"))
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    [item] = read_artifact(ctx.o("shorts.json"), "shorts")
    assert shorts_choice.verified(item, ctx.w("words.json").parent)
    assert not shorts_choice.verified(item | {"title": "different"}, ctx.w("words.json").parent)


def test_short_windows_manual_and_routed_stay_in_python(monkeypatch, ctx_factory):
    from rushes.artifacts import read_artifact
    from rushes.stages import shorts

    ctx = _short_context(ctx_factory, monkeypatch)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("loaded a library"))
    ctx.profile.values["llm.routing"] = "local"
    monkeypatch.setattr(shorts.roles, "pick", lambda cfg, rows: rows[::-1])
    shorts.shorts(ctx)
    assert read_artifact(ctx.o("shorts.json"), "shorts")[0]["from"] == 2
    ctx.profile.values["llm.routing"] = ""
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "shorts": [{"from": 1, "to": 1}]}))
    shorts.shorts(ctx)
    assert read_artifact(ctx.o("shorts.json"), "shorts")[0]["from"] == 1


@built
def test_short_windows_empty_winner_stops_before_rendering(monkeypatch, ctx_factory):
    from rushes.artifacts import write_artifact
    from rushes.pipeline import StageFailed
    from rushes.stages import shorts

    ctx = _short_context(ctx_factory, monkeypatch)
    # The closing sentence starts earlier than the opener. Its words fall outside the winning window.
    sents = [{"id": 0, "t0": 3, "t1": 4, "text": ""}, {"id": 1, "t0": 0, "t1": 6, "text": "And then."}]
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    write_artifact(ctx.w("words.json"), "words", [{"t0": 0, "t1": 1, "w": "And then."}])
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(shorts, "_short_windows_python", lambda *_: pytest.fail("fell back"))
    with pytest.raises(StageFailed, match="could not find the words"):
        shorts.shorts(ctx)


@built
def test_trim_candidates_match_every_field(monkeypatch):
    from rushes import trims

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    cases = [
        "",
        "uh um, uh... uh",
        "so so these are",
        "what it is, is sitting",
        "it is, is sitting",
        "the the the the the",
        "very very very",
        "again and again and again",
        "day- to- day",
        "the year before, and the year before, and the year before that",
        "we saw heat, we saw rain",
        "This is a fi- It's the fifth",
        "a fi- it's the fifth",
        "in the st- in the street",
        "fi- fifth",
        "a C- in chemistry",
        "Wi- uh Fi",
        "New- uh York",
        "U- und Straßenbahn",
        "pre- and post-war",
        "T- shirt",
        "D- Day",
        "re- recording",
        "AI- uh powered",
        "24 h- uh high",
        "twenty- uh two",
        "not- nothing",
        "we are seeing the impacts of those. We're seeing those impacts",
        "a fi- It’s the fifth",
        "ΑΘΗΝΑΣ αθηνας ΟΣ Σ Ι İ i é e 今日 今日 ٢ ٢ ² ²",
        "we saw A2, we saw 3B",
        "a ‘fi-, uh b",
        "is, is writing",
        "I won’t, I won't",
        "It is happening now it's happening",
        "the first person, the first people",
    ]
    for line in cases:
        for unsure in (True, False):
            words = _take(line.split(), 1001 / 30000)
            opts = dict(include_lists=True, unsure=unsure)
            same(exact.trim_candidates(words, **opts), trims.detect(words, **opts))
    words = _take("Uh, and we are seeing the impacts of those. We're seeing those impacts".split())
    opts = dict(sent_of={i: int(i >= 9) for i in range(len(words))})
    want = trims.detect(words, **opts)
    assert "restart_t0" in want[-1]
    same(exact.trim_candidates(words, **opts), want)
    words = _take(["uh", "οΣ", "", "the", "the", "fi-", "five"] * 3000)
    same(exact.trim_candidates(words), trims.detect(words))


@built
def test_random_trim_candidates(monkeypatch):
    from rushes import trims

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(1704)
    pool = sorted(set().union(*trims._LEX.values(), trims._CONTRACT))
    pool += ["we" + suffix for suffix, _ in trims._SUFFIX]
    pool += (
        "x2 ΟΣ ος İ Straße إ ² ٢ ٢- é a a it it's It’s we the the that you so yes he is fi- fifth st- street re- really".split()
    )
    pool += ["", "a\n", "'i'", "uh...\n", "we—", "go,", "like", "é", "ン", "‘fi-"]
    for _ in range(2000):
        line = rng.choices(pool, k=rng.randrange(1, 23))
        i = rng.randrange(len(line))
        line[i:i] = line[max(0, i - rng.randint(1, 5)) : i]
        t, words = -0.0, []
        for word in line:
            end = t + rng.choice([0, 0.125, 1001 / 24000, 1001 / 60000])
            words.append(
                {"w": word + rng.choice(["", "", "", ",", "-", "…", "."]), "t0": t, "t1": end, "unheard": rng.random() < 0.04}
            )
            t = end + rng.choice([0, 0.14999999, 0.15, 0.15000001, 0.3, 0.3000001])
        opts = dict(
            lang=rng.choice([*trims._LEX, "en-US", "zz", None]),
            extra_fillers=rng.choice([(), ["like", "İ", "a"]]),
            include_lists=rng.random() < 0.6,
            max_fs_words=rng.randrange(9),
            max_restart_words=rng.randrange(13),
            sent_of=rng.choice([None, {k: k // 8 for k in range(len(words)) if rng.random() < 0.9}]),
            unsure=rng.random() < 0.5,
            fillers=rng.random() < 0.8,
            repeats=rng.random() < 0.8,
            false_starts=rng.random() < 0.8,
        )
        same(exact.trim_candidates(words, **opts), trims.detect(words, **opts))


def test_only_cut_uses_compiled_trims(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from rushes import trims
    from rushes.stages import cut

    words = _take(["uh", "it", "works"])
    ctx = SimpleNamespace(w=lambda name: tmp_path / name, p={}.get, profile=SimpleNamespace(source={}, get={}.get))
    monkeypatch.setattr(cut.languages, "confirmed", lambda _: "en")

    def run():
        return cut.word_trims(ctx, words, dict.fromkeys(range(3), 0), {0}, {}, {}, env=None, misheard={})[0]

    monkeypatch.setattr(exact, "trim_candidates", lambda *a, **kw: [])  # deliberately misses "uh"
    assert run()[0]["reason"] == "filler"
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    assert run()[0]["reason"] == "filler" and native.differences["trim_candidates"] == 1
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    assert run() == []
    assert trims.leftovers(words)["fillers"] == [{"t": 0.0, "words": "uh"}]
    monkeypatch.setattr(exact, "trim_candidates", lambda *a, **kw: None)
    with pytest.raises(native.RushesError, match="trim_candidates"):
        run()
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    assert run()[0]["reason"] == "filler"


@built
def test_trim_artifact_and_qa(tmp_path, monkeypatch):
    from tests.test_trims import _cut_then_qa, _ran_on_ctx

    ctx = _ran_on_ctx(tmp_path)
    calls = []

    def recorded(name, data):
        calls.append(name)
        return native.text(name, data)

    monkeypatch.setattr(exact, "text", recorded)
    edl, items, words, qa = _cut_then_qa(ctx)
    expected = ctx.w("trims.json").read_bytes()
    assert items and not calls and qa.gates["edit_no_repeats"]
    for mode in ("auto", "shadow", "only"):
        calls.clear()
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        got, found, kept, checked = _cut_then_qa(ctx)
        assert calls == ["trim_candidates"]
        assert ctx.w("trims.json").read_bytes() == expected
        same((got, found, kept, checked.gates), (edl, items, words, qa.gates))
    assert native.differences["trim_candidates"] == 0


@built
def test_trim_document_bounds_and_retry(monkeypatch):
    from rushes import trims

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    words = _take(["uh", "the", "the"])
    monkeypatch.setattr(exact, "text", lambda name, data: native.text(name, data, 1))
    same(exact.trim_candidates(words), trims.detect(words))
    assert native.text("trim_candidates", b"[]") is None
    assert native.text("trim_candidates", b"\xff") is None
    assert exact.trim_candidates(words, max_fs_words=2**40) is None
    assert exact.trim_candidates(_take(["\u1c89"])) is None
    assert exact.trim_candidates(_take(["\ud800"])) is None
    assert exact.trim_candidates([{"w": "uh", "t0": 1 << 53, "t1": 0}]) is None
    assert exact.trim_candidates(words, sent_of={0: 1 << 100}) is None
    assert exact.trim_candidates(iter(words)) is None


@pytest.mark.parametrize("name", ["trim_candidates", "caption_chunks", "emphasis_quantities"])
def test_speech_library_failures(monkeypatch, name):
    from types import SimpleNamespace

    def call():
        if name == "emphasis_quantities":
            return exact.emphasis_quantities([("−10%", True)])
        if name == "caption_chunks":
            return exact.caption_chunks([[0, 1, "um"]])
        return exact.trim_candidates(_take(["um"]))

    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    monkeypatch.setenv("RUSHES_NATIVE_LIB", "")
    assert call() is None
    monkeypatch.setenv("RUSHES_NATIVE_LIB", "different-interface")
    monkeypatch.setattr(native.ctypes, "CDLL", lambda _: SimpleNamespace(rushes_abi=lambda: native.ABI - 1))
    assert call() is None
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(native.RushesError, match="interface"):
        call()
    monkeypatch.setattr(native, "_load", lambda path: _Refuses())
    with pytest.raises(native.RushesError, match="code 7"):
        call()


def _compare_captions(words, width, lines, rules, cuts=(), runtime=None, starts=()):
    from rushes.stages import captions as c

    args = (words, width, lines, rules, cuts, runtime, starts)
    want = c.chunk_words(*args)
    got = exact.caption_chunks(*args)
    same(got, want)
    assert list(map(len, got)) == list(map(len, want))
    assert all(x is y for x, y in zip(itertools.chain.from_iterable(got), words, strict=True))
    same([c.split_lines(g, width, lines) for g in got], [c.split_lines(g, width, lines) for g in want])
    same(c.cue_frames(got, rules, runtime), c.cue_frames(want, rules, runtime))


@built
def test_emphasis_quantities(monkeypatch):
    from rushes.stages import captions as c

    phrases = [
        "ROI −10% and ROI .5% then +3.25x speed or −$1,200.50 dollars",
        "− 10 percent or minus .5 minutes and 10 °C or +2.50 %",
        "two hundred thirty five percent and twenty five hours or about 10 degrees Fahrenheit",
        "up to 10 dollars and at least 20 minutes or less than 2 seconds",
        "five point six percent or 3 to 5 days and twenty four seven",
        "one hundred and five hours or one and a half minutes or −10 dollars per hour",
        "5 – 7 days and 1 . 5 percent or − $ 2.50 and 4.5 mW",
    ]
    words = [[i * 0.4, i * 0.4 + 0.3, w] for i, w in enumerate(" and ".join(phrases).split())]
    calls = []

    def recorded(name, data):
        calls.append(name)
        return native.text(name, data)

    monkeypatch.setattr(exact, "text", recorded)
    expected = c.emphasis_candidates(words)
    assert expected and not calls
    for mode in ("auto", "shadow", "only"):
        calls.clear()
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        same(c.emphasis_candidates(words), expected)
        assert calls == ["emphasis_quantities"]
    assert native.differences["emphasis_quantities"] == 0


@built
def test_caption_chunks_at_boundaries(monkeypatch):
    from rushes.stages import captions as c

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    _compare_captions([], 12, 1, c.Reading())
    phrases = [
        "The boat drifted across the water, and into the bay; then turned back.",
        "And and And we keep finding out about two degrees Fahrenheit.",
        "The Sky Was Blue Then We Left By Boat",
        "Wait... really?” Then ‘we’ll’ look at it...and it goes on.",
        "One fifth of the €20,000.00 plus 3x the 19th and ٤٥° Celsius",
        "he said...’ you mean?」 the time is right.】 they said!",
        "ΟΣ ος İ Σ é 今日。 Ａ ไทย 한국어 😀 “And word… a a a.",
        "One. Two. Three. Four. Five. Six. Seven. Eight. Nine.",
        "Then to the " + "x" * 200 + " which would go on and on",
    ]
    for fps in (24000 / 1001, 30000 / 1001, 60000 / 1001, 25):
        for line in phrases:
            words = [[(i * 5 + 0.5) / fps, (i * 5 + 4.5) / fps, s] for i, s in enumerate(line.split())]
            for late, lines in ((0, 1), (0.25, 2)):
                rules = c.Reading(fps=fps, max_late_s=late, restart_frames=frozenset({5, 15}))
                _compare_captions(words, 16, lines, rules, [words[2][0]], words[-1][0] + 0.01, [2])
    # Same key after rounding, including negative zero. A capital on a quoted word, and a newline before $.
    _compare_captions(
        [[-0.0, 0, "and"], [0.0000004, 0.1, "and"], [1, 1.2, "'And"], [2, 3, "x.\n"], [3, 3.1, "x"]],
        10,
        1,
        c.Reading(),
        starts={1},
    )
    words = [[i * 0.35, i * 0.35 + 0.3, w] for i, w in enumerate(phrases[0].split() * 1500)]
    _compare_captions(words, 32, 1, c.Reading(fps=30000 / 1001))


@built
def test_random_caption_chunks(monkeypatch):
    from rushes.stages import captions as c

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(1705)
    pool = sorted(c.STOP | c.PARTICLES | c.CLAUSE_OPENERS | c.FRACTION_WORDS)
    pool += "a a and two and fish degrees °C Fahrenheit of the other hand turn out ΟΣ İ ٢ ² ١st 12th 3X 界 é".split()
    pool += ["", "wait…", "wait...", "Wait...’", "we?」", "word.\n", "a\n", "x" * 45, "can't", '"And', "e.g.", "one two"]
    pauses = [x + d for x in (0.15, 0.5, 1.2) for d in (0, 0.00149, 0.0015, 0.00151)]
    for _ in range(1500):
        fps = rng.choice(FPS[:-1])
        t = rng.choice([0, 0.0, -0.0, 0.5 / fps, 0.0000005])
        words = []
        for _ in range(rng.randint(1, 19)):
            s = rng.choice(pool)
            if rng.randrange(5) == 0:
                s = s.title()
            end = t + rng.choice([0.01, 1 / fps, 0.12, 0.22, 0.5, 0.8])
            words.append([t, end, s + rng.choice(["", "", "", "", ",", ";", ".", "?”"])])
            t = end + rng.choice([0, 0, 0.001, -0.001, rng.choice(pauses)])
        cuts = [rng.choice(w[:2]) for w in words if rng.random() < 0.17]
        starts = {i for i in range(len(words)) if rng.random() < 0.15}
        rules = c.Reading(
            fps=fps,
            min_s=rng.choice([0.25, 0.5, 0.83]),
            max_s=rng.choice([1.5, 3, 7]),
            gap_frames=rng.randrange(4),
            hold_s=rng.choice([0, 0.18, 0.25]),
            pause_s=rng.choice([0.15, 0.5]),
            chain_s=rng.choice([0, 0.5]),
            max_late_s=rng.choice([0, 0.25, 0.5]),
            max_cps=rng.choice([12, 17, 28]),
            restart_frames=frozenset(c.frame_of(words[i][0], fps) for i in starts),
        )
        _compare_captions(
            words,
            rng.choice([10, 16, 24, 32]),
            rng.choice([1, 2]),
            rules,
            cuts,
            rng.choice([None, end, end - 0.05, end + 0.25]),
            starts,
        )


@built
def test_caption_document_bounds_and_retry(monkeypatch):
    from rushes.stages import captions as c

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(exact, "text", lambda name, data: native.text(name, data, 1))
    words = [[0, 1, "Hello.", 24], [1, 2, "Again.", 25]]
    _compare_captions(words, 10, 1, c.Reading())
    assert native.text("caption_chunks", b"[]") is None
    assert native.text("caption_chunks", b"\xff") is None
    assert exact.caption_chunks([[0, 1, "\u1c89"]]) is None
    assert exact.caption_chunks([[0, 1, "\ud800"]]) is None
    assert exact.caption_chunks([[0, math.nan, "hello"]]) is None
    assert exact.caption_chunks(words, rules=c.Reading(fps=1e10)) is None
    assert exact.caption_chunks(words, runtime=1e15) is None
    assert exact.caption_chunks(words, 1 << 70) is None
    assert exact.caption_chunks([[0, "one", "hello"]]) is None
    assert exact.caption_chunks(words, cuts=iter([1.0])) is None


@built
def test_caption_artifacts_and_subtitle_bytes(caption_take, monkeypatch):  # noqa: F811
    from rushes.stages import captions as c

    ctx = caption_take
    ctx.profile.values["captions.max_chars"] = 9
    files = [ctx.w("captions.json"), ctx.w("words_out.json"), ctx.w("captions.ass"), ctx.o("captions.srt"), ctx.o("captions.vtt")]
    calls = []

    def recorded(name, data):
        calls.append(name)
        return native.text(name, data)

    monkeypatch.setattr(exact, "text", recorded)
    c.captions(ctx)
    assert not calls
    expected = [f.read_bytes() for f in files]
    for mode in ("auto", "shadow", "only"):
        calls.clear()
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        c.captions(ctx)
        assert calls == ["caption_chunks"]
        assert [f.read_bytes() for f in files] == expected
    assert native.differences["caption_chunks"] == 0
    calls.clear()
    monkeypatch.setattr(c.languages, "confirmed", lambda _: "fr")
    c.captions(ctx)
    assert not calls


def test_caption_check_uses_python(monkeypatch):
    from rushes.stages import captions as c
    from rushes.stages import qa

    words = [[0, 0.2, "Look."], [1, 2, "Again."]]
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(exact, "caption_chunks", lambda *args: [words])
    assert c.chunk_words(words) == [[words[0]], [words[1]]]
    ok, info = qa.caption_sentences_check([{"t0": 0, "text": "Look. Again."}], words)
    assert not ok and info["crossing"][0]["at"] == "Again."
