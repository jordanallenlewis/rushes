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
