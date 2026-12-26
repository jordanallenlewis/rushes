#!/usr/bin/env python3
"""Does a new version of Rushes make better storyboards or better thumbnails than an old one?

Both versions work on the same recordings: ten in five kinds (interview, screen recording, vlog, talk, product), made by
script or in the public domain. Fresh judges then compare the results blind and in both orders, and say why in one
sentence. The judges are checked too: they also get pairs with a deliberately worse side, and when they miss those there
is no verdict. A page shows both sides beside each other, so that you can vote as well.

    python scripts/taste_bench.py storyboards OLD NEW     OLD and NEW: a folder with the source, or a commit or branch
    python scripts/taste_bench.py thumbnails OLD NEW
    python scripts/taste_bench.py recordings              the recordings and where they come from
    python scripts/taste_bench.py count RUN VOTES...      who won by the votes from the page

Stopped half way? The same command goes on where it was. Guide: docs/how-to/taste-bench.md
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import secrets
import shlex
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path

from taste import count, page, pool, recordings, versions, views
from taste import judge as judging

from rushes import examples, profiles
from rushes.cache import atomic_write, file_lock
from rushes.contract import RushesError
from rushes.util import user_cache_dir

KNOWN_LEAST = 5  # pairs with a known answer, however few recordings there are
TWICE = 2  # pairs of one thing with itself: nobody may win
RIGHT_LEAST = 0.8  # of the worse sides a judge has to find, and it may never prefer one
NO_VERDICT = 3  # exit code: everything was made, but nobody able to judge was there


def some(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


@contextmanager
def alone(folder: Path) -> Generator[None]:
    """Only one start at a time writes into a folder; the other one says that it waits."""
    told = threading.Timer(1.0, say, [f"another start is at work in {folder}; waiting until it is done"])
    told.daemon = True
    told.start()
    try:
        with file_lock(folder / ".lock"):
            told.cancel()
            yield
    finally:
        told.cancel()


# --------------------------------------------------------------------------------------------------------------- pairs
def real_pairs(what: str, made: list[dict], kept: Path) -> list[dict]:
    """One pair per recording. ``settled``: there is nothing to look at, and why."""
    pairs = []
    for row in made:
        rec = row["recording"]
        pair = {
            "id": rec.id,
            "kind": rec.kind,
            "about": rec.about,
            "credit": rec.credit,
            "told": rec.id,
            "known": None,
            "expect": None,
            "settled": None,
        }
        pair |= {f"made_{k}": {x: row[k].get(x) for x in ("ok", "seconds", "by", "error")} for k in ("new", "old")}
        broken = {k: (row[k]["error"], row[k]["lost"]) for k in ("new", "old") if not row[k]["ok"]}
        sides: dict[str, views.Side] = {}
        for k in ("new", "old"):
            try:
                pair[k] = None
                if row[k]["ok"]:
                    pair[k] = sides[k] = views.side(what, row[k], row["take"], kept)
            except views.Unknown as e:
                pair[k], broken[k] = None, (str(e), False)
        by = {k: row[k]["by"] for k in ("new", "old")}
        if len(broken) == 2:
            pair |= {"settled": f"neither made something that can be shown: {broken['new'][0]}", "outcome": None}
        elif broken:
            ((k, (error, lost)),) = broken.items()
            other = "old" if k == "new" else "new"
            if lost:
                pair |= {"settled": f"{{{k}}} made nothing: {error}", "outcome": other}
            else:  # that is about this command or this computer, not about taste
                pair |= {"settled": f"not counted, {{{k}}} could not be shown: {error}", "outcome": None}
        elif what == "storyboards" and by["new"] != by["old"] and "rules" in by.values():
            k = "new" if by["new"] == "rules" else "old"
            pair |= {"settled": f"not counted, {{{k}}} was made without the model; start again when it is there", "outcome": None}
        elif views.same(sides["new"], sides["old"]):
            pair |= {"settled": "both made exactly the same", "outcome": "same"}
        if pair["settled"]:
            pair["why"] = pair["settled"][:1].upper() + pair["settled"][1:] + "."
        pairs.append(pair)
    return pairs


def known_pairs(what: str, pairs: list[dict], seed: int) -> list[dict]:
    """Pairs whose answer is known: something a version made beside a spoiled copy, and beside itself. Which version is
    left to chance: two of them are on the page, and a side seen twice must not tell which one it is."""
    rng = random.Random(seed)
    there = [(p, rng.choice([k for k in ("new", "old") if p[k]])) for p in pairs if p["old"] or p["new"]]
    ways, out = views.WORSE[what], []
    for n in range(min(max(KNOWN_LEAST, len(there)), len(there) * len(ways))):
        pair, k = there[n % len(there)]
        name, spoiled = views.worse(what, pair[k], n % len(there) + n // len(there))  # another way for each recording
        out.append({"id": f"known-{n + 1}", "kind": pair["kind"], "about": pair["about"], "credit": pair["credit"], "told": "a known pair", "known": name,
                    "expect": "new", "settled": None, "new": pair[k], "old": spoiled, "from": pair["id"]})  # fmt: skip
    for n, (pair, k) in enumerate(there[:TWICE]):
        out.append({"id": f"twice-{n + 1}", "kind": pair["kind"], "about": pair["about"], "credit": pair["credit"], "told": "a known pair", "from": pair["id"],
                    "known": "the same thing twice", "expect": "same", "settled": None, "new": pair[k], "old": pair[k]})  # fmt: skip
    return out


def check_of(pairs: list[dict]) -> dict:
    """How the judges did on the pairs whose answer is known, and whether they can be trusted."""
    done = [p for p in pairs if p.get("looks") and not p.get("refused")]
    worse, twice = ([p for p in done if p["expect"] == k] for k in ("new", "same"))
    looks = [x for p in done if p["expect"] != "same" for x in p["looks"]]
    picked = [a["place"] for x in looks for a in x["answers"] if a["place"] != "same"]
    right, wrong = (sum(p["outcome"] == k for p in worse) for k in ("new", "old"))
    return {
        "worse": len(worse), "right": right, "wrong": wrong,
        "twice": len(twice), "twice_same": sum(p["outcome"] == "same" for p in twice),
        "agreed": sum(x["agreed"] for x in looks), "looks": len(looks),
        "first_place": picked.count("P"), "picked": len(picked),
        "trusted": bool(worse) and not wrong and right >= RIGHT_LEAST * len(worse) and all(p["outcome"] == "same" for p in twice),
    }  # fmt: skip


# -------------------------------------------------------------------------------------------------------------- report
def _cell(text: object) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _named(text: str) -> str:
    text = text.replace("{new}", "the new one").replace("{old}", "the old one")
    return text[:1].upper() + text[1:]


def report(doc: dict) -> str:
    """The whole result as a page of text, to be read or pasted."""
    pairs = [p for p in doc["pairs"] if not p["known"]]
    t, check, lines = doc.get("result"), doc.get("check"), []
    lines += [f"# {doc['what'].capitalize()}: is the new version better?", "", f"Old: {doc['old']}  ", f"New: {doc['new']}  "]
    lines += [
        f"Judge: {doc['judge'] or 'none'}"
        + (f", {doc['judges']} fresh judges a pair, each in both orders" if doc["judge"] else "")
    ]
    lines += ["", f"**{doc['summary']}**", ""]
    lines += [f"- {n}" for n in doc["notes"]] + ([""] if doc["notes"] else [])
    if t:
        lines += ["| Kind | Wins | Losses | Ties |", "|---|---|---|---|"]
        for kind in sorted({p["kind"] for p in pairs}):
            got = [p.get("outcome") for p in pairs if p["kind"] == kind]
            lines.append(f"| {kind} | {got.count('new')} | {got.count('old')} | {got.count('same')} |")
        lines.append("")
    lines += ["| Recording | Better | Why | Old: seconds, by | New: seconds, by |", "|---|---|---|---|---|"]
    better = {"new": "new", "old": "old", "same": "tie", None: "-"}
    for p in pairs:
        by = [f"{m['seconds']} s, {m['by']}" if m["ok"] else "nothing" for m in (p["made_old"], p["made_new"])]
        lines.append(
            f"| {p['id']} | {better[p.get('outcome')]} | {_cell(_named(p.get('why') or 'not judged'))} | {by[0]} | {by[1]} |"
        )
    lines.append("")
    if check:
        lines += [
            "## The judges themselves",
            "",
            "They can be trusted here." if check["trusted"] else "**They cannot be trusted here: there is no verdict.**",
            "",
            f"- Pairs with a deliberately worse side: found in {check['right']} of {check['worse']}, preferred in {check['wrong']}. "
            f"At least {RIGHT_LEAST:.0%} have to be found and none preferred.",
            f"- The same thing twice: a tie in {check['twice_same']} of {check['twice']}. All have to be.",
            f"- Same opinion in both orders: {check['agreed']} of {check['looks']}. An opinion that changed counts as a tie.",
            f"- Chose the one shown first: {check['first_place']} of {check['picked']} (about half is right).",
            "",
            "| Known pair | Spoiled | Judges | Why |",
            "|---|---|---|---|",
        ]
        for p in doc["pairs"]:
            if p["known"] and p.get("looks"):
                verdict = "right" if p["outcome"] == p["expect"] else "missed" if p["outcome"] == "same" else "wrong"
                why = _named(p["why"].replace("{new}", "the original").replace("{old}", "the spoiled one"))
                lines.append(f"| {p['from']} | {p['known']} | {verdict} | {_cell(why)} |")
        lines.append("")
    if votes := doc.get("votes"):
        lines += ["## Votes from the page", "", votes["summary"], ""]
    lines += [
        "## How to read this",
        "",
        "Each recording counts once, whatever the number of judges. The range is the exact 90 % range of the share of decided "
        "recordings that the new version wins. Ties are not decided. The new version is clearly better only when the whole range is "
        "above 50 %.",
        "",
    ]
    return "\n".join(lines)


def _write(path: Path, text: str) -> None:
    with atomic_write(path) as tmp:
        tmp.write_text(text, encoding="utf-8")


def _plain(pair: dict) -> dict:
    return {k: v for k, v in pair.items() if k not in ("new", "old")}


# ----------------------------------------------------------------------------------------------------------------- run
def make_all(args: argparse.Namespace, recs: list, both: dict, work: Path, notes: list[str], model: bool) -> list[dict]:
    """What each version makes of each recording."""

    def fetch(rec: recordings.Recording) -> tuple | None:
        try:
            return rec, recordings.ready(rec, work, say)
        except recordings.Unavailable as e:
            notes.append(f"Left out: {rec.id}, {e}")
            say(notes[-1])
            return None

    with pool.workers(args.jobs) as at_work:
        takes = [t for t in at_work.map(fetch, recs) if t]
        jobs = [(rec, take, k) for n, (rec, take) in enumerate(takes) for k in (("old", "new") if n % 2 else ("new", "old"))]
        twins = both["old"].key == both["new"].key  # the same code twice: made twice all the same, to see what chance does
        done: dict[tuple[str, str], dict] = {}

        def make(job: tuple) -> None:
            rec, take, k = job
            options = [x for s in args.set for x in ("--set", s)] + (["--hardware", args.hardware] if args.hardware else [])
            got = versions.make(args.what, both[k], take, rec.profile, options, work, args.minutes, model, k if twins else "")
            done[rec.id, k] = got
            told = f"{got['seconds']:.0f} s, by {got['by']}" if got["ok"] else f"nothing: {got['error']}"
            say(f"made {len(done)} of {len(jobs)}: {rec.id}, {k} version ({told})")

        list(at_work.map(make, jobs))
    return [{"recording": rec, "take": take, "old": done[rec.id, "old"], "new": done[rec.id, "new"]} for rec, take in takes]


def compare(args: argparse.Namespace) -> int:
    work = examples._safe_destination(args.work)
    recs = recordings.chosen(recordings.listed(args.recordings), args.only)
    own = any(r.own for r in recs)
    say(f"{some(len(recs), 'recording')} of {some(len({r.kind for r in recs}), 'kind')}")
    both = {"old": versions.freeze(args.old, work, say), "new": versions.freeze(args.new, work, say)}
    rules_only = profiles.load("talking-head", overrides=args.set).get("llm.provider") == "none"
    sets = [s for s in args.set if not (rules_only and s.startswith("llm."))]  # "made by rules" does not mean "not judged"
    if any(j.split("=")[0].strip() == "provider" for j in args.judge):  # named for this, so the routing of Rushes steps back
        sets.append("llm.routing=")
    prof = profiles.load("talking-head", overrides=[*sets, *(f"llm.{j}" for j in args.judge)])
    maker = profiles.load("talking-head", overrides=args.set).section("llm")
    model = bool(judging.services(maker)[0])
    choice = json.dumps([[r.id for r in recs], args.set, args.hardware, sorted(args.judge), args.judges, args.no_judge])
    name = f"{args.what}-{both['old'].key[:8]}-{both['new'].key[:8]}-{hashlib.sha256(choice.encode()).hexdigest()[:6]}"
    out = examples._safe_destination(args.out) if args.out else work / "runs" / name
    out.mkdir(parents=True, exist_ok=True)
    with alone(out):
        return _compare(args, recs, own, both, prof.section("llm"), model, work, out)


def _compare(args: argparse.Namespace, recs: list, own: bool, both: dict, cfg: dict, model: bool, work: Path, out: Path) -> int:
    notes: list[str] = []
    if both["old"].key == both["new"].key:
        notes.append("Both versions are the same code. Every difference is chance: what the model does another time.")
    made = make_all(args, recs, both, work, notes, model)
    if not made:
        raise SystemExit("none of the recordings could be had, so there is nothing to compare")
    if len({r.kind for r in recs}) < recordings.KINDS_LEAST or len(made) < len(recs):
        notes.append(
            f"Only {some(len(made), 'recording')} of {some(len({m['recording'].kind for m in made}), 'kind')}: a proof needs all five."
        )
    pairs = real_pairs(args.what, made, work / "stills")
    plain = [f"{m['recording'].id} ({k})" for m in made for k in ("old", "new") if model and m[k]["by"] == "rules"]
    if plain:
        notes.append(f"A model is connected, but these were made by the built-in rules alone: {', '.join(plain)}.")
    kept = recordings.load(out / "seed.json") or {"seed": secrets.randbelow(2**32)}  # the page stays the same when a run goes on
    recordings.store(out / "seed.json", kept)
    pairs += known_pairs(args.what, pairs, kept["seed"])

    judge, stopped, open_ = None, None, [p for p in pairs if not p["settled"]]
    if args.no_judge:
        notes.append("No model was asked, as you wished. The page is there for your own votes.")
    elif any(not p["known"] for p in open_):
        judge = _find(args, cfg, work, own, notes)
    if judge:
        say(f"asking {args.judges * 2 * len(open_)} short questions, {judge.at_once} at a time")
        try:
            judging.compare(judge, args.what, open_, args.judges, judge.pictures, say)
        except judging.Stopped as e:
            stopped = str(e)

    quoted = subprocess.list2cmdline([str(out)]) if os.name == "nt" else shlex.quote(str(out))
    if lost := [p["id"] for p in pairs if not p["known"] and p.get("outcome", "") is None]:
        notes.append(f"Not counted: {', '.join(lost)}. The table says why.")
    count_line = f"uv run python scripts/taste_bench.py count {quoted} LINE"
    key = page.write(args.what, pairs, kept["seed"], out / "page.html")
    recordings.store(out / "key.json", key)
    doc = {
        "schema": "rushes.taste-result/1", "what": args.what, "old": both["old"].name, "new": both["new"].name,
        "judge": judge.name if judge else None, "judge_sees": bool(judge and judge.pictures), "judges": args.judges,
        "asked": judge.asked if judge else 0, "reused": judge.reused if judge else 0, "unusable": judge.unusable if judge else 0,
        "notes": notes, "pairs": [_plain(p) for p in pairs],
    }  # fmt: skip
    code = _result(doc, judge is not None, stopped, bool(open_))
    if (old := recordings.load(out / "votes.json")) and old.get("id") == key["id"]:
        doc["votes"] = _count_votes(old["lines"], key, doc)
    recordings.store(out / "result.json", doc)
    _write(out / "report.md", report(doc))
    print(doc["summary"])
    for n in notes:
        print(f"- {n}")
    print(f"\nReport: {out / 'report.md'}")
    if key["pairs"]:
        print(f"Vote yourself: open {out / 'page.html'}\nThen: {count_line}")
    return code


def _result(doc: dict, judged: bool, stopped: str | None, open_: bool) -> int:
    """Put the verdict into the document; the exit code."""
    real = [p for p in doc["pairs"] if not p["known"]]
    if stopped:
        doc["summary"] = f"No verdict yet: the judge stopped answering ({stopped}). Run the same command again to go on."
        return 1
    if judged:
        doc["check"] = check_of(doc["pairs"])
    if open_ and any(not p["settled"] for p in real):
        if not judged:
            doc["summary"] = "No verdict: nobody has judged yet."
            return NO_VERDICT
        if not doc["check"]["trusted"]:
            c = doc["check"]
            doc["summary"] = (
                f"No verdict: this judge cannot be trusted with this. Of {c['worse']} deliberately worse ones it found {c['right']} "
                f"and preferred {c['wrong']}; of {c['twice']} pairs of the same thing twice {c['twice_same']} were ties. Use a stronger model, or vote on the page."
            )
            return NO_VERDICT
        if doc["unusable"] > 0.2 * 2 * doc["judges"] * len([p for p in doc["pairs"] if not p["settled"]]):
            doc["notes"].append(f"{doc['unusable']} answers could not be used and count as ties: use a stronger model.")
    if not any(p.get("outcome") for p in real):
        doc["summary"] = "No verdict: no recording could be counted."
        return NO_VERDICT
    doc["result"] = count.tally(p["outcome"] for p in real if p.get("outcome"))
    doc["summary"] = count.sentence(doc["result"])
    return 0


def _find(args: argparse.Namespace, cfg: dict, work: Path, own: bool, notes: list[str]) -> judging.Judge | None:
    """A connected model that can see pictures. A storyboard may also be judged by its words; thumbnails never."""
    try:
        return judging.find(cfg, work / "answers", own, True, args.at_once, say)
    except judging.NoJudge as blind:
        plain = f"No judge that can see pictures is there: {blind}."
        how = "Connect one in Rushes' settings, or name one: --judge provider=... --judge model=... (docs/how-to/taste-bench.md)."
        if args.what == "thumbnails":
            notes.append(f"{plain} Thumbnails cannot be judged without seeing them. {how}")
            return None
        try:
            judge = judging.find(cfg, work / "answers", own, False, args.at_once, say)
        except judging.NoJudge:
            notes.append(f"{plain} {how}")
            return None
        notes.append(f"{plain} The storyboards were judged by their words alone. {how}")
        return judge


# --------------------------------------------------------------------------------------------------------------- others
def _count_votes(lines: list[str], key: dict, doc: dict) -> dict:
    """The votes of one or more people, counted like the judges': one outcome per recording."""
    people = [page.read(line, key) for line in lines]
    pairs = {p["id"]: p for p in doc["pairs"]}
    outcomes, right, known, alike, both = [], 0, 0, 0, 0
    for row in key["pairs"]:
        votes = [p[row["pair"]] for p in people if row["pair"] in p]
        if not votes:
            continue
        pair = pairs[row["pair"]]
        new, old = votes.count("new"), votes.count("old")
        outcome = "new" if new > old else "old" if old > new else "same"
        if pair["known"]:
            known, right = known + 1, right + (outcome == pair["expect"])
        else:
            outcomes.append(outcome)
            if pair.get("looks"):
                both, alike = both + 1, alike + (outcome == pair["outcome"])
    t = count.tally(outcomes)
    who = "one person" if len(people) == 1 else f"{len(people)} people"
    summary = f"By {who}: {count.sentence(t)}"
    if known:
        summary += f" Of {known} known pairs {right} were right."
    if both:
        summary += f" The judges had the same opinion on {alike} of {both} recordings."
    return {**t, "people": len(people), "known": known, "right": right, "summary": summary}


