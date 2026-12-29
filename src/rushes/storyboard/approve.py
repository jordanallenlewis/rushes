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
- A plugin approval fixes the request and the verified files before any drawing. Test: tests/test_storyboard_plugins.py::test_approval_and_pins
- Full words that do not support a part hold the run until a person has seen which part and why. Test: tests/test_storyboard_bind.py::test_a_part_the_recording_does_not_say_holds_the_run
- Only the person takes back that they want to see the storyboard first. Test: tests/test_storyboard_approve.py::test_only_the_person_takes_back_the_question
- What an agent asks for itself is no request of the person. Test: tests/test_signoff.py::test_an_agents_own_hands_on_is_no_request_of_the_person
- An agent approves only what ``agent_rights`` lets it, naming the version it looked at, and is recorded as the agent. Test: tests/test_storyboard_approve.py::test_an_agent_cannot_approve_a_persons_storyboard
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import agent_rights, edit_log, origin
from ..artifacts import read_artifact, write_artifact
from ..cache import atomic_write
from ..contract import RushesError
from ..decision_id import rev_of
from ..lease import STUDIO_ENV
from ..util import jsonable, log, now
from . import bind, edits, pins, plugins, strategy
from .board import spell
from .pins import FILE, run_folder

if TYPE_CHECKING:
    from ..pipeline import Ctx

LIGHT = ("ingest", "analyze", "transcribe", "retakes")  # what the storyboard is checked against; everything else waits
MODES_FILE = "storyboard-modes.json"  # <take>/_rushes: per profile what was last asked for
OWN = "ask-agent"  # in it: an agent session wants to look first itself. That holds its own runs, never a person's
KEPT = (
    "the person asked to see it before the video is made, and only they can change that: in the studio, or by running "
    "this command themselves in a terminal"
)
_LOCK = threading.RLock()


# ------------------------------------------------------------------------------------------------------------ the parts
def said_in(row: dict, said: dict | None, trims: list[list[float]]) -> list[list]:
    """The words of a part that play: inside its edges and not taken out."""
    inside = [w for w in (said or {}).get("words", []) if w[1] >= row["t0"] - 0.02 and w[2] <= row["t1"] + 0.02]
    return [w for w in inside if not edits.taken_out(w[1], w[2], trims)]


def _shown_of(seen: dict) -> dict:
    """What a part shows, without the note of who placed a clip: that changes nothing anybody sees."""
    out = {k: v for k, v in seen.items() if k != "placed"}
    return out | {"more": [_shown_of(s) for s in seen["more"]]} if "more" in seen else out


def parts_of(doc: dict, entries: dict[str, Any], said: dict[str, dict]) -> list[dict]:
    """The parts in the video, in playing order, with everything a step has to follow. ``rev`` is the hash of what is
    approved about a part: its own words, picture, cards and place, and nothing that a neighbour decides."""
    from . import large_type, numbers  # noqa: PLC0415 - it needs the step, which reads the approval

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
            "seen": _shown_of(b.get("seen") or {"kind": "speaker"}),
            "cards": b.get("cards") or [],
            "camera": {"kind": row["camera"]} if "camera" in row else b.get("camera"),
            "next": (b.get("next") or {}).get("join", "cut"),
        }
        request = b.get("plugin_offer") or b.get("plugin_request") or {}
        decision = entries.get(f"beats/{row['id']}/plugin") or {}
        if request.get("kind") == "phrase-card" or decision.get("id") == "graphics/hyperframes":
            own["plugin_phrases"] = True
        if decision:
            if decision["id"] == "graphics/cinetic":
                own["cards"] = [c for c in own["cards"] if c["kind"] != "title-card"]
            if choice := plugins.chosen(b, entries):
                own["plugin"] = choice
        if hand := large_type.edits_of(entries, row["id"]):  # their places follow from this and the picture
            own["large"] = hand
        if shown := numbers.of_part(entries, b):
            own["numbers"] = [row for _, row in shown]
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
                **({"type": there["type"]} if "type" in (there := said.get(row["id"]) or {}) else {}),
                "rev": rev_of(own),
            }
        )
    return out


