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
import io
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

from taste import clean, count, page, plain, pool, recordings, versions, views
from taste import judge as judging

from rushes import examples, profiles, roles
from rushes.cache import atomic_write, file_lock
from rushes.contract import RushesError
from rushes.util import user_cache_dir

KNOWN_LEAST = 10  # every way to spoil something once: pairs with a known answer, however few recordings there are
TWICE = 2  # pairs of one thing with itself: nobody may win
RIGHT_LEAST = 0.8  # of the worse sides a judge has to find, and it may never prefer one
NO_VERDICT = 3  # exit code: nobody could judge, the judge failed its check, or nothing was decided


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
def real_pairs(what: str, made: list[dict], kept: Path, overrides: dict | None = None) -> list[dict]:
    """One pair per recording. ``settled``: there is nothing to look at, and why. ``missing``: the version that made nothing
    that can be shown. Nobody wins by that, but ``verdict`` does not forget it."""
    pairs = []
    for row in made:
        rec = row["recording"]
        pair = {
            "id": rec.id,
            "kind": rec.kind,
            "profile": profiles.asked_name(getattr(rec, "profile", "")),
            "about": rec.about,
            "credit": rec.credit,
            "told": rec.id,
            "known": None,
            "expect": None,
            "settled": None,
            "missing": None,
        }
        pair |= {f"made_{k}": {x: row[k].get(x) for x in ("ok", "seconds", "by", "error")} for k in ("new", "old")}
        old, new = (row[k].get("settings", {}) for k in ("old", "new"))
        keys = {"llm.provider", "llm.model", "llm.frames", "llm.seed", "llm.routing", *(overrides or {})}
        keys.update(k for k in ("llm.pins", "llm.services", "llm.local_model") if old.get(k) or new.get(k))
        if what == "thumbnails":
            keys.update(k for k in old.keys() | new.keys() if k.startswith(("thumbnails.creative.", "thumbnails.judge.")))
        if old and new:
            keys.update(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
        for side in ("old", "new"):
            keys.update(row[side].get("take_keys", []))
        for side, values in (("old", old), ("new", new)):
            pair[f"made_{side}"]["settings"] = {k: values[k] for k in sorted(keys & values.keys())} if values else None
        broken = {k: row[k]["error"] for k in ("new", "old") if not row[k]["ok"]}
        sides: dict[str, views.Side] = {}
        for k in ("new", "old"):
            try:
                pair[k] = None
                if row[k]["ok"]:
                    pair[k] = sides[k] = views.side(what, row[k], row["take"], kept)
            except views.Unknown as e:
                pair[k], broken[k] = None, str(e)
        ruled = {k: "rules" in str(row[k]["by"]).split(", ") for k in ("new", "old")}  # all of it or a part
        if len(broken) == 2:
            pair |= {"settled": f"not measured, neither made something that can be shown: {broken['new']}", "outcome": None}
        elif broken:  # a crash, a limit of this computer, an unknown shape: none of them says anything about taste
            ((k, error),) = broken.items()
            pair |= {"settled": f"not measured, {{{k}}} made nothing that can be shown: {error}", "outcome": None, "missing": k}
        elif ruled["new"] != ruled["old"]:
            k = "new" if ruled["new"] else "old"
            pair |= {
                "settled": f"not measured, {{{k}}} was made without the model, or a part of it; start again when it is there",
                "outcome": None,
            }
        elif views.same(sides["new"], sides["old"]):
            pair |= {"settled": "both made exactly the same", "outcome": "same"}
        elif views.same_preview(sides["new"], sides["old"]):
            pair |= {"settled": "not measured because the words and pictures do not show how the edits differ", "outcome": None}
        if not pair["settled"]:
            pair["differ"] = plain.differ(plain.measure(sides["new"]), plain.measure(sides["old"]), 0.25)
        if pair["settled"]:
            pair["why"] = pair["settled"][:1].upper() + pair["settled"][1:] + "."
        pairs.append(pair)
    return pairs


def known_pairs(what: str, pairs: list[dict], seed: int) -> list[dict]:
    """Pairs whose answer is known: something a version made beside a spoiled copy, and beside itself. Which version is
    left to chance: some of them are on the page, and a side seen twice must not tell which one it is.

    Every way to spoil something is there at least once. When a plain thing in which the real pairs differ (``plain``) is
    not yet covered in both directions, more pairs are added until it is."""
    rng = random.Random(seed)
    there = [(p, rng.choice([k for k in ("new", "old") if p[k]])) for p in pairs if p["old"] or p["new"]]
    ways, out = views.WORSE[what], []

    def spoiled(pair: dict, k: str, way: int) -> dict:
        name, good, copy = views.worse(what, pair[k], way)
        spoilt, whole = plain.measure(copy), plain.measure(good)
        traps, alike = plain.differ(spoilt, whole), plain.alike(spoilt, whole)
        return {"kind": pair["kind"], "about": pair["about"], "credit": pair["credit"], "told": "a known pair", "known": name, "expect": "new",
                "settled": None, "new": good, "old": copy, "from": pair["id"], "traps": traps, "alike": alike}  # fmt: skip

    for n in range(max(KNOWN_LEAST, len(ways), len(there)) if there else 0):
        out.append(spoiled(*there[n % len(there)], n))  # another way each time
    for n in range(max(0, plain.ALIKE - len(views.ALIKE[what])) if there else 0):
        out.append(spoiled(*there[-1 - n % len(there)], list(ways).index(views.ALIKE[what][n % len(views.ALIKE[what])])))
    open_ = {s: plain.TRAPS - sum(s in p["traps"] for p in out) for s in plain.needed(pairs)}
    every = len(ways) + len(views.SPARE[what])
    more = [(p, k, w) for p, _ in there for k in ("new", "old") if p[k] for w in range(every)]
    more = sorted(
        rng.sample(more, len(more)),
        key=lambda c: c[2] < len(ways) and any(open_.get(s, 0) > 0 for n in plain.PLACES for s in ("+" + n, "-" + n)),
    )
    for choice in more[:90] if any(n > 0 for n in open_.values()) else ():
        row = spoiled(*choice)
        if any(open_.get(s, 0) > 0 for s in row["traps"]):
            out.append(row)
            open_ = {s: n - (s in row["traps"]) for s, n in open_.items()}
        if not any(n > 0 for n in open_.values()):
            break
    # no recording can have such an id: a point is not allowed there
    out = [{"id": f"known.{n}", **p} for n, p in enumerate(out, 1)]
    both = there + [(p, "old" if k == "new" else "new") for p, k in there if p["old"] and p["new"]]
    for n, (pair, k) in enumerate(both[:TWICE]):
        out.append({"id": f"twice.{n + 1}", "kind": pair["kind"], "about": pair["about"], "credit": pair["credit"], "told": "a known pair", "from": pair["id"],
                    "known": "the same thing twice", "expect": "same", "settled": None, "new": pair[k], "old": pair[k]})  # fmt: skip
    return out


def check_of(pairs: list[dict], pictures: bool = True) -> dict:
    """How the judges did on the pairs whose answer is known, and whether they can be trusted. A known pair without an
    answer is one they did not find. ``open``: the plain things they may still go by, see ``plain.unproven``."""
    worse, twice = ([p for p in pairs if p["expect"] == k] for k in ("new", "same"))
    looks = [x for p in worse for x in p.get("looks", ()) if x.get("vote", "") is not None]
    picked = [a["place"] for x in looks for a in x["answers"] if a["place"] != "same"]
    right, wrong = (sum(p.get("outcome") == k for p in worse) for k in ("new", "old"))
    twice_same, open_ = sum(p.get("outcome") == "same" for p in twice), plain.unproven(pairs, pictures)
    alike = [p.get("outcome") == "new" for p in worse if p.get("alike")]
    nonsense = sum(alike) * 2 > len(alike) if any("alike" in p for p in worse) else True
    found = (
        bool(worse) and nonsense and not wrong and right >= RIGHT_LEAST * len(worse) and bool(twice) and twice_same == len(twice)
    )
    return {
        "worse": len(worse), "right": right, "wrong": wrong, "twice": len(twice), "twice_same": twice_same,
        "agreed": sum(x["agreed"] for x in looks), "looks": len(looks), "first_place": picked.count("P"), "picked": len(picked),
        "alike": len(alike), "alike_right": sum(alike), "open": [plain.told(s) for s in open_], "trusted": found and not open_,
    }  # fmt: skip


def verdict(pairs: list[dict], outcomes: list[str]) -> dict:
    """The count of these recordings, and its sentence. A recording on which one version made nothing is no win for the
    other. But a version that only works on some of them is not called better either, when it would not be with the
    others lost."""
    t = count.tally(outcomes)
    winner = {"better": "new", "worse": "old"}.get(t["verdict"])
    missing = sum(p.get("missing") == winner for p in pairs) if winner else 0
    t["summary"] = count.sentence(t)
    if missing and count.tally([*outcomes, *[("old" if winner == "new" else "new")] * missing])["verdict"] != t["verdict"]:
        t["verdict"] = "not clear"
        t["summary"] = (
            f"{count.told(t)} That is not clear: on {some(missing, 'other recording')} the {winner} version made nothing, "
            "and with those against it the lead is too small."
        )
    return t


# -------------------------------------------------------------------------------------------------------------- report
def _cell(text: object) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _named(text: str) -> str:
    text = text.replace("{new}", "the new one").replace("{old}", "the old one")
    return text[:1].upper() + text[1:]


def _choices(values: dict | None) -> str:
    if values is None:
        return "not reported"
    return ", ".join(f"`{k}={_cell(json.dumps(v))}`" for k, v in values.items()) or "none"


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
    header = "Better" if t or not doc["judge"] else "Better (does not count)"
    lines += [f"| Recording | {header} | Why | Old: seconds, by | New: seconds, by |", "|---|---|---|---|---|"]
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
            "- Whether they only go by something plain, such as brightness or length: "
            + (
                f"not ruled out for the side that is {', '.join(check['open'])}."
                if check["open"]
                else "ruled out for everything measured"
                + ("." if doc.get("judge_sees", True) else " in the words; it saw no pictures.")
            ),
            f"- Pairs that are the same in all of that, one side being nonsense: found in {check['alike_right']} of {check['alike']}. "
            "More than half have to be.",
            f"- The same thing twice: a tie in {check['twice_same']} of {check['twice']}. All have to be, and answered.",
            f"- Same opinion in both orders: {check['agreed']} of {check['looks']}. An opinion that changed counts as a tie.",
            f"- Chose the one shown first: {check['first_place']} of {check['picked']} (about half is right).",
            "",
            "| Known pair | Spoiled | The spoiled side is also | Judges | Why |",
            "|---|---|---|---|---|",
        ]
        for p in doc["pairs"]:
            if p["known"] and p.get("looks"):
                got = {None: "no answer", "same": "missed", p["expect"]: "right"}.get(p["outcome"], "wrong")
                also = ", ".join(plain.told(s) for s in p.get("traps", ())) or "-"
                why = _named(p["why"].replace("{new}", "the original").replace("{old}", "the spoiled one"))
                lines.append(f"| {p['from']} | {p['known']} | {also} | {got} | {_cell(why)} |")
        lines.append("")
    if votes := doc.get("votes"):
        lines += ["## Votes from the page", "", votes["summary"], ""]
    if "judge_settings" in doc:  # an older report can still be opened to count votes
        lines += ["## Settings", "", f"**Judge** {_choices(doc['judge_settings'])}", ""]
        if doc.get("hardware"):
            lines += [f"**Hardware** `{doc['hardware']}`", ""]
        if doc.get("overrides"):
            lines += [f"**Requested for both versions** {_choices(doc['overrides'])}", ""]
        for p in pairs:
            old, new = (p[f"made_{k}"]["settings"] for k in ("old", "new"))
            common = {k: v for k, v in (old or {}).items() if (new or {}).get(k) == v}
            shared = _choices(old) if old == new else _choices(common) if common else ""
            lines.append(f"- **{p['id']}** ({p['profile']}) {shared}".rstrip())
            if old != new:
                for label, values in (("Old", old), ("New", new)):
                    own = {k: v for k, v in values.items() if k not in common} if values is not None else None
                    lines.append(f"  - **{label}** {_choices(own)}")
        lines.append("")
    lines += [
        "## How to read this",
        "",
        "Each recording counts once, whatever the number of judges. The range is the exact 90 % range of the share of decided "
        "recordings that the new version wins. Ties are not decided. The new version is clearly better only when the whole range is "
        "above 50 %. What was not measured counts for nobody: a version made nothing, an answer was missing or could not be used.",
        "",
    ]
    return "\n".join(lines)


