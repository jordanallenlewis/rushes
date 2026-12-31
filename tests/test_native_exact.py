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


def same(got, want):
    assert got is not None, "left to Python"
    assert repr(got) == repr(want)  # the bits of every number, the sign of a zero, int or float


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
    pieces = T._frame_pieces_python(spans, draw(st.sampled_from(FPS)), "main")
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
    same(compiled(lambda: T._framed(spans, fps, "cam")), T._frame_pieces_python(spans, fps, "cam"))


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
    same(compiled(lambda: exact.words_in_pieces(words, pieces, share)), T._words_in_pieces_python(words, pieces, share))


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
    want = T._words_in_pieces_python(words, pieces, 0.5)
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
        want = T._words_in_pieces_python(words, pieces, 0.5)
        same(compiled(lambda p=pieces, w=words: exact.words_in_pieces(w, p, 0.5)), want)


@built
def test_the_kept_part_is_added_as_this_python_adds():
    """From Python 3.12 on ``sum`` keeps what 2**53 + 1.0 loses, and here that decides whether the word is kept."""
    big = 2.0**53
    pieces = [T.Piece("main", 0.0, end, 0.0, end, 0, 30) for end in (big, 1.0, 1.0)]
    words = [{"w": "a", "t0": 0.0, "t1": big + 2}]
    want = T._words_in_pieces_python(words, pieces, 1.0)
    assert bool(want) is exact.CARRY
    same(compiled(lambda: exact.words_in_pieces(words, pieces, 1.0)), want)


@built
def test_a_word_counts_from_half_of_it_with_pythons_tolerance():
    pieces = [T.Piece("main", 0.0, 1.0, 0.0, 1.0, 0, 30)]
    words = [{"w": str(d), "t0": 0.0, "t1": 2.0 + d} for d in (0.0, 1.9e-9, 2.1e-9, 1e-6)]
    want = T._words_in_pieces_python(words, pieces, 0.5)
    assert len(want) == 2
    same(compiled(lambda: exact.words_in_pieces(words, pieces, 0.5)), want)


@built
def test_the_last_corrected_end_of_a_word_counts():
    marks = ((0.5, 1.0, 0.7), (0.5, 1.0, 0.8)), ((0.5, 1.0, 0.9),)
    pieces = [T.Piece("main", 0.0, 2.0, 0.0, 2.0, 0, 60, word_ends=m) for m in marks]
    words = [{"w": "a", "t0": 0.5, "t1": 1.0}]
    for some, end in ((pieces, 0.9), (pieces[:1], 0.8), (pieces[::-1], 0.8)):
        want = T._words_in_pieces_python(words, some, 0.5)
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
    return words, T._frame_pieces_python(spans, 30000 / 1001, "main")


@built
def test_a_very_long_take():
    words, pieces = _long(20_000)
    same(compiled(lambda: exact.words_in_pieces(words, pieces, 0.5)), T._words_in_pieces_python(words, pieces, 0.5))
    spans = [(i * 1.1, i * 1.1 + 1.0) for i in range(100_000)]
    same(compiled(lambda: T._framed(spans, 60000 / 1001, "main")), T._frame_pieces_python(spans, 60000 / 1001, "main"))


@built
def test_one_word_of_a_megabyte():
    words = [{"w": "日本\n" * 150_000, "t0": 0.0, "t1": 1.0}]
    pieces = T._frame_pieces_python([(0.0, 1.0)], 25, "main")
    same(compiled(lambda: exact.words_in_pieces(words, pieces, 0.5)), T._words_in_pieces_python(words, pieces, 0.5))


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
    pieces = T._frame_pieces_python([(0.0, 1.0), (2.0, 3.0)], 30, "main")
    word = {"w": "a", "t0": 0.0, "t1": 1.0}
    for spans, fps, why in (([(1.0, 1.0)], 30, "empty or reversed"), ([(0.0, 1.0)], 0, "must be positive")):
        assert T._framed(spans, fps, "main") is None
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
    return got, S._sentences_python(words, gap, end_t, lang)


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


def _left_open(chars, ask):
    """The characters whose answer the library leaves to Python. Every other answer has to be Python's."""
    got, want = ask(chars)
    if got is not None:
        same(got, want)
        return []
    if len(chars) == 1:
        return chars
    half = len(chars) // 2
    return _left_open(chars[:half], ask) + _left_open(chars[half:], ask)


def _all_left_open(ask):
    letters = _letters()
    return {c for k in range(0, len(letters), 1024) for c in _left_open(letters[k : k + 1024], ask)}


def _only_newer(left):
    assert len([c for c in left if ord(c) < 0x3000]) < 60  # all of them rare: no letter of a living script's everyday text
    assert not [c for c in left if unicodedata.ucd_3_2_0.category(c) != "Cn"]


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
    left = _all_left_open(lambda chars: _sentences(_take([w for c in chars for w in words(c)]), lang=lang))
    _only_newer(left - ({"Σ"} if lang == "en" else set()))


