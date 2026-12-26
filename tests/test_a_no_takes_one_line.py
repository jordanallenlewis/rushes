"""A "no" to the first or the last line takes out that line only (#1019): the finished sentence beside it stays, whole, also
when the voice runs straight on, when word times overlap and when a word has no length. Titles and warnings say one thing."""

import random

import pytest

from rushes import edges

from . import test_compared_with_main as compared

LINES = [
    "We are ready now.", "Thanks for watching.", "Hold the line.", "That is all.", "Right.", "Yes.", "Where are we?",
    "Now we go up.", "We want more music.", "It works.", "Check the valve now.",
]  # fmt: skip


def _take(spec, duration, **more):
    """A take of lines, each ``[(word, start, end)]``, for ``test_compared_with_main.played``."""
    spans = [(line[0][1], line[-1][2]) for line in spec]
    return {
        "spec": [w for line in spec for w in line], "duration": duration, "loud": [], "heard": spans, "voiced": spans, "no": [],
        "by_words": False, "keep": [], "private": [], "retake": [], "within": 15.0, "timing": "aligned",
    } | more  # fmt: skip


def _line(text, t0, step=0.5, length=0.45):
    return [(w, round(t0 + step * k, 3), round(t0 + step * k + length, 3)) for k, w in enumerate(text.split())]


def _with_and_without(tmp_path, monkeypatch, take, no):
    out = []
    for name, ids in (("asked", []), ("no", no)):
        (tmp_path / name).mkdir(exist_ok=True)
        monkeypatch.setattr(compared, "take", lambda _seed, ids=ids: take | {"no": ids})
        out.append(compared.played(1, tmp_path / name))
    return out


RUNS_ON = [_line("Right.", 1.0), _line("We are ready now.", 4.35), _line("Thanks for watching.", 6.32)]
ASKS = [_line("Thanks for listening.", 1.0), _line("Where are we?", 3.0), _line("Check the valve now.", 4.45)]
NO_LENGTH = [_line("Check the valve now.", 2.0, 0.3, 0.0), _line("We want more music.", 2.9, 0.3, 0.0)]
LAST_NO_LENGTH = [
    _line("Hold the line.", 0.5, 0.3, 0.25),
    _line("Thanks for watching.", 2.0, 0.5, 0.0),
    _line("Now we go up.", 3.0),
]
OVERLAPS = [_line("Hold the line.", 1.0), _line("It works.", 2.38, 0.5, 0.0), _line("We go up now.", 5.0)]
ENDS_LATER = [
    _line("Where are we?", 2.0),
    [("Right.", 3.38, 3.78)],
    [("Yes.", 3.48, 3.73)],
    _line("We are ready now.", 3.48, 0.3, 0.2),
]
THAT = [_line("Right.", 1.0), _line("The first thing you need is that.", 4.0), _line("Hold the line.", 7.47)]


@pytest.mark.parametrize("by_words", [False, True], ids=["the line", "all its words"])
@pytest.mark.parametrize(
    ("spec", "no"),
    [(RUNS_ON, 2), (ASKS, 2), (THAT, 2), (NO_LENGTH, 0), (LAST_NO_LENGTH, 2), (OVERLAPS, 0), (ENDS_LATER, 3)],
    ids=[
        "runs straight on",
        "a question",
        "ends on that",
        "no length",
        "no length at the end",
        "overlaps",
        "a word before ends later",
    ],
)
def test_the_finished_sentence_beside_it_stays(tmp_path, monkeypatch, spec, no, by_words):
    if by_words and spec is ENDS_LATER:
        by_words = False  # single words are cut where the sound says (rushes.word_cuts), not at their written times
    take = _take(spec, spec[-1][-1][2] + 1.5, by_words=by_words)
    before, after = _with_and_without(tmp_path, monkeypatch, take, [no])
    assert before["edl"]["kept_sentences"] == list(range(len(spec)))
    assert after["edl"] is not None, after.get("why")
    assert after["edl"]["kept_sentences"] == [k for k in range(len(spec)) if k != no]
    if not by_words:
        assert set(before["plays"]) - {no} <= set(after["plays"])
    assert not any(w.startswith(("ending trimmed", "Cut repair: dropped")) for w in after["edl"]["warnings"])


def test_the_last_check_takes_the_ending_they_asked_for(tmp_path, monkeypatch):
    _, after = _with_and_without(tmp_path, monkeypatch, _take(RUNS_ON, 9.0), [2])
    assert after["edl"]["edges"]["override"]