def _write(path: Path, text: str) -> None:
    with atomic_write(path) as tmp:
        tmp.write_text(text, encoding="utf-8")


def _plain(pair: dict) -> dict:
    return {k: v for k, v in pair.items() if k not in ("new", "old")}


# ----------------------------------------------------------------------------------------------------------------- run
def make_all(
    args: argparse.Namespace, recs: list, both: dict, work: Path, notes: list[str], model: bool, tidy: clean.Clean = str
) -> list[dict]:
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
        if problem := recordings.twice(takes):
            raise SystemExit(problem)
        jobs = [(rec, take, k) for n, (rec, take) in enumerate(takes) for k in (("old", "new") if n % 2 else ("new", "old"))]
        twins = both["old"].key == both["new"].key  # the same code twice: made twice all the same, to see what chance does
        done: dict[tuple[str, str], dict] = {}

        def make(job: tuple) -> None:
            rec, take, k = job
            options = [x for s in args.set for x in ("--set", s)] + (["--hardware", args.hardware] if args.hardware else [])
            twin = k if twins else ""
            try:
                got = versions.make(args.what, both[k], take, rec.profile, options, work, args.minutes, model, twin, tidy)
            except Exception as e:  # noqa: BLE001 - whatever is odd about one result: the others are worth a report
                if "the run was cancelled" in str(e):  # this command is being stopped
                    raise
                got = {"ok": False, "files": [], "folder": "", "seconds": None, "by": None}
                got["error"] = tidy(f"its result could not be kept ({type(e).__name__}: {' '.join(str(e).split())[:160]})")
            done[rec.id, k] = got
            told = f"{got['seconds']:.0f} s, by {got['by']}" if got["ok"] else f"nothing: {got['error']}"
            say(f"made {len(done)} of {len(jobs)}: {rec.id}, {k} version ({told})")

        list(at_work.map(make, jobs))
    return [{"recording": rec, "take": take, "old": done[rec.id, "old"], "new": done[rec.id, "new"]} for rec, take in takes]