@built
def test_a_small_letter_after_a_hesitation():
    cased = [c for c in _letters() if c.lower() != c or c.upper() != c or c.isascii()]

    def ask(chars):
        return _sentences(_take([w for c in chars for w in ("so", "uh...", c + "b.")]))

    left = [c for k in range(0, len(cased), 512) for c in _left_open(cased[k : k + 512], ask)]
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
        assert S.sentences_from_words(words, end_t=end) == S._sentences_python(words, 1.6, end, "en")
    assert exact.sentences([a | {"i": 1}, b | {"i": 0}], 1.6, 1.0, "en") is None  # numbered otherwise, and Python looks them up
    assert S.sentences_from_words([a | {"i": 5}, b | {"i": 6}])[0]["w1"] == 6
    for wrong, error in (({"i": 0, "w": "a"}, KeyError), (a | {"w": 7}, TypeError), (a | {"t1": "1"}, TypeError)):
        with pytest.raises(error):
            S.sentences_from_words([wrong, b])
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


def _starts_python(pieces):
    """Where Python's words begin. Each keeps the fields of its first piece, so a number on every piece tells."""
    return [w["n"] for w in S.join_words([p | {"n": k} for k, p in enumerate(pieces)])]


def _joined(pieces):
    """Where the library's words begin, and Python's; the first is None where the library leaves them to Python."""
    return compiled(lambda: exact.word_starts(pieces)), _starts_python(pieces)


def _pairs(texts):
    """Each two texts beside each other, with nothing known about the space between them, and apart from the next two."""
    return [{"w": w, "t0": k, "t1": k + 1} | ({} if k % 2 else {"_space": True}) for k, w in enumerate(texts)]


LEFT = "l L’ l' qu Qu' JUSQU’ lorsqu lorſqu ſ' il' n s 's a A É É. é D D.C D. D.C. DC 1D.C 1.C D.CC 2 2,000 ² ٣ Ⅷ ½ a1 1a _ a_ - . 日 ǅ".split()
RIGHT = "-term -5 - -_ ‐a ‑é n't N’T, n't. n'té n't_ n' 's ’S. 'ſ 'll, 'l 're! 'rex 've 'd 'm 't '_ 'ici ' été 5 .C .C. .C., .C.,, .C.. .é .5".split()
RIGHT += ",000 ,000% ,000%. ,000., .5.5 .5. .5% .5%% ,٣ .² , . %".split()
RIGHT += ["", " ", " -term", "\x1c-term", "\u3000-term", "-term ", "-\n", "'s\n", ",000\n"]
glued = st.one_of(st.sampled_from(LEFT + RIGHT), st.text(st.sampled_from("lqusnt'’-.,%5²aAéÉ日_ \n"), max_size=5), spoken)


@st.composite
def recognised(draw):
    t, pieces = draw(st.sampled_from([0, 0.0, 3.25])), []
    for k in range(draw(st.integers(0, 24))):
        t0 = t + draw(st.sampled_from([0, 0, 0.0, 0.1, 0.3, 0.3000001, 1, -0.5]))
        t = t0 + draw(st.sampled_from([0.25, 1, 0.3, 0.0, -0.5]))
        pieces.append({"w": draw(glued), "t0": t0, "t1": t})
        extra = [{"_space": False}, {"_space": True}, {"_space": 0}, {"i": k + 7}, {"_probability": 0.5}, {"_probability": 1}]
        extra += [{"asr_t0": t0, "asr_t1": t + 1}, {"asr_t0": t0}, {"aligned": True}, {"aligned": False}, {"placed": "asr"}]
        extra += [{"unheard": True}, {"gap_t0": t0, "gap_t1": t}]
        for more in draw(st.lists(st.sampled_from(extra), max_size=2)):
            pieces[-1] |= more
    return pieces


@built
@settings(max_examples=400, deadline=None)
@given(recognised())
@example([])
def test_joined_words_are_pythons(pieces):
    same(*_joined(pieces))


@built
def test_any_two_pieces_join_as_in_python():
    pieces = _pairs([w for a in LEFT for b in RIGHT for w in (a, b)])
    got, want = _joined(pieces)
    same(got, want)
    assert len(LEFT) * len(RIGHT) + 200 < len(want) < len(pieces) - 200  # some join and some do not


@built
@pytest.mark.parametrize(
    "beside",
    [
        [("{}", "-a"), ("a", "-{}"), ("a", "{}-b"), ("a{}", "-b"), ("a", "{}b")],  # after a letter, and the space around it
        [("{}", "n't"), ("a", "n't{}"), ("a", "{}'t"), ("a", "n{}t"), ("a", "n'{}")],
        [("l'", "{}"), ("{}'", "a"), ("lor{}qu'", "a"), ("{}", "'en"), ("l", "'{}"), ("a", "{}")],
        [("a", "'s{}"), ("a", "'{}"), ("a", "'{}e"), ("a", "'r{}")],
        [("{}", ".5"), ("1", ".{}"), ("1", ",5{}"), ("1", ",5%{}")],
        [("{}", ".A"), ("A", ".{}"), ("A{}B", ".C"), ("A", ".B{}")],
    ],
)
def test_every_character_joins_as_in_python(beside):
    _only_newer(_all_left_open(lambda chars: _joined(_pairs([x.format(c) for c in chars for pair in beside for x in pair]))))