def count_votes(args: argparse.Namespace) -> int:
    if not (args.run / "key.json").is_file():
        raise SystemExit(f"{args.run} is not a folder this command wrote")
    with alone(args.run):
        return _add_votes(args)


def _add_votes(args: argparse.Namespace) -> int:
    doc, key = recordings.load(args.run / "result.json"), recordings.load(args.run / "key.json")
    if not doc or not key:
        raise SystemExit(f"{args.run} has no finished comparison")
    lines = [v.strip().lower() for v in args.votes]  # two people may well vote the same
    doc["votes"] = _count_votes(lines, key, doc)
    recordings.store(args.run / "votes.json", {"id": key["id"], "lines": lines})
    recordings.store(args.run / "result.json", doc)
    _write(args.run / "report.md", report(doc))
    print(doc["votes"]["summary"])
    return 0


def show_recordings(args: argparse.Namespace) -> int:
    for r in recordings.chosen(recordings.listed(args.recordings), args.only):
        print(f"{r.kind}: {r.id}\n  {r.about}\n  source: {r.source}\n  licence: {r.licence}")
        if args.make:
            try:
                folder = recordings.ready(r, examples._safe_destination(args.work), say)
                print(f"  {sum(p.stat().st_size for p in folder.iterdir()) / 1e6:.1f} MB in {folder}")
            except recordings.Unavailable as e:
                print(f"  not here: {e}")
    return 0


