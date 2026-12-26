"""Learn from my corrections (``rushes profile learn``): a profile diff proposed from fixes repeated take after take.

Each take keeps its own corrections: the applied-feedback log of its run (``<take>/_rushes/<profile>/feedback_log.json``,
``rushes.feedback_log/1``) and the per-take values in ``<take>/edits.json`` ``profile``. One deterministic rule per kind
of correction reads them across the takes that used the profile:

- ``profile``: a per-take value set on most takes (the captions band dragged up, music rejected, a style note for one
  video) proposes that key at the takes' median (numbers) or their common value (anything else).
- ``moves``: one kind of camera move rejected on most takes proposes turning that kind off where a key does
  (``flow`` -> ``moves.flow``, ``cut-cover`` -> ``moves.cover_screen_cuts``), else fewer moves (``moves.max_per_min``
  at half, or half the style's preset).
- ``answer``: the same answer in the storyboard's conversation in each of the last ``min_takes`` videos it was given in
  proposes the settings that give it everywhere (``storyboard.strategy.habit``), so it is not asked again.
- ``transitions``: one kind of transition answered the same way on most takes (made a straight cut, or given a style)
  proposes ``transitions.<kind>``, with the median of the lengths.
- ``graphics.hold``: card holds changed on most takes propose ``graphics.hold`` at the median of the takes' medians.

Invariants:

- A rule fires only on at least ``min_takes`` takes and ``min_share`` of the takes read (default 3 and 60 %).
- ``propose`` is read-only and returns rows ``{key, current, proposed, why, rule, evidence, confidence}``;
  ``evidence`` names the takes and the decision ids. ``confidence`` is the share of the takes that showed it.
- Every proposed value passes ``profiles.value_errors``; a key in ``locks`` goes to ``blocked_by_lock``.
- A row the user rejected (``reject``) is remembered with its evidence digest and not offered again for the same
  evidence; new evidence offers it again.
- A no to an ``answer`` row holds for that same answer for good; taking a yes back is a no too (``ask_again``).
  Test: tests/test_storyboard_habits.py::test_a_no_is_remembered
- ``rushes.keep_style`` asks the same rules (``changes_for``) about one finished video, with its own, stricter reading
  of what counts there. ``propose`` never reads who made a correction.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from .contract import RushesError
from .decision_id import digest
from .style_say import MOVES_PRESET as FEWER_MOVES_PRESET

MIN_TAKES = 3
MIN_SHARE = 0.6
MOVE_KIND_KEY = {"flow": ("moves.flow", False), "cut-cover": ("moves.cover_screen_cuts", False)}
SKIP_PROFILE_KEYS = frozenset(
    {"sound.sfx_mute", "cut.straight_joins"}
)  # ids of one take's sounds and joins: never a house-style value


def _read(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def take_record(take: Path, profile: str) -> dict | None:
    """One take's corrections for ``profile``: ``{take, profile, log}``; None when the take has neither a run of the
    profile nor per-take values."""
    take = Path(take)
    log = _read(take / "_rushes" / profile / "feedback_log.json").get("applied") or []
    edits = _read(take / "edits.json")
    if not log and not (take / "_rushes" / profile).is_dir():
        return None
    return {
        "take": take.name,
        "profile": edits.get("profile") or {},
        "log": log,
        "joins": edits.get("transitions") or [],
        "answers": answers_of(take),
    }


def answers_of(take: Path) -> dict[str, tuple[str, str]]:
    """What a person decided in the storyboard's conversation of this take and still stands: decision -> ``(choice, when)``.
    What was handed back to Rushes is no answer, nor is anything a program wrote."""
    from . import edit_log  # noqa: PLC0415

    if not (Path(take) / edit_log.LOG).is_file():
        return {}
    try:
        history = edit_log.load(take)
        state = edit_log.add_up(**history)
    except (OSError, RushesError):
        return {}
    off = {*state["undone"], *state["waiting"]}
    out = {}
    for op in history["operations"]:
        for c in op.get("set") or [] if op["op"] not in off else []:
            section, _, what = c["entry"].partition("/")
            if section != "strategy":
                continue
            given = c.get("to") or {}
            out.pop(what, None)
            if op["by"] == "person" and given.get("by") == "person" and not given.get("words"):
                out[what] = (given["choice"], op["at"])
    return out


def find_takes(root: Path, profile: str) -> list[Path]:
    """Take folders under ``root`` (it and its children) that hold a run of ``profile``."""
    root = Path(root)
    cands = [root, *sorted(p for p in root.iterdir() if p.is_dir())] if root.is_dir() else []
    return [p for p in cands if (p / "_rushes" / profile).is_dir()]


def _ids_for(rec: dict, pred) -> list[str]:  # noqa: ANN001 - callable(change) -> bool
    return sorted({r["id"] for r in rec["log"] if any(pred(c) for c in r.get("changes") or [])})


def _row(key: str, current: Any, proposed: Any, why: str, rule: str, hits: list[tuple[str, list[str]]], n: int) -> dict:
    return {
        "key": key,
        "current": current,
        "proposed": proposed,
        "why": why,
        "rule": rule,
        "evidence": {"takes": [t for t, _ in hits], "decisions": sorted({i for _, ids in hits for i in ids}), "of": n},
        "confidence": round(len(hits) / n, 3),
    }


def _fires(hits: list, n: int, min_takes: int, min_share: float) -> bool:
    return len(hits) >= min_takes and n > 0 and len(hits) / n >= min_share


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def rule_profile(prof: Any, recs: list[dict], min_takes: int, min_share: float) -> list[dict]:
    """Per-take values set on most takes: the median (numbers) or the value most takes share (anything else)."""
    n, rows = len(recs), []
    keys = sorted({k for r in recs for k in r["profile"]} - SKIP_PROFILE_KEYS)
    for key in keys:
        whole = dict if not key.startswith("transitions.") else ()  # how a transition looks is one value
        seen = [(r, r["profile"][key]) for r in recs if key in r["profile"]]
        seen = [(r, v) for r, v in seen if not isinstance(v, list) and not isinstance(v, whole)]
        if not seen:
            continue
        if all(_num(v) for _, v in seen):
            hits = seen
            med = statistics.median(float(v) for _, v in seen) if len(seen) > 1 else seen[0][1]
            cur = prof.get(key)
            whole = len(seen) > 1 and isinstance(cur, int) and not isinstance(cur, bool)
            proposed: Any = int(round(med)) if whole else med if len(seen) == 1 else round(med, 4)
            why = f"set on {len(seen)} of {n} takes; the median"
        else:
            common, _c = Counter(json.dumps(v) for _, v in seen).most_common(1)[0]
            hits = [(r, v) for r, v in seen if json.dumps(v) == common]
            proposed, why = json.loads(common), f"set to this on {len(hits)} of {n} takes"
        if not _fires(hits, n, min_takes, min_share):
            continue
        ev = [(r["take"], _ids_for(r, lambda c, k=key: c.get("path") == f"profile.{k}")) for r, _ in hits]
        rows.append(_row(key, prof.get(key), proposed, why, "profile", ev, n))
    return rows


def rule_moves(prof: Any, recs: list[dict], min_takes: int, min_share: float) -> list[dict]:
    """One kind of camera move rejected on most takes: that kind off, or fewer moves."""
    n = len(recs)
    by_kind: dict[str, list[tuple[str, list[str]]]] = {}
    for r in recs:
        kinds: dict[str, set[str]] = {}
        for e in r["log"]:
            if e.get("action") != "reject":
                continue
            for c in e.get("changes") or []:
                v = c.get("value")
                if c.get("path") == "moves" and isinstance(v, dict) and v.get("hide") and v.get("kind"):
                    kinds.setdefault(str(v["kind"]), set()).add(e["id"])
        for k, ids in kinds.items():
            by_kind.setdefault(k, []).append((r["take"], sorted(ids)))
    rows, fewer = [], []
    for kind, hits in sorted(by_kind.items()):
        if not _fires(hits, n, min_takes, min_share):
            continue
        if kind in MOVE_KIND_KEY:
            key, val = MOVE_KIND_KEY[kind]
            rows.append(_row(key, prof.get(key), val, f"{kind} moves rejected on {len(hits)} of {n} takes", "moves", hits, n))
        else:
            fewer.append((kind, hits))
    if fewer:
        from .notes import style_value  # noqa: PLC0415

        cur = prof.get("moves.max_per_min") or 0
        preset = FEWER_MOVES_PRESET.get(str(prof.get("moves.style")), 8)
        new = style_value("moves.max_per_min", "fewer", preset // 2, cur)
        merged: dict[str, set[str]] = {}
        for _, hs in fewer:
            for take, ids in hs:
                merged.setdefault(take, set()).update(ids)
        hits = [(t, sorted(ids)) for t, ids in sorted(merged.items())]
        kinds = ", ".join(k for k, _ in fewer)
        top = max(len(hs) for _, hs in fewer)
        row = _row("moves.max_per_min", cur, new, f"{kinds} moves rejected on {top} of {n} takes", "moves", hits, n)
        row["confidence"] = round(top / n, 3)
        rows.append(row)
    return rows


def rule_graphics_hold(prof: Any, recs: list[dict], min_takes: int, min_share: float) -> list[dict]:
    """Card holds changed on most takes: ``graphics.hold`` at the median of each take's median hold."""
    n, hits, meds = len(recs), [], []
    for r in recs:
        holds, ids = [], set()
        for e in r["log"]:
            for c in e.get("changes") or []:
                v = c.get("value")
                if c.get("path") == "graphics" and isinstance(v, dict) and _num(v.get("hold")):
                    holds.append(float(v["hold"]))
                    ids.add(e["id"])
        if holds:
            hits.append((r["take"], sorted(ids)))
            meds.append(statistics.median(holds))
    if not _fires(hits, n, min_takes, min_share):
        return []
    new = round(statistics.median(meds), 3)
    why = f"card holds changed on {len(hits)} of {n} takes; the median hold"
    return [_row("graphics.hold", prof.get("graphics.hold"), new, why, "graphics.hold", hits, n)]


