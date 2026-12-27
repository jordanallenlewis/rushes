"""What is decided before the parts: what the video is for, its title, how it opens, what goes, order, length, camera and sound.

``decisions`` reads the storyboard and the edit log and says, for each choice there is, what the options from this footage
are, what each would change, which one Rushes suggests and why. It never calls a model: with one, the proposal already holds
its titles and openings; without one, the options come from the recordings' own words and pictures.

An answer is one ordinary edit: the entries of the option plus ``strategy/<id>`` {choice, by}. So it stands in the history,
can be undone, and changes only the parts named in ``touches``. The level (hands-off, guided, hands-on) is no input: it only
says which open decisions are asked (``ask``), so changing it loses nothing.

Invariants:
- Hands-off asks nothing, guided at most two questions. Test: tests/test_storyboard_strategy.py::test_who_is_asked_what
- What Rushes suggests before anybody answered is the storyboard as it is. Test: tests/test_storyboard_strategy.py::test_handing_back_changes_nothing_by_itself
- An answer that is changed takes its own edits back and nothing else. Test: tests/test_storyboard_strategy.py::test_any_answers_can_all_be_taken_back
- Only an answer that would hold for any video can go into a profile (``habit``). Test: tests/test_storyboard_habits.py::test_answers_of_one_video_never_become_a_habit
- A change made by hand is never overwritten by an answer; it is named. Test: tests/test_storyboard_strategy.py::test_changes_by_hand_stay
- A length in own words leaves alone what somebody set by hand. Test: tests/test_storyboard_words.py::test_a_length_leaves_alone_what_was_set_by_hand
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import edit_log
from ..decision_id import rev_of
from . import edits
from .board import FLAG_WHY, clock_text
from .promise import _REAL_SUPER, leans, stems

GUIDED_MOST = 2
SHORT_S = 20.0  # a video this short is not asked to be shorter
LEVELS = ("hands-off", "guided", "hands-on")
ABOUT = {"point": "What it is for", "title": "Title", "opening": "Opening", "out": "What to leave out", "order": "Order",
         "length": "Length", "look": "Camera", "sound": "Sound"}  # fmt: skip
HABITS = {"look": "moves", "sound": "sound"}  # the decisions a profile can settle for good, and their section of it
_NOT_A_NAME = re.compile(
    r"^(?:take|img|dsc|dji|gopr|gx|gh|mvi|vid|video|clip|new|untitled|project|recording|test)?[\W\d_]*$", re.I
)


def clip(text: str, most: int) -> str:
    return text if len(text) <= most else re.sub(r"\s+\S*$", "", text[:most]).rstrip(" ,;:.") + "…"


def line_of(text: str, most: int = 90) -> str:
    """The sentence of a part with a number or a "most" in it, else its first."""
    said = re.findall(r"\S(?:.*?\S)??[.!?](?=\s|$)|\S.*$", text)
    return clip(next((t for t in said if _bold(t)), said[0] if said else text), most)


def titled(about: str, said: str) -> str:
    return f"{about} {said}" if about.endswith("?") else f"{about}: {said}"


@functools.lru_cache(maxsize=4096)
def _stems(text: str) -> frozenset[str]:
    return frozenset(stems(text))


@functools.lru_cache(maxsize=4096)
def _bold(text: str) -> int:
    from .propose import _facts  # noqa: PLC0415

    return 2 * bool(_facts(text)) + bool(_REAL_SUPER.search(text))


class Sheet:
    """The storyboard as it stands, and who changed what on it."""

    def __init__(self, doc: dict, words: dict[str, dict], history: dict):
        self.doc, self.words, self.history = doc, words, history
        self.state = edit_log.add_up(**history)
        self.entries: dict[str, Any] = self.state["entries"]
        self.beats = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
        off = {*self.state["undone"], *self.state["waiting"]}
        self.live = [r for r in history["operations"] if "set" in r and r["op"] not in off]
        self.last = {c["entry"]: r for r in self.live for c in r["set"]}  # entry -> the edit that has the last word on it
        self.rows = self.play(self.entries)
        self.kept = [r for r in self.rows if r["keep"]]
        self.speech = any(b["heard"]["text"] for b in doc["beats"])
        self.n = {r["id"]: r["n"] for r in self.kept}

    def play(self, entries: dict) -> list[dict]:
        return edits.resolve(self.doc, self.words, entries)["parts"]

    def text(self, key: str) -> str:
        return self.beats[key]["heard"]["text"]

    def name(self, key: str) -> str:
        b = self.beats[key]
        file = re.sub(r"[-_]+", " ", Path(b["at"]["file"]).stem)
        # the same words as the page's nameOf (ui/src/lib/storyboard.ts)
        return b.get("title") or clip(self.text(key), 34) or f"{file} at {int(b['at']['t0'] // 60)}:{int(b['at']['t0'] % 60):02d}"

    def bold(self, key: str) -> int:
        """What code can see of a line that stays with people: a number, a "biggest"."""
        return _bold(self.text(key))

    def strength(self, key: str) -> int:
        """The same, and a picture of its own."""
        other = (self.beats[key].get("seen") or {}).get("kind") in ("clip", "still", "screen")
        return 2 * self.bold(key) + (other and bool(self.text(key)))

    def stands(self, key: str) -> bool:
        """Whether somebody understands this part with nothing before it."""
        i = next((k for k, r in enumerate(self.kept) if r["id"] == key), 0)
        asked = i and self.text(self.kept[i - 1]["id"]).rstrip().endswith("?")
        return not self.text(key) or not (asked or leans(self.text(key)))

    def by_hand(self, entry: str) -> bool:
        row = self.last.get(entry)
        if row is None:  # there from the start: written in the take's own edits
            return entry in self.entries
        return entry in _beside(row) or not any(c["entry"].startswith("strategy/") for c in row["set"])

    def touched_by_hand(self, key: str) -> bool:
        from . import numbers  # noqa: PLC0415

        own = [f"beats/{key}/{what}" for what in ("keep", "start", "end", "camera", "seen")] + [f"order/{key}"]
        own += [e for e in self.entries if e.startswith(f"beats/{key}/{edits.LARGE}")]
        own += [e for e, _ in numbers.of_part(self.entries, self.beats[key])]
        return any(map(self.by_hand, own))

    def show(self, key: str) -> dict:
        """The seconds of the recording an option can play."""
        r = next(r for r in self.rows if r["id"] == key)
        return {"part": key, "file": self.beats[key]["at"]["file"], "t0": r["t0"], "t1": r["t1"]}

    def usual(self, entry: str) -> Any:
        """What an entry is worth while nobody has set it."""
        section, _, rest = entry.partition("/")
        key, _, what = rest.partition("/")
        if section == "title":
            return self.doc["title"]
        if section == "order" and key in self.beats:
            return {"rank": self.beats[key]["rank"]}
        if what == "keep" and key in self.beats:
            return {"keep": self.beats[key]["keep"]}
        if what == "camera" and key in self.beats:
            return {"camera": "push-in"} if self.beats[key].get("camera") else None  # None: as the profile does it
        return None

    def told(self) -> bool:
        """Whether the maker said what this is about in words of his own, outside of any question here."""
        return bool(self.entries.get("brief")) and self.by_hand("brief")

    def before(self, what: str) -> Sheet:
        """The storyboard as if ``what`` had never been answered: what its options are weighed on. Of every other decision
        the latest answer counts, with the entries it names as its own; what else an answer set only took an older one back."""
        given = [{c["entry"]: c["to"] for c in r["set"] if c["entry"].startswith("strategy/") and "to" in c} for r in self.live]
        latest = {key: i for i, row in enumerate(given) for key in row}
        rows = []
        for i, (row, answers) in enumerate(zip(self.live, given)):
            if answers:
                own = {key for key in answers if latest[key] == i and key != f"strategy/{what}"}
                everything = [c["entry"] for c in row["set"] if not c["entry"].startswith("strategy/")]
                own |= {e for key in own for e in answers[key].get("entries", everything)} | _beside(row)
                row = {**row, "set": [c for c in row["set"] if c["entry"] in own]}
            if row["set"]:
                rows.append(row)
        return Sheet(self.doc, self.words, {"start": self.history["start"], "operations": rows})

    def changes(self, what: str, wanted: dict[str, Any]) -> tuple[list[dict], list[str]]:
        """The entries that bring ``wanted`` about, with the edits of the earlier answer taken back, and the names of the
        parts where a change made by hand stays instead."""
        before, stays = self.before(what).entries, []
        out = {
            e: {"entry": e, "to": before[e]} if e in before else {"entry": e, "drop": True}
            for e in {**self.entries, **before}
            if self.entries.get(e) != before.get(e) and e != f"strategy/{what}"
        }
        for entry, value in wanted.items():
            if self.by_hand(entry):
                if self.entries.get(entry, self.usual(entry)) != value:
                    stays.append(edit_log.plain(entry, {k: self.name(k) for k in self.beats}))
            elif before.get(entry, self.usual(entry)) == value:
                pass  # taking the earlier answer back is enough
            else:
                out[entry] = {"entry": entry, "to": value}
        return list(out.values()), stays


def _beside(row: dict) -> set[str]:
    """What an edit with an answer in it changes besides, as the person asked for it: "make it 3 minutes and leave out part 5"."""
    return {e for c in row["set"] if c["entry"].startswith("strategy/") for e in (c.get("to") or {}).get("beside", [])}


def _apply(entries: dict, changes: list[dict]) -> dict:
    out = dict(entries)
    edit_log._apply(out, {"set": changes})
    return out


def _answer(what: str, changes: list[dict], wanted: dict, choice: str, by: str) -> list[dict]:
    """The edit of one answer. It names the entries that are its own; the others take the earlier answer back."""
    own = [c["entry"] for c in changes if c["entry"] in wanted and "to" in c]
    return [*changes, {"entry": f"strategy/{what}", "to": {"choice": choice, "by": by, "entries": own}}]


# ----------------------------------------------------------------------------------------------------------- one choice
class Choice:
    """One decision while its options are collected."""

    def __init__(
        self, s: Sheet, what: str, ask: str, depends: str, *, about: str = "", free: str = "note", unknown: bool = False
    ):
        self.s, self.what = s, what
        self.row: dict[str, Any] = {
            "id": what, "about": about or ABOUT[what], "ask": ask, "depends": depends, "free": free, "unknown": unknown,
            "options": [],
        }  # fmt: skip

    def option(
        self, key: str, label: str, why: str, wanted: dict | None = None, *, now: bool = False, show: str = "", say: str = "",
        short: str = "", hear: tuple[str, float] | None = None,
    ) -> None:  # fmt: skip
        s = self.s
        changes, stays = s.changes(self.what, wanted or {})
        after = _apply(s.entries, changes)
        was, new = {r["id"]: r for r in s.rows}, {r["id"]: r for r in s.play(after)}
        same = ("keep", "t0", "t1", "rank", "camera")
        touches = [k for k in was if [was[k].get(f) for f in same] != [new[k].get(f) for f in same]]
        if after.get("title", s.doc["title"]) != s.entries.get("title", s.doc["title"]):
            carded = [b["id"] for b in s.doc["beats"] if any(c["kind"] == "title-card" for c in b.get("cards") or [])]
            touches += [k for k in carded if k in s.n and k not in touches]
        self.row["options"].append(
            {
                "id": key, "label": label, "short": short or clip(label, 120), "why": why, "now": now, "recommended": False,
                "set": changes, "wanted": wanted or {}, "say": say or titled(self.row["about"], short or label),
                "touches": [{"id": k, "title": s.name(k)} for k in touches],
                "seconds": edits.r3(sum(r["s"] for r in new.values() if r["keep"])),
                "keeps": stays,
                "loses": [s.name(k) for k in touches if was[k]["keep"] and not new[k]["keep"] and s.touched_by_hand(k)],
                "show": s.show(show) if show else None,
                "hear": {"music": hear[0], "level": hear[1]} if hear else None,  # the start of the video with this music
            }
        )  # fmt: skip

    def done(self, *, best: str = "", known: str = "", least: int = 2, chosen: tuple[str, str] = ("", "")) -> dict | None:
        """The decision, or None when there is nothing to choose. ``best``: the option Rushes suggests (else the first,
        which is the storyboard as Rushes made it); ``known``: why it needs no question; ``chosen``: what holds now, when no option says it."""
        s, row = self.s, self.row
        given = s.entries.get(f"strategy/{self.what}")
        if len(row["options"]) < least and not given:
            return None
        now_ = next((o for o in row["options"] if o["now"]), None)
        pick = next((o for o in row["options"] if o["id"] == best), None) or (row["options"] or [None])[0]
        if pick:
            pick["recommended"] = True
        state, by, label, why = "open", "rushes", *(chosen if not now_ else (now_["short"], now_["why"]))
        if given:
            state, by = ("handed" if given["by"] == "rushes" else "decided"), given["by"]
            mine = next((o for o in row["options"] if o["id"] == given["choice"]), None)
            label = given.get("words") or (mine["short"] if mine else label or "As the storyboard is now")
            why = (
                "you wrote this"
                if given.get("words")
                else (mine["why"] if mine else why or "it was changed after this was decided")
            )
        elif known:
            state, label, why = "known", chosen[0] or label, known
            by = "person" if known.startswith("you ") else by
            wrote = s.last.get("title" if self.what == "title" else "brief") or {}
            if by == "person" and self.what != "opening" and wrote.get("by") == "agent":
                by, why = "agent", known.replace("you ", "your AI agent ", 1)
        clear, _ = s.changes(self.what, {})
        for o in row["options"]:
            o["set"] = _answer(self.what, o["set"], o.pop("wanted"), o["id"], "person")
        brief = next((c.get("to", "") for c in clear if c["entry"] == "brief"), s.entries.get("brief", ""))
        return {**row, "state": state, "by": by, "chosen": label, "why": why, "clear": clear, "brief": brief,
                "op": (s.last.get(f"strategy/{self.what}") or {}).get("op") if given else None}  # fmt: skip


# ------------------------------------------------------------------------------------------------------- the decisions
def _point(s: Sheet) -> dict | None:
    doc, given, brief = s.doc, s.entries.get("strategy/point"), s.entries.get("brief", "")
    waiting = bool(doc.get("waiting")) or (not s.speech and bool(given))
    asked = next((q["ask"] for q in doc["questions"]), "") if doc.get("waiting") else ""
    if not s.speech:
        c = Choice(s, "point", asked.split(" My guess")[0] or "What is this video for?",
                   "the story: which shots stay, their order and the title", free="brief", unknown=waiting or not doc["point"])  # fmt: skip
        if m := re.search(r"only from the pictures: (.+)\.$", asked):
            guess = m[1][:1].upper() + m[1][1:]
            c.option("guess", guess, "my guess, only from the pictures", {"brief": guess})
        views = "A sequence of views that is good to look at, without a story"
        c.option("views", views, "the pictures speak for themselves", {"brief": views}, short="A sequence of views")
        order = "What happened, in the order it was filmed"
        c.option("order", order, "somebody can follow it from beginning to end", {"brief": order}, short=order)
        known = "you said so" if s.told() and not given else ""
        return c.done(
            best="guess" if m else "views",
            known=known,
            chosen=(brief or doc["point"] or "A sequence of views", known or "nobody has said yet what it is for"),
        )
    c = Choice(s, "point", "What should somebody remember from this video?", "how it opens" if doc["made"]["by"] == "rules" else "how it opens, which parts stay, and the title",
               free="brief", unknown=not doc["point"])  # fmt: skip
    if doc["point"]:
        c.option("proposed", doc["point"], "the strongest thing I heard in your recordings", now=True)
    said = stems(doc["point"])
    lines = [r["id"] for r in s.kept if s.bold(r["id"]) and s.stands(r["id"]) and len(s.text(r["id"]).split()) >= 4]
    if not s.beats[s.kept[0]["id"]].get("again"):
        lines = [k for k in lines if len(said & _stems(s.text(k))) < 0.6 * max(1, len(said))] if said else lines
    chosen = (given or {}).get("choice", "")
    lines = sorted(lines, key=lambda k: (f"part:{k}" != chosen, -s.strength(k), s.n[k]))[:2]
    for k in sorted(lines, key=lambda k: s.n[k]):
        line = line_of(s.text(k))
        c.option(f"part:{k}", f"“{line}”", "a line with a number or a “most” in it stays with people",
                 {"brief": f'The one thing to remember: "{line}"'}, show=k, short=f"“{clip(line, 60)}”")  # fmt: skip
    if not doc["point"]:
        c.option("all", "No single thing: tell all of it", "nothing you recorded is put in front", now=True,
                 short="Tell all of it")  # fmt: skip
    known = "you said so" if s.told() and not given else ""
    return c.done(best="" if doc["point"] else "all", known=known, chosen=(brief, known))


def _title(s: Sheet) -> dict | None:
    doc = s.doc
    card = any(x["kind"] == "title-card" for b in doc["beats"] for x in b.get("cards") or [])
    c = Choice(s, "title", "What should it be called?", "the title and the card that shows it" if card else
               "only the title", free="title")  # fmt: skip
    shown = s.entries.get("title", doc["title"])
    own = s.by_hand("title")
    titles = list(dict.fromkeys(t for t in [doc["title"], *(doc.get("alternative_titles") or [])[:2]] if t))
    if not titles:
        c.option("later", "Rushes writes it with the full edit", "it knows the whole video by then", {}, now=not shown,
                 short="Written with the full edit")  # fmt: skip
        name = re.sub(r"[-_\s]+", " ", str(doc.get("take") or "")).strip()
        if name and not _NOT_A_NAME.match(name):
            name = name[:1].upper() + name[1:]
            c.option("name", name, "the name of your project", {"title": name}, now=shown == name)
    for t in titles:
        why = "it says what the video holds" if t == doc["title"] else "another way to say it"
        c.option(f"title:{rev_of(t)}", t, why, {"title": t}, now=shown == t)
    return c.done(
        best="" if titles else "later", known="you wrote this" if own else "", chosen=(shown, "you wrote this" if own else "")
    )


def _rank_first(s: Sheet, key: str) -> dict:
    """The entries that make a part the first one. A copy that opened the video goes: its line stays in its own place."""
    first = s.kept[0]
    out = {f"beats/{first['id']}/keep": {"keep": False}} if s.beats[first["id"]].get("again") else {}
    return out | {f"order/{key}": {"rank": edits.r3(first["rank"] - 1)}}


def _opening(s: Sheet, point: str) -> dict | None:
    base, first = s.before("opening"), s.kept[0]["id"]
    now_ = base.kept[0]["id"]
    c = Choice(s, "opening", "How should it open?", "which part comes first; the others keep their order")
    whys = {o["first"]: o["why"] for o in s.doc.get("openings") or [] if o["why"]}
    units = s.beats[now_].get("units") or []

    def told(key: str) -> str:
        own = next((whys[u] for u in s.beats[key].get("units") or [] if u in whys), "")
        if own:
            return own
        if key == point:
            return "it is what you want people to remember"
        if not s.speech:
            return "another view to start on" if key != now_ else "the first view of the storyboard"
        if s.bold(key):
            return "a line with a number or a “most” in it, and it needs nothing before it"
        return s.beats[key].get("why") or "it needs nothing before it"

    c.option(f"part:{now_}", s.name(now_), s.beats[now_].get("why") or told(now_), {}, now=first == now_, show=now_)
    others = [r["id"] for r in base.kept[1:] if (r["id"] in s.n or r["id"] == first) and (base.stands(r["id"]) or any(u in whys for u in s.beats[r["id"]].get("units") or []))
              and (s.beats[r["id"]].get("units") or [None])[:1] != units[:1]]  # fmt: skip
    if s.speech:
        score = lambda k: 4 * (k == point) + 3 * any(u in whys for u in s.beats[k].get("units") or []) + s.strength(k)  # noqa: E731
        others = sorted((k for k in others if score(k)), key=lambda k: (-score(k), base.n[k]))
    else:
        here = s.beats[now_]["at"]["file"]
        others = sorted(others, key=lambda k: (s.beats[k]["at"]["file"] == here, base.n[k]))
    taken = str((s.entries.get("strategy/opening") or {}).get("choice", "")).removeprefix("part:")
    others = sorted(others, key=lambda k: k != taken)[:2]
    for k in sorted(others, key=lambda k: base.n[k]):
        c.option(f"part:{k}", s.name(k), told(k), _rank_first(base, k), now=first == k, show=k)
    by_hand = "you put it first" if "strategy/opening" not in s.entries and s.by_hand(f"order/{first}") else ""
    return c.done(best=f"part:{point}" if point in others else "", known=by_hand)


def _can_go(s: Sheet, held: set[str]) -> list[str]:
    """Parts the video survives without, the weakest first: not its ends, not its boldest lines, not what was chosen, nothing the next part leans
    on, no question, and nothing somebody changed by hand."""
    out = []
    for a, b in zip(s.kept[1:-1], s.kept[2:]):
        key = a["id"]
        if key in held or s.bold(key) or s.touched_by_hand(key) or s.beats[key].get("again"):
            continue
        if s.speech and not s.text(key):  # a loud moment nobody talks over is no weak line
            continue
        if s.speech and (leans(s.text(b["id"])) or s.text(key).rstrip().endswith("?")):
            continue
        out.append(key)
    new, heard = {}, set()  # how much a part says that nothing before it said
    for r in s.kept:
        said = _stems(s.text(r["id"]))
        new[r["id"]] = len(said - heard)
        heard |= said
    return sorted(out, key=lambda k: (s.strength(k), new[k], s.n[k]))


def _out(s: Sheet, held: set[str]) -> dict | None:
    base = s.before("out")
    choice = str((s.entries.get("strategy/out") or {}).get("choice", ""))
    c = Choice(s, "out", "Should anything else go, or come back?", "only the part you pick")
    c.option("as-is", f"Keep these {len(base.kept)} parts", "each of them adds something", {}, now=choice in ("", "as-is"),
             short="Nothing more")  # fmt: skip
    if len(base.kept) > 3 and (weak := _can_go(base, held)):
        k = weak[0]
        why = "nothing after it needs it" if s.speech else "the video has other views like it"
        c.option(
            f"drop:{k}", f"Leave out “{s.name(k)}”", why, {f"beats/{k}/keep": {"keep": False}}, now=choice == f"drop:{k}", show=k
        )
    flags = set(FLAG_WHY.values())
    gone = [r for r in base.rows if not r["keep"] and not s.touched_by_hand(r["id"]) and s.beats[r["id"]].get("why") not in flags]
    gone = [r for r in gone if r["s"] >= 1.5 and not s.beats[r["id"]].get("again")]
    if s.speech:
        gone = [r for r in gone if len(s.text(r["id"]).split()) >= 4]
    if gone:
        k = max(gone, key=lambda r: (s.strength(r["id"]), r["s"]))["id"]
        why = s.beats[k].get("why") if not s.beats[k]["keep"] else ""
        c.option(f"back:{k}", f"Bring back “{s.name(k)}”", f"I left it out: {why}" if why else "it is left out now",
                 {f"beats/{k}/keep": {"keep": True}}, now=choice == f"back:{k}", show=k)  # fmt: skip
    return c.done()


def _order(s: Sheet, held: set[str]) -> dict | None:
    base = s.before("order")
    known = {b["at"]["file"]: b["rank"] - b["at"]["t0"] for b in s.beats.values() if not b.get("moved") and not b.get("again")}
    movable = [r for r in base.kept if r["id"] not in held and not s.beats[r["id"]].get("again")]
    if any(s.beats[r["id"]]["at"]["file"] not in known for r in movable):
        return None
    filmed = {r["id"]: edits.r3(known[s.beats[r["id"]]["at"]["file"]] + s.beats[r["id"]]["at"]["t0"]) for r in movable}
    if sorted(filmed, key=lambda k: filmed[k]) == list(filmed):
        return None
    choice = str((s.entries.get("strategy/order") or {}).get("choice", ""))
    c = Choice(s, "order", "In which order should it be told?", "the place of the parts, not what is in them")
    moved = next((b["why"] for b in s.doc["beats"] if b.get("moved") and b.get("why")), "")
    c.option("as-is", "The order of the storyboard", moved or "it is how I would tell it", {}, now=choice in ("", "as-is"))
    c.option("filmed", "The order you filmed it in", "nothing jumps back in time",
             {f"order/{k}": {"rank": rank} for k, rank in filmed.items()}, now=choice == "filmed")  # fmt: skip
    return c.done()


def _length(s: Sheet, held: set[str], prof: Any) -> dict | None:
    base = s.before("length")
    total = sum(r["s"] for r in base.kept)
    known = ""
    if prof is not None:
        on = prof.get("cut.selector", "off") != "off" if s.speech else True
        source = str(getattr(prof, "source", {}).get("cut.selector_target_s" if s.speech else "cut.target_s", ""))
        want = float(prof.get("cut.selector_target_s" if s.speech else "cut.target_s", 0) or 0)
        if on and want and source and Path(source).name != "base.toml" and abs(total - want) <= 0.25 * want:
            who = "this video was set to" if source == "edits.json" else "your profile asks for"
            known = f"{who} about {clock_text(want)}"
    if total < SHORT_S:
        return None
    choice = str((s.entries.get("strategy/length") or {}).get("choice", ""))
    c = Choice(s, "length", "How long should it be?", "which parts stay; the weakest go first")
    c.option("as-is", f"{clock_text(total)}, as it is", "every part I found worth keeping", {}, now=choice in ("", "as-is"),
             short=clock_text(total))  # fmt: skip
    weak, last = _can_go(base, held), 0
    for key, share in (("shorter", 0.75), ("short", 0.5)):
        gone, left = [], total
        for k in weak:
            i = next(i for i, r in enumerate(base.kept) if r["id"] == k)
            if left <= share * total or len(base.kept) - len(gone) <= 3:
                break
            if base.kept[i - 1]["id"] in gone and s.speech and leans(s.text(k)):
                continue
            gone.append(k)
            left -= base.kept[i]["s"]
        if left > 0.92 * total or len(gone) <= last:
            continue
        last = len(gone)
        names = [f"“{s.name(k)}”" for k in gone]
        told = (
            names[0]
            if len(names) == 1
            else f"{', '.join(names[:-1])} and {names[-1]}"
            if len(names) < 4
            else f"{len(names)} parts"
        )
        c.option(key, f"About {clock_text(left)}", f"without {told}", {f"beats/{k}/keep": {"keep": False} for k in gone},
                 now=choice == key)  # fmt: skip
    return c.done(known=known)


def _look(s: Sheet, prof: Any) -> dict | None:
    if prof is not None and str(prof.get("moves.style", "subtle")) in ("off", "none"):
        return None
    speaking = [r["id"] for r in s.kept if (s.beats[r["id"]].get("seen") or {}).get("kind") == "speaker"]
    on_camera = [r["id"] for r in s.kept if r["id"] in speaking and r["s"] >= 2.5]  # long enough to move in
    if not on_camera:
        return None
    base = s.before("look")
    moves = lambda sheet, k: next(r for r in sheet.rows if r["id"] == k).get("camera", (  # noqa: E731
        "push-in" if s.beats[k].get("camera") else "still")) == "push-in"  # fmt: skip
    proposed = [k for k in on_camera if moves(base, k)]
    choice = str((s.entries.get("strategy/look") or {}).get("choice", ""))
    names = lambda some: " and ".join(f"“{s.name(k)}”" for k in some) if len(some) < 3 else f"{len(some)} parts"  # noqa: E731
    want = lambda some: {f"beats/{k}/camera": {"camera": "push-in" if k in some else "still"} for k in speaking}  # noqa: E731
    c = Choice(s, "look", "Should the camera move?", "the parts where somebody is on camera")
    known = "your profile says so" if own(prof, "moves.style") else ""
    if proposed:
        c.option("as-is", f"Move in slowly on {names(proposed)}", "it brings you closer where it matters", {},
                 now=choice in ("", "as-is"), show=proposed[0], short=f"Slowly closer on {names(proposed)}")  # fmt: skip
    else:
        c.option("as-is", "Move it as your profile does", "the way your videos usually look", {}, now=choice in ("", "as-is"),
                 short="As your profile does it")  # fmt: skip
    c.option("still", "Hold the picture still", "calm, and nothing distracts from the words", want([]), now=choice == "still")
    if not proposed:
        best = sorted(on_camera, key=lambda k: (-s.strength(k), -s.n[k]))[:1]
        c.option("closer", f"Move in slowly on {names(best)}", "it brings you closer once, at the line that matters most", want(best),
                 now=choice == "closer", show=best[0], short=f"Slowly closer on {names(best)}")  # fmt: skip
    return c.done(known=known)


FAST = 2.9  # words a second: somebody who speaks faster than this carries lively music
MOODS = {"calm": ("Calm music", "it leaves the words in front"), "upbeat": ("Lively music", "it goes with how fast this moves"),
         "warm": ("Warm music", "it feels friendly without pushing"), "focus": ("Music to concentrate", "even and quiet")}  # fmt: skip


_HEARD = ("sound.music", "sound.music_mood", "sound.ambience", "sound.music_gap_db")


def own(prof: Any, key: str) -> bool:
    """Whether the person's own profile says ``key``: not a built-in one, and not a style somebody else shared."""
    from ..profiles import BUILTIN, shared_file  # noqa: PLC0415

    source = str((getattr(prof, "source", None) or {}).get(key, ""))
    path = Path(source)
    return source.endswith(".toml") and BUILTIN.resolve() not in path.resolve().parents and not shared_file(path)


