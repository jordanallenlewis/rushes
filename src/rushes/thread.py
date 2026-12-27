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


def with_saved_cuts(ctx: Any, doc: dict, parsed: dict) -> dict:
    """The same piece has one entry, both in the file and when applying this direction alone."""
    targets = {c["decision"]["id"] for c in parsed.get("changes", []) if c.get("decision", {}).keys() & {"sid", "sids"}}
    previous = {d["id"]: d for d in doc.get("decisions", []) if d["id"] in targets and d["id"].startswith("cut:")}
    if not previous:
        return parsed
    _, retired = fb.reviewed_entries(ctx.take, doc, ctx.outdir / fb.LOG_FILE)
    changes = []
    for change in parsed.get("changes", []):
        entry = change.get("decision", {})
        old = previous.get(entry.get("id"))
        if old and fb.entry_fp(old) not in retired:
            if old.get("rev") != entry.get("rev") or old["action"] == "reject":
                return {
                    "understood": False,
                    "refused": True,
                    "changes": [],
                    "message": "This part already has a different choice, so nothing changed.",
                }
            if old["action"] == "change":
                ids = sorted({sid for d in (old, entry) for sid in d.get("sids", [d.get("sid")]) if sid is not None})
                combined = {k: v for k, v in (old | entry).items() if k not in ("sid", "sids")}
                combined.update({"sid": ids[0]} if len(ids) == 1 else {"sids": ids})
                change = {**change, "decision": combined}
        changes.append(change)
    return {**parsed, "changes": changes}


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


def _reply(parsed: dict, res: dict, note: dict | None) -> tuple[str, str, list[str]]:
    """(status, the answer in the past tense, each change in plain words)."""
    if parsed.get("refused"):
        return "unchanged", parsed["message"], []
    said = [c["say"] for c in parsed.get("changes") or []]
    mine = next((n for n in res["notes"] if note and n["t"] == note["t"] and n["text"] == note["text"]), None)
    if mine is not None and mine["status"] == "applied":
        labels = {
            "captions_bigger": "Captions 15% bigger, whole video",
            "captions_smaller": "Captions 15% smaller, whole video",
            "music_quieter": "Music 3 dB quieter, whole video",
            "music_louder": "Music 3 dB louder, whole video",
            "no_music": "Music off, whole video",
            "no_sfx": "Sound effects off, whole video",
            "tighter": "Maximum pause 20% shorter, whole video",
            "looser": "Maximum pause 25% longer, whole video",
        }
        said = [labels.get(mine.get("intent"), mine["text"])]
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
        saved = fb.read_doc(take)
        parsed = with_saved_cuts(ctx, saved, parsed)
        note = (
            None
            if parsed.get("understood") or parsed.get("refused")
            else {"t": float(at or 0.0), "text": clean, "scope": "video"}
        )
        # what a language model read into the message is the model's choice, not the person's
        with origin.acting(origin.MODEL if parsed.get("via") == "model" else origin.who()):
            if not parsed.get("refused"):
                fb.save(take, run, _merge(saved, parsed, note), base_profile)
        res = fb.apply_to_run(ctx, base_profile, direction=_merge({}, parsed, None) if parsed.get("refused") else None)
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
