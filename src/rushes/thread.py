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

- The studio previews the same change it applies. Test: tests/test_conversation.py::test_preview_and_change_read_the_same_setting
- The thread tries a plain setting before asking a model. Test: tests/test_thread.py::test_a_plain_setting_precedes_the_model_in_the_thread
- A failed proposal never applies pending feedback. Test: tests/test_thread.py::test_failed_direction_has_one_plain_reply_and_does_not_repeat_model_output
- The thread is a record: deleting ``thread.json`` changes no edit. ``edits.json`` holds the result, as always.
- ``say`` never signs off and never starts a run: who signs off (``review.signoff``, ``--no-signoff``) is the run's
  choice, made by the person (the studio's autonomy dial), never by a message.
- Messages are appended under ``<take>/.thread.lock``; ids are ``m1``, ``m2``, ... in writing order.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import directions, notes, origin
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


def answer_offer(text: str, messages: list[dict], profile: str) -> dict | None:
    """A yes answers only the immediately preceding whole-video offer."""
    answer = notes.normal(text).rstrip(".!")
    if len(messages) < 2 or answer not in ("yes", "yes please", "yes, please", "no", "no thanks", "no, thanks"):
        return None
    request, reply = messages[-2:]
    if request.get("profile") != profile or reply.get("reply_to") != request["id"] or reply.get("status") != "unchanged":
        return None
    offer = notes.timed_style(request["text"])
    if offer and reply["text"] == offer["why"]:
        if answer.startswith("no"):
            return {"understood": False, "refused": True, "message": "Nothing changed."}
        return {"understood": False, "note": offer["options"][0]["text"]}
    return None


def _note_change(row: dict) -> dict:
    """An applied note in the same words for the proposal and the reply."""
    if "key" in row:
        return {"profile": {row["key"]: row["value"]}, "say": row["say"], "t": None}
    if "cut" in row:
        entry = {"id": row["target"], "action": "change", "sid": row["cut"][0]}
        say = "Remove this sentence"
    elif "keep" in row:
        entry = {"id": row["target"], "action": "reject"}
        say = "Put back the removed sentence"
    elif "change" in row:
        entry = {"id": row["change"], "action": "change", "hold": row["hold"]}
        what = "insert" if row["change"].startswith("broll:") else "graphic"
        say = f"Hold the {what} for {row['hold']:g} seconds"
    else:
        entry = {"id": row["reject"], "action": "reject"}
        what = {"hide_caption": "caption", "no_zoom": "zoom", "no_graphic": "graphic", "no_broll": "insert"}
        say = f"Hide the {what[row['intent']]}"
    return {"decision": entry, "say": say, "t": row["t"]}


def read_change(
    ctx: Any,
    profile: Any,
    text: str,
    at: float | None,
    selected: str | None,
    messages: list[dict],
    *,
    meant: list[int] | None = None,
    peek: bool = False,
    review: fb.TurnReview | None = None,
) -> tuple[dict, dict | None, bool]:
    """The proposal, its original note if any, and whether a model may try. Only this request is tried,
    counting earlier notes so asking for the same step again takes another step."""
    if offer := answer_offer(text, messages, profile.name):
        parsed = {"text": text, "changes": [], "via": "rules", "message": offer.get("note", ""), **offer}
    else:
        parsed = directions.parse_to_run(ctx, profile, text, at=at, selected=selected, meant=meant, review=review)
    if parsed["understood"] or parsed.get("refused"):
        return parsed, None, False
    note = {"text": parsed.get("note", text), "scope": "video", "t": float(at or 0)}
    probe = fb.apply_to_run(
        ctx,
        profile,
        dry_run=True,
        peek=peek,
        review=review,
        direction=_merge({}, parsed, note),
        prior_notes=fb.read_doc(ctx.take).get("notes", []),
    )
    row = probe["notes"][0]
    if row["status"] == "applied":
        change = _note_change(row) | {"stage": probe["rerun_from"]}
        parsed = {
            **parsed,
            "understood": True,
            "via": "rules",
            "changes": [change],
            "message": change["say"],
            "effect": probe["effect"],
        }
    return parsed, note, row["status"] == "not_understood"


def _merge(doc: dict, parsed: dict, note: dict | None) -> dict:
    """``feedback.json`` with the parsed direction's entries in it (one entry per decision id: the newest wins) or,
    when nothing read it, the note (once)."""
    doc = {"schema": "rushes.feedback/1", **{k: v for k, v in doc.items() if k != "schema"}}
    decisions = list(doc.get("decisions") or [])
    profile = dict(doc.get("profile") or {})
    # The value shown for a relative note is a preview. Applying both would take the step twice.
    for c in [] if note else parsed.get("changes") or []:
        if "decision" in c:
            decisions = [d for d in decisions if d["id"] != c["decision"]["id"]] + [c["decision"]]
        else:
            profile |= c["profile"]
    doc["decisions"] = decisions
    if profile:
        doc["profile"] = profile
    if note is not None:
        saved = list(doc.get("notes") or [])
        if notes.relative(note) or not any(n.get("t") == note["t"] and n.get("text") == note["text"] for n in saved):
            saved.append(note)
        doc["notes"] = saved
    return doc


def _reply(parsed: dict, res: dict, note: dict | None) -> tuple[str, str, list[str]]:
    """(status, the answer in the past tense, each change in plain words)."""
    if parsed.get("refused"):  # understood, and it would spoil the picture: the answer says what works instead
        return "unchanged", parsed["message"], []
    said = [c["say"] for c in parsed.get("changes") or []]
    mine = next((n for n in reversed(res["notes"]) if note and n["t"] == note["t"] and n["text"] == note["text"]), None)
    if mine is not None and mine["status"] == "applied":
        said = [_note_change(mine)["say"]]
    if res["edits_changed"] or res["always"]:
        stage = res["rerun_from"]
        tail = f" The re-run starts at {stage}; the stages before it are kept." if stage else ""
        return "applied", "Changed: " + "; ".join(s.rstrip(".") for s in said) + "." + tail, said
    if mine is not None and mine["status"] == "already" and mine.get("why"):
        return "unchanged", mine["why"], []
    if parsed.get("understood"):
        return "unchanged", "Nothing changed: the edit already does that.", said
    why = (mine or {}).get("why") or (mine or {}).get("status") or ""
    msg = parsed.get("message") or f"{directions.NOT_APPLIED}. {directions.KEPT}"
    if why and why not in msg and (mine or {}).get("status") != "not_understood":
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
        parsed, note, unknown = read_change(ctx, base_profile, clean, at, selected, said_before)
        if llm and unknown:
            parsed = directions.parse_to_run(ctx, base_profile, clean, at=at, selected=selected, llm=True, messages=said_before)
            if parsed["understood"]:
                note = None
        if parsed.get("refused"):  # asking for clarification must not apply earlier notes
            res = fb.apply_to_run(ctx, base_profile, decisions=[], dry_run=True)
        else:
            with origin.acting(origin.MODEL if parsed.get("via") == "model" else origin.who()):
                before = fb.read_doc(take)
                fb.save(take, run, _merge(before, parsed, note), base_profile)
            if parsed.get("note") or (llm and unknown and note):
                res = fb.apply_to_run(ctx, base_profile, direction=_merge({}, parsed, note), prior_notes=before.get("notes", []))
            else:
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