def habit(what: str, choice: str, prof: Any) -> dict[str, Any]:
    """The settings that give this answer in every video, or {} when it belongs to one video: a title, an order, what to
    leave out, an opening, a length weighed on these parts, one part to move in on."""
    kind, _, mood = choice.partition(":")
    if what == "look":
        return {"still": {"moves.style": "off"}, "as-is": {"moves.style": prof.get("moves.style")}}.get(choice, {})
    if what != "sound" or prof.get("audio.music"):
        return {}
    if kind == "mood" and mood in MOODS:
        return {"sound.music": "auto", "sound.music_mood": mood}
    if choice == "front":
        db = {k: float(prof.get(k)) + 6.0 for k in ("sound.music_under_db", "sound.music_gap_db")}
        return db if db["sound.music_gap_db"] <= 30 and db["sound.music_under_db"] <= 40 else {}
    return {"none": {"sound.music": "none"}, "place": {"sound.ambience": "roomtone", "sound.ambience_db": -48.0},
            "as-is": {"sound.music": prof.get("sound.music")}}.get(choice, {})  # fmt: skip


def mood_for(pace: float) -> str:
    return "upbeat" if pace >= FAST else "calm"


def _sound(s: Sheet, prof: Any) -> dict | None:
    """Music or none, its mood and the place's own sound: one question, with what the full edit of this footage can play."""
    get = (lambda k, d: prof.get(k, d)) if prof is not None else (lambda k, d: d)
    music, beds = s.doc.get("music"), not s.speech or str(get("audio.chain", "voice")) == "voice"
    if not beds and not (music and music["track"]):
        return None
    words = sum(len(s.text(r["id"]).split()) for r in s.kept)
    # without words, a video of short views moves fast
    pace = words / max(1.0, sum(r["s"] for r in s.kept)) if s.speech else FAST + 2.5 - sum(r["s"] for r in s.kept) / len(s.kept)
    choice = str((s.entries.get("strategy/sound") or {}).get("choice", ""))
    taken = choice.partition(":")[2]
    now_ = lambda key: (choice or "as-is") == key  # noqa: E731
    c = Choice(s, "sound", "What should be heard with it?" if not s.speech else "What should be heard behind the voice?",
               "only the sound; every part stays as it is")  # fmt: skip
    ends = " at the beginning and the end" if music and music["where"] == "bookends" else ""
    place = "only the voice and the place" if s.speech else "only what was recorded there"
    if music:
        track = Path(music["track"]).stem if music["track"] else ""
        label = f"“{track}”" if track else MOODS[music["mood"]][0] if music["mood"] in MOODS else "Music that fits each section"
        c.option("as-is", f"{label}{ends}", "the way your profile does it", {}, now=now_("as-is"), hear=("profile", 1.0))
        c.option("none", f"No music, {place}", "nothing competes with the words" if s.speech else "it feels like being there",
                 {"sound": {"music": "none"}}, now=now_("none"), short="No music", hear=("none", 0.0))  # fmt: skip
    else:
        c.option("as-is", f"No music, {place}", "the way your profile does it", {}, now=now_("as-is"), short="No music",
                 hear=("none", 0.0))  # fmt: skip
    if beds:
        usual = (music or {}).get("mood")
        best = mood_for(pace)
        mood = taken if choice.startswith("mood:") and taken in MOODS else best if best != usual else "warm"
        if s.speech or not music:
            c.option(f"mood:{mood}", MOODS[mood][0], MOODS[mood][1], {"sound": {"music": mood}}, now=now_(f"mood:{mood}"),
                     hear=(mood, 1.0))  # fmt: skip
        if not s.speech and music:
            c.option("front", "The place in front, music quietly behind it", "wind, water and voices stay to be heard",
                     {"sound": {"place": "up"}}, now=now_("front"), short="The place in front of the music",
                     hear=("profile", 0.5))  # fmt: skip
        if s.speech and not music:
            c.option("place", "Hear more of the place between the words", "it sounds less like a studio",
                     {"sound": {"place": "up"}}, now=now_("place"), short="More of the place")  # fmt: skip
    settled = [k for k in (*_HEARD, "audio.music") if own(prof, k)]
    known = "your profile names this track" if music and music["track"] else "your profile says so" if settled else ""
    return c.done(known=known)