def _many(least: int) -> Callable[[str], int]:
    def number(text: str) -> int:
        if not text.isdigit() or int(text) < least:
            raise argparse.ArgumentTypeError(f"a whole number from {least} on")
        return int(text)

    return number


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    here = argparse.ArgumentParser(add_help=False)
    here.add_argument("--work", type=Path, default=user_cache_dir() / "taste-bench", help="where recordings and results are kept")
    here.add_argument(
        "--recordings", type=Path, metavar="FILE", help="your own list, in the form of examples/taste/recordings.toml"
    )
    here.add_argument("--only", action="append", default=[], metavar="NAME", help="only this kind or recording (repeatable)")
    for what in versions.WHAT:
        p = sub.add_parser(what, parents=[here], help=f"compare the {what} of two versions")
        p.add_argument("old", help="the version of today: a folder or a commit")
        p.add_argument("new", help="the version that should be better: a folder or a commit")
        p.add_argument("--out", type=Path, help="folder for the report and the page (default: inside --work)")
        p.add_argument(
            "--set", action="append", default=[], metavar="KEY=VALUE", help="a profile key, the same for both versions"
        )
        p.add_argument("--hardware", help="hardware preset for both versions (cpu, nvidia, ...)")
        p.add_argument("--judge", action="append", default=[], metavar="KEY=VALUE",
                       help="an llm setting for the judge only, such as provider=openai or model=NAME (default: the connected model)")  # fmt: skip
        p.add_argument("--judges", type=_many(1), default=3, help="fresh judges for every pair (default 3)")
        p.add_argument("--at-once", type=_many(1), default=0, help="questions at the same time (default 4; 1 on this computer)")
        p.add_argument("--no-judge", action="store_true", help="ask no model; only make both sides and the page")
        p.add_argument(
            "--jobs", type=_many(1), default=max(1, min(3, (os.cpu_count() or 1) // 2)), help="recordings made at the same time"
        )
        p.add_argument("--minutes", type=float, default=30.0, help="the longest a version may take for one recording")
        p.set_defaults(fn=compare)
    p = sub.add_parser("recordings", parents=[here], help="the recordings and where they come from")
    p.add_argument("--make", action="store_true", help="also make or fetch them now")
    p.set_defaults(fn=show_recordings)
    p = sub.add_parser("count", help="count the votes from the page")
    p.add_argument("run", type=Path, help="the folder of the report")
    p.add_argument("votes", nargs="+", metavar="VOTES", help="the line from the page, one per person")
    p.set_defaults(fn=count_votes)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, signal.default_int_handler)  # a stopped job ends like Ctrl-C: with everything it started
    try:
        return args.fn(args)
    except (RushesError, profiles.ProfileError) as e:
        raise SystemExit(str(e)) from None
    except KeyboardInterrupt:
        say("\nstopped; the same command goes on from here")
        return 130


if __name__ == "__main__":
    code = main()
    if code == 130:  # a thread may still wait for another start of this command: nothing here is worth waiting for
        sys.stdout.flush()
        os._exit(code)
    sys.exit(code)