def rule_answers(prof: Any, recs: list[dict], min_takes: int, min_share: float) -> list[dict]:
    """The same answer in the last ``min_takes`` videos where the question was answered: the settings that give it."""
    from .storyboard import strategy  # noqa: PLC0415

    rows = []
    for what in strategy.HABITS:
        given = [(r["answers"][what][1], r["take"], r["answers"][what][0]) for r in recs if what in (r.get("answers") or {})]
        last = sorted(given)[-min_takes:]
        if len(last) < min_takes or len({choice for *_, choice in last}) > 1:
            continue
        wanted = strategy.habit(what, last[0][2], prof)
        if not wanted or all(strategy.own(prof, k) and prof.get(k) == v for k, v in wanted.items()):
            continue
        why = f"your answer to “{strategy.ABOUT[what]}” in your last {len(last)} videos"
        hits = [(take, []) for _, take, _ in last]
        rows += [
            _row(k, prof.get(k), v, why, "answer", hits, len(last)) | {"what": what, "choice": last[0][2]}
            for k, v in wanted.items()
        ]
    return rows


def join_kind(change: dict) -> str:
    """The entry of ``[transitions]`` one changed join goes by."""
    from .feedback import CHAPTER  # noqa: PLC0415

    join = change["value"]["join"]
    return "layout" if join.startswith("layout") else "chapter" if change.get("scope") == CHAPTER else join