def _asked(s: Sheet) -> list[dict]:
    """What the storyboard's own check wants to know from the maker. A missing shot is no question: its part says so."""
    out = []
    if s.doc.get("waiting"):
        return out
    kinds = [(b.get("seen") or {}).get("kind") for b in s.doc["beats"]]
    for q in s.doc["questions"]:
        if q["beat"] and q["beat"] <= len(kinds) and kinds[q["beat"] - 1] == "missing":
            continue
        c = Choice(s, f"ask-{rev_of(q['ask'])}", q["ask"], "what the storyboard can say about it", about=clip(q["ask"], 80), free="brief",
                   unknown=True)  # fmt: skip
        c.option("leave", "Leave it as it is", "the storyboard works without it", {}, now=True)
        if got := c.done(least=1):
            out.append(got)
    return out


def decisions(doc: dict, words: dict[str, dict], history: dict, prof: Any = None) -> list[dict]:
    """Every choice there is, in the order they are best made. See the module for what one holds."""
    s = Sheet(doc, words, history)
    if not s.kept:
        return []
    named = lambda what: str((s.entries.get(f"strategy/{what}") or {}).get("choice", ""))  # noqa: E731
    point = named("point").removeprefix("part:") if named("point").startswith("part:") else ""
    point = point if point in s.n else ""
    first = named("opening").removeprefix("part:") if named("opening").startswith("part:") else ""
    held = {k for k in (point, first) if k}
    steps: list[Callable[[], dict | None]] = [
        lambda: _point(s), lambda: _title(s), lambda: _opening(s, point), lambda: _out(s, held),
        lambda: _order(s, {k for k in (first,) if k}), lambda: _length(s, held, prof), lambda: _look(s, prof),
        lambda: _sound(s, prof),
    ]  # fmt: skip
    rows = [got for step in steps if (got := step())]
    return [*rows[:1], *_asked(s), *rows[1:]] if rows and rows[0]["id"] == "point" else [*_asked(s), *rows]