def _judge_settings(args: argparse.Namespace, usual: dict, sets: list[str]) -> dict:
    """The ``llm`` section for the judge. Who names a service steps past the choice of Rushes among the approved ones, but
    not past "nothing leaves this computer": that takes a ``--judge routing=`` of its own. Naming a model alone changes
    nothing about who may be asked."""
    keys = {j.split("=")[0].strip() for j in args.judge}
    if keys & {"provider", "base_url"} and "routing" not in keys and usual.get("routing") != "local":
        sets = [*sets, "llm.routing="]
    cfg = profiles.load("talking-head", overrides=[*sets, *(f"llm.{j}" for j in args.judge)]).section("llm")
    return judging.named(cfg, usual, args.judge)


def _forbidden(cfg: dict, maker: dict, given: list[str]) -> dict:
    """What ``--set`` takes away from the making is taken from the judge too: a service, or judging outside."""
    keys = {j.split("=")[0].strip() for j in given}
    if "services" not in keys:
        cfg = {**cfg, "services": [s for s in cfg.get("services") or [] if s in (maker.get("services") or [])]}
    if "pins" not in keys and roles.pins(cfg).get("judge") != "off":
        pin = roles.pins(maker).get("judge")
        if pin in ("local", "off"):
            cfg = {**cfg, "pins": [*cfg.get("pins", []), f"judge={pin}"]}
    return cfg