def rule_transitions(prof: Any, recs: list[dict], min_takes: int, min_share: float) -> list[dict]:
    """One kind of transition changed to the same look on most takes: that look for the kind, in every video. The way into
    and out of a clip are two kinds; both ways between the presenter and the screen are one."""
    n = len(recs)
    looks: dict[str, list[tuple[str, str, float | None, list[str]]]] = {}
    for r in recs:
        stands = r.get("joins")  # what was taken back since is no answer: the one before it holds again
        last: dict[str, tuple[str, dict, str]] = {}  # the join -> its kind, what it was given last, the decision
        for e in r["log"]:
            for c in e.get("changes") or []:
                v = c.get("value")
                if c.get("path") == "transitions" and isinstance(v, dict) and v.get("join") and v.get("style"):
                    if stands is not None and v not in stands:
                        continue
                    where = json.dumps([v["join"], v.get("t"), v.get("rush"), v.get("insert"), v.get("cold_open")])
                    last.pop(where, None)
                    last[where] = (join_kind(c), v, e["id"])
        mine: dict[str, dict[str, list[tuple[float | None, str]]]] = {}
        for kind, v, i in last.values():
            mine.setdefault(kind, {}).setdefault(v["style"], []).append((v.get("duration_s"), i))
        for kind, styles in mine.items():  # the look this take gave most of them
            style, got = max(styles.items(), key=lambda x: len(x[1]))
            secs = [float(s) for s, _ in got if s is not None and _num(s)]
            looks.setdefault(kind, []).append(
                (r["take"], style, statistics.median(secs) if secs else None, sorted({i for _, i in got}))
            )
    rows = []
    for kind, seen in sorted(looks.items()):
        style, _c = Counter(s for _, s, _, _ in seen).most_common(1)[0]
        hits = [x for x in seen if x[1] == style]
        if not _fires(hits, n, min_takes, min_share):
            continue
        secs = [x[2] for x in hits if x[2] is not None]
        new = {"style": style} | ({"duration_s": round(statistics.median(secs), 2)} if secs and style != "none" else {})
        key, what = f"transitions.{kind}", "made straight cuts" if style == "none" else f"changed to a {style}"
        why = f"transitions {what} on {len(hits)} of {n} takes"
        rows.append(_row(key, prof.get(key), new, why, "transitions", [(x[0], x[3]) for x in hits], n))
    return rows