@built
def test_a_word_goes_on_until_pythons_longest_pause():
    for end, start in ((1.0, 1.3), (0.0, 0.3), (0.0, math.nextafter(0.3, 1)), (2, 2.3), (0.1, 0.4), (4.0, 1.0), (1, 2)):
        same(*_joined([{"w": "long", "t0": 0, "t1": end}, {"w": "-term", "t0": start, "t1": 9.0}]))
    # the second piece ends before the first one does, and the pause counts from the first
    first, second = {"w": "a", "t0": 0, "t1": 2}, {"w": "b", "t0": 1, "t1": 1.5, "_space": False}
    same(*_joined([first, second, {"w": "-c", "t0": 2.25, "t1": 3}]))


@built
def test_pieces_the_library_leaves_to_python(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    a, b = {"w": "long", "t0": 0.0, "t1": 1.0}, {"w": "-term", "t0": 1.0, "t1": 2.0}
    for pieces in (
        [a, b | {"_space": None}],  # known to be unknown, so a space in the text says nothing
        [a, b | {"w": " -term", "_space": None}],
        [a, b | {"t0": 1 << 53}],
        [a, b | {"t1": math.inf}],
        [a, b | {"w": "-term\ud800"}],
        [a, b | {"w": "-\u1c89"}],
        [{"w": "a", "t1": 1.0}, b | {"_space": True}],  # a time that Python does not need here
    ):
        assert exact.word_starts(pieces) is None
        assert S.join_words(pieces)
    assert exact.word_starts(iter([a, b])) is None
    for wrong, error in (({"w": "-b", "t1": 2.0}, KeyError), (b | {"w": 7}, AttributeError), (b | {"t0": "1"}, TypeError)):
        assert exact.word_starts([a, wrong]) is None
        with pytest.raises(error):
            S.join_words([a, wrong])


@built
def test_the_pieces_of_a_very_long_take():
    rng = random.Random(4)
    pieces = [{"w": rng.choice(LEFT + RIGHT), "t0": k * 0.5, "t1": k * 0.5 + 0.5} for k in range(30_000)]
    got, want = _joined(pieces)
    assert 1_000 < len(want) < 29_000
    same(got, want)
    same(*_joined([p | {"_space": False} for p in pieces]))
    same(*_joined([{"w": "日本 " * 100_000, "t0": 0, "t1": 1}, {"w": "-b", "t0": 1, "t1": 2}]))


class _Refuses:
    """A library whose calls all stop early."""

    @staticmethod
    def blood_last_trap_code():
        return 7

    def __getattr__(self, name):
        return lambda *_: 0


def _use_every_one():
    pieces = T.frame_pieces([(0.0, 1.0), (2.0, 3.0)], 30000 / 1001)
    words = [{"w": "größer", "t0": 0.8, "t1": 1.1}, {"w": "日本", "t0": 2.0, "t1": 2.5}]
    return pieces, T.words_in_pieces(words, pieces), S.sentences_from_words(_take(["Größer,", "uh...", "größer.", "日本"]))


def test_a_failed_call_falls_back_to_python(monkeypatch):
    want = _use_every_one()
    monkeypatch.setattr(native, "_load", lambda path: _Refuses())
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    assert _use_every_one() == want
    assert exact.to_output(want[0], 1.0) is None and exact.to_take(want[0], 1.0) is None
    assert exact.word_starts(_take(["a", "b"])) is None
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(native.RushesError, match="code 7"):
        T.frame_pieces([(0.0, 1.0)], 30)


def test_what_is_slower_through_the_library_stays_in_python(monkeypatch):
    """The call costs more than the whole answer does in Python, so these three move with their callers."""
    pieces = T._frame_pieces_python([(0.0, 1.0), (2.0, 3.0)], 30, "main")
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("loaded a library"))
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    assert (T.to_output(pieces, 2.5), T.to_output(pieces, 1.5), T.to_take(pieces, 1.5)) == (1.5, None, 2.5)
    assert len(S.join_words(_take(["long", "-term"]))) == 1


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
    assert native.differences == dict.fromkeys(("frame_pieces", "words_in_pieces", "sentences"), 0.0)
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
    from rushes.cache import fingerprint_modules

    names = fingerprint_modules("rushes.stages.cut")
    assert "rushes.timeline" in names and not [n for n in names if n.startswith("rushes.native")]
    assert "rushes.native.exact" not in fingerprint_modules("rushes.stages.transcribe")