def ask(rows: list[dict], entries: dict) -> dict[str, list[str]]:
    """Level -> the ids still to ask, in order. Guided: only what nobody but the maker knows, two in all."""
    open_ = [r for r in rows if r["state"] == "open"]
    had = sum(1 for k in entries if k == "strategy/point" or k.startswith("strategy/ask-"))
    unknown = [r["id"] for r in open_ if r["unknown"]][: max(0, GUIDED_MOST - had)]
    return {"hands-off": [], "guided": unknown, "hands-on": [r["id"] for r in open_]}


# ------------------------------------------------------------------------------------------ answers in the person's own words
TRIES = 12
CLOSE = 0.05  # this near to a length in own words it has it


def in_words(s: Sheet, what: str, wanted: dict[str, Any], words: str, by: str, **more: Any) -> list[dict]:
    """The edit of an answer nobody offered: ``wanted``, with the earlier answer to ``what`` taken back. What it names is
    set also where a change made by hand stood: the person says it now."""
    changes = {c["entry"]: c for c in s.changes(what, {})[0]} | {k: {"entry": k, "to": v} for k, v in wanted.items()}
    answer = {"choice": more.pop("choice", "own"), "by": by, "words": words, "entries": sorted(wanted), **more}
    return [*changes.values(), {"entry": f"strategy/{what}", "to": answer}]