def whole(doc: dict, entries: dict) -> dict:
    """What is decided for the whole video, not for one part."""
    thumb, heard = doc.get("thumbnail"), entries.get("sound") or {}
    music = doc.get("music")
    if mood := heard.get("music"):
        where = (music or {}).get("where") or "all"
        music = None if mood == "none" else {"track": "", "mood": mood, "where": where}
    return {
        "title": entries.get("title", doc["title"]),
        "thumbnail": {k: thumb[k] for k in ("file", "time", "idea")} if thumb else None,
        "music": music,
        **({"sound": heard} if heard else {}),
        "spelling": doc.get("spelling") or [],
        "chapters": [{"beat": c["beat"], "title": c["title"]} for c in doc.get("chapters") or []],
    }


def cuts_on_beat(ctx: Ctx) -> bool:
    """Whether the cut chooses the music as well (``cut.on_beat``): only then does another music make a new cut."""
    return ctx.p("cut.engine", "words") == "highlights" and ctx.p("cut.on_beat", "off") != "off"


def seen_rev(parts: list[dict], every: dict, approved: dict | None) -> str:
    """The version of the whole storyboard a page shows, with what the full words say against it: what is approved is
    exactly what was looked at."""
    against = [[u["id"], u["why"]] for u in unsupported(approved)] if approved else []
    return rev_of([[p["id"], p["rev"]] for p in parts] + [every] + against)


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
    names = {
        "title": "the title",
        "thumbnail": "the thumbnail idea",
        "music": "the music",
        "spelling": "how a name is written",
        "chapters": "the chapters",
    }
    differs = [k for k in names if approved.get(k, every[k]) != every[k]]
    place = lambda whole: (whole.get("sound") or {}).get("place")  # noqa: E731
    odd = [names[k] for k in differs] + (["the sound of the place"] if place(approved) != place(every) else [])
    return out + [{"id": "", "n": 0, "title": t, "what": "changed"} for t in odd]


def unsupported(approved: dict) -> list[dict]:
    """The approved parts the full words of the recording do not support and nobody has looked at yet: like ``changes``,
    with ``what`` = unsupported and ``why``."""
    parts = {p["id"]: p for p in approved["parts"]}
    return [
        {"id": u["id"], "n": parts[u["id"]]["n"], "title": parts[u["id"]]["title"], "what": "unsupported", "why": u["why"]}
        for u in approved["unsupported"]
        if not u["accepted"]
    ]


# -------------------------------------------------------------------------------------------------------- the approval
def load(run: Path) -> dict | None:
    path = Path(run) / FILE
    return read_artifact(path, "storyboard_approved") if path.is_file() else None


def current(take: Path, run: Path, prof: str, entries: dict | None = None) -> tuple[dict, str, dict, dict, dict] | None:
    """(document, its version, edits in force, the words of its parts, the words of its recordings): what the storyboard
    page shows now. ``entries``: with these edits instead."""
    from ..serve.storyboard import Boards  # noqa: PLC0415 - the page and this read one board the same way
    from . import large_type  # noqa: PLC0415

    boards = Boards()
    if entries is None:
        there = (take / edit_log.LOG).exists() or (take / "edits.json").exists()
        entries = edit_log.snapshot(take) if there else {}
    got = boards.board(run, prof, entries, take=take)
    if got is None:
        return None
    doc, rev, _ = got
    files = boards.files(take, prof)
    said = boards.said(take, doc, rev, files)
    shown = large_type.kept(run, large_type.state_of(doc, said, entries, files)[0])
    return doc, rev, entries, large_type.attach(said, shown), boards.words(take, files)


def said_rev(approved: dict) -> str:
    """The version of what was approved, whoever approved it and when: the check of the finished video depends on this
    much of ``storyboard.json``, so the same storyboard approved again needs no new check."""
    out = {k: v for k, v in approved.items() if k not in ("schema", "at", "by", "strategy", "unsupported", "without_words")}
    return rev_of(jsonable(out | {"parts": [{k: v for k, v in p.items() if k != "approved"} for p in approved["parts"]]}))