RULES = (rule_answers, rule_profile, rule_moves, rule_transitions, rule_graphics_hold)


def evidence_digest(row: dict) -> str:
    if row["rule"] == "answer":  # a no holds for this answer, however many more videos give it
        return digest([row["key"], row["proposed"], "answer"])[:16]
    return digest([row["key"], row["proposed"], sorted(row["evidence"]["takes"]), row["evidence"]["decisions"]])[:16]


def rejected_path(profile_name: str) -> Path:
    """Rows the user rejected: ``<user data>/learn/<profile>.json`` (``{"rejected": {key: [evidence digest]}}``)."""
    from .util import user_data_dir  # noqa: PLC0415

    return user_data_dir() / "learn" / f"{profile_name}.json"


def remember_rejected(profile_name: str, rows: list[dict]) -> None:
    from .cache import atomic_write  # noqa: PLC0415

    p = rejected_path(profile_name)
    doc = _read(p) or {"rejected": {}}
    for r in rows:
        doc["rejected"].setdefault(r["key"], [])
        if (d := evidence_digest(r)) not in doc["rejected"][r["key"]]:
            doc["rejected"][r["key"]].append(d)
    p.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(p) as tmp:
        Path(tmp).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def changes_for(prof: Any, recs: list[dict], min_takes: int, min_share: float) -> tuple[list[dict], list[dict]]:
    """``(rows, invalid)``: what every rule proposes from these takes' records, without the values the profile already
    has and with the ones the schema refuses split off."""
    from .profiles import value_errors  # noqa: PLC0415

    rows, invalid = [], []
    for rule in RULES:
        for row in rule(prof, recs, min_takes, min_share):
            if row["proposed"] == row["current"] and row["rule"] != "answer":
                continue  # an answer that is what the profile does already still says: do not ask
            if any(r["key"] == row["key"] for r in rows):
                continue
            if errs := value_errors(prof, {row["key"]: row["proposed"]}):
                invalid.append({**row, "errors": errs})
                continue
            rows.append(row)
    return rows, invalid


ANSWERED = "you answered this the same way in your last videos"  # provenance of a setting that settles a question


def settled(prof: Any) -> list[dict]:
    """The questions the profile answers because the person said so in the conversation: ``{what, about, values}``."""
    from .storyboard import strategy  # noqa: PLC0415

    own = [k for k, why in prof.provenance.items() if why == ANSWERED and strategy.own(prof, k)]
    rows = {what: {k: prof.get(k) for k in own if k.startswith(f"{sec}.")} for what, sec in strategy.HABITS.items()}
    return [{"what": what, "about": strategy.ABOUT[what], "values": values} for what, values in rows.items() if values]


def offer(prof: Any, take: Path) -> dict | None:
    """What to ask once in the conversation of ``take``: the answer it just gave for the third time, with the settings it
    would become. ``own``: they go into the profile in use; else into a new one called ``name``. None: nothing to ask."""
    from .keep_style import _own, free_name  # noqa: PLC0415
    from .profiles import shared_file  # noqa: PLC0415

    here = answers_of(take)
    if not here:
        return None
    recs = [r for t in find_takes(take.parent, prof.name) if (r := take_record(t, prof.name)) is not None]
    rows = rule_answers(prof, recs, MIN_TAKES, MIN_SHARE)
    no = _read(rejected_path(prof.name)).get("rejected") or {}
    from .profile_proposal import locked  # noqa: PLC0415

    for what in here:
        mine = [r for r in rows if r["what"] == what and take.name in r["evidence"]["takes"]]
        if mine and not locked(prof, mine)[1] and not any(evidence_digest(r) in (no.get(r["key"]) or []) for r in mine):
            own = _own(prof) and not shared_file(Path(prof.path))
            return {"what": what, "times": MIN_TAKES, "keys": [r["key"] for r in mine], "own": own,
                    "name": prof.name if own else free_name(prof)}  # fmt: skip
    return None


