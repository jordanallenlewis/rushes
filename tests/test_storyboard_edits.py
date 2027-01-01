"""The storyboard as it is shown: proposal + edits, the same here and in the page (ui/tests/unit/storyboard.test.ts)."""

import json
import random
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes.contract import RushesError
from rushes.storyboard import board, edits

from .storyboard_look import profile, spoken

DATA = json.loads((Path(__file__).parent / "data/storyboard-edits.json").read_text(encoding="utf-8"))
DOC, WORDS = DATA["board"], DATA["words"]


def proposal():
    look = spoken()
    board.number_shots(look)
    prof = profile()
    units = board.units_of(look, prof)
    plan = board.Plan(order=[u["n"] for u in units if not u["flag"]], drop={u["n"]: "x" for u in units if u["flag"]})
    plan.drop[plan.order[1]] = "left out"
    doc = board.lay_out(look, units, plan, prof)
    return doc, edits.words_of(doc, {r["name"]: r["words"] for r in look["files"]})


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda c: c["name"])
def test_examples(case):
    assert edits.resolve(DOC, WORDS, case["entries"]) == case["expected"]


def test_returning_to_unchecked_footage_does_not_identify_a_speaker():
    part = {"id": "one"}
    doc = edits.pictured({"beats": [part], "left_out": []}, {"beats/one/seen": {"seen": {"kind": "filmed"}}})
    assert board.seen_text(doc["beats"][0]["seen"]) == "The picture has not been checked"


@pytest.mark.parametrize("case", DATA["edges"], ids=lambda c: c["name"])
def test_a_start_the_final_check_would_refuse_is_named(case):
    words = {k: v | case["unclean"].get(k, {}) for k, v in WORDS.items()}
    got = edits.resolve(DOC, words, case["entries"]).get("edges", [])
    assert [{"note": n, "text": edits.edge_text(n, words)} for n in got] == case["expected"]


def test_words_of_matches_a_scan_in_source_order():
    rng = random.Random(14)
    for i in range(1000):
        # Ties and points just inside and outside the 20 ms allowance, before rounding.
        grid = [edge + offset for edge in (1.0, 2.0) for offset in (-0.0201, -0.02, 0, 0.02, 0.0201)]
        pairs = [sorted(rng.choices(grid, k=2)) for _ in range(rng.randrange(13))]
        starts, ends = [a for a, b in pairs], [b for a, b in pairs]
        if i % 2:
            starts.sort()
        if i % 4 >= 2:
            ends.sort()
        rows = [{"w": rng.choice(["ah", "हाँ", "南", "هنا"]), "t0": a, "t1": b} for a, b in zip(starts, ends)]
        bad = {str(k): str(k) for k in range(0, len(rows), 2)}
        part = {"id": "p", "at": {"file": "f", "t0": 1.0, "t1": 2.0}, "heard": {"trims": []}}
        doc = {"beats": [part], "left_out": []} if i % 2 else {"beats": [], "left_out": [part]}
        got = edits.words_of(doc, {"f": rows}, {"f": {"starts": bad}})["p"]
        mine = [k for k, w in enumerate(rows) if w["t0"] >= 0.98 and w["t1"] <= 2.02]
        assert got["words"] == [[rows[k]["w"], edits.r3(starts[k]), edits.r3(ends[k])] for k in mine]
        assert got["before"] == max((edits.r3(t) for t in ends if t <= 1.02), default=None)
        assert got["after"] == min((edits.r3(t) for t in starts if t >= 1.98), default=None)
        assert got.get("no_start", []) == [[edits.r3(starts[k]), str(k)] for k in mine if str(k) in bad]


def test_no_edits_is_the_proposal():
    doc, words = proposal()
    got = edits.resolve(doc, words, {})
    assert [r["id"] for r in got["parts"] if r["keep"]] == [b["id"] for b in doc["beats"]]
    assert got["title"] == doc["title"] and not got["lost"]
    assert abs(got["seconds"] - doc["seconds"]) < 0.5 * len(doc["beats"])
    assert not any(r["moved"] or r["cut"] for r in got["parts"])


entry = st.one_of(
    st.tuples(st.just("keep"), st.booleans()),
    st.tuples(st.sampled_from(["start", "end", "rank"]), st.floats(0, 60, allow_nan=False)),
)