def opens_with(s: Sheet, key: str) -> dict[str, Any]:
    """The entries that put a part first; nothing when the video opens with it, or with a copy of its line."""
    first = s.kept[0]["id"]
    return {} if key == first or (s.beats[first].get("again") and s.text(first) == s.text(key)) else _rank_first(s, key)


def filmed(s: Sheet) -> list[str] | None:
    """The parts of the video in the order of the recordings; None when nobody can tell it."""
    known = {b["at"]["file"]: b["rank"] - b["at"]["t0"] for b in s.beats.values() if not b.get("moved") and not b.get("again")}
    at = {r["id"]: s.beats[r["id"]]["at"] for r in s.kept}
    if any(a["file"] not in known for a in at.values()):
        return None
    first = [k for k in at if s.beats[k].get("again")]  # a line that opens the video and plays again in its place
    return first + sorted((k for k in at if k not in first), key=lambda k: known[at[k]["file"]] + at[k]["t0"])


def in_order(s: Sheet, order: list[str], words: str, by: str) -> list[dict]:
    """The edit that plays the parts in ``order``, whatever moved them before: the person names the whole order now."""
    ranks = sorted(r["rank"] for r in s.kept)
    if len(set(ranks)) < len(ranks):
        ranks = [ranks[0] + i for i in range(len(ranks))]
    rows = in_words(s, "order", {f"order/{k}": {"rank": r} for k, r in zip(order, ranks)}, words, by)
    opening = str((s.entries.get("strategy/opening") or {}).get("choice", "")).removeprefix("part:")
    return [*rows, {"entry": "strategy/opening", "drop": True}] if opening and opening != order[0] else rows


