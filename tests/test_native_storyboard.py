"""Only proposals select compiled speech trims. The board and its checks stay independently callable."""

from __future__ import annotations

import json
import random
from copy import deepcopy

import pytest

from rushes import native
from rushes.cache import fingerprint_modules
from rushes.native import exact
from rushes.storyboard import board, propose
from tests.native_decisions import built, modes, same
from tests.storyboard_look import TEXT, profile, row, shot, spoken, words_of


def _read(rng, case):
    sentences = TEXT + [
        "Um, we started, we started on the broken keel.",
        "We saw the sails, and the sails came down.",
        "It is not, it is not the same.",
        "The café was closed — but we stayed anyway.",
        "Le bateau flotte à nouveau, malgré la pluie.",
        "El barco volvió al puerto ayer.",
        "港に戻りました。 波は穏やかでした。",
        "نعود إلى الميناء في المساء.",
    ]
    files = []
    for k in range(1 + (case % 5 == 0)):
        fps = (24.0, 25.0, 30000 / 1001, 24000 / 1001, 60.0)[case % 5]
        lines = rng.choices(sentences, k=rng.randrange(1, 9))
        if case % 19 == 0:
            lines = ["Hello."]
        words = words_of(lines, rng.choice([0.25, 0.35, 0.48, 0.5]), rng.choice([0, 0.35, 0.600, 1.6]))
        for i, w in enumerate(words):
            if case % 3:
                for key in ("t0", "t1"):
                    w[key] = round(w[key] * fps) / fps
            if case % 11 == 0 and not i:
                w["word_under_filler"] = True
        end = words[-1]["t1"] + 0.5
        cuts = sorted({0.0, end, *(rng.choice(words)["t0"] for _ in range(case % 5))})
        lang = rng.choice(["es", "fr", "ja", "ar", None]) if case % 7 == 0 else "en"
        files.append(
            row(
                f"film{k}.mp4",
                "talk",
                words,
                [shot(a, b) for a, b in zip(cuts, cuts[1:])],
                end,
                language=lang,
                width=1080 if case % 2 else 1920,
                height=1920 if case % 2 else 1080,
            )
        )
    look = {"files": files, "library": []}
    board.number_shots(look)
    return look


def _reference_split(words, idx, edges, max_pause, norm):
    """Score each cut by playing both parts separately, including their original rounding."""
    length = board._played(words, idx, max_pause)[0]
    best = None
    for k in range(1, len(idx)):
        left, right = words[idx[k - 1]], words[idx[k]]
        a, b = (board._played(words, part, max_pause)[0] for part in (idx[:k], idx[k:]))
        if min(a, b) < board.UNIT_MIN_S or (k + 1 < len(idx) and norm(left["w"]) in board._TIE):
            continue
        turn = norm(right["w"]) in board._TURN
        clause = bool(board._CLAUSE.search(left["w"]))
        gap = right["t0"] - left["t1"]
        if not (clause or turn or gap >= 0.35) and length <= board.BEAT_GOOD_S:
            continue
        picture = any(left["t1"] - 0.4 <= edge <= right["t0"] + 0.4 for edge in edges)
        score = 1.2 * clause + min(gap, 0.8) + 0.7 * turn - 1.2 * abs(a - b) / length + 0.8 * picture
        if best is None or score > best[0]:
            best = score, k, picture
    if best is None or (length <= board.UNIT_S and not best[2]):
        return [idx]
    return [unit for part in (idx[: best[1]], idx[best[1] :]) for unit in _reference_split(words, part, edges, max_pause, norm)]