@settings(max_examples=60, deadline=None)
@given(st.lists(st.tuples(st.integers(0, 4), entry), max_size=12))
def test_any_edits_still_play(changes):
    parts = [*DOC["beats"], *DOC["left_out"]]
    entries = {}
    for i, (what, value) in changes:
        key = parts[i]["id"]
        field = {"start": "t0", "end": "t1"}.get(what, what)
        entries[f"order/{key}" if what == "rank" else f"beats/{key}/{what}"] = {field: value}
    got = edits.resolve(DOC, WORDS, entries)
    clock = 0.0
    for r in got["parts"]:
        assert r["s"] > 0 and all(a < b for a, b in r["spans"])
        assert r["from"] == pytest.approx(clock, abs=0.002)
        clock += r["s"] if r["keep"] else 0
    assert got["seconds"] == pytest.approx(clock, abs=0.002)
    assert [r["join"] for r in got["parts"] if r["keep"]][-1:] in ([], ["end"])


def op(entry, to):
    return {"set": [{"entry": entry, "to": to}]}


A, B = DOC["beats"][0], DOC["beats"][1]


@pytest.mark.parametrize(
    ("operation", "says"),
    [
        (op("beats/beat:nobody/keep", {"keep": False}), "not in the storyboard any more"),
        (op("order/beat:nobody", {"rank": 1}), "not in the storyboard any more"),
        (op("captions/2", {"text": "x"}), "does not belong"),
        (op("profile/sound.music", False), "does not belong"),
        (op(f"beats/{A['id']}", {"keep": False}), "does not belong"),
        (op(f"beats/{A['id']}/start", {"t0": 3, "keep": False}), "does not belong"),
        (op(f"beats/{A['id']}/start", {"t0": A["at"]["t0"] - 1}), "only be shortened"),
        (op(f"beats/{A['id']}/end", {"t1": A["at"]["t1"] + 1}), "only be shortened"),
        (op("title", "x" * 121), "120 characters"),
    ],
)
def test_refused(operation, says):
    with pytest.raises(RushesError) as e:
        edits.check(DOC, WORDS, operation)
    assert says in e.value.message and "beats/" not in e.value.message


def test_a_state_nobody_could_play_is_refused():
    gone = {f"beats/{b['id']}/keep": {"keep": False} for b in DOC["beats"]}
    with pytest.raises(RushesError, match="At least one part"):
        edits.check_result(DOC, WORDS, gone)
    edits.check_result(DOC, WORDS, dict(list(gone.items())[1:]))
    at = A["at"]
    with pytest.raises(RushesError, match="nothing of this part"):
        edits.check_result(DOC, WORDS, {f"beats/{A['id']}/start": {"t0": at["t1"]}})


def test_captions_follow_the_words():
    doc, words = proposal()
    caps = edits.captions_of(doc, words)
    for b in doc["beats"]:
        said = " ".join(c[2] for c in caps[b["id"]])
        assert said and all(len(c[2]) <= edits.CAPTION_CHARS + 12 for c in caps[b["id"]])
        assert all(len(c[3]) == len(c[2].split()) and c[3] == sorted(c[3]) for c in caps[b["id"]])  # one start per word
        assert all(b["at"]["t0"] - 0.03 <= c[0] < c[1] <= b["at"]["t1"] + 0.03 for c in caps[b["id"]])


def test_caption_language():
    def preview(tag, tokens, most=32):
        language = {"confirmed": tag}
        doc = {
            "made": {"languages": {"one": language}},
            "beats": [{"id": "a", "at": {"file": "one", "t0": 0, "t1": 3}, "heard": {"trims": []}}],
            "left_out": [],
        }
        words = edits.words_of(doc, {"one": [dict(t0=i / 2, t1=i / 2 + 0.45, **w) for i, w in enumerate(tokens)]})
        return edits.captions_of(doc, words, fits={"one": lambda s: len(s) <= most})["a"]

    assert preview("es", [{"w": "Muy"}, {"w": "fácil."}]) == [[0, 0.95, "Muy fácil.", [0, 0.5]]]
    assert preview("ar", [{"w": "موعدنا"}, {"w": "12:34"}]) == [[0, 0.95, "موعدنا 12:34", []]]
    assert preview("fr", [{"w": "Salut"}, {"w": "!", "sep": "\u202f"}]) == [[0, 0.95, "Salut\u202f!", []]]
    assert preview("ja", [{"w": "今日は晴れです。次は？", "cue": True}], 6) == [[0, 0.45, "今日は晴れで\nす。次は？", []]]
    assert preview("zh", [{"w": "看"}, {"w": "看"}]) == [[0, 0.95, "看看", []]]