def stays(s: Sheet) -> set[str]:
    """What a length never takes out: the first and the last part, what somebody set by hand, and what was chosen to open with."""
    chosen = {str((s.entries.get(f"strategy/{w}") or {}).get("choice", "")).removeprefix("part:") for w in ("point", "opening")}
    ends = {s.kept[0]["id"], s.kept[-1]["id"]}
    return {r["id"] for r in s.kept if r["id"] in chosen | ends or s.beats[r["id"]].get("again") or s.touched_by_hand(r["id"])}


def to_length(s: Sheet, seconds: float, words: str, by: str, *, most: bool = False) -> list[dict]:
    """The edit that brings the video to about ``seconds`` (``most``: at most that), or [] when it has that length already or
    nothing comes nearer. The parts are chosen the way the storyboard itself is cut to a length (``fit_length``). What an
    earlier length left out can come back; what the person left out does not."""
    from .fit_length import WHY  # noqa: PLC0415

    now_ = sum(r["s"] for r in s.kept)
    near = lambda x: (most and x > seconds, abs(x - seconds))  # noqa: E731
    if now_ <= seconds if most else abs(now_ - seconds) <= CLOSE * seconds:
        return []
    base = s.before("length")
    fixed = stays(base)
    back = {
        r["id"] for r in base.rows if not r["keep"] and s.beats[r["id"]].get("why") == WHY and not base.touched_by_hand(r["id"])
    }
    pool = [r for r in base.rows if r["keep"] or r["id"] in back]
    best: tuple[tuple[bool, float], set[str]] | None = None
    for kept in _choices(base, pool, fixed, seconds):
        x = sum(r["s"] for r in pool if r["id"] in kept)
        if best is None or near(x) < best[0]:
            best = near(x), kept
    if best is None or best[0] >= near(now_):
        return []
    wanted = {f"beats/{r['id']}/keep": {"keep": r["id"] in best[1]} for r in pool if (r["id"] in best[1]) != r["keep"]}
    return in_words(s, "length", wanted, words, by, seconds=edits.r3(seconds), **({"most": True} if most else {}))


