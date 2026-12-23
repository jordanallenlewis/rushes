"""What was approved: the parts of the storyboard as they were on the screen, and what may start before that (#849).

The storyboard itself is never stored as truth; it is ``proposal + edits`` (``edits``). Approving freezes that sum in
``<run>/storyboard.json`` (``rushes.storyboard_approved/1``), part by part, each with a hash of what was seen. A later
change of one part leaves every other approval as it is.

``review.storyboard`` says who approves: ``ask`` a person, ``auto`` the profile, ``off`` nobody is asked. Whatever the
setting, what was approved is followed, and until it is settled only the steps in ``LIGHT`` run. That is a list of what
may start, so a step added later waits by itself.

Invariants:
- Without an approval only ``LIGHT`` steps start, whoever starts them and however. Test: tests/test_storyboard_approve.py::test_only_light_steps_run_before_approval
- ``off`` without an approved storyboard changes no key and writes nothing. Test: tests/test_storyboard_approve.py::test_off_changes_nothing
- Changing one part keeps the approval of the others. Test: tests/test_storyboard_approve.py::test_one_changed_part_keeps_the_other_approvals
- An agent never approves. Test: tests/test_storyboard_approve.py::test_an_agent_cannot_approve
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import edit_log
from ..artifacts import read_artifact, write_artifact
from ..cache import atomic_write
from ..contract import RushesError
from ..decision_id import rev_of
from ..util import log, now
from . import edits
from .board import spell

if TYPE_CHECKING:
    from ..pipeline import Ctx

LIGHT = ("ingest", "analyze", "transcribe", "retakes")  # what the storyboard is checked against; everything else waits
FILE = "storyboard.json"
MODES_FILE = "storyboard-modes.json"  # <take>/_rushes: per profile what was last asked for
_LOCK = threading.RLock()


# ------------------------------------------------------------------------------------------------------------ the parts
def said_in(row: dict, said: dict | None, trims: list[list[float]]) -> list[list]:
    """The words of a part that play: inside its edges and not taken out."""
    inside = [w for w in (said or {}).get("words", []) if w[1] >= row["t0"] - 0.02 and w[2] <= row["t1"] + 0.02]
    return [w for w in inside if not any(a <= (w[1] + w[2]) / 2 <= b for a, b in trims)]


def parts_of(doc: dict, entries: dict[str, Any], said: dict[str, dict]) -> list[dict]:
    """The parts in the video, in playing order, with everything a step has to follow. ``rev`` is the hash of what is
    approved about a part: its own words, picture, cards and place, and nothing that a neighbour decides."""
    spelling = {s["heard"]: s["write"] for s in doc.get("spelling", [])}
    beats = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
    out = []
    for row in edits.resolve(doc, said, entries)["parts"]:
        if not row["keep"]:
            continue
        b = beats[row["id"]]
        trims = [t for t in b["heard"]["trims"] if t[1] > row["t0"] and t[0] < row["t1"]]
        words = said_in(row, said.get(row["id"]), trims)
        own = {
            "file": b["at"]["file"],
            "t0": row["t0"],
            "t1": row["t1"],
            "trims": trims,
            "rank": row["rank"],
            "again": bool(b.get("again")),
            "seen": b.get("seen") or {"kind": "speaker"},
            "cards": b.get("cards") or [],
            "camera": b.get("camera"),
            "next": (b.get("next") or {}).get("join", "cut"),
        }
        text = spell(" ".join(w[0] for w in words), spelling)
        out.append(
            {
                "id": row["id"],
                "n": row["n"],
                "title": b.get("title") or " ".join(text.split()[:6]),
                **own,
                "join": row["join"],
                "text": text,
                "words": words,
                "seconds": row["s"],
                "rev": rev_of(own),
            }
        )
    return out


def whole(doc: dict) -> dict:
    """What is decided for the whole video, not for one part."""
    return {
        "music": doc.get("music"),
        "spelling": doc.get("spelling") or [],
        "chapters": [{"beat": c["beat"], "title": c["title"]} for c in doc.get("chapters") or []],
    }


def seen_rev(parts: list[dict], every: dict) -> str:
    """The version of the whole storyboard a page shows: what is approved is exactly what was looked at."""
    return rev_of([[p["id"], p["rev"]] for p in parts] + [every])


def changes(approved: dict, parts: list[dict], every: dict) -> list[dict]:
    """What is different from the approved storyboard: ``{id, n, title, what}`` with what = changed, added, removed;
    ``{id: "", what: ...}`` for music, spelling and chapters."""
    was = {p["id"]: p for p in approved["parts"]}
    out = [
        {"id": p["id"], "n": p["n"], "title": p["title"], "what": "changed" if p["id"] in was else "added"}
        for p in parts
        if p["id"] not in was or was[p["id"]]["rev"] != p["rev"]
    ]
    now_there = {p["id"] for p in parts}
    out += [
        {"id": p["id"], "n": p["n"], "title": p["title"], "what": "removed"}
        for p in approved["parts"]
        if p["id"] not in now_there
    ]
    names = {"music": "the music", "spelling": "how a name is written", "chapters": "the chapters"}
    return out + [{"id": "", "n": 0, "title": t, "what": "changed"} for k, t in names.items() if approved[k] != every[k]]


# -------------------------------------------------------------------------------------------------------- the approval
def load(run: Path) -> dict | None:
    path = Path(run) / FILE
    return read_artifact(path, "storyboard_approved") if path.is_file() else None


def current(take: Path, run: Path, prof: str) -> tuple[dict, str, dict, dict] | None:
    """(document, its version, edits in force, the words of its parts): what the storyboard page shows now."""
    from ..serve.storyboard import Boards  # noqa: PLC0415 - the page and this read one board the same way

    boards = Boards()
    there = (take / edit_log.LOG).exists() or (take / "edits.json").exists()
    entries = edit_log.snapshot(take) if there else {}
    got = boards.board(run, prof, entries)
    if got is None:
        return None
    doc, rev, _ = got
    return doc, rev, entries, boards.said(take, doc, rev, boards.files(take, prof))


def _person_only() -> None:
    if os.environ.get("RUSHES_AGENT_GUARD") == "1":
        raise RushesError("usage", "an agent cannot approve a storyboard", fix="the person approves it in the studio")


def approve(take: Path, run: Path, prof: str, *, by: str = "person", seen: str | None = None) -> dict:
    """Freeze the storyboard as it is now. ``seen``: the version the person looked at; another one is refused, so a
    change made elsewhere meanwhile is never approved unseen."""
    if by == "person":
        _person_only()
    got = current(take, run, prof)
    if got is None:
        raise RushesError("usage", "There is no storyboard here yet.", fix="Make the storyboard first.")
    doc, rev, entries, said = got
    parts, every = parts_of(doc, entries, said), whole(doc)
    if seen is not None and seen != seen_rev(parts, every):
        raise RushesError(
            "usage", "The storyboard changed since you looked at it.", fix="Look at the newest version, then approve it."
        )
    with _LOCK:
        old = load(run)
        at = now()
        was = {(p["id"], p["rev"]): p["approved"] for p in (old or {}).get("parts", [])}
        for p in parts:
            p["approved"] = was.get((p["id"], p["rev"])) or {"at": at, "by": by}
        out = {
            "at": at,
            "by": by,
            "profile": prof,
            "proposal": rev,
            "title": entries.get("title", doc["title"]),
            "parts": parts,
            **every,
        }
        write_artifact(Path(run) / FILE, "storyboard_approved", out)
    return out


def state(run: Path, doc: dict, entries: dict, said: dict[str, dict]) -> dict:
    """Where the approval stands, for the page: ``{state: none | approved | changed, seen, at, by, changes}``. ``seen`` is
    the version of what is shown, which the page sends back when the person approves it."""
    parts, every = parts_of(doc, entries, said), whole(doc)
    out: dict[str, Any] = {"state": "none", "seen": seen_rev(parts, every), "at": None, "by": None, "changes": []}
    approved = load(run)
    if approved is not None:
        diff = changes(approved, parts, every)
        out |= {"state": "changed" if diff else "approved", "at": approved["at"], "by": approved["by"], "changes": diff}
    return out


def withdraw(run: Path) -> bool:
    """Take the approval back; the next run no longer follows it."""
    _person_only()
    path = Path(run) / FILE
    there = path.is_file()
    path.unlink(missing_ok=True)
    return there


# ------------------------------------------------------------------------------------------------------ who is asked
def _modes(take: Path) -> dict:
    try:
        got = json.loads((Path(take) / "_rushes" / MODES_FILE).read_text(encoding="utf-8"))
        return {k: v for k, v in got.items() if v in ("ask", "auto")}
    except (OSError, ValueError, AttributeError):
        return {}


def remember(take: Path, prof: str, mode: str) -> None:
    """What was asked for in words of its own (the studio, ``--set``, a profile) stays for later runs that say nothing:
    an agent or a plain ``rushes run`` never gets past a storyboard a person wanted to see first."""
    with _LOCK:
        modes = _modes(take)
        new = {k: v for k, v in modes.items() if k != prof} | ({prof: mode} if mode != "off" else {})
        if new != modes:
            with atomic_write(Path(take) / "_rushes" / MODES_FILE) as tmp:
                tmp.write_text(json.dumps(new, indent=1), encoding="utf-8")


def mode_of(ctx: Ctx) -> str:
    value = str(ctx.p("review.storyboard", "off") or "off")
    source = ctx.profile.source.get("review.storyboard", "")
    if value != "off" or (source and Path(source).name != "base.toml"):
        return value
    return _modes(ctx.take).get(ctx.profile.name, "off")


def run_folder(ctx: Ctx) -> Path:
    """The run folder; for the draft, which works in a folder of its own inside it, the run it is a draft of."""
    out = Path(ctx.outdir)
    return out.parent.parent if (out.name, out.parent.name) == ("draft", "work") else out


# ------------------------------------------------------------------------------------------------------- the holding
class Gate:
    """One run and the approved storyboard. ``ctx._shared["storyboard"]`` while there is something to wait for or to
    follow; without a setting and without an approval there is no gate at all."""

    def __init__(self, ctx: Ctx, mode: str):
        self.mode = mode
        self.run = run_folder(ctx)
        self.lock = threading.Lock()
        self.preflight: Any = None  # what has to be prepared for the heavy steps once they may start
        self._answer: tuple[RushesError | None] | None = None
        self.closed = mode != "auto" and self._refusal(ctx) is not None  # known before anything ran

    def _refusal(self, ctx: Ctx) -> RushesError | None:
        """Why a person has to look first, or None."""
        approved = load(self.run)
        got = current(Path(ctx.take), self.run, ctx.profile.name)
        if approved is None:
            if got is None:
                return self._error(ctx, "There is no storyboard yet. It comes first, before anything heavy starts.", make=True)
            return self._error(ctx, "The storyboard is waiting for your approval. Nothing heavy starts before that.")
        if got is None:
            return None  # the proposal was cleaned away: what was approved still stands
        doc, _, entries, said = got
        diff = changes(approved, parts_of(doc, entries, said), whole(doc))
        if diff:
            return self._error(ctx, f"The storyboard changed after you approved it: {name_changes(diff)}.")
        return None

    def _error(self, ctx: Ctx, message: str, *, make: bool = False) -> RushesError:
        where = f"{ctx.take} --profile {ctx.profile.name}"
        if self.run.resolve() != (Path(ctx.take) / "_rushes" / ctx.profile.name).resolve():
            where += f" --out {self.run}"
        fix = f"look at it in the studio and press Approve and build, or `rushes storyboard approve {where}`"
        if make:
            fix = f"make it in the studio, or `rushes storyboard make {where}`, then approve it"
        return RushesError("gate_failed", message, fix=fix)

    def _by_profile(self, ctx: Ctx) -> None:
        """``auto``: the profile approves, once everything it is checked against is there."""
        take, prof = Path(ctx.take), ctx.profile.name
        if not (self.run / "work" / "storyboard" / "proposal.json").is_file():
            from .propose import Maker  # noqa: PLC0415

            log("storyboard: made and approved by the profile (review.storyboard = auto)")
            Maker(take, ctx.profile, self.run).make()
        approve(take, self.run, prof, by="profile")
        ctx.events.decided("storyboard", "review.storyboard = auto: approved by the profile", chosen="approved")

    def _settle(self, ctx: Ctx) -> RushesError | None:
        try:
            err = self._refusal(ctx)
            if err is not None and self.mode == "auto":
                self._by_profile(ctx)
                err = self._refusal(ctx)
            if err is None and self.closed and self.preflight:
                self.preflight()  # approved while the run was listening
            return err
        except RushesError as e:
            return e

    def hold(self, ctx: Ctx, name: str) -> RushesError | None:
        """Why step ``name`` may not start, or None. Answered once per run, after its light steps are done."""
        if name in LIGHT:
            return None
        with self.lock:
            if self._answer is None:
                self._answer = (self._settle(ctx),)
            return self._answer[0]


def name_changes(rows: list[dict], most: int = 3) -> str:
    """The changes in words: part 4 ("We measured it"), part 7 was removed, and 2 more."""
    said = {"changed": "", "added": " is new", "removed": " was removed"}
    names = [f'part {r["n"]} ("{r["title"]}"){said[r["what"]]}' if r["id"] else r["title"] for r in rows]
    more = len(names) - most
    return ", ".join(names[:most]) + (f" and {more} more" if more > 0 else "")


def open_run(ctx: Ctx) -> Gate | None:
    """The gate of a run that starts, or None: nobody is asked and nothing was approved."""
    mode = mode_of(ctx)
    value = str(ctx.p("review.storyboard", "off") or "off")
    source = ctx.profile.source.get("review.storyboard", "")
    if value != "off" or source == "--set":
        remember(Path(ctx.take), ctx.profile.name, value)
    if mode == "off" and not (run_folder(ctx) / FILE).is_file():
        return None
    return Gate(ctx, mode)