@pytest.mark.parametrize("no", [0, 1])
@pytest.mark.parametrize("more", [False, True], ids=["alone", "with a line after them"])
def test_a_line_of_one_word_without_a_length_stays(tmp_path, monkeypatch, no, more):
    """Both words were written at one instant: the piece that is left was empty, and the run broke off."""
    spec = [_line("Yes.", 2.9, 0.3, 0.0), _line("Right.", 2.9, 0.3, 0.0), *([_line("That is all.", 5.9)] if more else [])]
    _, after = _with_and_without(tmp_path, monkeypatch, _take(spec, 9.0), [no])
    assert after["edl"] is not None, after.get("why")
    assert after["edl"]["kept_sentences"] == [k for k in range(len(spec)) if k != no]


def test_an_unfinished_line_before_it_is_still_no_ending(tmp_path, monkeypatch):
    """Without a full stop the edit goes back to the last finished sentence, as after any other cut."""
    spec = [_line("That is all.", 1.0), _line("And then we go to", 4.0), _line("The door is off.", 8.6)]
    _, after = _with_and_without(tmp_path, monkeypatch, _take(spec, 12.0), [2])
    assert after["edl"]["kept_sentences"] == [0]


@pytest.mark.parametrize("by_words", [False, True])
def test_a_no_to_the_first_line_is_no_ending_either(tmp_path, monkeypatch, by_words):
    """The recording ends in the middle of a line: the edit does not go back to the line that is out."""
    spec = [
        _line("Hello and welcome here.", 1.0),
        _line("Now we go up.", 4.2),
        _line("It works.", 6.3),
        _line("Hold the line.", 7.4),
    ]
    spec.append(_line("And then we go to the", 9.0))
    take = _take(spec, spec[-1][-1][2] + 0.02, by_words=by_words)
    _, after = _with_and_without(tmp_path, monkeypatch, take, [0])
    assert after["edl"] is not None, after.get("why")
    assert after["edl"]["kept_sentences"] == [1, 2, 3]


def _heard(edl, a, b):
    """Seconds of ``a``..``b`` that the edit plays."""
    return sum(max(0.0, min(b, p["src1"]) - max(a, p["src0"])) for p in edl["pieces"])


def test_what_a_person_took_out_goes_with_its_waits(tmp_path, monkeypatch):
    """Words of no length cover nothing of their line: the waits between them are part of it."""
    spec = [
        _line("Thanks for watching.", 0.0),
        _line("Hold the line.", 1.65, 0.3, 0.2),
        _line("Check the valve now.", 2.39, 0.4, 0.0),
    ]
    spec[1][-1] = ("line.", 2.25, 2.45)
    take = _take(spec, 3.69, loud=[(0.0, 3.69)], heard=[(0.0, 1.4)], timing="asr")
    before, after = _with_and_without(tmp_path, monkeypatch, take, [2])
    assert _heard(before["edl"], 2.45, 3.59) > 1.1
    assert after["edl"]["kept_sentences"] == [0, 1] and _heard(after["edl"], 2.45, 3.59) <= 1 / 30 + 1e-6


def test_a_short_word_does_not_grow_into_the_line_that_is_out(tmp_path, monkeypatch):
    """ "Yes." alone is shorter than ``cut.min_piece``, and the line after it starts before it is over."""
    spec = [_line("We want more music.", 4.0, 0.4, 0.35), [("Yes.", 7.55, 8.0)], [("Yes.", 8.1, 8.4)]]
    spec.append(_line("Check the valve on the left", 8.38, 0.4, 0.35))
    take = _take(spec, 14.28, loud=[(1.0, 13.28)], timing="asr", private=[0, 1])
    _, after = _with_and_without(tmp_path, monkeypatch, take, [3])
    assert after["edl"]["kept_sentences"] == [2] and _heard(after["edl"], 8.4, 10.8) <= 1 / 30 + 1e-6


def test_a_word_of_next_to_no_length_right_after_a_hesitation_keeps_its_line(tmp_path, monkeypatch):
    """The cut takes the "Uh." before "we use the data." out, and its end lies on the short first word of that line."""
    _, after = _with_and_without(tmp_path, monkeypatch, compared.take(410) | {"keep": []}, [0])
    assert after["edl"]["kept_sentences"] == [1, 2, 3, 4, 5] and 4 in after["edl"]["trimmed_words"]
    assert _heard(after["edl"], 7.1, 7.46) == 0  # and nothing of the hesitation