def _makers(what: str, profile: profiles.Profile) -> list[dict]:
    """The jobs that can use a model while making this result, including the steps before thumbnails."""
    cfg = profile.section("llm")
    routed = cfg.get("routing")
    rows = []
    jobs = {"storyboard": cfg.get("frames")}
    if what == "thumbnails":
        skip = profile.get("stages.skip") or []
        jobs = {}
        if "retakes" not in skip and profile.get("retakes.enabled") and (routed or profile.get("retakes.llm")):
            jobs["retakes"] = False
        if "plan" not in skip:
            if profile.get("plan.llm"):
                jobs["plan"] = False
            if routed:
                jobs["ideas"] = False
        if "package" not in skip and profile.get("package.llm"):
            jobs["package"] = False
        if "thumbnails" not in skip:
            creative = profile.get("thumbnails.creative.provider")
            if not routed and creative in judging.detect.TEXT_PROGRAMS:
                rows.append({"provider": creative, "frames": False})
            elif creative != "none":
                jobs["concept"] = not routed and profile.get("thumbnails.creative.send_frames")
            if profile.get("thumbnails.judge.provider") == "auto" and profile.get("thumbnails.count") > 1:
                jobs["judge"] = cfg.get("frames") if routed else profile.get("thumbnails.judge.send_frames")
    for job, frames in jobs.items():
        for row in judging.services({**cfg, "job": job})[0]:
            rows.append({**row, "frames": frames and roles.SERVICES[row["provider"]].frames})
    return rows


