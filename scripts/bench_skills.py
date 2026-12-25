"""Does a set of editing skills make better storyboards? A blind comparison on the local model (#870).

Every take gets two storyboards from the same recording, style and model: one with all skills and one without the
skills under test (default: those of agent-video-editor). The house rules are in both. The same model then reads the two
as A and B, without skills and without being told which is which, and once more with the places swapped. A storyboard
wins only when it is preferred in both places; anything else is a tie. The skills are worth keeping when they win more
takes than they lose.

Only a model on this computer is ever asked, one question at a time. With more than six takes the run stops at six when
all of them would take longer than ``--minutes``. Run it again with the same ``--out`` to go on where it stopped or to
add takes: what is finished is not asked again. The storyboards hold the recording's words: keep ``--out`` outside the
repository.

    python scripts/bench_skills.py TAKE:STYLE [TAKE:STYLE ...] --out DIR [--style-path DIR] [--minutes 60] [--frames]
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from rushes import llm, skill_guides
from rushes.profiles import Profile, load
from rushes.storyboard import board, propose

LEAST_TAKES = 6
SYSTEM = (
    "You compare two storyboards for the same recording, as an experienced video editor. Judge only what a viewer would see "
    "and hear: does the opening make a stranger stay, does every part earn its place, does the order carry the story, does "
    "the picture change for a reason, does the video end well. Longer or more detailed is not better. The order in which "
    'they are shown means nothing. Reply with JSON only: {"why": "one short sentence", "better": "A" or "B" or "same"}.'
)
SCHEMA = {
    "type": "object",
    "required": ["why", "better"],
    "properties": {"why": {"type": "string"}, "better": {"enum": ["A", "B", "same"]}},
    "additionalProperties": False,
}


@contextmanager
def without(names: tuple[str, ...]):
    """The jobs of ``rushes.skill_guides`` without these skills, for the length of the block."""
    jobs = skill_guides.JOBS
    skill_guides.JOBS = {job: tuple(n for n in skills if n not in names) for job, skills in jobs.items()}
    try:
        yield
    finally:
        skill_guides.JOBS = jobs


def on_this_computer(profile: Profile) -> tuple[Profile, dict]:
    """The profile with the detected local model as its only service, and that model's settings."""
    cfg = profile.section("llm")
    url, model, why = llm.detect_local({**cfg, "provider": "auto"})
    if not url or not llm.is_loopback(url):
        raise SystemExit(f"No local model to compare with ({why}). Start it and run this again: no other service is asked.")
    local = llm.local_cfg(cfg, url, model)
    only = {f"llm.{k}": local[k] for k in ("provider", "base_url", "api_key_env", "model")}
    return replace(profile, values=profile.values | only | {"llm.routing": {}}), local | {"routing": {}}


def for_the_judge(text: str) -> str:
    """The storyboard as a viewer would get it: without the questions and notes that only tell how it was made."""
    return re.split(r"\n(?:QUESTIONS FOR YOU|GOOD TO KNOW)\n", text)[0]


def judge(ask: Callable[[str], str], with_skills: str, without_skills: str) -> dict:
    """``ask(prompt)`` answers ``A``, ``B`` or ``same``. Both places, so a model that always picks one makes a tie."""

    def prompt(a: str, b: str) -> str:
        return f"STORYBOARD A\n{for_the_judge(a)}\n\nSTORYBOARD B\n{for_the_judge(b)}\n\nWhich one is the better video?"

    first = {"A": "with", "B": "without"}.get(ask(prompt(with_skills, without_skills)), "same")
    second = {"A": "without", "B": "with"}.get(ask(prompt(without_skills, with_skills)), "same")
    return {"first": first, "swapped": second, "winner": first if first == second and first != "same" else "tie"}


def summary(rows: list[dict]) -> dict:
    count = {k: sum(r["winner"] == k for r in rows) for k in ("with", "without", "tie")}
    return {**count, "takes": len(rows), "keep": count["with"] > count["without"]}


def facts(doc: dict, seconds: float) -> dict:
    made = doc.get("made") or {}
    return {
        "beats": len(doc.get("beats") or []),
        "calls": made.get("calls"),
        "refused": len(made.get("refused") or []),
        "by": made.get("by"),
        "seconds": round(seconds, 1),
    }


