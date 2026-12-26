"""Which of two ways to make a storyboard is the better one? The same recordings, two storyboards each, compared blind.

``rushes storyboard make FOLDER --json > FOLDER.json`` writes a storyboard; do it per recording with each version of Rushes,
each on its own copy, in two folders under the same names. The recording stays beside its storyboard: what may leave this
computer is checked against it, as in Rushes itself. This shows every pair to several judges, in both orders, never saying which is which. The judges
are asked other questions than the ones Rushes asks itself (``rushes.storyboard.judge``), one of them knows everything that
was said in the recordings, and ``--model`` can name models that
did not make the storyboards. A pair is won by more than half of all answers with at least two more than the other side.

A ``pictures.json`` beside a recording, {file name: what is really on it}, is what the judges read over a beat. Without it they
take a wrong slide for the right one, because all they have is its name.

The storyboards hold the recordings' words: keep them outside the repository.

    python scripts/bench_storyboard_pairs.py OLD_DIR NEW_DIR --set llm.provider=PROVIDER [--model NAME ...] [--out FILE]
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from math import comb
from pathlib import Path

from rushes import llm
from rushes.disclosure import bound
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.storyboard.judge import watched

SYSTEM = "You have watched two finished videos. You say honestly which one is better, and you have no stake in it. Answer with JSON only."
JUDGES = {
    "friend": "You will send one of these to a friend who does not know the subject, and your name is on it. Which one do you send?",
    "owner": "You are the person who was filmed, and you know everything you recorded. Which one tells it truly, shows you well and "
    "leaves out nothing that matters?",
    "editor": "You cut videos for a living and must sign one of these off. Which one has the better beginning, order, tightness and end?",
}
TASK = """{who}
{recorded}
FIRST
{a}

SECOND
{b}