def _choices(s: Sheet, pool: list[dict], fixed: set[str], seconds: float) -> list[set[str]]:
    """Some sets of parts that last about ``seconds``, ``fixed`` in all of them."""
    whole = sum(r["s"] for r in pool)
    everything = {r["id"] for r in pool}
    if whole <= seconds:
        return [everything]
    if not s.speech:  # views without words: the weakest go first
        out, left = [everything], set(everything)
        for k in _can_go(s, fixed):
            left = left - {k}
            out.append(left)
        return out
    from . import fit_length  # noqa: PLC0415

    rows, t = [], 0.0
    for i, r in enumerate(pool):
        rows.append(
            {"id": i, "parts": [r["id"]], "t0": t, "t1": t + r["s"], "text": s.text(r["id"]), "loud": False, "again": None}
        )
        t += r["s"]
    base = fit_length._section(rows, set())
    out, aim = [], seconds
    stay = {i for i, r in enumerate(pool) if r["id"] in fixed}
    for _ in range(TRIES):
        kept = fit_length._choose(rows, base, aim, stay, set())
        if not kept:  # what has to stay is longer than this
            if aim >= whole:
                break
            aim = min(whole, aim * 1.25)
            continue
        out.append({pool[i]["id"] for i in kept})
        got = sum(pool[i]["s"] for i in kept)
        if abs(got - seconds) <= CLOSE * seconds or not got:
            break
        aim = min(aim * min(1.5, max(0.5, seconds / got)), 0.99 * whole)
    return out


_LEAD = re.compile(
    r"^(?:(?:just |only )?that |(?:please )?remember(?: that|:)? |(?:the (?:main |one |most important )?(?:point|thing|message)(?: to remember)? is(?: that|:)? )"
    r"|(?:i (?:think|want|would like|'d like) )?(?:people|viewers|everybody|everyone|somebody|they|them)(?: should| must| to) (?:remember|know)(?: that|:)? )",
    re.I,
)  # fmt: skip