def storyboard(take: Path, prof: Profile, out: Path, names: tuple[str, ...], identity: dict) -> tuple[str, dict]:
    """The storyboard as text and its facts, kept in ``out`` so a stopped run never asks for it twice."""
    kept = out / "made.json"
    if kept.exists():
        doc = json.loads(kept.read_text())
        if doc.get("identity") == identity:
            return doc["text"], doc["facts"]
    t0 = time.monotonic()
    with without(names):
        doc = propose.Maker(take, prof, out).make()
    text, row = board.show(doc), facts(doc, time.monotonic() - t0)
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps({"identity": identity, "text": text, "facts": row}, ensure_ascii=False))
    return text, row


def run(takes: list[tuple[Path, Profile]], names: tuple[str, ...], out: Path, minutes: float) -> dict:
    path = out / "result.json"
    old = json.loads(path.read_text()) if path.exists() else {}
    identity = {
        "skills": list(names),
        "guidance": skill_guides.fingerprint("storyboard"),
        "versions": [skill_guides.short_form(name)[1] for name in names],
    }
    rows, note = old.get("rows", []) if all(old.get(k) == v for k, v in identity.items()) else [], None
    todo = [(t, p) for t, p in takes if (t.name, p.name) not in {(r["take"], r["profile"]) for r in rows}]
    total = len(rows) + len(todo)
    for take, prof in todo:
        if len(rows) >= LEAST_TAKES:
            each = sum(r[side]["seconds"] for r in rows for side in ("with", "without")) / len(rows)
            if each * total > minutes * 60:
                note = f"stopped after {len(rows)} of {total} takes: all would take {each * total / 60:.0f} minutes"
                break
        prof, local = on_this_computer(prof)
        folder = out / f"{take.name}-{prof.name}"
        with_skills, with_facts = storyboard(take, prof, folder / "with", (), identity)
        without_skills, without_facts = storyboard(take, prof, folder / "without", names, identity)
        row = {"take": take.name, "profile": prof.name, "model": local["model"], "with": with_facts, "without": without_facts}
        provider = llm.Provider(local)  # no job: the judge gets no skills, so it cannot favour their advice
        row |= judge(lambda p, model=provider: llm.ask_json(model, SYSTEM, p, SCHEMA)["better"], with_skills, without_skills)
        if not (with_facts["calls"] and without_facts["calls"]):
            row |= {"winner": "tie", "note": "a storyboard was made without the model"}  # rules alone say nothing here
        rows.append(row)
        print(f"{take.name}: {row['winner']} (first {row['first']}, swapped {row['swapped']})", flush=True)
        path.write_text(json.dumps({**identity, "rows": rows, **summary(rows)}, indent=2, ensure_ascii=False) + "\n")
    return {**identity, "rows": rows, **summary(rows), "note": note}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("takes", nargs="+", help="TAKE:STYLE")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--style-path", dest="profile_path", metavar="DIR", type=Path, action="append", default=[])
    ap.add_argument("--profile-path", type=Path, action="append", default=argparse.SUPPRESS, help=argparse.SUPPRESS)  # the name it had before
    ap.add_argument("--skills", nargs="+", default=list(skill_guides.UPSTREAM_VIDEO_EDITOR))
    ap.add_argument("--minutes", type=float, default=60.0)
    ap.add_argument("--frames", action="store_true", help="show the model stills too (llm.frames), for footage without speech")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    takes = []
    for item in args.takes:
        folder, _, profile = item.rpartition(":")
        prof = load(profile, args.profile_path)
        if args.frames:
            prof = replace(prof, values=prof.values | {"llm.frames": True})
        takes.append((Path(folder).resolve(), prof))
    result = run(takes, tuple(args.skills), args.out, args.minutes)
    (args.out / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k not in ("rows", "versions", "guidance")}, indent=2))
    if not result["keep"]:
        print("They did not win more takes than they lost: take them out of JOBS in src/rushes/skill_guides.py.")


if __name__ == "__main__":
    main()