def compare(args: argparse.Namespace) -> int:
    work = examples._safe_destination(args.work)
    recs = recordings.chosen(recordings.listed(args.recordings), args.only)
    own = any(r.own for r in recs)
    say(f"{some(len(recs), 'recording')} of {some(len({r.kind for r in recs}), 'kind')}")
    requested = profiles.load("talking-head", overrides=args.set)
    maker = requested.section("llm")
    args.overrides = clean.settings({k: v for k, v in requested.values.items() if requested.source.get(k) == "--set"})
    if args.what == "thumbnails" and not maker.get("routing") and roles.pins(maker).get("judge") == "off":
        args.set = [*args.set, "thumbnails.judge.provider=none"]
    # --set is about making: it neither chooses the judge nor allows it anything, but what it forbids holds for both
    sets = [s for s in args.set if not s.strip().startswith("llm.")]
    sets += [
        f"llm.{k}={v}"
        for k, v, off in (("routing", "local", "local"), ("frames", "false", False), ("detect", "false", False))
        if maker.get(k) == off
    ]
    usual = profiles.load("talking-head", overrides=sets).section("llm")
    cfg = _forbidden(_judge_settings(args, usual, sets), maker, args.judge)
    both = {"old": versions.freeze(args.old, work, say), "new": versions.freeze(args.new, work, say)}
    makers = {
        name: _makers(args.what, profiles.load(name, hardware=args.hardware, overrides=args.set))
        for name in dict.fromkeys(r.profile for r in recs)
    }
    connected = any(makers.values())
    tidy = clean.cleaner(maker, usual, cfg, *(row for rows in makers.values() for row in rows))
    notes = []
    private = {r.profile for r in recs if r.own}
    services = (judging.Judge(row, work) for name, rows in makers.items() if name in private for row in rows)
    far = [j for j in services if not j.here]
    if far:
        names = " or ".join(dict.fromkeys(j.name for j in far))
        pictures = " or ".join(dict.fromkeys(j.name for j in far if j.cfg.get("frames")))
        what = "words and pictures" if pictures == names else "words"
        if pictures and pictures != names:
            names += f" and pictures only to {pictures}"
        local = "--set llm.provider=none"
        if args.what == "thumbnails":
            local += " --set thumbnails.creative.provider=none"
        notes.append(tidy(f"Making the {args.what} sends the {what} of your own recordings to {names}, as your settings allow. "
                          f"{local} keeps them on this computer."))  # fmt: skip
        say(notes[-1])
    choice = json.dumps([[r.id for r in recs], args.set, args.hardware, sorted(args.judge), args.judges, args.no_judge])
    name = f"{args.what}-{both['old'].key[:8]}-{both['new'].key[:8]}-{hashlib.sha256(choice.encode()).hexdigest()[:6]}"
    out = examples._safe_destination(args.out) if args.out else work / "runs" / name
    out.mkdir(parents=True, exist_ok=True)
    with alone(out):
        return _compare(args, recs, own, both, cfg, connected, work, out, notes, tidy)