def said_line(s: Sheet, words: str) -> str | None:
    """The one part in which ``words`` are said as whole sentences, for an answer that names a line; None for anything else."""
    from ..broll import phrase_tokens  # noqa: PLC0415

    text = re.sub(r"[“”\"«»]", " ", words.replace("’", "'"))
    text = " ".join(text.split())
    for line in dict.fromkeys((text, _LEAD.sub("", text))):
        want = phrase_tokens(line)
        if len(want) < 4 or (line.rstrip().endswith("?") and not any("?" in s.text(r["id"]) for r in s.kept)):
            continue
        found = [r["id"] for r in s.kept if not s.beats[r["id"]].get("again") and _whole_line(s.text(r["id"]), want)]
        if len(found) == 1:
            return found[0]
    return None


def _whole_line(text: str, want: list[str]) -> bool:
    """Whether ``want`` is one or more whole sentences of ``text``."""
    from ..broll import phrase_tokens  # noqa: PLC0415

    lines = [phrase_tokens(x) for x in re.split(r"(?<=[.?!…])\s+", text)]
    lines = [x for x in lines if x]
    return any(sum(lines[a:b], []) == want for a in range(len(lines)) for b in range(a + 1, len(lines) + 1))


def follow_up(doc: dict, words: dict[str, dict], history: dict, row: dict) -> list[dict]:
    """What an edit asks for besides itself. An answer in own words to what the video is for that names a line which is said
    opens the video with it. Going on with a newer storyboard fits it to the length somebody asked for in words."""
    own = {c["entry"]: c.get("to") for c in row.get("set", [])}
    point = own.get("strategy/point") or {}
    if point.get("choice") == "own" and point.get("words"):
        s = Sheet(doc, words, history)
        key = said_line(s, point["words"]) if s.kept else None
        # an opening the person chose stays
        if key and "strategy/opening" not in s.entries and not s.by_hand(f"order/{s.kept[0]['id']}"):
            wanted = opens_with(s, key)
            if wanted:
                entries = sorted({*point.get("entries", []), *wanted})
                return [
                    *({"entry": k, "to": v} for k, v in wanted.items()),
                    {"entry": "strategy/point", "to": {**point, "entries": entries}},
                ]
    if versions := {k: v for k, v in own.items() if k.startswith("storyboard/") and v}:
        earlier = history["operations"][: history["operations"].index(row)]
        was = edit_log.add_up(history["start"], earlier)["entries"]
        if all(was.get(k) in (None, v) for k, v in versions.items()):  # the first edit only notes which version it was made on
            return []
        s = Sheet(doc, words, history)
        asked = s.entries.get("strategy/length") or {}
        if asked.get("seconds") and s.kept:
            back = s.before("length")
            clean = {**history, "operations": back.history["operations"]}
            rows = to_length(
                Sheet(doc, words, clean), asked["seconds"], asked["words"], asked["by"], most=bool(asked.get("most"))
            )
            if rows:
                keep = {c["entry"] for c in rows}
                old = [c for c in s.changes("length", {})[0] if c["entry"] not in keep]
                return [*old, *rows]
            return [*s.changes("length", {})[0], {"entry": "strategy/length", "to": {**asked, "entries": []}}]
    return []


def rest(doc: dict, words: dict[str, dict], history: dict, prof: Any = None) -> list[dict]:
    """The changes of "Decide the rest for me": what Rushes suggests for every open decision, one after the other."""
    out: dict[str, dict] = {}
    history = {"start": history["start"], "operations": list(history["operations"])}
    for k in range(20):
        row = next((r for r in decisions(doc, words, history, prof) if r["state"] == "open"), None)
        if row is None:
            break
        changes = handed(row)
        out |= {c["entry"]: c for c in changes}
        history["operations"].append(
            {"schema": edit_log.SCHEMA, "op": f"rest-{k}", "by": "person", "at": "2026-01-01T00:00:00Z", "set": changes}
        )
    return list(out.values())


def handed(row: dict) -> list[dict]:
    """The edit of "You decide" for one decision. What Rushes picks never counts as the maker's own words."""
    pick = next(o for o in row["options"] if o["recommended"])
    said, own = {"brief", f"strategy/{row['id']}"}, pick["set"][-1]["to"]["entries"]
    changes = [*(c for c in row["clear"] if c["entry"] == "brief"), *(c for c in pick["set"] if c["entry"] not in said)]
    return _answer(row["id"], changes, {e: None for e in own}, pick["id"], "rushes")


def view(doc: dict, words: dict[str, dict], history: dict, prof: Any = None) -> dict:
    """What the page needs: ``{decisions, ask, rest, again, unfit}``. ``again``: whether a new purpose is worth making the
    storyboard again for; ``unfit``: changes that do not fit the storyboard shown now, as the history calls them."""
    rows = decisions(doc, words, history, prof)
    state = edit_log.add_up(**history)
    lost = set(edits.resolve(doc, words, state["entries"])["lost"])
    off = {*state["undone"], *state["waiting"]}
    unfit = [
        r["say"]
        for r in history["operations"]
        if r.get("say") and r["op"] not in off and lost & {c["entry"] for c in r.get("set", [])}
    ]
    for r in rows:
        r["handed"] = handed(r) if r["options"] else []
    return {
        "decisions": rows,
        "ask": ask(rows, state["entries"]),
        "rest": rest(doc, words, history, prof),
        "again": bool(doc.get("waiting")) or doc["made"]["by"] != "rules" or not any(b["heard"]["text"] for b in doc["beats"]),
        "unfit": list(dict.fromkeys(unfit)),
    }  # fmt: skip


def record(doc: dict, words: dict[str, dict], entries: dict) -> list[dict]:
    """What was decided and why, to keep with the approval: ``{id, about, choice, why, by}``."""
    rows = decisions(doc, words, {"start": entries, "operations": []})
    return [
        {"id": r["id"], "about": r["about"], "choice": r["chosen"], "why": r["why"], "by": r["by"]} for r in rows if r["chosen"]
    ]


def told(doc: dict) -> list[str]:
    """The same as lines of text, for ``rushes storyboard show``."""
    return [titled(r["about"], r["choice"]) + (f" ({r['why'].rstrip('.')})" if r["why"] else "") for r in record(doc, {}, {})]