def without_words(doc: dict) -> dict[str, list]:
    """Recording -> the stretches without words the storyboard shows: loud moments, and speech nobody understood."""
    out: dict[str, list] = {}
    for b in [*doc["beats"], *doc["left_out"]]:
        if not b["heard"]["text"]:
            out.setdefault(b["at"]["file"], []).append([b["at"]["t0"], b["at"]["t1"]])
    return {name: sorted(spans) for name, spans in sorted(out.items())}


def _frozen(got: tuple, old: dict | None, prof: str, by: str) -> dict:
    """The approval of what ``current`` gave. A part that stays as it was keeps its approval from ``old``."""
    doc, rev, entries, said, heard = got
    parts, at = parts_of(doc, entries, said), now()
    was = {(p["id"], p["rev"]): p["approved"] for p in (old or {}).get("parts", [])}
    for p in parts:
        p["approved"] = was.get((p["id"], p["rev"])) or {"at": at, "by": by}
    revs = {p["id"]: p["rev"] for p in parts}
    files = {p["file"] for p in parts if p["words"]}
    return {
        "at": at,
        "by": by,
        "profile": prof,
        "proposal": rev,
        "parts": parts,
        **whole(doc, entries),
        "strategy": strategy.record(doc, said, entries),
        "heard": {n: [[w["w"], edits.r3(w["t0"]), edits.r3(w["t1"])] for w in heard.get(n, [])] for n in sorted(files)},
        "without_words": without_words(doc),
        # what the full words said against a part was on the screen when it was approved again
        "unsupported": [{**u, "accepted": True} for u in (old or {}).get("unsupported", []) if revs.get(u["id"]) == u["rev"]],
    }


def approve(take: Path, run: Path, prof: str, *, by: str = "person", seen: str | None = None, profile: Any = None) -> dict:
    """Freeze the storyboard as it is now. ``seen``: the version the person looked at; another one is refused, so a
    change made elsewhere meanwhile is never approved unseen. ``profile``: the settings, for the large words they ask for."""
    from . import large_type  # noqa: PLC0415

    if by == "person" and origin.guarded():
        agent_rights.check(run, "approve the storyboard", take, profile or prof)
        by = origin.AGENT
        if seen is None:
            raise RushesError(
                "usage", "Say which version of the storyboard you looked at.", fix="--seen, from `rushes storyboard view`"
            )
    got = current(take, run, prof)
    if got is None:
        raise RushesError("usage", "There is no storyboard here yet.", fix="Make the storyboard first.")
    doc, _, entries, said, _ = got
    if seen is not None and seen != seen_rev(parts_of(doc, entries, said), whole(doc, entries), load(run)):
        raise RushesError(
            "usage", "The storyboard changed since you looked at it.", fix="Look at the newest version, then approve it."
        )
    if (
        by == origin.AGENT
        and (old := load(run))
        and old["by"] == "person"
        and state(run, doc, entries, said)["state"] == "approved"
    ):
        return old  # the person approved exactly this already, and that stays theirs
    if profile is not None:
        got = (*got[:3], large_type.placed(take, run, profile, *got[:4]), got[4])
    with _LOCK:
        old = load(run)
        from .. import versions

        out = _frozen(got, old, prof, by)
        selected = old.get("versions", {}) if old else versions.snapshot()
        if selected:
            out["versions"] = selected
        previous = {(p["id"], p["rev"]) for p in (old or {}).get("parts", [])}
        for p in out["parts"]:
            answer = entries.get(f"beats/{p['id']}/plugin") or {}
            if answer.get("decision") == "use":
                choice = p.get("plugin")
                if (
                    not choice
                    or not p["t0"] <= choice["t"] < p["t1"]
                    or choice["t"] + choice["duration"] > p["t1"] + 0.02
                    or any(w not in p["words"] for w in choice["anchors"])
                ):
                    raise RushesError(
                        "usage", f"The plugin no longer fits part {p['n']}.", fix="Choose again or keep the recording."
                    )
                if (p["id"], p["rev"]) not in previous:
                    plugins.verify(choice, Path(run) / "work")
        write_artifact(Path(run) / FILE, "storyboard_approved", out)
    return out


