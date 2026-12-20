"""retakes: flag dropped takes, false starts, pure filler and editor talk. Deterministic first; an LLM only adds flags.

Invariants:
- Flag the earlier of two matching takes as a retake. Test: tests/test_cut.py::test_retake_last_take_wins
- Flag a short unmarked aside immediately before editor talk as editor talk. Test: tests/test_retakes_split.py::test_a_short_aside_before_editor_talk_goes_with_it
- Preserve an existing filler flag when the next sentence addresses the editor. Test: tests/test_retakes_split.py::test_an_aside_already_flagged_keeps_its_own_flag_and_a_long_sentence_is_not_an_aside
"""

from __future__ import annotations

import re

from ..artifacts import read_artifact, write_artifact
from ..llm import LLMError, Provider, ask_json
from ..pipeline import Ctx, stage
from ..trims import is_filler
from ..util import log, norm_words, restarts

LLM_LABELS = ("false_start", "tangent", "aside_to_editor", "filler")


ASIDE_WORDS = 2  # a sentence this short right before talk aimed at the editor ("Oops.", "Sorry, sorry.") is part of it


def flag_sentences(
    sents: list[dict], filler: set[str], editor: list[str], min_shared: int = 3, fragments: bool = False
) -> dict[int, list[str]]:
    """Per sentence id -> flags. A sentence restarted by one of the next two with >= min_shared identical opening words is
    the dropped take ("last take wins").

    How the recogniser splits sentences must not change the edit: talk aimed at the editor takes a short sentence
    right before it with it ("Oops." then "Let me say that again."), a restart looks past those asides and past pure
    filler to the next two spoken sentences, and fillers at a sentence's start ("Um, long silences ...") do not hide
    the restart of its opening words."""
    ed = [re.compile(p, re.I) for p in editor]
    flags: dict[int, list[str]] = {s["id"]: [] for s in sents}
    words = [norm_words(s["text"]) for s in sents]
    for i, s in enumerate(sents):
        w = words[i]
        if not w or all(x in filler for x in w):
            flags[s["id"]].append("filler")
        if any(r.search(s["text"]) for r in ed):
            flags[s["id"]].append("editor")
            if i and 0 < len(words[i - 1]) <= ASIDE_WORDS and not flags[sents[i - 1]["id"]]:
                flags[sents[i - 1]["id"]].append("editor")

    def opening(w: list[str]) -> list[str]:
        k = 0
        while k < len(w) and w[k] in filler and (is_filler(w[k]) or w[k] == "so"):
            k += 1
        return w[k:]

    spoken = [i for i, s in enumerate(sents) if not {"editor", "filler"} & set(flags[s["id"]])]
    for n, i in enumerate(spoken):
        for j in spoken[n + 1 : n + 3]:
            if restarts(words[i], words[j], min_shared) or restarts(opening(words[i]), opening(words[j]), min_shared):
                flags[sents[i]["id"]].append("retake")
                break
    for i, s in enumerate(sents):
        w = words[i]
        if fragments and 0 < len(w) <= 3 and not re.search(r"[.?!]$", s["text"]) and i + 1 < len(sents):
            flags[s["id"]].append("fragment")
    return flags


@stage(
    "retakes",
    reads=["retakes", "llm", "scan.secrets", "scan.pii", "scan.words"],
    inputs=["work/sentences.json"],
    outputs=["work/flags.json"],
)
def retakes(ctx: Ctx) -> None:
    """Flag retakes (last take wins), false starts, pure-filler sentences and talk aimed at the editor."""
    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    if not ctx.p("retakes.enabled", True):
        write_artifact(ctx.w("flags.json"), "flags", {})
        log("retakes: disabled by profile")
        return
    flags = flag_sentences(
        sents,
        set(ctx.p("retakes.filler_words") or []),
        ctx.p("retakes.editor_phrases") or [],
        int(ctx.p("retakes.min_shared_words", 3)),
        bool(ctx.p("retakes.cut_fragments")),
    )
    prov = Provider(ctx.profile.section("llm"))
    if ctx.p("retakes.llm") and prov.enabled and sents:
        ids = {s["id"] for s in sents}
        system = (
            "You label sentences from an unscripted recording. For each sentence id give zero or more labels from: "
            "false_start (abandoned sentence), tangent (off-topic aside the video is better without), aside_to_editor "
            "(talk about the recording itself), filler (no content). Most sentences get no label; when unsure, none. "
            'Reply with JSON only: {"<id>": ["label", ...]} listing only labelled ids.'
        )
        schema = {"type": "object", "additionalProperties": {"type": "array", "items": {"enum": list(LLM_LABELS)}}}
        for k in range(0, len(sents), 30):
            batch = sents[k : k + 30]
            try:
                r = ask_json(
                    prov,
                    system,
                    "\n".join(f"{s['id']}: {s['text']}" for s in batch),
                    schema,
                    check=lambda d: [f"unknown id {x}" for x in d if not str(x).isdigit() or int(x) not in ids],
                )
                for sid, labs in r.items():
                    for lab in labs:
                        if lab not in flags[int(sid)]:
                            flags[int(sid)].append(lab)
            except LLMError as e:
                log(f"retakes: LLM batch skipped ({e}); deterministic flags kept")
    out = {str(k): v for k, v in flags.items() if v}
    write_artifact(ctx.w("flags.json"), "flags", out)
    counts: dict[str, int] = {}
    for v in out.values():
        for f in v:
            counts[f] = counts.get(f, 0) + 1
    log(f"retakes: {len(out)} sentences flagged {counts}")
