"""retakes: flag dropped takes, false starts, pure filler and editor talk. Deterministic first; an LLM only adds flags.

Invariants:
- Only confirmed English can trigger automatic take selection. Test: tests/test_keep_speech.py::test_keep_speech
- Model labels belong to the batch it read and are discarded on a terminal capacity failure. Test: tests/test_skills_kept.py::test_retakes_stop_keeps_only_rules
- Source previews use clip time while saved choices use recording time.
  Test: tests/test_script_takes.py::test_choice_event_and_conversation_use_the_same_attempt
- Keep complete comparisons even with a shared opening. Test: tests/test_protected_speech.py::test_complete_comparisons
- Flag the earlier of two matching takes as a retake. Test: tests/test_cut.py::test_retake_last_take_wins
- A measured instruction and the question before it stay. Test: tests/test_protected_speech.py::test_measure_is_not_editor_talk
- Flag a short unmarked aside immediately before editor talk as editor talk. Test: tests/test_retakes_split.py::test_a_short_aside_before_editor_talk_goes_with_it
- Preserve an existing filler flag when the next sentence addresses the editor. Test: tests/test_retakes_split.py::test_an_aside_already_flagged_keeps_its_own_flag_and_a_long_sentence_is_not_an_aside
- The labels a model added go to flags.json ``model`` and a decided event with the model choice (provider, model,
  seed, prompt digest). Test: tests/test_style_determinism.py::test_retake_labels_a_model_added_are_recorded_with_the_choice
"""

from __future__ import annotations

import re
from pathlib import Path

from .. import languages, protected_speech, script_takes, trims
from ..artifacts import read_artifact, write_artifact
from ..llm import LLMError, NoRoom, Provider, ask_json, halves
from ..pipeline import TAKE_EDITS, Ctx, StageFailed, stage
from ..trims import is_filler
from ..util import log, norm_words, restarts

LLM_LABELS = ("false_start", "tangent", "aside_to_editor", "filler")


ASIDE_WORDS = 2  # a sentence this short right before talk aimed at the editor ("Oops.", "Sorry, sorry.") is part of it


def flag_sentences(
    sents: list[dict], filler: set[str], editor: list[str], min_shared: int = 3, fragments: bool = False
) -> dict[int, list[str]]:
    """Per sentence id -> flags, after checking what the proposed restart would lose."""
    flags, pairs, _ = _proposals(sents, filler, editor, min_shared, fragments)
    protected_speech.protect(flags, sents, pairs)
    return flags


def _proposals(
    sents: list[dict], filler: set[str], editor: list[str], min_shared: int, fragments: bool
) -> tuple[dict[int, list[str]], list[list[int]], list[dict]]:
    """Return the two positions behind each proposed retake for comparison with the scripted takes.

    How the recogniser splits sentences must not change the edit: talk aimed at the editor takes a short sentence
    right before it with it ("Oops." then "Let me say that again."), a restart looks past those asides and past pure
    filler to the next two spoken sentences, and fillers at a sentence's start ("Um, long silences ...") do not hide
    the restart of its opening words."""
    ed = [re.compile(p, re.I) for p in editor]
    pairs, protected = [], []
    flags: dict[int, list[str]] = {s["id"]: [] for s in sents}
    words = [norm_words(s["text"]) for s in sents]
    for i, s in enumerate(sents):
        w = words[i]
        if not w or all(x in filler for x in w):
            flags[s["id"]].append("filler")
        if protected_speech.editor_match(s, ed, protected):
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
                pairs.append([i, j])
                break
    for i, s in enumerate(sents):
        w = words[i]
        if fragments and 0 < len(w) <= 3 and not re.search(r"[.?!]$", s["text"]) and i + 1 < len(sents):
            flags[s["id"]].append("fragment")
    return flags, pairs, protected


def script_file(ctx: Ctx) -> Path | None:
    """``retakes.script`` in the take folder (never outside it), or None when the key is empty."""
    name = str(ctx.p("retakes.script") or "")
    if not name:
        return None
    f = ctx.take / name
    if not f.resolve().is_relative_to(ctx.take.resolve()) or not f.is_file():
        raise StageFailed(
            f"retakes.script {name!r} is not a file in the take folder",
            kind="usage",
            fix="put the script (one line per text line) in the take folder, or set retakes.script to its name",
            detail="Add the script file to the project folder.",
        )
    return f