def test_a_lone_hesitation_beside_it_never_stops_the_run(tmp_path, monkeypatch):
    """There is no clean cut around the "uh" between two lines that are out: it goes, and the rest plays."""
    _, after = _with_and_without(tmp_path, monkeypatch, compared.take(271), [0])
    assert after["edl"] is not None, after.get("why")
    assert after["edl"]["kept_sentences"] == [3, 7]


# ------------------------------------------------------------------------------------------------ random takes
def _random(seed: int) -> dict:
    """Finished sentences only; their times touch, overlap a little or have no length."""
    r = random.Random(seed * 7 + 1)
    spec, t = [], r.choice([0.0, 0.3, 1.0, 2.0])
    for text in [r.choice(LINES) for _ in range(r.randint(2, 5))]:
        step, kind = r.choice([0.3, 0.4, 0.5]), r.random()
        length = 0.0 if kind < 0.15 else 0.02 if kind < 0.25 else step - r.choice([0.02, 0.05, 0.1])
        line = _line(text, t, step, length)
        if kind > 0.85:
            line[-1] = (line[-1][0], line[-1][1], round(line[-1][1] + step + 0.1, 3))  # its time runs into the next line
        spec.append(line)
        t = max(line[-1][1], line[-1][2] + r.choice([-0.15, -0.06, -0.02, 0.0, 0.0, 0.05, 0.1, 0.25, 0.45, 1.0, 3.0]))
    duration = max(w[2] for line in spec for w in line) + r.choice([0.3, 0.5, 1.5, 3.0])
    a = r.uniform(0, duration * 0.7)
    return _take(
        spec, round(duration, 2), loud=r.choice([[], [(0.0, duration)], [(a, min(duration, a + r.uniform(1.5, 8.0)))]]),
        heard=r.choice([None, [], [(line[0][1], line[-1][2]) for line in spec]]), timing=r.choice(["aligned", "asr"]),
        within=r.choice([0.0, 15.0, 15.0]),
    )  # fmt: skip


@pytest.mark.parametrize("group", range(6))
def test_no_finished_sentence_goes_with_the_first_or_the_last_line(tmp_path, monkeypatch, group):
    wrong = []
    for seed in range(group, 120, 6):
        take = _random(seed)
        folder = tmp_path / str(seed)
        folder.mkdir()
        for no in (0, -1):
            before, after = _with_and_without(folder, monkeypatch, take, [no % len({s["id"] for s in _ids(take)})])
            if before["edl"] is None:
                continue
            others = set(before["edl"]["kept_sentences"]) - set(after["no"])
            if after["edl"] is None:
                wrong += [f"{seed}, no to {after['no']}: the run stops ({after['why'][:80]})"] if others else []
            elif lost := others - set(after["edl"]["kept_sentences"]):
                wrong.append(f"{seed}, no to {after['no']}: {sorted(lost)} went too")
    assert not wrong


def _ids(take: dict) -> list[dict]:
    from rushes.stages.transcribe import sentences_from_words

    return sentences_from_words([{"w": w, "t0": a, "t1": b, "i": i} for i, (w, a, b) in enumerate(take["spec"])])


# ------------------------------------------------------------------------------------------------ what the warnings say
STAYS, KEPT = "the sound under them stays", "the rest of the recording is kept"


def test_a_no_to_every_line_says_one_thing(tmp_path, monkeypatch):
    """ "Their sound is out and the rest is kept" and "their sound stays" stood side by side."""
    said = set()
    for seed in range(60):
        folder = tmp_path / str(seed)
        folder.mkdir()
        take = _random(seed) | {"heard": []}
        monkeypatch.setattr(compared, "take", lambda _seed, take=take: take | {"no": list(range(99))})
        edl = compared.played(1, folder)["edl"]
        if edl is not None:
            both = tuple(any(text in w for w in edl["warnings"]) for text in (STAYS, KEPT))
            assert both != (True, True), seed
            said.add(both)
    assert {(True, False), (False, True)} <= said  # each of them is still said


def test_a_full_stop_is_no_ellipsis():
    assert edges.full_stop("that.") and edges.full_stop('we?"') and not edges.full_stop("and...") and not edges.full_stop("we")
