"""A take's steering thread (#40): ``<take>/thread.json`` (``rushes.thread/1``), what the person said in plain words and
what Rushes did with each message.

A message is never a second way to edit. ``say`` reads it like ``rushes feedback parse`` (the direction grammar, and
with ``llm`` the profile's language model, ADR 0002), turns it into normal ``feedback.json`` entries (a decision entry
or a per-take profile value) or, when nothing reads it, a note at the playhead (the phrasebook of ``rushes.notes`` may
still apply it; the rest stays listed for whoever drives Rushes), then applies just this message like ``rushes
feedback apply``. The answer says in the past tense what changed, the decision ids it touched and the earliest stage
that reads them (``rerun_from``): a plain ``rushes run`` afterwards re-runs that stage and what depends on it, and the
cache keeps every stage before it.

Invariants:

- The thread is a record: deleting ``thread.json`` changes no edit. ``edits.json`` holds the result, as always.
- ``say`` never signs off and never starts a run: who signs off (``review.signoff``, ``--no-signoff``) is the run's
  choice, made by the person (the studio's autonomy dial), never by a message.
- Messages are appended under ``<take>/.thread.lock``; ids are ``m1``, ``m2``, ... in writing order.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import directions
from . import feedback as fb

FILE = "thread.json"
LOCK = ".thread.lock"
MAX_MESSAGES = 2000  # a thread longer than this keeps its newest messages


def path(take: Path) -> Path:
    return Path(take) / FILE


def load(take: Path) -> dict:
    """``<take>/thread.json``, or an empty thread when there is none yet."""
    from .artifacts import read_artifact  # noqa: PLC0415

    p = path(take)
    if not p.exists():
        return {"schema": "rushes.thread/1", "messages": []}
    return read_artifact(p, "thread")


def _merge(doc: dict, parsed: dict, note: dict | None) -> dict:
    """``feedback.json`` with the parsed direction's entries in it (one entry per decision id: the newest wins) or,
    when nothing read it, the note (once)."""
    doc = {"schema": "rushes.feedback/1", **{k: v for k, v in doc.items() if k != "schema"}}
    decisions = list(doc.get("decisions") or [])
    profile = dict(doc.get("profile") or {})
    for c in parsed.get("changes") or []:
        if "decision" in c:
            decisions = [d for d in decisions if d["id"] != c["decision"]["id"]] + [c["decision"]]
        else:
            profile |= c["profile"]
    doc["decisions"] = decisions
    if profile:
        doc["profile"] = profile
    if note is not None:
        notes = list(doc.get("notes") or [])
        if not any(n.get("t") == note["t"] and n.get("text") == note["text"] for n in notes):
            notes.append(note)
        doc["notes"] = notes
    return doc


def _apply(ctx: Any, profile: Any, parsed: dict, note: dict | None, *, take_choice=None, record=True) -> dict:
    """A turn never applies unrelated pending feedback. Save its entries only after the safety checks."""
    if not parsed.get("refused"):
        try:
            return fb.apply_to_run(
                ctx,
                profile,
                direction=_merge({}, parsed, note),
                take_choice=take_choice,
                record_direction=_merge(fb.read_doc(ctx.take), parsed, note) if record else None,
                via=parsed.get("via") or "rules",
                review_mixed=fb.MIXED in parsed.get("warnings", []),
            )
        except fb.UnsafeCut as error:
            parsed.update(refused=True, message=error.message, changes=[])
    return {
        "applied": [],
        "changes": [],
        "notes": [],
        "conflicts": [],
        "edits_changed": False,
        "warnings": [],
        "rerun_from": None,
        "next": None,
    }


def _reply(parsed: dict, res: dict, note: dict | None) -> tuple[str, str, list[str]]:
    """(status, the answer in the past tense, each change in plain words)."""
    if parsed.get("refused"):  # understood, and it would spoil the picture: the answer says what works instead
        return "unchanged", parsed["message"], []
    said = [c["say"] for c in parsed.get("changes") or []]
    if res.get("review"):
        items = [line.split(" (proposed by")[0] for line in said]
        reason = fb.MIXED if fb.MIXED in res["warnings"] else "Proposed changes would remove more than half the video."
        return "unchanged", reason + " " + ". ".join(items) + ".", items
    mine = next((n for n in res["notes"] if note and n["t"] == note["t"] and n["text"] == note["text"]), None)
    if mine is not None and mine["status"] == "applied":
        what = mine.get("why") or ", ".join(f"{c['op']} {c['path']}" for c in mine.get("changes") or [])
        said = [f"Applied the note: {what}" if what else "Applied the note"]
    if res["edits_changed"] or res["always"]:
        stage = res["rerun_from"]
        tail = f" The re-run starts at {stage}; the stages before it are kept." if stage else ""
        return "applied", "Changed: " + "; ".join(s.rstrip(".") for s in said) + "." + tail, said
    if parsed.get("understood"):
        return "unchanged", "Nothing changed: the edit already does that.", said
    why = (mine or {}).get("why") or (mine or {}).get("status") or ""
    msg = parsed.get("message") or f"{directions.NOT_APPLIED}. {directions.KEPT}"
    if note and (mine or {}).get("status") == "not_understood":
        msg = f"{directions.NOT_APPLIED} — {directions.noted(note['text'])}"
    elif why and why not in msg:
        msg += f" (the note: {why})"
    return "noted", msg, []


def say(
    ctx: Any,
    base_profile: Any,
    text: str,
    *,
    at: float | None = None,
    selected: str | None = None,
    llm: bool = False,
) -> dict:
    """Append ``text`` (about the playhead ``at``, output seconds, or the ``selected`` decision id) and Rushes's
    answer to the thread, after applying it as feedback. Returns ``{message, reply, apply, rerun_from, next}``."""
    from .artifacts import write_artifact  # noqa: PLC0415
    from .cache import file_lock  # noqa: PLC0415
    from .contract import RushesError  # noqa: PLC0415
    from .util import now  # noqa: PLC0415

    clean = (text or "").strip()
    if not clean:
        raise RushesError("usage", "the message is empty", fix='rushes thread say <take> --text "cut the long pause"')
    take = Path(ctx.take)
    with file_lock(take / LOCK):
        thread = load(take)
        said_before = thread["messages"]
        parsed = directions.parse_to_run(ctx, base_profile, clean, at=at, selected=selected, llm=llm, messages=said_before)
        note = (
            None
            if parsed.get("understood") or parsed.get("refused")
            else {"t": float(at or 0.0), "text": clean, "scope": "video"}
        )
        res = _apply(ctx, base_profile, parsed, note)
        status, answer, said = _reply(parsed, res, note)
        msgs = list(thread["messages"])
        n = int(msgs[-1]["id"].removeprefix("m")) if msgs else 0
        stamp = now()
        mine = {"id": f"m{n + 1}", "from": "you", "text": clean, "at": stamp, "profile": base_profile.name}
        mine |= {"t": at, "decision": selected}
        decided = sorted({c["source"] for c in res["changes"] if str(c.get("source", "")).count(":")})
        reply = {"id": f"m{n + 2}", "from": "rushes", "text": answer, "at": stamp, "reply_to": mine["id"]}
        reply |= {"status": status, "changes": said, "decisions": decided, "rerun_from": res["rerun_from"]}
        msgs = [*msgs, mine, reply][-MAX_MESSAGES:]
        write_artifact(path(take), "thread", {"messages": msgs})
    return {
        "message": mine,
        "reply": reply,
        **({"proposal": parsed} if res.get("review") else {}),
        "apply": {k: res[k] for k in ("applied", "changes", "notes", "conflicts", "edits_changed", "warnings")},
        "rerun_from": res["rerun_from"],
        "next": res["next"],
        "warnings": [*(parsed.get("warnings") or []), *res["warnings"]],
    }
