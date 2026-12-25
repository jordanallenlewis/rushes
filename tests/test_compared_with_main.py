"""Random takes against what the cut did before it asked about words nobody may have said (#1019).

No sentence that played then may be missing now, unless the person said no to exactly that sentence, or it is the hint
Rushes gives the recogniser, written back (that one is listed with ``no_voice`` and can be brought back).

``tests/data/cut_before_questions.json`` holds what the older code played. It is written by this file, run on that code:
``PYTHONPATH=<checkout of 45e7c954>/src python -m tests.test_compared_with_main > tests/data/cut_before_questions.json``"""

from __future__ import annotations

import json
import random
import tempfile
from pathlib import Path
from unittest import mock

import numpy as np
import pytest

from rushes.pipeline import StageFailed
from rushes.stages.cut import build_edl
from rushes.trims import is_filler, norm

from .test_edges import _cut_ctx

BEFORE = Path(__file__).parent / "data" / "cut_before_questions.json"
TAKES, GROUPS = 240, 8
RATE = 16000
LINES = [
    "We are ready now.", "Thanks for watching.", "Hold the line.", "The first thing you need to know is that.",
    "That is all.", "And then we go to the", "So this is where we", "Check the valve on the left", "Here we go now",
    "Uh.", "Uh.", "So.", "Um", "Right.", "The", "up", "Yes.", "Where are we?", "Now we go up.", "it works", "We want more music.",
    "We want more music.", "Today we're here, and I'll show you what we do.", "Hello, and welcome.", "we use the data.",
    "So, uh, we use the, uh, data, and, uh, it's basically, uh, the same.",
]  # fmt: skip


def take(seed: int) -> dict:
    """A made-up take with the choices a person made on it. Plain ``random``: the same on every computer."""
    r = random.Random(seed)
    lines = [r.choice(LINES) for _ in range(r.randint(1, 6))]
    if r.random() < 0.2:
        lines = [*lines, "we use the data.", "we use the data.", "we use the data.", "we use the data.", "we use the"]
    spec, spans, t = [], [], r.choice([0.0, 0.3, 1.0, 1.0, 2.0, 4.0])
    for line in lines:
        step = r.choice([0.3, 0.4, 0.5])
        length = 0.02 if r.random() < 0.1 else round(step - r.choice([0.02, 0.05, 0.1]), 3)
        a = t
        for w in line.split():
            spec.append((w, round(t, 3), round(t + length, 3)))
            t += step
        spans.append((a, spec[-1][2]))
        t = spec[-1][2] + r.choice([-0.06, -0.02, 0.0, 0.05, 0.1, 0.1, 0.25, 0.45, 0.6, 1.0, 2.0, 5.0])
    duration = round(spec[-1][2] + r.choice([0.02, 0.1, 0.5, 1.5, 3.0, 8.0]), 2)
    loud = {
        "none": [],
        "all": [(0.0, duration)],
        "nearly": [(1.0, max(1.5, duration - 1.0))],
        "part": [(x := r.uniform(0, duration * 0.7), min(duration, x + r.uniform(1.5, 12.0)))],
        "line": [(max(0.0, spans[k][0] - 1.0), min(duration, spans[k][1] + 1.0)) for k in [r.randrange(len(spans))]],
    }[r.choice(["none", "all", "nearly", "part", "part", "part", "line", "line"])]
    heard = r.choice([None, [], "some", "some", "some", "some", "all"])
    if heard == "some":
        heard = [s for s in spans if r.random() < 0.5]
    elif heard == "all":
        heard = spans
    ids = range(len(lines))
    pick = lambda share: [k for k in ids if r.random() < share]  # noqa: E731
    said_no = r.choice([[], [], pick(0.4), pick(0.4), [len(lines) - 1], [0], list(ids)])
    return {
        "spec": spec, "duration": duration, "loud": loud, "heard": heard, "voiced": [s for s in spans if r.random() < 0.8],
        "no": said_no, "by_words": r.random() < 0.2, "keep": pick(0.3) if r.random() < 0.15 else [],
        "private": r.choice([[], [], [], [len(lines) - 1], pick(0.3)]), "retake": pick(0.3) if r.random() < 0.25 else [],
        "within": r.choice([0.0, 15.0, 15.0, 15.0]), "timing": r.choice(["aligned", "aligned", "asr"]),
    }  # fmt: skip