def _compare(
    args: argparse.Namespace, recs: list, own: bool, both: dict, cfg: dict, model: bool, work: Path, out: Path,
    notes: list[str], tidy: clean.Clean,
) -> int:  # fmt: skip
    if both["old"].key == both["new"].key:
        notes.append("Both versions are the same code. Every difference is chance: what the model does another time.")
    made = make_all(args, recs, both, work, notes, model, tidy)
    if not made:
        raise SystemExit("none of the recordings could be had, so there is nothing to compare")
    if len({r.kind for r in recs}) < recordings.KINDS_LEAST or len(made) < len(recs):
        notes.append(
            f"Only {some(len(made), 'recording')} of {some(len({m['recording'].kind for m in made}), 'kind')}: a proof needs all five."
        )
    pairs = real_pairs(args.what, made, work / "stills", args.overrides)
    by_rules = [f"{m['recording'].id} ({k})" for m in made for k in ("old", "new") if model and m[k]["by"] == "rules"]
    if by_rules:
        notes.append(f"A model is connected, but these were made by the built-in rules alone: {', '.join(by_rules)}.")
    makers = {m[k]["by"] for m in made for k in ("old", "new") if m[k]["ok"]} - {"rules"}
    if len(makers) > 1 and any(m["old"]["by"] != m["new"]["by"] for m in made if m["old"]["ok"] and m["new"]["ok"]):
        notes.append(
            f"Not everything was made by the same model: {', '.join(sorted(makers))}. The table says which one made what."
        )
    kept = recordings.load(out / "seed.json")  # the page stays the same when a run goes on
    if not isinstance(kept, dict) or not isinstance(kept.get("seed"), int):
        kept = {"seed": secrets.randbelow(2**32)}
    recordings.store(out / "seed.json", kept)
    pairs += known_pairs(args.what, pairs, kept["seed"])

    judge, stopped, open_ = None, None, [p for p in pairs if not p["settled"]]
    if args.no_judge:
        notes.append("No model was asked to judge, as you wished. The page is there for your own votes.")
    elif roles.pins(cfg).get("judge") == "off":
        notes.append("Judging is switched off, so you can vote on the page yourself.")
    elif any(not p["known"] for p in open_):
        judge = _find(args, cfg, work, own, notes)
    if judge and not judge.pictures:
        for p in open_:
            if not p["known"] and p["new"].text() == p["old"].text():
                p |= {"outcome": None, "why": "Not measured: the two differ in their pictures only, and this judge saw none."}
        # nor can it find a spoiled copy that differs in the pictures only: such a pair is no question for it
        unseen = {p["id"] for p in open_ if p["known"] and p["expect"] == "new" and p["new"].text() == p["old"].text()}
        pairs = [p for p in pairs if p["id"] not in unseen]
        open_ = [p for p in open_ if "outcome" not in p and p["id"] not in unseen]
    if judge:
        notes += judge.notes
        say(f"asking {args.judges * 2 * len(open_)} short questions, {judge.at_once} at a time")
        try:
            judging.compare(judge, args.what, open_, args.judges, judge.pictures, say)
        except judging.Stopped as e:
            stopped = str(e)

    for p in pairs:
        p |= clean.everywhere({k: v for k, v in p.items() if k not in ("new", "old")}, tidy)
    quoted = subprocess.list2cmdline([str(out)]) if os.name == "nt" else shlex.quote(str(out))
    if lost := [p["id"] for p in pairs if not p["known"] and p.get("outcome", "") is None]:
        notes.append(f"Not measured, so no win for anybody: {', '.join(lost)}. The table says why.")
    count_line = f"uv run python scripts/taste_bench.py count {quoted} LINE"
    believed = bool(judge and not stopped and check_of(pairs, judge.pictures)["trusted"])
    key = page.write(args.what, pairs, kept["seed"], out / "page.html", believed)
    recordings.store(out / "key.json", key)
    doc = {
        "schema": "rushes.taste-result/1", "what": args.what, "old": both["old"].name, "new": both["new"].name,
        "hardware": profiles.asked_name(args.hardware) if args.hardware else None, "overrides": args.overrides,
        "judge_settings": clean.settings({f"llm.{k}": v for k, v in cfg.items()}) if not args.no_judge else {},
        "judge": judge.name if judge else None, "judge_sees": bool(judge and judge.pictures), "judges": args.judges,
        "asked": judge.asked if judge else 0, "reused": judge.reused if judge else 0, "unusable": judge.unusable if judge else 0,
        "notes": notes, "pairs": [_plain(p) for p in pairs],
    }  # fmt: skip
    code = _result(doc, judge is not None, stopped, bool(open_))
    doc = clean.everywhere(doc, tidy)
    old = recordings.load(out / "votes.json")
    if isinstance(old, dict) and old.get("id") == key["id"] and isinstance(old.get("lines"), list):
        doc["votes"] = _count_votes(old["lines"], key, doc)
    recordings.store(out / "result.json", doc)
    _write(out / "report.md", report(doc))
    print(doc["summary"])
    for n in doc["notes"]:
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
        doc["check"] = check_of(doc["pairs"], doc.get("judge_sees", True))
    if open_ and any(not p["settled"] for p in real):
        if not judged:
            doc["summary"] = "No verdict: nobody has judged yet."
            return NO_VERDICT
        if unusable := doc.get("unusable"):
            doc["notes"].append(
                f"{some(unusable, 'answer')} could not be used and {'says' if unusable == 1 else 'say'} nothing: a stronger model helps."
            )
        if not doc["check"]["trusted"]:
            doc["summary"] = (
                f"No verdict: this judge cannot be trusted with this. {_distrust(doc['check'])} Use a stronger model, or vote on the page."
            )
            return NO_VERDICT
        if shared := plain.of_all_winners(real):
            doc["notes"].append(f"Every winner was also {', '.join(plain.told(s) for s in shared)} than the other side. The judge found worse sides like "
                                "that, so this alone did not decide; look at a few pairs on the page all the same.")  # fmt: skip
    measured = [p["outcome"] for p in real if p.get("outcome")]
    if not measured:
        doc["summary"] = "No verdict: no recording could be counted."
        return NO_VERDICT
    left = len(real) - len(measured)
    result = verdict(real, measured)
    doc["summary"] = f"{result.pop('summary')}" + (f" {some(left, 'recording')} could not be measured." if left else "")
    doc["result"] = result | {"not_measured": left}
    if not {"new", "old"} & set(measured):
        if left or any(not p["settled"] for p in real):
            doc["summary"] = f"No verdict. {doc['summary']}"
            return NO_VERDICT
        doc["summary"] = (
            f"Both versions made exactly the same for {some(len(real), 'recording')}: there is nothing to choose between."
        )
    return 0