def _inputs(ctx: Ctx) -> list[Path]:
    """The transcript; with a script also the script, the voice (its level), the joined clips and the chosen takes."""
    out = [ctx.w("sentences.json"), ctx.w("transcribe.json")]
    if ctx.p("retakes.enabled", True) and (name := str(ctx.p("retakes.script") or "")):
        out += [
            ctx.take / name,
            ctx.w("words.json"),
            ctx.w("ingest.json"),
            ctx.w("voice.wav"),
            ctx.take / TAKE_EDITS.removeprefix("<take>/"),
        ]
    return out


def pick_takes(
    ctx: Ctx,
    script: Path,
    sents: list[dict],
    flags: dict[int, list[str]],
    pairs: list[list[int]] | None = None,
    protected: list[dict] | None = None,
) -> dict:
    """Choose a take per script line. Check all proposed removals before reporting rejected takes."""
    lines = script_takes.read_lines(script.read_text(encoding="utf-8-sig"))
    if not lines:
        raise StageFailed(
            f"retakes.script {script.name!r} has no lines",
            kind="usage",
            fix="write one line of the script per text line",
            detail="The script file is empty.",
        )
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    starts = {c["file"]: c["t0"] for c in ingest.get("clips") or []}
    from ..native.exact import pick  # noqa: PLC0415
    from ..native.retakes import match  # noqa: PLC0415

    args = (
        lines,
        read_artifact(ctx.w("words.json"), "words"),
        sents,
        ingest.get("clips"),
    )
    options = dict(
        mode=str(ctx.p("retakes.script_pick", "last")),
        takes=ctx.edits().get("takes"),
        env=trims.envelope_file(ctx.w("voice.wav"), 0.01) if ctx.w("voice.wav").exists() else None,
        lang=languages.base(languages.confirmed(ctx)),
    )

    def python() -> tuple[dict, dict]:
        plan = script_takes.match(*args, **options)
        script_takes.apply(flags, plan, defer_comparison=True)
        return plan, flags

    doc, updated = pick(
        "script_attempts", lambda: match(*args, **options, labels=flags, defer_comparison=True), python, strict=True
    )
    flags.update(updated)
    checks = protected_speech.protect(flags, sents, pairs or [], doc, native=True)
    if protected is not None:
        protected.extend(checks)
    retained = {row["line"]: set() for row in doc["lines"]}
    for check in checks:
        if "line" in check:
            retained[check["line"]].update(check["sids"])
    for row in doc["lines"]:
        if retained[row["line"]]:
            row["why"] += ". Kept another version because the words differ. Review the takes."
    for row in script_takes.table(doc):
        log(f"retakes: {row}")
    for row in doc["lines"]:
        takes = [{"t": a["t"], "clip": a["clip"]} for a in row["attempts"]]
        chosen = None if row["chosen"] is None else takes[row["chosen"]]
        kept = retained[row["line"]]
        rejected = [t for t, a in zip(takes, row["attempts"]) if t is not chosen and kept.isdisjoint(a["sids"])]
        candidates = [
            {
                "label": f"Take {i + 1}",
                "source": Path(a["clip"] or ingest["main"]).name,
                "start": max(0, a["t"] - starts.get(a["clip"], 0)),
                "duration": max(0, round(a["t1"] - a["t"], 3)),
                "score": a["score"],
                "evidence": "Complete line" if a["complete"] else f"Only {a['coverage']:.0%} of the line",
                "recommended": i == row["chosen"],
            }
            for i, a in enumerate(row["attempts"])
        ]
        ctx.events.decided(
            f"take of line {row['line']}",
            row["why"],
            chosen=chosen,
            rejected=rejected,
            confidence=1.0,
            candidates=candidates if len(candidates) > 1 else None,
        )
    if missing := [str(row["line"]) for row in doc["lines"] if row["chosen"] is None]:
        ctx.events.notice("warning", f"retakes: script line(s) {', '.join(missing)} never said in the recording")
    return doc


