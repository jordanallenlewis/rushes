"""Blunt words about how a video looks, such as "this looks cheap": no request a rule could carry out, and no reason to ask
back. They are kept word for word. The next full run looks for the two or three things that make the video look that way,
mends them one at a time on the draft and keeps what is better (``rushes.better``).

``<run>/looks.json`` is the record: for each look what was seen, tried and kept. It is how the same words never lead to
the same repair twice, and how the studio says what a run improved.
"""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any

from . import notes, thread
from .util import jload, jsave, now

FILE = "looks.json"
PICTURES = "looks"
PICTURE = re.compile(r"\d{3,6}-(before|after)\.jpg", re.ASCII)
MOST = 50
_ABOUT = r"(?:(?:this|it|that|everything|(?:the|this|my) (?:whole |entire )?(?:thing|video|edit|film|cut|result|version|opening|start|beginning|ending|end))\b)"
_HOW = (
    r"(?:cheap|cheesy|boring|dull|flat|lifeless|bland|ugly|amateur(?:ish)?|unprofessional|awful|terrible|horrible|bad|poor|weak|"
    r"mediocre|underwhelming|messy|chaotic|cluttered|busy|hectic|restless|generic|soulless|off|wrong|unfinished|sloppy|clunky|"
    r"slow|long|dated|old|tacky|like (?:ai|a template|garbage|crap|trash))"
)
_BLUNT = re.compile(
    rf"(?:(?:honestly|sorry|hm+|no|ugh|wow)[, ]+)*(?:{_ABOUT}(?:'s| is| looks?| feels?| seems?| sounds?| still| just| really)+|(?:looks?|feels?|sounds?))"
    rf"(?: (?:still|just|really|very|so|too|way too|a bit|a little|kind of|pretty|quite|extremely|totally|all))* {_HOW}(?: to me| now| again)?"
    rf"|i (?:really |just |still )*(?:hate|dislike|don't like|do not like|am not happy with|'m not happy with) {_ABOUT}"
    rf"|{_ABOUT} (?:sucks|does(?: not|n't) (?:look|feel) (?:good|right|professional|finished))",
    re.I,
)


def blunt(text: str) -> bool:
    """Whether the words judge the video and name nothing to change."""
    return bool(_BLUNT.fullmatch(" ".join(notes.normal(text).replace("’", "'").split()).rstrip(" .!")))


def said(take: Path, profile: str) -> list[dict]:
    """Every such message about this taste, oldest first: ``{id, text}``."""
    rows = thread.load(Path(take))["messages"]
    return [
        {"id": m["id"], "text": m["text"]}
        for m in rows
        if m["from"] == "you" and m.get("profile", profile) == profile and blunt(m["text"])
    ]


def looks(run: Path) -> list[dict]:
    path = Path(run) / FILE
    try:
        rows = jload(path)["looks"] if path.is_file() else []
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [r for r in rows if isinstance(r, dict)]


def waiting(take: Path, run: Path, profile: str) -> dict | None:
    """The newest one nobody looked into yet."""
    seen = {(r.get("for") or {}).get("id") for r in looks(run)}
    rows = said(take, profile)
    return rows[-1] if rows and rows[-1]["id"] not in seen else None


def tried(run: Path) -> set[str]:
    """Repairs an earlier look made or took back. Said again after them, the words ask for another way."""
    return {str(r["id"]) for look in looks(run) for r in look.get("rounds") or [] if r.get("id")}


def record(run: Path, done: dict, words: dict | None = None) -> None:
    run = Path(run)
    rows = [*looks(run), {"at": now(), "for": words, **done}][-MOST:]
    jsave(run / FILE, {"looks": rows})


def keep_pictures(run: Path, pair: tuple[str, str]) -> list[str]:
    """A kept repair as two pictures, before and after; their paths below the run folder."""
    folder = Path(run) / PICTURES
    folder.mkdir(parents=True, exist_ok=True)
    n = 1 + max((int(m[1]) for f in folder.glob("*-before.jpg") if (m := re.match(r"(\d+)-", f.name))), default=0)
    names = []
    for name, picture in zip(("before", "after"), pair, strict=True):
        (folder / f"{n:03d}-{name}.jpg").write_bytes(base64.b64decode(picture.rpartition(",")[2]))
        names.append(f"{PICTURES}/{n:03d}-{name}.jpg")
    return names


def answer(ctx: Any) -> str:
    """What the chat says to such words: what will happen, or why it cannot."""
    from . import roles  # noqa: PLC0415

    cfg = roles.for_job({**ctx.profile.section("llm"), "routing": ctx.p("llm.routing") or "local"}, "critic")
    if not cfg.get("frames") or not roles.order(cfg):
        return (
            "I kept your words. No connected service may see your pictures, so I cannot judge how the video looks. "
            "Choose one in Settings, or tell me what to change."
        )
    return (
        "I kept your words. Run again: I will look for what makes it look that way, and mend two or three things I can show you."
    )