def _distrust(c: dict) -> str:
    """Why a judge is not believed."""
    said = [f"Of {c['worse']} deliberately worse ones it found {c['right']} and preferred {c['wrong']}."]
    if c["twice_same"] < c["twice"] or not c["twice"]:
        said.append(f"Of {some(c['twice'], 'pair')} of the same thing twice {c['twice_same']} were ties.")
    if not c.get("alike", 1):
        said.append("No pair could be made that tells it from one who only goes by something plain.")
    elif c.get("alike") and c["alike_right"] * 2 <= c["alike"]:
        said.append(
            "It may only go by something plain: it missed nonsense that is as bright, as long and as colourful as the original."
        )
    if c["open"]:
        said.append(f"It may only go by which side is {' or '.join(c['open'][:4])}.")
    return " ".join(said)


def _find(args: argparse.Namespace, cfg: dict, work: Path, own: bool, notes: list[str]) -> judging.Judge | None:
    """A connected model that can see pictures. A storyboard may also be judged by its words; thumbnails never."""
    try:
        return judging.find(cfg, work / "answers", own, True, args.at_once, say)
    except judging.NoJudge as blind:
        nobody = f"No judge that can see pictures is there: {blind}."
        how = "Connect one in Rushes' settings, or name one: --judge provider=... --judge model=... (docs/how-to/taste-bench.md)."
        if args.what == "thumbnails":
            notes.append(f"{nobody} Thumbnails cannot be judged without seeing them. {how}")
            return None
        try:
            judge = judging.find(cfg, work / "answers", own, False, args.at_once, say)
        except judging.NoJudge:
            notes.append(f"{nobody} {how}")
            return None
        notes.append(f"{nobody} The storyboards were judged by their words alone. {how}")
        return judge