def counts(ctx: Ctx, run: Path, approved: dict | None) -> bool:
    """Whether an approval settles the storyboard for this session: one of an agent does not where a person asks to look
    first, also when it was given before that (``agent_rights``)."""
    theirs = approved is not None and approved["by"] == origin.AGENT and origin.guarded() and mode_of(ctx) == "ask"
    return not theirs or agent_rights.may_sign(run, ctx.take, ctx.profile)


def state(run: Path, doc: dict, entries: dict, said: dict[str, dict], *, ctx: Ctx | None = None) -> dict:
    """Where the approval stands, for the page: ``{state: none | approved | changed, seen, at, by, changes}``. ``seen`` is
    the version of what is shown, which the page sends back when the person approves it. ``ctx``: only an approval that
    ``counts`` is said."""
    parts, every = parts_of(doc, entries, said), whole(doc, entries)
    approved = load(run)
    seen = seen_rev(parts, every, approved)
    out: dict[str, Any] = {"state": "none", "seen": seen, "at": None, "by": None, "changes": []}
    if approved is not None and (ctx is None or counts(ctx, run, approved)):
        diff = changes(approved, parts, every)
        shown = {(p["id"], p["rev"]) for p in parts}
        open_ = {u["id"] for u in approved["unsupported"] if (u["id"], u["rev"]) in shown}
        diff += [u for u in unsupported(approved) if u["id"] in open_]
        out |= {"state": "changed" if diff else "approved", "at": approved["at"], "by": approved["by"], "changes": diff}
    return out


def withdraw(run: Path, take: Path | None = None, profile: Any = None) -> bool:
    """Take the approval back; the next run no longer follows it."""
    agent_rights.check(run, "take the approval back", take, profile)
    path = Path(run) / FILE
    there = path.is_file()
    path.unlink(missing_ok=True)
    return there


# ------------------------------------------------------------------------------------------------------ who is asked
def _modes(take: Path) -> dict:
    try:
        got = json.loads((Path(take) / "_rushes" / MODES_FILE).read_text(encoding="utf-8"))
        return {k: v for k, v in got.items() if v in ("ask", "auto", OWN)}
    except (OSError, ValueError, AttributeError):
        return {}


def asked_by_person(take: Path, prof: str) -> str | None:
    """``ask`` or ``auto`` where a person said so for this take and profile, else None."""
    mode = _modes(take).get(prof)
    return mode if mode != OWN else None


def remember(take: Path, prof: str, mode: str, *, own: bool = False) -> None:
    """What was asked for in words of its own (the studio, ``--set``, a profile) stays for later runs that say nothing:
    an agent or a plain ``rushes run`` never gets past a storyboard a person wanted to see first. ``own``: an agent session
    asks for itself; that takes the place of nothing a person said."""
    with _LOCK:
        modes = _modes(take)
        if own:
            if asked_by_person(take, prof) is not None or mode != "ask":
                return
            mode = OWN
        new = {k: v for k, v in modes.items() if k != prof} | ({prof: mode} if mode != "off" else {})
        if new != modes:
            with atomic_write(Path(take) / "_rushes" / MODES_FILE) as tmp:
                tmp.write_text(json.dumps(new, indent=1), encoding="utf-8")


def _takes_back(ctx: Ctx) -> bool:
    """Whether an agent's ``--set`` would take back that a person asked to see the storyboard first (#1119). Only the person
    can: in the studio, or at a terminal. A command that a program ran counts as an agent's (``origin.who``)."""
    if ctx.profile.source.get("review.storyboard") != "--set" or ctx.p("review.storyboard", "off") == "ask":
        return False
    agent = origin.guarded() or (origin.who() == origin.AGENT and not os.environ.get(STUDIO_ENV))
    return agent and asked_by_person(ctx.take, ctx.profile.name) == "ask"


def mode_of(ctx: Ctx) -> str:
    if _takes_back(ctx):
        return "ask"
    value = str(ctx.p("review.storyboard", "off") or "off")
    source = ctx.profile.source.get("review.storyboard", "")
    if value != "off" or (source and Path(source).name != "base.toml"):
        return value
    mode = _modes(ctx.take).get(ctx.profile.name, "off")
    return mode if mode != OWN else "ask" if origin.guarded() else "off"


