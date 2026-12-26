"""Large type (#1047): which words stand together, how large each is, where the lines break."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rushes.bigtype import words as W


def said(text: str, pause: dict[int, float] | None = None) -> list[W.Word]:
    out, t = [], 0.0
    for i, w in enumerate(text.split()):
        out.append(W.Word(i, t, t + 0.06 * len(w) + 0.05, w))
        t = out[-1].t1 + 0.03 + (pause or {}).get(i, 0.0)
    return out


def width(ln) -> float:  # noqa: ANN001
    return sum(0.45 * len(w.text) * W.SIZES[w.level] for w in ln) + 0.23 * (len(ln) - 1)


def lines(ws) -> list[str]:  # noqa: ANN001
    return [" ".join(w.text for w in ws if w.line == q) for q in range(ws[-1].line + 1)]


SENTENCES = [
    "The James Webb Space Telescope launched on Christmas Day after 25 years of work.",
    "We have 20 million people living near the coast of New York City today.",
    "It went from 3 percent to 1.5 degrees Celsius in only two years.",
]


def test_names_and_numbers_stay_together():
    kept = ["James Webb Space Telescope", "Christmas Day", "25 years", "20 million people", "New York City", "3 percent",
            "1.5 degrees Celsius", "two years"]  # fmt: skip
    for s in SENTENCES:
        groups = W.split_groups(said(s))
        set_ = [ln for g in groups for ln in lines(W.set_lines(W.levels(g, W.weights(g)), width, (9.0, 6.0), 1.0)[0])]
        for name in (k for k in kept if k in s):
            assert any(name in ln for ln in set_), (name, set_)


def test_a_fixed_phrase_is_not_torn():
    groups = W.split_groups(said("We even got to work a little bit on Saturday fixing our treadmill as well as we could."))
    texts = [" ".join(w.text for w in g) for g in groups]
    for phrase in ("a little bit", "as well"):
        assert any(phrase in t for t in texts), texts


def test_one_big_word():
    for s in SENTENCES:
        for g in W.split_groups(said(s)):
            assert sum(w.level == "big" for w in W.levels(g, W.weights(g))) <= 1


@given(
    st.lists(
        st.sampled_from("the a we never go 25 years New York records, broken. because it is".split()), min_size=1, max_size=40
    )
)
def test_every_word_once_in_order(texts):
    ws = said(" ".join(texts))
    groups = W.split_groups(ws)
    assert [w.i for g in groups for w in g] == [w.i for w in ws]
    for g in groups:
        laid, base = W.set_lines(W.levels(g, W.weights(g)), width, (9.0, 6.0), 1.0)
        assert [w.i for w in laid] == [w.i for w in g] and base > 0
        assert [w.line for w in laid] == sorted(w.line for w in laid)


def test_the_word_that_matters_is_the_big_one():
    for text, big in [("because that baseline is moving all the time.", "moving"), ("we don't go back to what it was.", "back"),
                      ("It was the hottest year on record.", "hottest"), ("That is 40 percent more than before.", "40")]:  # fmt: skip
        ws = said(text)
        assert next(w.text for w in W.levels(ws, W.weights(ws)) if w.level == "big") == big, text


def test_a_group_breaks_where_the_speaker_does():
    ws = said("when the water is warm the storm grows and nobody can stop it", {4: 0.6})
    assert [w.text for w in W.split_groups(ws)[0]] == ["when", "the", "water", "is", "warm"]


def test_halfway_never_parts_a_name():
    ws = said("we flew to New York City yesterday")
    assert W.halfway(ws) not in (4, 5)


def test_a_block_ends_without_a_comma():
    assert [w.text for w in W.shown(said("we don't know,"))] == ["we", "don\u2019t", "know"]


WHOLE = [
    ("Dr. Smith moved to St. Louis last year.", ["Dr. Smith", "St. Louis"]),
    ("Leonardo da Vinci never finished the Battle of Anghiari on that wall.", ["Leonardo da Vinci", "Battle of Anghiari"]),
    ("About two thirds of the Bank of America staff said no to it.", ["two thirds", "Bank of America"]),
    ("They moved there in nineteen ninety nine with one hundred and ten people.", ["nineteen ninety nine", "one hundred and ten"]),
    ("On July 4 1976 the Viking 1 lander was three point five hours late.", ["July 4 1976", "Viking 1", "three point five hours"]),
    ("The iPhone 15 Pro has version 17.2 on it and weighs 187 g.", ["iPhone 15 Pro", "version 17.2", "187 g"]),
    ("You have fifteen minutes to get from chapter 3 to page 12.", ["fifteen minutes", "chapter 3", "page 12"]),
    ("It costs twenty five dollars and fifty cents a month.", ["twenty five dollars", "fifty cents"]),
    ("The U.S. Army met J. R. Miller at the University of the West Indies.", ["U.S. Army", "J. R. Miller", "University of the West Indies"]),
    ("We grew twenty-five percent to 20-30 percent in No. 5 at 3 o'clock.", ["twenty-five percent", "20-30 percent", "No. 5", "3 o'clock"]),
    ("It costs 3 to 4 dollars and takes two and a half times as long.", ["3 to 4 dollars", "two and a half times"]),
    ("Das haben schon 25 Millionen Menschen in 5 Jahren zu 25 Prozent gesehen.", ["25 Millionen Menschen", "5 Jahren", "25 Prozent"]),
    ("Hace 10 años eran cinco 20 por ciento de todos.", ["10 años", "20 por ciento"]),
    ("The biggest storm in the twenty-first century came in 2020 an hour later.", ["twenty-first century"]),
    ("That is what van Gogh wrote about Alexander the Great in his letters.", ["van Gogh", "Alexander the Great"]),
]  # fmt: skip


def blocks(text: str) -> list[list[W.Word]]:
    ws = said(text)
    score = W.weights(ws, [False] * (len(ws) - 1) + [True])
    return [W.set_lines(W.levels(g, [score[w.i] for w in g]), width, (9.0, 6.0), 1.0)[0] for g in W.split_groups(ws)]


def test_names_and_numbers_of_every_kind_stay_on_one_line():
    for text, kept in WHOLE:
        rows = [ln for g in blocks(text) for ln in lines(g)]
        for name in kept:
            assert any(name in ln for ln in rows), (name, rows)


def test_a_name_or_a_spoken_number_has_one_size():
    """ "New York" small beside a large "City" reads as two things. Figures may be large before their unit."""
    for text, name in [("We look at the sky above New York City.", "New York City"), ("He was born in nineteen ninety nine.", "nineteen ninety nine"),
                       ("We met Mary Smith.", "Mary Smith"), ("We love van Gogh.", "van Gogh"),
                       ("It took two and a half hours.", "two and a half"), ("It grew 5 to 10 percent.", "5 to 10")]:  # fmt: skip
        ws = [w for g in blocks(text) for w in g]
        part = [w.level for w in ws if W.bare(w.text) in name.lower().split()]
        assert len(part) == len(name.split()) and set(part) == {"strong"}, (text, part)
    ws = [w for g in blocks("We raised $25 million for it.") for w in g]
    assert [w.level for w in ws if w.text in ("$25", "million")] == ["big", "plain"]


def test_the_big_word_is_two_to_three_times_the_rest():
    rest = [v for k, v in W.SIZES.items() if k != "big"]
    assert all(2 <= W.SIZES["big"] / v <= 3 for v in rest)


def test_the_word_that_is_set_against_another_is_the_big_one():
    for text, big in [("You can't fix what you can't see.", "see"), ("It is not about the money, it is about the people.", "people"),
                      ("We do not need more time, we need more courage.", "courage")]:  # fmt: skip
        ws = said(text)
        assert W.bare(next(w.text for w in W.levels(ws, W.weights(ws)) if w.level == "big")) == big, text


def test_a_sentence_has_one_big_word_unless_figures_ask_for_more():
    """However many blocks it takes: the most telling word of all, not one in each (#1047)."""
    from rushes.stages.spokentype import ALSO_BIG

    for text, want in [("We visited Paris in May, and never again, because the cheapest room costs 40 dollars and nobody told us.", ["40"]),
                       ("I think the important thing you can do is to start long before you are ready.", ["ready"])]:  # fmt: skip
        ws = said(text)
        score = W.weights(ws, [False] * (len(ws) - 1) + [True])
        groups = [(g, [score[w.i] for w in g]) for g in W.split_groups(ws)]
        top = max(W.leading(g, q) for g, q in groups)
        big = [
            w.text
            for g, q in groups
            for w in W.levels(g, q, big=W.leading(g, q) >= min(ALSO_BIG, top - 1e-9))
            if w.level == "big"
        ]
        assert len(groups) >= 2 and [W.bare(b) for b in big] == want, big


def test_a_name_has_no_middle_to_break_at():
    ws = said("New York City Hall")
    assert W.halfway(ws) == 0


def test_a_block_has_at_most_four_lines():
    for text in ["one two", "We looked at every single picture of the sky that they had ever sent us", "a b c d e f g h i j k l"]:
        ws = said(text)
        laid, _ = W.set_lines(W.levels(ws, W.weights(ws)), width, (2.0, 40.0), 1.0)  # narrow and high: many lines would fit
        assert laid[-1].line + 1 <= 4


def test_a_block_does_not_end_on_a_word_the_next_one_takes_away_at_once():
    ws = [W.Word(i, t, t + 0.1, w) for i, (w, t) in enumerate([("we", 0.0), ("saw", 0.3), ("that", 0.6), ("it", 1.0), ("and", 1.06),
          ("they", 1.4), ("said", 1.8), ("this", 2.2), ("was", 2.6), ("right", 3.0)])]  # fmt: skip
    ends = [g[-1].text for g in W.split_groups(ws)[:-1]]
    assert "it" not in ends


def test_compound_numbers_ending_in_one_keep_their_unit():
    for tens in "twenty thirty forty fifty sixty seventy eighty ninety".split():
        for unit in ("miles", "years", "percent"):
            phrase = f"{tens} one {unit}"
            assert any(phrase in ln for g in blocks(f"We drove {phrase} today.") for ln in lines(g))
    assert W.ties("one hundred and one miles".split()) == [True] * 4
    assert W.ties("one point one seconds".split()) == [True] * 3
    assert W.ties("the last one did".split()) == [False] * 3


def test_a_repeated_name_includes_its_and():
    for name in "Johnson Smith Brown Lee Baker Jones".split():
        for join in ("and", "&"):
            phrase = f"{name} {join} {name}"
            assert any(phrase in ln for g in blocks(f"She works at {phrase}.") for ln in lines(g))
            assert W.ties(f"{name} {join} {name}".split()) == [True, True]
    for pair in ("Pat and Kim", "London and Paris", "Rain and rain", "Wait, and Wait", "Wait. and Wait"):
        assert W.ties(pair.split()) == [False, False]
