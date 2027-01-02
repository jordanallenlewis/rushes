"""Pairs of invented English speech, labelled by what the speaker intended."""

from pathlib import Path

from rushes.profiles import load
from rushes.stages.retakes import flag_sentences

PAIRS = Path(__file__).with_name("fixtures") / "retake_pairs.tsv"
RETAKES = {"retake", "correction", "restart"}


# Rows the original shared-opening rule missed. Extra catches cannot hide lost ones.
MISSED_BEFORE = {9, 34, 35, 36, 40, 46, 49, 50, 51, 52}


def corpus():
    for line in PAIRS.read_text(encoding="utf-8").splitlines()[1:]:
        yield line.split("\t")


def test_retake_corpus():
    cfg = load("base", hardware="cpu").section("retakes")
    missed, lost = set(), []
    genuine = distinct = 0
    for row, (kind, first, second) in enumerate(corpus(), 2):
        sents = [{"id": 0, "text": first}, {"id": 1, "text": second}]
        flags = flag_sentences(sents, set(cfg["filler_words"]), cfg["editor_phrases"], cfg["min_shared_words"])
        if kind in RETAKES:
            genuine += 1
            if "retake" not in flags[0]:
                missed.add(row)
            assert not flags[1], second
        else:
            distinct += 1
            lost.extend(s["text"] for s in sents if flags[s["id"]])
    print(f"Genuine retakes removed {genuine - len(missed)}/{genuine}, statements wrongly removed {len(lost)}/{2 * distinct}")
    baseline = genuine - len(MISSED_BEFORE)
    retained = baseline - len(missed - MISSED_BEFORE)
    print(f"Previously caught retakes still removed {retained}/{baseline}")
    assert genuine >= 60 and distinct >= 40
    assert not lost, lost
    assert retained >= 0.95 * baseline, missed
    assert all(row not in missed for row, (kind, _, _) in enumerate(corpus(), 2) if kind == "correction")