# --------------------------------------------------------------------------------------------------------------- others
def _count_votes(lines: list[str], key: dict, doc: dict) -> dict:
    """The votes of one or more people, counted like the judges': one outcome per recording, by more than half of the
    people, and only of those who found the known pairs."""
    pairs = {p["id"]: p for p in doc["pairs"]}
    known = [r["pair"] for r in key["pairs"] if pairs[r["pair"]]["known"]]
    everybody = [page.read(line, key) for line in lines]

    def found(votes: dict[str, str]) -> bool:
        got = [votes.get(k) == pairs[k]["expect"] for k in known]
        preferred = any(votes.get(k) not in (None, "same", pairs[k]["expect"]) for k in known)
        return bool(got) and not preferred and sum(got) >= RIGHT_LEAST * len(got)

    people = [votes for votes in everybody if found(votes)]
    outcomes, alike, both = [], 0, 0
    for row in key["pairs"]:
        pair, votes = pairs[row["pair"]], [p[row["pair"]] for p in people or everybody if row["pair"] in p]
        if pair["known"] or len(votes) * 2 <= len(people or everybody):  # not shown for that, or most people skipped it
            continue
        outcome = next((k for k in ("new", "old") if votes.count(k) * 2 > len(people or everybody)), "same")
        outcomes.append(outcome)
        if (doc.get("check") or {}).get("trusted") and pair.get("looks") and pair.get("outcome"):
            both, alike = both + 1, alike + (outcome == pair["outcome"])
    t = verdict(doc["pairs"], outcomes)
    out, trick = len(everybody) - len(people), "the known pairs, in which one side is deliberately worse"
    if not people:
        summary = f"No verdict by the votes: {'nobody' if out > 1 else 'the one who voted has not'} found {trick}."
    else:
        summary = f"By {'one person' if len(people) == 1 else f'{len(people)} people'}: {t['summary']}"
        if out:
            summary += f" The votes of {'one more person' if out == 1 else f'{out} more people'} do not count: they did not find {trick}."
        if both:
            summary += f" The judges had the same opinion on {alike} of {both} recordings."
    right = sum(sum(v.get(k) == pairs[k]["expect"] for k in known) for v in everybody)
    return {**t, "people": len(everybody), "counted": len(people), "known": len(known) * len(everybody), "right": right,
            "verdict": t["verdict"] if people else None, "summary": summary}  # fmt: skip


def count_votes(args: argparse.Namespace) -> int:
    if not (args.run / "key.json").is_file():
        raise SystemExit(f"{args.run} is not a folder this command wrote")
    with alone(args.run):
        return _add_votes(args)


def _add_votes(args: argparse.Namespace) -> int:
    doc, key = recordings.load(args.run / "result.json"), recordings.load(args.run / "key.json")
    lines = [v.strip().lower() for v in args.votes]  # two people may well vote the same
    try:
        doc["votes"] = _count_votes(lines, key, doc)
    except (KeyError, TypeError, AttributeError, IndexError):  # not finished, or changed by hand
        raise SystemExit(f"{args.run} has no finished comparison") from None
    recordings.store(args.run / "votes.json", {"id": key["id"], "lines": lines})
    recordings.store(args.run / "result.json", doc)
    _write(args.run / "report.md", report(doc))
    print(doc["votes"]["summary"])
    return 0 if doc["votes"]["verdict"] and doc["votes"]["wins"] + doc["votes"]["losses"] else NO_VERDICT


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
                       help="an llm setting for the judge only, such as provider=openai, model=NAME or frames=true (default: the connected model)")  # fmt: skip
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
    for stream in (sys.stdout, sys.stderr):  # a console may not know every letter; that is no reason to end
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, signal.default_int_handler)  # a stopped job ends like Ctrl-C: with everything it started
    try:
        return args.fn(args)
    except (RushesError, profiles.ProfileError) as e:
        raise SystemExit(clean.cleaner()(str(e))) from None
    except OSError as e:  # a file where a folder belongs, a full disk, a name no file can have
        raise SystemExit(clean.cleaner()(f"stopped: {str(e)[:400]}")) from None
    except KeyboardInterrupt:
        say("\nstopped; the same command goes on from here")
        return 130


if __name__ == "__main__":
    code = main()
    if code == 130:  # a thread may still wait for another start of this command: nothing here is worth waiting for
        sys.stdout.flush()
        os._exit(code)
    sys.exit(code)