@stage(
    "retakes",
    version=3,
    edits=("takes",),
    reads=["retakes", "llm", "transcribe.language", "scan.secrets", "scan.pii", "scan.words"],
    inputs=_inputs,
    outputs=["work/flags.json"],
    needs=["work/sentences.json", "work/transcribe.json", "work/words.json", "work/ingest.json", "work/voice.wav"],
)
def retakes(ctx: Ctx) -> None:
    """Flag dropped takes, false starts, pure filler and editor talk. Record protected speech separately."""
    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    if not ctx.p("retakes.enabled", True) or languages.base(languages.confirmed(ctx)) != "en":
        write_artifact(ctx.w("flags.json"), "flags", {})
        log("retakes: skipped")
        return
    from ..native.exact import pick  # noqa: PLC0415
    from ..native.retakes import proposals  # noqa: PLC0415

    args = (
        sents,
        set(ctx.p("retakes.filler_words") or []),
        ctx.p("retakes.editor_phrases") or [],
        int(ctx.p("retakes.min_shared_words", 3)),
        bool(ctx.p("retakes.cut_fragments")),
    )
    flags, pairs, protected = pick("retake_flags", lambda: proposals(*args), lambda: _proposals(*args), strict=True)
    prov = Provider({**ctx.profile.section("llm"), "job": "retakes"})
    by_model: dict[str, list[str]] = {}  # the labels the model added (flags.json model): chosen_by model in the pack
    if (ctx.p("retakes.llm") or prov.cfg.get("routing")) and prov.enabled and sents:
        system = (
            "You label sentences from an unscripted recording. For each sentence id give zero or more labels from: "
            "false_start (abandoned sentence), tangent (off-topic aside the video is better without), aside_to_editor "
            "(talk about the recording itself), filler (no content). Most sentences get no label; when unsure, none. "
            'Reply with JSON only: {"<id>": ["label", ...]} listing only labelled ids.'
        )
        schema = {"type": "object", "additionalProperties": {"type": "array", "items": {"enum": list(LLM_LABELS)}}}
        decisions = []
        batches = [sents[k : k + 30] for k in range(0, len(sents), 30)]
        while batches:
            batch = batches.pop(0)
            ids = {str(s["id"]) for s in batch}
            smaller = halves(batch)
            user = "\n".join(f"{s['id']}: {s['text']}" for s in batch)
            try:
                r = ask_json(
                    prov,
                    system,
                    user,
                    schema,
                    check=lambda d, ids=ids: [f"unknown id {x}" for x in d if x not in ids],
                    splits=bool(smaller),
                )
            except NoRoom as e:
                if not smaller:
                    decisions.clear()
                    log(f"retakes: stopped ({e}); deterministic flags kept")
                    break
                batches[:0] = smaller  # each part carries the skills
                continue
            except LLMError as e:
                log(f"retakes: LLM batch skipped ({e}); deterministic flags kept")
                continue
            decisions.append((batch, r, prov.choice(system, user, schema)))
        for batch, reply, choice in decisions:
            added: dict[str, list[str]] = {}
            for sid, labs in reply.items():
                for lab in labs:
                    if lab not in flags[int(sid)]:
                        flags[int(sid)].append(lab)
                        added.setdefault(sid, []).append(lab)
            by_model |= added
            ctx.events.decided(
                f"retake labels (sentences {batch[0]['id']}-{batch[-1]['id']})",
                f"the model labelled {len(added)} of {len(batch)} sentences; the rules' flags are kept",
                chosen={"tier": "llm", "labels": added, **choice},
            )
    script = script_file(ctx)
    plan = None
    if script is not None:
        plan = pick_takes(ctx, script, sents, flags, pairs, protected)
    else:
        protected.extend(protected_speech.protect(flags, sents, pairs, native=True))
    out = {str(k): v for k, v in flags.items() if v}
    model = {k: kept for k, labs in by_model.items() if (kept := [x for x in labs if x in out.get(k, [])])}
    doc = {"flags": out} | ({"script": plan} if plan else {}) | ({"model": model} if model else {})
    if protected:
        doc["protected"] = protected
    write_artifact(ctx.w("flags.json"), "flags", doc)
    counts: dict[str, int] = {}
    for v in out.values():
        for f in v:
            counts[f] = counts.get(f, 0) + 1
    log(f"retakes: {len(out)} sentences flagged {counts}")