Read both to the end before you decide. Small differences are allowed to be small: then say "equal".
- reason: at most 25 words, naming what decided it.
- pick: "first", "second" or "equal"."""
SCHEMA = {
    "type": "object",
    "properties": {"reason": {"type": "string", "maxLength": 300}, "pick": {"enum": ["first", "second", "equal"]}},
    "required": ["reason", "pick"],
    "additionalProperties": False,
}


def both(old: Path, new: Path) -> tuple[dict[str, tuple[dict, dict]], list[str]]:
    """Name -> the two storyboards, and the names where one of them is missing or failed."""
    names = sorted({x.stem for x in old.glob("*.json")} | {x.stem for x in new.glob("*.json")})
    got = {n: (board(old / f"{n}.json"), board(new / f"{n}.json")) for n in names}
    return {n: (a, b) for n, (a, b) in got.items() if a and b}, [n for n, (a, b) in got.items() if not (a and b)]


def truly(doc: dict, folder: Path) -> dict:
    """The storyboard with what its pictures really show."""
    try:
        known = json.loads((folder / "pictures.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return doc
    doc = json.loads(json.dumps(doc))
    for b in doc["beats"]:
        for s in (b["seen"], b["seen"].get("until_then") or {}, *b["seen"].get("more", [])):
            if s.get("file") in known:
                s["shows"] = known[s["file"]]
    return doc


def recorded(docs: tuple[dict, ...]) -> str:
    """Everything that was said, in the order it was recorded, out of what plays and what was left out of one storyboard."""
    rows = {
        (b["at"]["file"], b["at"]["t0"]): b["heard"]["text"]
        for b in [*docs[0]["beats"], *docs[0]["left_out"]]
        if not b.get("again")
    }
    return "\n".join(text for _, text in sorted(rows.items()) if text)


def board(path: Path) -> dict | None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return doc.get("data", doc) if "ok" not in doc or doc["ok"] else None
    except (OSError, ValueError):
        return None


def ask(ctx: Ctx, cfg: dict, model: str, who: str, old: str, new: str, said: str, flip: bool) -> tuple[int | None, str]:
    """1: the new one, -1: the old one, 0: equal, None: no answer; with the reason."""
    a, b = (new, old) if flip else (old, new)
    told = f"\nEverything that was said in the recordings:\n{said}\n" if who == "owner" and said else ""
    user = TASK.format(who=JUDGES[who], recorded=told, a=a, b=b)
    with bound(ctx):
        got = llm.ask_tiers(
            {**cfg, "model": model or cfg.get("model", ""), "max_tokens": 200}, SYSTEM, user, SCHEMA, label="pair"
        )
    if not got.data:
        return None, got.why
    if got.data["pick"] == "equal":
        return 0, got.data["reason"]
    return (1 if (got.data["pick"] == "first") == flip else -1), got.data["reason"]


def verdict(votes: list[int | None]) -> str:
    if None in votes:
        return "?"
    n = Counter(votes)
    side = 1 if n[1] > n[-1] else -1
    return {1: "new", -1: "old"}[side] if n[side] > len(votes) / 2 and n[side] - n[-side] >= 2 else "tie"


def chance(wins: int, losses: int) -> float:
    """How likely at least this many wins are when both were equally good (a sign test over the decided pairs)."""
    n = wins + losses
    return sum(comb(n, k) for k in range(wins, n + 1)) / 2**n if n else 1.0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("old", type=Path)
    p.add_argument("new", type=Path)
    p.add_argument("--profile", default="talking-head")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--model", action="append", default=[], help="a model that judges; several times for several")
    p.add_argument("--at-once", type=int, default=4)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    prof = load(args.profile, overrides=args.set)
    cfg = prof.section("llm")
    pairs, missing = both(args.old, args.new)
    jobs = [(n, m, who, flip) for n in pairs for m in args.model or [""] for who in JUDGES for flip in (False, True)]
    shown = {n: (*(watched(truly(d, args.new / n)) for d in docs), recorded(docs)) for n, docs in pairs.items()}
    of = {
        n: Ctx(args.new / n, args.new / n / "_rushes" / prof.name / "work/storyboard", prof, apply_take_profile=False)
        for n in pairs
    }
    with ThreadPoolExecutor(args.at_once) as pool:
        got = list(pool.map(lambda j: ask(of[j[0]], cfg, j[1], j[2], *shown[j[0]], j[3]), jobs))
    rows = []
    for n in pairs:
        mine = [(job, vote, why) for job, (vote, why) in zip(jobs, got) if job[0] == n]
        votes = [v for _, v, _ in mine]
        said = [{"model": j[1], "judge": j[2], "new_first": j[3], "vote": v, "reason": w} for j, v, w in mine]
        rows.append(
            {
                "take": n,
                "won": verdict(votes),
                "new": votes.count(1),
                "old": votes.count(-1),
                "equal": votes.count(0),
                "said": said,
            }
        )
        none = f"  no answer {votes.count(None)}: {next(w for _, v, w in mine if v is None)[:160]}" if None in votes else ""
        print(f"{n:<20} {rows[-1]['won']:<4} new {votes.count(1):>2}  old {votes.count(-1):>2}  equal {votes.count(0):>2}{none}")
    won = Counter(r["won"] for r in rows)
    print(
        f"\n{len(rows)} pairs: new {won['new']}, old {won['old']}, tie {won['tie']}, no answer {won['?']}; by chance alone p = {chance(won['new'], won['old']):.3f}"
    )
    print(
        f"single answers: new {sum(r['new'] for r in rows)}, old {sum(r['old'] for r in rows)}, equal {sum(r['equal'] for r in rows)}"
    )
    for m in args.model or [""]:
        by = Counter(s["vote"] for r in rows for s in r["said"] if s["model"] == m)
        print(f"  judged by {m or 'the default model'}: new {by[1]}, old {by[-1]}, equal {by[0]}, no answer {by[None]}")
    for k, side in enumerate(("old", "new")):
        made = [docs[k]["made"] for docs in pairs.values()]
        calls = sorted(m.get("calls") or 0 for m in made)
        who = ", ".join(sorted({str(m["by"]) for m in made}))
        print(f"  {side} made by {who or 'nobody'}, {calls[0] if calls else 0} to {calls[-1] if calls else 0} questions each")
    if missing:
        print(f"not compared, because one of the two is missing or failed: {', '.join(missing)}")
    if args.out:
        args.out.write_text(json.dumps({"rows": rows, "won": dict(won)}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