def ask_again(prof: Any, whats: list[str]) -> list[str]:
    """Take the settings that settle these questions out of the profile again; the same answer is not offered anew."""
    from . import profile_edit, profile_proposal  # noqa: PLC0415

    rows = [r for r in settled(prof) if r["what"] in whats]
    if missing := sorted(set(whats) - {r["what"] for r in rows}):
        raise RushesError("usage", f"not settled in {prof.name}: {', '.join(missing)}", fix="see rushes profile learn")
    keys = {k: v for r in rows for k, v in r["values"].items()}
    profile_edit.unset_keys(profile_proposal.target(prof), list(keys), reason="ask me again")
    remember_rejected(prof.name, [{"key": k, "proposed": v, "rule": "answer"} for k, v in keys.items()])
    return list(keys)


def settle(prof: Any, takes: list[Path], keys: list[str]) -> None:
    """The person has answered about these settings another way (kept one from a finished video, or said it is for that
    video only): the corrections made up to now are not offered as another value for them."""
    d = propose(prof, takes)
    remember_rejected(prof.name, [r for r in d["rows"] if r["key"] in keys and r["rule"] != "answer"])


def propose(prof: Any, takes: list[Path], *, min_takes: int = MIN_TAKES, min_share: float = MIN_SHARE) -> dict:
    """The profile diff the corrections on ``takes`` support. Returns ``{rows, blocked_by_lock, rejected, invalid,
    takes}``; writes nothing."""
    from .profile_proposal import locked  # noqa: PLC0415

    recs = [r for t in takes if (r := take_record(t, prof.name)) is not None]
    rows, invalid = changes_for(prof, recs, min_takes, min_share)
    seen = _read(rejected_path(prof.name)).get("rejected") or {}
    rejected = [r for r in rows if evidence_digest(r) in (seen.get(r["key"]) or [])]
    rows = [r for r in rows if r not in rejected]
    from .style_rules import explained  # noqa: PLC0415

    open_rows, blocked = locked(prof, explained(prof, rows))
    return {
        "rows": open_rows,
        "blocked_by_lock": blocked,
        "rejected": rejected,
        "invalid": invalid,
        "takes": [r["take"] for r in recs],
        "settled": settled(prof),
        "min_takes": min_takes,
        "min_share": min_share,
    }


def text_report(d: dict) -> str:
    j = json.dumps
    lines = [f"read {len(d['takes'])} take(s); a rule needs {d['min_takes']} takes and {d['min_share']:.0%} of them"]
    for r in d["rows"]:
        ev = r["evidence"]
        lines.append(f"{r['says']}.")
        lines += [f"  {c['says']}" for c in r["conflicts"]]
        lines.append(
            f"  {r['key']}: {j(r['current'])} -> {j(r['proposed'])} ({r['why']}; confidence {r['confidence']:.0%}; "
            f"takes {', '.join(ev['takes'])}" + (f"; decisions {', '.join(ev['decisions'])}" if ev["decisions"] else "") + ")"
        )
    lines += [f"blocked_by_lock: {r['key']} -> {j(r['proposed'])} (locked)" for r in d["blocked_by_lock"]]
    lines += [f"rejected before: {r['key']} -> {j(r['proposed'])} (same evidence)" for r in d["rejected"]]
    lines += [f"invalid: {r['key']} -> {j(r['proposed'])}: {'; '.join(r['errors'])}" for r in d["invalid"]]
    lines += [
        f"not asked any more: {r['about']} ({', '.join(f'{k} = {j(v)}' for k, v in r['values'].items())})" for r in d["settled"]
    ]
    if not d["rows"]:
        lines.append("no correction repeats often enough to propose a profile change")
    elif "written" in d:
        lines.append(f"wrote {len(d['written'])} key(s) into {d['file']}" if d["written"] else "wrote nothing")
    else:
        lines.append("nothing written: add --write (and --accept key1,key2 to take only some rows, --reject to drop rows)")
    return "\n".join(lines)