def asked(ctx: Ctx) -> dict[str, list]:
    """What the last run was asked by the storyboard: step -> its pins, and for ``qa`` the version it compares with."""
    out: dict[str, list] = dict(pins.on_disk(ctx.work))
    return out | {"qa": [said_rev(approved)]} if out and (approved := load(run_folder(ctx))) else out


def wanted(ctx: Ctx, entries: dict) -> tuple[dict[str, list], bool]:
    """What the storyboard with the edits ``entries`` asks of each step (like ``asked``), and whether a person has to
    approve it before a run follows it. Nothing without an approval where nobody is asked; writes nothing."""
    mode, approved = mode_of(ctx), load(run_folder(ctx))
    if approved is None and mode == "off":
        return {}, False
    got, waits = current(Path(ctx.take), run_folder(ctx), ctx.profile.name, entries), False
    if got is not None:
        doc, _, _, said, _ = got
        if approved is None or changes(approved, parts_of(doc, entries, said), whole(doc, entries)):
            approved, waits = _frozen(got, approved, ctx.profile.name, "person"), mode != "auto"
    if approved is None or not all(ctx.w(f"{n}.json").is_file() for n in ("words", "ingest")):
        return {}, waits or mode == "ask"
    words, ing = read_artifact(ctx.w("words.json"), "words"), read_artifact(ctx.w("ingest.json"), "ingest")
    asks = bind.pins_of(approved, bind.fit(approved, words, ing), ing, beat=cuts_on_beat(ctx))
    return {n: jsonable(rows) for n, rows in asks.items() if rows} | {"qa": [said_rev(approved)]}, waits