def played(seed: int, folder: Path) -> dict:
    """What the cut makes of a take: the sentences, the ones that play, and what a test asks about; ``edl`` None: it stopped."""
    import soundfile as sf

    c = take(seed)
    ctx = _cut_ctx(folder, c["spec"], c["voiced"], c["duration"])
    y, _ = sf.read(ctx.w("voice.wav"), dtype="float32")
    t = np.arange(len(y)) / RATE
    noise = 0.3 * np.random.default_rng(seed).standard_normal(len(y))
    y = 0.15 * y + sum((noise * ((t >= a) & (t < b)) for a, b in c["loud"]), np.zeros(len(y)))
    sf.write(ctx.w("voice.wav"), y.astype(np.float32), RATE)
    said = {"schema": "rushes.transcribe/1", "engine": "whisper.cpp", "timing": c["timing"]}
    ctx.w("transcribe.json").write_text(json.dumps(said), encoding="utf-8")
    ctx.profile.values["cut.end_complete_within_s"] = c["within"]
    sents = json.loads(ctx.w("sentences.json").read_text(encoding="utf-8"))["sentences"]
    words = json.loads(ctx.w("words.json").read_text(encoding="utf-8"))["words"]
    ids = {s["id"] for s in sents}
    no = sorted(ids & set(c["no"]) - set(c["keep"])) if len(c["no"]) < len(ids) else sorted(ids - set(c["keep"]))
    edits = {"schema": "rushes.edits/2", "keep": sorted(ids & set(c["keep"]))}
    if c["by_words"]:
        ws = [w for s in sents if s["id"] in no for w in words[s["w0"] : s["w1"] + 1]]
        edits["cut_words"] = [f"word:main:{round(w['t0'] * 1000)}-{round(w['t1'] * 1000)}" for w in ws]
    else:
        edits["cut"] = no
    (folder / "edits.json").write_text(json.dumps(edits), encoding="utf-8")
    flags = {str(k): ["retake"] for k in c["retake"] if k in ids}
    ctx.w("flags.json").write_text(json.dumps({"schema": "rushes.flags/1", "flags": flags}), encoding="utf-8")
    private = ids & set(c["private"])
    with (
        mock.patch("rushes.stages.cut.speech_spans", lambda _path: c["heard"]),
        mock.patch("rushes.voice_activity.speech_spans", lambda _path: c["heard"]),
    ):
        try:
            edl = build_edl(ctx, prohibit=private)
        except StageFailed as e:
            return {"sents": sents, "no": no, "private": private, "edl": None, "why": str(e), "plays": [], "words": words}
    trimmed = set(edl.get("trimmed_words") or [])

    def plays(s: dict) -> bool:
        """Every word of it that is not a hesitation is heard whole."""
        ws = [w for w in words[s["w0"] : s["w1"] + 1] if not is_filler(w["w"], "en")]
        at = lambda w: any(p["src0"] - 0.04 <= w["t0"] and w["t1"] <= p["src1"] + 0.04 for p in edl["pieces"])  # noqa: E731
        return bool(ws) and s["id"] in edl["kept_sentences"] and all(at(w) and w["i"] not in trimmed for w in ws)

    return {
        "sents": sents,
        "no": no,
        "private": private,
        "edl": edl,
        "words": words,
        "plays": [s["id"] for s in sents if plays(s)],
    }


def faults(seed: int, before: list[int] | None, now: dict) -> list[str]:
    """What is worse than before in take ``seed``: ``before`` is what played then (None: the run stopped)."""
    edl = now["edl"]
    if edl is None:
        return [f"{seed}: the run stops, and did not before: {now['why'][:90]}"] if before is not None else []
    hint = {int(k) for k, why in (edl.get("cut_reasons") or {}).items() if why == "no_voice"}
    hint |= {
        s["id"] for s in now["sents"] if any(w.startswith(f"dropped sentence {s['id']} (no_voice)") for w in edl["warnings"])
    }
    out = []
    if other := [s["text"] for s in now["sents"] if s["id"] in hint - set(now["no"]) and not _from_the_hint(s["text"])]:
        out.append(f"{seed}: {other} are called the hint")
    if lost := set(before or []) - set(now["plays"]) - set(now["no"]) - hint:
        out.append(f"{seed}: {sorted(lost)} played before")
    heard = lambda a, b: sum(max(0.0, min(b, p["src1"]) - max(a, p["src0"])) for p in edl["pieces"])  # noqa: E731
    if any(heard(s["t0"], s["t1"]) > 0.05 for s in now["sents"] if s["id"] in now["private"]):
        out.append(f"{seed}: a private sentence is heard")
    asked = [next(s for s in now["sents"] if s["id"] == u["sid"]) for u in edl.get("unsure") or []]
    said = lambda s: [w for w in now["words"][s["w0"] : s["w1"] + 1] if w["i"] not in (edl.get("trimmed_words") or [])]  # noqa: E731
    if ghosts := [s["id"] for s in asked if not any(heard(w["t0"], w["t1"]) >= 0.5 * (w["t1"] - w["t0"]) for w in said(s))]:
        out.append(f"{seed}: {ghosts} are asked about and do not play")
    return out


def _from_the_hint(text: str) -> bool:
    from rushes.primers import primers  # the older code has no such module

    said = {norm(w) for w in text.split()}
    return any(said <= {norm(w) for w in hint.split()} for hint in primers("en"))


@pytest.mark.parametrize("group", range(GROUPS))
def test_no_sentence_that_played_before_is_missing(tmp_path, group):
    before = json.loads(BEFORE.read_text(encoding="utf-8"))
    assert len(before) == TAKES
    wrong = []
    for seed in range(group, TAKES, GROUPS):
        (tmp_path / str(seed)).mkdir()
        wrong += faults(seed, before[seed], played(seed, tmp_path / str(seed)))
    assert not wrong


if __name__ == "__main__":
    import sys

    first, last = (int(x) for x in sys.argv[1:3]) if len(sys.argv) > 2 else (0, TAKES)
    rows = []
    for k in range(first, last):
        with tempfile.TemporaryDirectory() as d:
            got = played(k, Path(d))
        rows.append(got["plays"] if got["edl"] is not None else None)
    print(json.dumps(rows))
