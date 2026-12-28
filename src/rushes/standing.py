"""What every turn of a conversation about an edit carries, however long the conversation is.

A turn is one request: the job's editing skills and the person's rules in the system message, then what is already
decided in this project, then the earlier talk, then what the person says now. Only the talk is ever shortened
(``skill_guides.with_talk``), from its oldest line on; when the rest has no room the turn stops with a plain message
(``llm.NoRoom``). Nothing is carried from one request to the next, so there is nothing a model could forget.

Invariants:
- A service gets earlier messages only from this profile. Test: tests/test_standing.py::test_only_this_profiles_messages_reach_the_service
- The 60th turn has the skills, the rules and the decisions of the first, byte for byte. Test: tests/test_standing.py::test_the_sixtieth_turn_has_what_the_first_had
- The person's rules come from the profile, never from the take or the talk. Test: tests/test_standing.py::test_rules_come_from_the_profile_only
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Standing:
    """What a turn carries besides the skills: ``rules`` and ``decided`` always whole, ``talk`` as far as there is room."""

    rules: str = ""
    decided: str = ""
    talk: list[str] = field(default_factory=list)


def rules(profile: Any) -> str:
    """The person's own rules, from their profile: how their videos should look and what may never be changed."""
    notes = " ".join(str(profile.get("style.notes") or "").split())
    locks = [str(k) for k in profile.get("locks") or []]
    rows = [f"- {notes}"] if notes else []
    rows += [f"- Never change these settings: {', '.join(locks)}."] if locks else []
    head = "The person's own rules. They hold for every request and override the editing guidance:"
    return "\n".join([head, *rows]) if rows else ""


def decided(take: Path, run: Path, pack: dict, *, structure_only: bool = False) -> str:
    """What the person already decided in this project, in plain words: the brief, the settings chosen for this video and
    every decision they made about the edit."""
    from . import directions, edit_log, feedback  # noqa: PLC0415
    from .artifacts import read_artifact  # noqa: PLC0415

    rows = []
    if (take / edit_log.LOG).is_file():
        brief = " ".join(str(edit_log.snapshot(take).get("brief") or "").split())
        rows += [f"- What the video is for: {brief}"] if brief else []
    doc = feedback.read_doc(take)
    edits = read_artifact(take / "edits.json", "edits") if (take / "edits.json").exists() else {}
    chosen = {**(edits.get("profile") or {}), **(doc.get("profile") or {})}
    rows += [f"- {key} = {json.dumps(value, ensure_ascii=False)}" for key, value in sorted(chosen.items())]
    log = run / feedback.LOG_FILE
    applied = read_artifact(log, "feedback_log")["applied"] if log.exists() else []
    known = {f["id"] for sec in feedback.KINDS for f in pack.get(sec) or []}
    entries = {r["id"]: {"id": r["id"], "action": r["action"]} for r in applied if r["id"] in known}
    entries |= {d["id"]: d for d in doc.get("decisions") or []}
    for entry in entries.values():
        if structure_only:
            # A revision, matching key or annotation may quote the original footage.
            choice = {k: v for k, v in entry.items() if k not in ("rev", "key", "note")}
            rows.append("- " + json.dumps(choice, ensure_ascii=False))
        else:
            rows.append(f"- {directions.describe(entry, pack)}")
    return "\n".join(["Already decided in this project. Keep it unless the reviewer now says otherwise:", *rows]) if rows else ""


def talk(messages: list[dict]) -> list[str]:
    """The thread as lines, oldest first."""
    return [f"{'reviewer' if m['from'] == 'you' else 'Rushes'}: {' '.join(m['text'].split())}" for m in messages]


def standing(
    take: Path, run: Path, pack: dict, profile: Any, messages: list[dict] | None = None, *, structure_only: bool = False
) -> Standing:
    history, mine = [], set()
    for message in messages or []:
        if message["from"] == "you":
            if not profile.name or message.get("profile") != profile.name:
                continue
            if message.get("id"):
                mine.add(message["id"])
        elif structure_only or message.get("reply_to") not in mine or message.get("profile", profile.name) != profile.name:
            continue
        history.append(message)
    return Standing(rules(profile), decided(Path(take), Path(run), pack, structure_only=structure_only), talk(history))