# ------------------------------------------------------------------------------------------------------- the holding
class Gate:
    """One run and the approved storyboard. ``ctx._shared["storyboard"]`` while there is something to wait for or to
    follow; without a setting and without an approval there is no gate at all."""

    def __init__(self, ctx: Ctx, mode: str):
        self.mode = mode
        self.run = run_folder(ctx)
        self.lock = threading.Lock()
        self.preflight: Any = None  # what has to be prepared for the heavy steps once they may start
        self.left_out: list[dict] = []  # the style's pictures that are not on the storyboard this run follows
        self._answer: tuple[RushesError | None] | None = None
        self.closed = mode != "auto" and self._refusal(ctx) is not None  # known before anything ran

    def _refusal(self, ctx: Ctx) -> RushesError | None:
        """Why a person has to look first, or None."""
        approved = load(self.run)
        got = current(Path(ctx.take), self.run, ctx.profile.name)
        if approved is None or not counts(ctx, self.run, approved):
            if got is None:
                return self._error(ctx, "There is no storyboard yet. It comes first, before anything heavy starts.", make=True)
            return self._error(ctx, "The storyboard is waiting for your approval. Nothing heavy starts before that.")
        if got is None:
            return None  # the proposal was cleaned away: what was approved still stands
        doc, _, entries, said, _ = got
        diff = changes(approved, parts_of(doc, entries, said), whole(doc, entries))
        if diff:
            return self._error(ctx, f"The storyboard changed after you approved it: {name_changes(diff)}.")
        return None

    def plain(self) -> bool:
        """Whether ``hold`` has nothing to say or to approve but what each step is asked, so that it can be answered as
        soon as the light steps are known to be finished."""
        return self.mode != "auto" and not self.closed and not (load(self.run) or {}).get("unsupported")

    def _error(self, ctx: Ctx, message: str, *, make: bool = False) -> RushesError:
        from ..publish.in_step import typed  # noqa: PLC0415

        args = [str(ctx.take), "--profile", ctx.profile.name]
        if self.run.resolve() != (Path(ctx.take) / "_rushes" / ctx.profile.name).resolve():
            args += ["--out", str(self.run)]
        where = typed(args)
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
        approve(take, self.run, prof, by="profile", profile=ctx.profile)
        ctx.events.decided("storyboard", "review.storyboard = auto: approved by the profile", chosen="approved")

    def _bind(self, ctx: Ctx) -> RushesError | None:
        """The approved parts on the full words: what each step is asked, or which part the recording does not support."""
        if not all(ctx.w(f"{n}.json").is_file() for n in ("words", "ingest")):
            return None  # a run of one step in an empty folder: the step itself says what is missing
        words, ing = read_artifact(ctx.w("words.json"), "words"), read_artifact(ctx.w("ingest.json"), "ingest")
        with _LOCK:
            approved = load(self.run)
            rows = bind.fit(approved, words, ing)
            known = {(u["id"], u["why"]) for u in approved["unsupported"] if u["accepted"]}
            found = [
                {"id": p["id"], "rev": p["rev"], "why": r["why"], "accepted": self.mode == "auto" or (p["id"], r["why"]) in known}
                for p, r in zip(approved["parts"], rows)
                if r["why"]
            ]
            if found != approved["unsupported"]:
                approved["unsupported"] = found
                write_artifact(self.run / FILE, "storyboard_approved", approved)
        if open_ := unsupported(approved):
            first, more = open_[0], len(open_) - 1
            others = f" {more} more part{'s' if more > 1 else ''} of the storyboard have the same problem." if more else ""
            err = self._error(ctx, f"P{_name(first)[1:]} does not fit the recording: {first['why']}.{others}")
            err.fix = "change the part, or approve it again as it is: " + err.fix
            return err
        for u in found:
            n = next(p["n"] for p in approved["parts"] if p["id"] == u["id"])
            ctx.events.notice("warning", f"storyboard: part {n} does not fit the recording: {u['why']}")
        pins.write(ctx.work, bind.pins_of(approved, rows, ing, beat=cuts_on_beat(ctx)))
        self._name_left_out(ctx)
        return None

    def _name_left_out(self, ctx: Ctx) -> None:
        """The approval wins over a style that changed since, and the run says so."""
        from . import offers  # noqa: PLC0415

        got = current(Path(ctx.take), self.run, ctx.profile.name)
        if got is None:
            return
        try:
            self.left_out = offers.of_run(ctx, self.run, got)
        except Exception as e:  # noqa: BLE001 - the video is worth more than this note
            log(f"storyboard: the style's pictures could not be compared ({type(e).__name__}: {e})")
        if self.left_out:
            where = f"{ctx.take} --profile {ctx.profile.name}"
            ctx.events.notice("notice", offers.say(self.left_out), fix=f"rushes storyboard view {where}")

    def _settle(self, ctx: Ctx) -> RushesError | None:
        try:
            err = self._refusal(ctx)
            if err is not None and self.mode == "auto":
                self._by_profile(ctx)
                err = self._refusal(ctx)
            if err is None:
                err = self._bind(ctx)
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


def _name(part: dict) -> str:
    return f"part {part['n']}" + (f' ("{part["title"]}")' if part["title"] else "")


def name_changes(rows: list[dict], most: int = 3) -> str:
    """The changes in words: part 4 ("We measured it"), part 7 was removed, and 2 more."""
    said = {"changed": "", "added": " is new", "removed": " was removed"}
    names = [f"{_name(r)}{said[r['what']]}" if r["id"] else r["title"] for r in rows]
    more = len(names) - most
    return ", ".join(names[:most]) + (f" and {more} more" if more > 0 else "")


def open_run(ctx: Ctx) -> Gate | None:
    """The gate of a run that starts, or None: nobody is asked and nothing was approved."""
    mode = mode_of(ctx)
    value = str(ctx.p("review.storyboard", "off") or "off")
    source = ctx.profile.source.get("review.storyboard", "")
    if _takes_back(ctx):
        log(f"storyboard: {KEPT}")
    elif value != "off" or source == "--set":
        remember(Path(ctx.take), ctx.profile.name, value, own=origin.guarded() and source == "--set")
    if mode == "off" and not (run_folder(ctx) / FILE).is_file():
        pins.write(ctx.work, {})  # what a withdrawn approval asked for
        return None
    return Gate(ctx, mode)