@built
def test_storyboard_units_and_document_bytes(monkeypatch):
    rng = random.Random(27384)
    prof = profile(**{"cut.fillers": "remove", "cut.repeats": "remove", "cut.false_starts": "remove"})
    calls = []
    kernel = exact.trim_candidates

    def counted(*args, **kwargs):
        result = kernel(*args, **kwargs)
        assert result is not None
        calls.append(len(result))
        return result

    monkeypatch.setattr(exact, "trim_candidates", counted)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for case in range(610):
        look = _read(rng, case)
        before = len(calls)
        with monkeypatch.context() as reference:
            reference.setattr(board, "_split", _reference_split)
            want = board.units_of(look, prof)
        assert len(calls) == before
        got = board.units_of(look, prof, _propose=True)
        assert len(calls) - before == (0 if case % 7 == 0 else len(look["files"]))
        same(got, want)

        def doc(units, look=look):
            return board.lay_out(look, units, propose.rules_plan(look, units, prof), prof)

        a, b = doc(got), doc(want)
        same(a, b)
        assert json.dumps(a, ensure_ascii=False).encode() == json.dumps(b, ensure_ascii=False).encode()
        assert board.show(a) == board.show(b)
    assert len(calls) >= 500
    assert board.units_of({"files": []}, prof, _propose=True) == []
    look = spoken()
    board.number_shots(look)
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    monkeypatch.delitem(native.differences, "storyboard_trims", raising=False)
    same(board.units_of(look, prof, _propose=True), board.units_of(look, prof))
    assert native.differences["storyboard_trims"] == 0


@pytest.mark.parametrize("change", ["none", "words", "shots", "first_picture", "cut", "profile", "plan"])
def test_only_unchanged_sketches_share_work(tmp_path, monkeypatch, change):
    look = spoken()
    r = look["files"][0]
    r["kind"] = "video"
    if change == "first_picture":
        r["shots"].clear()
    maker = propose.Maker(tmp_path, profile(), tmp_path / "out", threads=1)
    counts = {"units_of": 0, "lay_out": 0}
    for name in counts:
        original_call = getattr(board, name)

        def counted(*args, function=original_call, key=name, **kwargs):
            counts[key] += 1
            if change == "first_picture" and key == "lay_out":
                expected = None if counts[key] == 1 else 1
                assert all(u["shot"] == expected for u in args[1])
            return function(*args, **kwargs)

        monkeypatch.setattr(board, name, counted)
    events = []

    def tell(kind, **data):
        if kind == "sketch":
            events.append(data["board"])
            data["board"]["beats"][0]["title"] = "preview only"

    def read(on_words):
        maker.reader.rows = look["files"]
        on_words()
        if change == "shots":
            r["shots"][0]["shows"] = "the deck"
        if change == "first_picture":
            r["shots"].append(shot(0.0, r["duration"]))
        if change == "cut":
            r["shots"] = [shot(0.0, 3.0), shot(3.0, r["duration"])]
        if change == "words":
            r["words"][0]["w"] = "Goodbye"
        if change == "profile":
            maker.prof.values["cut.max_pause"] = 0.15
        maker.reader.seconds["read"] = 0.0
        return look

    maker.tell = tell
    maker.reader.read = read
    if change == "plan":
        original = propose.rules_plan

        def plan(*args, **kw):
            value = original(*args, **kw)
            value.title = "A new title" if events else ""
            return value

        monkeypatch.setattr(propose, "rules_plan", plan)
    result = maker.make(model=False, improve=False)
    assert len(events) == 2 and events[0] is not events[1]
    assert result["beats"][0]["title"] != "preview only"
    assert counts == {"units_of": 1 + int(change in ("words", "cut", "profile")), "lay_out": 1 + int(change != "none")}
    if change == "plan":
        assert result["title"] == "A new title"
    if change == "words":
        assert result["beats"][0]["heard"]["text"].startswith("Goodbye")


def test_board_reference_and_modes(monkeypatch):
    look, prof = spoken(), profile(**{"cut.fillers": "remove"})
    board.number_shots(look)
    modes(monkeypatch, "storyboard_trims", lambda: exact.trim_candidates(look["files"][0]["words"]))
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda *_: pytest.fail("the reference loaded Blood"))
    units = board.units_of(deepcopy(look), prof)
    assert units and "rushes.native.exact" not in fingerprint_modules("rushes.storyboard.board")
