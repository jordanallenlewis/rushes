"""A take's steering thread (#40): ``<take>/thread.json`` (``rushes.thread/1``), what the person said in plain words and
what Rushes did with each message.

A message is never a second way to edit. ``say`` reads it like ``rushes feedback parse`` (the direction grammar, and
with ``llm`` the profile's language model, ADR 0002), turns it into normal ``feedback.json`` entries (a decision entry
or a per-take profile value) or, when nothing reads it, a note at the playhead (the phrasebook of ``rushes.notes`` may
still apply it; the rest stays listed for whoever drives Rushes), then applies the feedback file like ``rushes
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

from . import directions, origin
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


def _record(p: Path, kind: str) -> dict:
    from .artifacts import read_artifact  # noqa: PLC0415

    return read_artifact(p, kind) if p.exists() else {}


def _merge(
    doc: dict,
    parsed: dict,
    note: dict | None,
    waits: set[str] | None = None,
    together: bool = False,
    held: set[str] | None = None,
    index: dict | None = None,
) -> dict:
    """``feedback.json`` with the parsed direction's entries in it (one entry per decision id: the newest wins) or,
    when nothing read it, the note (once). ``waits`` (``feedback.waits``): the decisions of the file that are not in the edit
    yet. ``held`` (``feedback.choices``): what the file has held since the message was sent, for one that had to wait. The
    last one asked for counts: what was chosen after the message stays, and of what was there only what waits and the message
    does not name. The message is applied on its own, or, with ``together`` (the whole file is applied next), the two become
    one entry. ``index``: the decisions of the review, to find what a decision and a value for the whole video both set, such as
    the corner of the camera picture: that has one place in the file too."""
    waits, index = waits or set(), index or {}
    doc = {"schema": "rushes.feedback/1", **{k: v for k, v in doc.items() if k != "schema"}}
    decisions = list(doc.get("decisions") or [])
    profile = dict(doc.get("profile") or {})
    for c in parsed.get("changes") or []:
        if "decision" in c:
            entry = c["decision"]
            old = next((d for d in decisions if d["id"] == entry["id"]), None)
            if old and together:
                entry = fb.added(old, entry) if entry["id"] in waits else entry
            elif old:
                entry = fb.stay(old, entry, entry["id"] in waits, fb.choices(doc) if held is None else held) or entry
            decisions = [d for d in decisions if d["id"] != entry["id"]] + [entry]
            for k in fb.values_of(c["decision"], index).keys() & profile.keys():
                if held is None or fb.setting_fp(k, profile[k]) in held:
                    del profile[k]
        else:
            later = {k for k, v in profile.items() if held is not None and fb.setting_fp(k, v) not in held}
            decisions, by_hand = fb.one_name(decisions, c["profile"], index, held)
            profile |= {k: v for k, v in c["profile"].items() if k not in later | by_hand}
    doc["decisions"] = decisions
    if profile:
        doc["profile"] = profile
    if note is not None:
        notes = list(doc.get("notes") or [])
        if not any(n.get("t") == note["t"] and n.get("text") == note["text"] for n in notes):
            notes.append(note)
        doc["notes"] = notes
    return doc


def _reply(parsed: dict, res: dict, note: dict | None) -> tuple[str, str, list[str]]:
    """(status, the answer in the past tense, each change in plain words)."""
    if parsed.get("refused"):  # understood, and it would spoil the picture: the answer says what works instead
        return "unchanged", parsed["message"], []
    said = [c["say"] for c in parsed.get("changes") or []]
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
    if why and why not in msg:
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
    take, run = Path(ctx.take), Path(ctx.outdir)
    with file_lock(take / LOCK):
        thread = load(take)
        said_before = thread["messages"]
        parsed = directions.parse_to_run(ctx, base_profile, clean, at=at, selected=selected, llm=llm, messages=said_before)
        note = (
            None
            if parsed.get("understood") or parsed.get("refused")
            else {"t": float(at or 0.0), "text": clean, "scope": "video"}
        )
        # what a language model read into the message is the model's choice, not the person's
        with origin.acting(origin.MODEL if parsed.get("via") == "model" else origin.who()):
            doc = fb.read_doc(take)
            waits = fb.waits(doc, _record(run / fb.LOG_FILE, "feedback_log"))
            fb.save(take, run, _merge(doc, parsed, note, waits, together=True, index=fb.reviewed(run)), base_profile)
        res = fb.apply_to_run(ctx, base_profile)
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
        "apply": {k: res[k] for k in ("applied", "changes", "notes", "conflicts", "edits_changed", "warnings")},
        "rerun_from": res["rerun_from"],
        "next": res["next"],
        "warnings": [*(parsed.get("warnings") or []), *res["warnings"]],
    }
