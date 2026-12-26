"""From several ideas to one strong storyboard, before anybody is asked.

1. **Breadth.** The plain story (``Story.understand``) and other ways to tell it (``ideas``), side by side where the model
   takes several questions at once.
2. **A blind comparison** of every pair (``judge.blind``). A storyboard from before, for the same question, is one more of
   them. The winner goes on and takes over what the others do better, if that wins too.
3. **Rounds.** Four readers begin from nothing (``judge.look``). What they stumble over is mended, or the beginning, the
   order or the point is made anew (``ideas.rework``), and a new version stays only when it wins the blind comparison.
4. **The bar** (``judge.BAR``). It ends when a full round finds nothing that matters. It also ends when the time
   (``review.storyboard_minutes``) or the rounds are used up, or when every way to mend it and a few new ideas on top have
   lost; then it says what is still weak and asks at most two questions.

What a model can do decides how it is asked (``Means``): one with room for everything makes whole running orders and gets two
viewers and more rounds; a small one gets one idea, one fault and a few beats at a time (``review.improve``). What was not
done is written down with the storyboard (``made``), never passed over.

Invariants:
- A version takes the place of the best one only when it wins the blind comparison. Test: tests/test_storyboard_rounds.py::test_never_worse
- It ends when fresh eyes find nothing that matters, and says so. Test: tests/test_storyboard_rounds.py::test_it_stops_when_a_fresh_round_finds_nothing
- It ends in time, and says what is still weak. Test: tests/test_storyboard_rounds.py::test_the_time_limit_ends_it_and_the_weak_places_are_told
- Without a gain it does not try the same again: the next round goes another way. Test: tests/test_storyboard_rounds.py::test_after_a_miss_it_goes_another_way
- Pictures nobody could look at are not put in another order by guessing. Test: tests/test_storyboard_rounds.py::test_silent_clips_nobody_saw_keep_the_makers_order
- A small model is asked less at a time, and the storyboard says so. Test: tests/test_storyboard_rounds.py::test_a_small_model_gets_smaller_questions
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import combinations
from types import SimpleNamespace
from typing import TYPE_CHECKING

from ..agent.detect import TEXT_PROGRAMS
from ..util import log
from . import best, board, ideas, judge, promise, review
from .board import Plan, clock_text
from .propose import CHAPTERS_TASK, _obj, _text, text_problem

if TYPE_CHECKING:
    from .propose import Maker, Story

SIDE_BY_SIDE = 6  # questions at once, where the model is not on this computer
ROOM = 24_000  # tokens a local model has to hold to be asked about everything at once
ROUNDS, ROUNDS_SMALL = 6, 3
LOOKS_SMALL = 3  # faults a small model takes up in one round, one at a time
LAST_S = 60.0  # for the last questions, after the time for the rounds
WEAK_MOST = 4
DETOURS = ("one point", "repeats", "earns its place")  # what is mended by leaving the part out
SMALL_MOST = 0.2  # the share of the video that may go for detours that do not matter much
LINE_MOST = 140  # letters in the line that says what is being done


# ------------------------------------------------------------------------------------------------- what the model can do
@dataclass(frozen=True)
class Means:
    """How the model that answers is asked: ``small`` questions, how many ``at_once``, ``rounds``, ``viewers`` in a
    comparison, and whether it ``sees`` pictures."""

    small: bool = False
    at_once: int = 1
    rounds: int = ROUNDS
    viewers: int = 2
    sees: bool = False


def means_of(story: Story) -> Means:
    """By the service that answered last: one that is not on this computer takes several questions at once; a local one as many
    as it has slots, and with little room, or room it does not name, it counts as small."""
    from .. import reply_cache, skill_guides  # noqa: PLC0415
    from ..llm import detect_timeout  # noqa: PLC0415

    tier, provider, url, model = story.at
    cfg = story.prof.section("llm")
    sees = bool(cfg.get("frames")) and provider not in TEXT_PROGRAMS
    if tier != "local":
        return Means(at_once=SIDE_BY_SIDE, sees=sees)
    window, slots = 0, 1
    if url:
        window = skill_guides.context({**cfg, "provider": "openai-compatible", "base_url": url, "model": model or ""})
        slots = (reply_cache._props(url, detect_timeout(cfg)) or {}).get("total_slots")
        slots = slots if type(slots) is int and slots > 0 else 1
    text = sum(len(u["text"].encode()) for u in story.units)  # a question about two storyboards says all of it some six times
    small = window is not None and window < max(ROOM, 4000 + 1.6 * text)
    return Means(small, min(slots, SIDE_BY_SIDE), ROUNDS_SMALL if small else ROUNDS, 1 if small else 2, sees)


def together(at_once: int) -> Callable[[Story, list[Callable]], list]:
    """Runs questions side by side, each on a fork of the story; what they noted is joined in the order they were given."""

    def run(story: Story, jobs: list[Callable]) -> list:
        forks = [story.fork() for _ in jobs]
        if at_once <= 1 or len(jobs) <= 1:
            out = [job(f) for job, f in zip(jobs, forks)]
        else:
            with ThreadPoolExecutor(min(at_once, len(jobs))) as pool:
                out = list(pool.map(lambda x: x[0](x[1]), zip(jobs, forks)))
        story.join(forks)
        return out

    return run


one_by_one = together(1)


# ------------------------------------------------------------------------------------------------------------- the work
@dataclass
class Version:
    """A storyboard that can be compared. ``stuck``: one from before that these recordings no longer give, so there is no
    ``plan`` of it to work on."""

    plan: Plan
    doc: dict
    way: str = ""  # how it is told
    old: bool = False
    stuck: bool = False
    mends: list[dict] = field(default_factory=list)  # the faults it was made for


@dataclass
class Work:
    maker: Maker
    story: Story
    document: Callable[..., dict]
    means: Means
    until: float
    old: dict | None  # the finished storyboard there was, for the same question
    best: Version = field(default_factory=lambda: Version(Plan(), {}, stuck=True))
    found: list[dict] = field(default_factory=list)
    compared: list[dict] = field(default_factory=list)  # the ideas, and which one won
    pairs: int = 0  # of them, those somebody answered about
    near: bool = False  # two of the ideas share their point, their opening or their order
    rounds: int = 0
    ended: str = ""
    seen: judge.Look = field(default_factory=judge.Look)
    fresh: bool = False  # the last look was at the best version as it is now
    took: float = 0.0  # seconds of the longest round so far
    lost: set[tuple] = field(default_factory=set)  # pictures that were tried and did not win

    # -- small things
    def together(self, jobs: list[Callable]) -> list:
        return together(self.means.at_once)(self.story, jobs)

    def left(self) -> float:
        return self.until - time.monotonic()

    def say(self, text: str) -> None:
        """One line on what is being done, for whoever waits."""
        self.maker.tell(
            "doing", say=text if len(text) <= LINE_MOST else text[: LINE_MOST - 2].rsplit(" ", 1)[0] + " …", round=self.rounds
        )

    def version(self, plan: Plan, way: str = "") -> Version:
        return Version(plan, self.document(plan), way)

    def beats(self, a: dict, b: dict, facts: list[str] | None = None, run: Callable = one_by_one) -> int | None:
        """Whether ``b`` wins against ``a`` (``judge.blind``)."""
        return judge.blind(run, self.story, a, b, self.means.viewers, facts)

    def other(self, doc: dict) -> dict | None:
        """The storyboard somebody else made meanwhile, unless ``doc`` wins against it."""
        there = self.maker.earlier()
        if there is None or best.rev(there) in self.maker.known or there["made"].get("task") != self.maker.task:
            return None
        if self.beats(there, doc) == 1:
            self.maker.known.add(best.rev(there))
            return None
        log("storyboard: a better one was made somewhere else meanwhile; it stays")
        return there

    def write(self, v: Version) -> None:
        """``v`` is the best so far: on disk and on the page, but not over a better one somebody else made meanwhile. The work
        goes on with ``v``, and at the end the two are compared once more."""
        self.best, self.fresh = v, False
        if self.other(v.doc) is None:
            self.maker.write(v.doc)

    def write_small(self, doc: dict) -> dict:
        """The same for ``review.improve``, which has compared ``doc`` itself."""
        return doc if self.other(doc) is not None else self.maker.write(doc)

    def timed(self, st: Story) -> Story:
        """This question is about more than the first storyboard: it has to fit into the time."""
        st.until = self.until
        return st

    @staticmethod
    def untimed(st: Story) -> Story:
        """This one belongs to the first storyboard, and takes what it takes."""
        st.until = None
        return st

    # -- the ideas
    def ideas(self, plan: Plan) -> bool:
        """Several ways to tell it, compared; False: no model answered."""
        story = self.story
        found = None
        if story.at[0] is None and story.speech:  # nobody has answered yet: is anybody there, and who?
            if (found := promise.find(story)) is None:
                return False
            self.means = means_of(story)
        if story.at[0] is not None:
            self.say("Thinking of different ways to tell it")
        others: list[tuple[Plan, str]] = []
        if story.at[0] is None or self.means.small:
            found = found or (promise.find(story) if story.speech else None)
            if story.speech and found is None:
                return False
            plain = story.understand(plan, found)
            self.means = means_of(story)
            if self.means.small and plain is not plan:
                others = self._few(plain, found["rest"] if found else [{"what": plain.point}])
        else:
            plain, others = self.together(
                [lambda st: st.understand(plan, found), lambda st: ideas.different(self.timed(st), plan)]
            )
        if plain is plan:
            return False
        self.timed(story)
        first = self.version(self.story.apply_house(plain), "as it was recorded")
        if self.old is None:
            self.maker.mark("story")
            self.write(first)
            self.maker.tell("story", board=first.doc)
        others = self._apart(plain, others)
        self.together([lambda st, p=p: self._name(st, p, plain) for p, _ in others])
        rows = [first, *(self.version(story.apply_house(p), way) for p, way in others)]
        if self.old is not None:
            there = best.plan_of(story, self.old)
            rows.insert(0, Version(there or Plan(), self.old, "the one there was", old=True, stuck=there is None))
        self._choose(rows)
        return True

    def _few(self, plain: Plan, finds: list[dict]) -> list[tuple[Plan, str]]:
        """Other ways with one small question at a time: ``finds`` ({what}) are the points they make."""
        story, others = self.story, []
        for find in finds[: ideas.LEAST]:
            if len(others) + 1 < ideas.LEAST and self.left() > 0 and (got := ideas.in_blocks(story, plain, find)):
                if all(len(ideas.alike(story, got[0], p)) <= 1 for p in (plain, *(p for p, _ in others))):
                    others.append(got)
        return others

    def _apart(self, plain: Plan, others: list[tuple[Plan, str]]) -> list[tuple[Plan, str]]:
        """The ideas that are not the plain one again; when too few are left, some more are asked for, now that it is known."""
        good = [x for x in others if len(ideas.alike(self.story, plain, x[0])) <= 1]
        short = (ideas.LEAST - 1 if others else ideas.LEAST) - len(good)
        if short > 0 and not self.means.small and self.left() > 0:
            good += ideas.different(self.story, plain, short, good)
        return good[: ideas.MOST - 1]

    def _name(self, st: Story, plan: Plan, plain: Plan | None = None) -> None:
        """A title for the promise and the opening it has now. Without speech the title comes from what the maker told."""
        plan.spelling |= plain.spelling if plain else {}
        if st.speech:
            old, plan.title, plan.alternative_titles = plan.title, "", []
            promise.name(st, plan, {"what": plan.point})
            plan.title = plan.title or old
        elif plain and not plan.title:
            plan.title, plan.alternative_titles = plain.title, list(plain.alternative_titles)

    def _choose(self, rows: list[Version]) -> None:
        """Every pair, blind. The first one is on the page already, so only one that wins against it can take its place; of
        those the one with the most wins goes on, and between equals the one with fewer faults that code can prove."""
        story, wins, better = self.story, [0.0] * len(rows), {0}
        if len(rows) > 1:
            self.say(f"Comparing {len(rows)} versions, as somebody who only sees the video")
            pairs = list(combinations(range(len(rows)), 2))
            for (a, b), got in zip(pairs, self.together([self._pair(rows[a].doc, rows[b].doc) for a, b in pairs])):
                wins[a] += got == -1
                wins[b] += got == 1
                self.pairs += got is not None
                if a == 0 and got == 1:
                    better.add(b)
        plans = [v.plan for v in rows if not v.old]
        self.near = any(ideas.alike(story, a, b) for a, b in combinations(plans, 2))
        faults = [0.0 if v.stuck else review.weight(story, v.plan) for v in rows]
        better = better - {0} or better
        order = sorted(range(len(rows)), key=lambda k: (k not in better, -wins[k], faults[k], k))
        first = order[0]
        for k, v in enumerate(rows):
            told = {"point": v.doc["point"], "opens": " ".join(v.doc["beats"][0]["heard"]["text"].split()[:12]), "title": v.doc["title"],
                    "seconds": v.doc["seconds"]}  # fmt: skip
            self.compared.append({"way": v.way, **told, "wins": int(wins[k]), "won": k == first})
        log(f"storyboard: {len(rows)} versions compared, {rows[first].way!r} won {int(wins[first])} of {len(rows) - 1}")
        self._grow(rows[first], [rows[k] for k in order[1:3]])

    def _pair(self, a: dict, b: dict, facts: list[str] | None = None) -> Callable[[Story], int | None]:
        return lambda st: judge.blind(one_by_one, st, a, b, self.means.viewers, facts)

    def _grow(self, won: Version, lost: list[Version]) -> None:
        """The winner gets its pictures and reasons, and beside that a version with what the others do better."""
        story = self.story
        if won.old:
            self.best = won
        if won.stuck:
            return  # it cannot be worked on with these recordings, and it is the better one: it stays as it is
        self.say("Choosing the pictures and writing the reasons")
        losers = [review.board_text(story, v.plan) for v in lost if not v.stuck]
        jobs: list[Callable] = [lambda st: self.dress(self.untimed(st), won.plan)]
        if losers and not self.means.small and story.speech:
            jobs.append(lambda st: self.anew(st, won.plan, "carry", [], losers))
        dressed, *more = self.together(jobs)
        for v in lost:  # a title that fits this video too is one more to choose from
            if not v.stuck and v.doc["title"] and len(dressed.alternative_titles) < 2 and story.speech:
                known = {t.casefold() for t in (dressed.title, *dressed.alternative_titles)}
                if v.doc["title"].casefold() not in known and not promise.mismatch(story, dressed, v.doc["title"]):
                    dressed.alternative_titles.append(v.doc["title"])
        good = self.version(dressed, won.way)
        if self._same_video(good.doc, won.doc):
            if won.old:
                self.best = Version(dressed, good.doc, won.way)
            else:
                self.write(good)
        elif won.old:
            self.best = won
        else:
            self.write(good if self._pictures_fit(won.doc, good.doc) else self._bare(won, dressed))
        if more and more[0] is not None:
            self._duel([more[0]], [], "with what the others do better")

    def _pictures_fit(self, won: dict, good: dict) -> bool:
        """The winner won with its words. With the pictures over them it must still beat the storyboard from before, and without
        one it must be no worse than its words alone."""
        self.timed(self.story)
        if self.old is not None:
            return self.beats(self.old, good, run=together(self.means.at_once)) == 1
        return self.beats(won, good, run=together(self.means.at_once)) != -1

    def _bare(self, won: Version, dressed: Plan) -> Version:
        """The winner as it was compared, with the titles and reasons that were written since."""
        log("storyboard: the pictures chosen for it made it worse, so it shows what was filmed")
        plan = won.plan.copy()
        self.found = [f for f in self.found if not f["did"].startswith("joined beats")]  # they are two again
        for g in board.group(self.story.by_n, plan):
            new = dressed.notes.get(g[0], {})
            plan.notes[g[0]] = {**plan.notes.get(g[0], {}), **{k: new[k] for k in ("title", "why") if new.get(k)}}
        return self.version(plan, won.way)

    @staticmethod
    def _same_video(a: dict, b: dict) -> bool:
        return judge.watched(a) == judge.watched(b)

    # -- what makes a plan whole
    def dress(self, st: Story, plan: Plan) -> Plan:
        """Titles, pictures and reasons for the beats that have none yet."""
        new = plan.copy()
        self.found += review.tidy(st, new)
        groups = board.group(st.by_n, new)
        bare = [k for k, g in enumerate(groups, 1) if not all(new.notes.get(g[0], {}).get(x) for x in ("title", "why"))]
        if bare:
            new = st.pictures(new, bare)
        new = st.apply_house(new)
        review.vary(st, new)
        return review._reasons(st, new)

    def anew(self, st: Story, plan: Plan, way: str, faults: list[dict], others: Sequence[str] = ()) -> Version | None:  # fmt: skip
        """The best one told anew in one of ``ideas.WAYS``, ready to be compared."""
        got = ideas.rework(st, plan, way, faults, self._tried(), others)
        if got is None:
            return None
        new, change = got
        if way in ("opening", "point") or new.point != plan.point or promise.mismatch(st, new):
            self._name(st, new)
        return Version(self.dress(st, new), {}, change, mends=faults)

    def _tried(self) -> list[str]:
        return [f["did"] for f in self.found if f.get("way") and not f["kept"]]

    # -- a round
    def look(self) -> bool:
        """The four readers on the best version; False: nobody answered."""
        v, t = self.best, time.monotonic()
        self.rounds += 1
        self.say(f"Round {self.rounds}: reading it with fresh eyes")
        seen = judge.look(together(self.means.at_once), self.story, v.plan, v.doc, sees=self.means.sees, small=self.means.small)
        log(f"storyboard: round {self.rounds}: {len(seen.open)} faults that matter, {len(seen.faults) - len(seen.open)} more, "
            f"read by {', '.join(sorted(seen.answered)) or 'nobody'} in {time.monotonic() - t:.0f} s")  # fmt: skip
        if not seen.answered:
            self.rounds -= 1  # nobody read it
            return False
        for f in seen.open:  # that very picture was tried there, and nobody liked the video better with it
            if f["lens"] == "pictures" and self._spot(f) in self.lost:
                f["tried"] = True
        self.seen, self.fresh = seen, True
        return True

    def run(self) -> None:
        """Rounds until the bar is met, or the time, the rounds or the model are used up."""
        misses: list[str] = []  # the ways that did not help since the last gain
        tight = False  # what is only a small detour was tried without
        idle, spent = 0, False  # every way and new ideas on top: one more look, then it is over
        while not self.best.stuck:
            t = time.monotonic()
            if self.left() <= self.took * 0.4:
                self.ended = "time"
                return
            if not self.look():
                self.ended = "time" if self.left() <= 0 else "model"
                return
            todo = [f for f in self.seen.open if not f.get("tried")]
            if not todo and not self.seen.unplaced:  # nothing, or only what cannot be helped
                if not tight and self.rounds < self.means.rounds and self.left() > self.took:
                    tight = True
                    if self.tighten():
                        continue
                self.ended = "bar" if judge.good_enough(self.seen) else "tried" if self.seen.open else "model"
                return
            if spent or self.rounds >= self.means.rounds:
                self.ended = "tried" if spent else "rounds"
                return
            if self.left() <= self.took * 0.6:
                self.ended = "time"
                return
            if not todo:  # somebody found something and could not say where: it is read once more
                continue
            before = len(misses)
            won = self.mend_small(misses) if self.means.small else self.mend(misses)
            idle = 0 if won else idle + (len(misses) == before)
            if won:
                misses.clear()
            elif idle > 1:  # only a picture or a title was wrong, and nothing else for it wins
                spent = True
            elif set(misses) >= {"mend", "opening", "order", "point"} and self.left() > self.took:
                if self.other_ideas():
                    misses.clear()
                else:
                    spent = True
            self.took = max(self.took, time.monotonic() - t)
        self.ended = self.ended or "kept"

    def _spot(self, f: dict) -> tuple:
        """Which picture over which part."""
        return self.best.doc["beats"][f["beat"] - 1]["id"], f["better"]

    def mend(self, misses: list[str]) -> bool:
        """What the readers found, mended: the words nobody hears at once, everything somebody sees only by winning."""
        story, faults = self.story, [f for f in self.seen.open if not f.get("tried")]
        plan, groups = self.best.plan.copy(), board.group(story.by_n, self.best.plan)
        note = lambda f: plan.notes.setdefault(groups[f["beat"] - 1][0], {})  # noqa: E731
        written = [f for f in faults if f.get("where") in ("reason", "beat title") and f["beat"]]
        for f in written:
            note(f).pop("why" if f["where"] == "reason" else "title", None)
        shown = plan.copy()
        pictures = [f for f in faults if f["lens"] == "pictures" and f["better"] != "none"]
        done = [
            f
            for f in pictures
            if story.set_picture(shown, groups[f["beat"] - 1], f["better"], "", "", story.options(), story.source())
        ]
        titled = [f for f in faults if f.get("where") == "title" or (f["lens"] == "code" and f["check"] == "promise")]
        shown, short = self._without(shown, [f for f in faults if f["lens"] == "code" and f["what"].startswith("it is over")])
        rest = [f for f in faults if f not in written and f not in pictures and f not in titled and f not in short]
        what = (
            ["another title"] * bool(titled) + ["another picture"] * bool(done) + ["without what is over at once"] * bool(short)
        )
        of = "the title and the pictures" if titled or done else "a part that is over at once" if short else "the reasons"
        self.say(f"Round {self.rounds}: mending " + (f"what readers stumbled over: “{rest[0]['what']}”" if rest else of))
        jobs: list[Callable] = [lambda st: review._reasons(st, plan)] if written else []
        if titled or done or short:

            def small(st: Story) -> Version | None:
                new = shown.copy()
                if titled:
                    self._name(st, new)
                return Version(self.dress(st, new), {}, " and ".join(what), mends=[*titled, *done, *short])

            jobs.append(small)
        away = [f for f in rest if f["lens"] == "editor" and f["check"] in DETOURS and f["beat"]]
        cut, gone = self._without(plan, away)
        if gone:

            def shorter(st: Story) -> Version:
                new = cut.copy()
                if promise.mismatch(st, new):
                    self._name(st, new)
                return Version(self.dress(st, new), {}, "without what leads away from it", mends=gone)

            jobs.append(shorter)
        ways = self.ways(rest, misses) if rest else []
        jobs += [lambda st, w=w: self.anew(st, plan, w, rest) for w in ways]
        got = self.together(jobs)
        if written:  # nobody who watches the video sees these: they are put right without a comparison
            new = got.pop(0)
            self.write(self.version(new, self.best.way))
            for f in written:
                there = new.notes.get(groups[f["beat"] - 1][0], {}).get("why" if f["where"] == "reason" else "title")
                self._note([f], True, "wrote it anew" if there else "took it out", "")
        won = self._duel([v for v in got if v is not None], [f for f in faults if f not in written], "")
        if not won:
            misses += ways
            self.lost |= {self._spot(f) for f in pictures}
        return won

    def tighten(self) -> bool:
        """Nothing that matters is left. What the editor called a small detour or a repeat goes too, if the video wins by it."""
        plan = self.best.plan
        small = [
            f for f in self.seen.faults if not f["matters"] and f["lens"] == "editor" and f["check"] in DETOURS and f["beat"]
        ]
        rows: list[Version] = []
        for some in (small, small[:1]):  # all of them, and only the worst
            cut, gone = self._without(plan, some, SMALL_MOST)
            worse = gone and review.weight(self.story, cut) > review.weight(self.story, plan)  # no new fault for a small one
            if gone and not worse and gone not in [v.mends for v in rows]:
                rows.append(Version(cut, {}, "tighter", mends=gone))
        if not rows:
            return False
        self.say(f"Round {self.rounds}: trying it a little tighter")

        def whole(st: Story, v: Version) -> Version:
            if promise.mismatch(st, v.plan):
                self._name(st, v.plan)
            v.plan = self.dress(st, v.plan)
            return v

        return self._duel(self.together([lambda st, v=v: whole(st, v) for v in rows]), [], "")

    def _without(self, plan: Plan, faults: list[dict], most: float = 1.0) -> tuple[Plan, list[dict]]:
        """The video without the parts these faults name, and the faults it takes care of: a detour, or a part that is over
        before it is heard and has no neighbour to join (``review.tidy``). All of it together leaves what every repair has to
        leave, and takes no more than the share ``most``."""
        groups, gone = board.group(self.story.by_n, self.best.plan), []
        plays = lambda p: sum(board._length(self.story.by_n, g) for g in board.group(self.story.by_n, p))  # noqa: E731
        least = max(ideas.floor(self.story, plays(self.best.plan)), (1 - most) * plays(self.best.plan))
        for f in faults:
            part = groups[f["beat"] - 1]
            cut = {"fix": "drop", "first": part[0], "last": part[-1], "beat": f["beat"], "what": f["what"]}
            new, _ = review.repair(self.story, plan, cut)
            if new is not None and plays(new) >= least:
                plan, gone = new, [*gone, f]
        return plan, gone

    def other_ideas(self) -> bool:
        """Nothing mends the best one: some more ideas, unlike it, against it. One of them may be the better start."""
        story, now_ = self.story, self.best.plan
        self.say(f"Round {self.rounds}: nothing mended it, so trying other ideas")
        got = ideas.different(story, now_, ideas.LEAST - 1)
        made = self.together([lambda st, p=p, way=way: self.whole(st, p, way) for p, way in got])
        return self._duel(made, self.seen.open, "")

    def whole(self, st: Story, plan: Plan, way: str) -> Version:
        self._name(st, plan, self.best.plan)
        return Version(self.dress(st, plan), {}, way)

    def ways(self, faults: list[dict], misses: list[str]) -> list[str]:
        """Two ways to put it right: by what is wrong, and after a miss one that was not tried since."""
        checks = {f["check"] for f in faults}
        fits = ["mend"]
        fits += ["opening"] * ("opening" in checks) + ["point"] * bool(checks & {"one point", "promise"})
        fits += ["order"] * bool(checks & {"order", "repeats", "earns its place", "ending", "truth"})
        fits += [w for w in ("opening", "order", "point") if w not in fits]
        new = [w for w in fits if w not in misses]
        return (new or fits)[:2] if len(new) != 1 else [*new, "mend"]

    def _duel(self, rows: list[Version], faults: list[dict], did: str) -> bool:
        """New versions against the best so far; the one that wins takes its place."""
        story, now_ = self.story, self.best
        ready = []
        for v in rows:
            v.doc = self.document(v.plan)
            before, after = review.weight(story, now_.plan), review.weight(story, v.plan)
            if after > before + 1.0:
                self._note(
                    v.mends or faults,
                    False,
                    f"{v.way}: not kept, it makes a new fault ({review.faults(story, v.plan)[0]['what']})",
                    v.way,
                )
            elif self._same_video(now_.doc, v.doc):
                self._note(v.mends or faults, False, f"{v.way}: nobody would see a difference", v.way)
            else:
                ready.append(v)
        if not ready:
            return False
        self.say(
            (f"Round {self.rounds}: comparing" if self.rounds else "Comparing")
            + " it with the best so far, without knowing which is new"
        )
        truth = [f["true_is"] for f in faults if f.get("true_is") and f.get("where") in ("title", "words", "point")]
        got = self.together([self._pair(now_.doc, v.doc, truth) for v in ready])
        winners = [v for v, vote in zip(ready, got) if vote == 1]
        if len(winners) > 1 and self.beats(winners[0].doc, winners[1].doc, truth, together(self.means.at_once)) == 1:
            winners.reverse()
        for v in ready:
            if not winners or v is not winners[0]:
                self._note(v.mends or faults, False, f"{v.way}: not kept, it was no better", v.way)
        if not winners:
            return False
        self.write(winners[0])
        row = self._note(winners[0].mends or faults, True, did or winners[0].way, winners[0].way)
        row["at"] = round(time.monotonic() - self.maker.reader.started, 2)
        self.maker.tell("improved", fault=row, board=self.best.doc)
        return True

    def _note(self, faults: list[dict], kept: bool, did: str, way: str) -> dict:
        """What was found and what came of it, for the list the storyboard carries."""
        some = faults or [{"check": "one point", "beat": 0, "what": "the other ideas do something better", "by": "model"}]
        rows = [{**{k: f[k] for k in ("check", "beat", "what", "lens", "words") if f.get(k) or k == "beat"}, "kept": kept, "did": did,
                 "by": f["by"], "round": self.rounds} | ({"way": way} if way else {}) for f in some]  # fmt: skip
        self.found += rows
        if not kept:
            self.maker.tell("checked", fault=rows[0])
        return rows[0]

    def mend_small(self, misses: list[str]) -> bool:
        """For a model that reads little: one fault and one repair at a time, and when that brings nothing another order."""
        story, before = self.story, judge.watched(self.best.doc)
        guarded = SimpleNamespace(
            tell=self.maker.tell, write=self.write_small, reader=self.maker.reader, seconds=self.maker.seconds
        )
        self.say(f"Round {self.rounds}: mending one thing at a time")
        doc = review.improve(
            story, self.best.plan, self.document, guarded, looks=LOOKS_SMALL, hint=ideas.said_of(self.seen.open),
            wins=lambda old, new: self.beats(self.document(old), self.document(new)) == 1,
        )  # fmt: skip
        self.found += [{**f, "round": self.rounds} for f in doc["review"] if f.get("did") != "still open"]
        plan = best.plan_of(story, doc)
        if plan is not None:
            self.best = Version(plan, doc, self.best.way)
        if judge.watched(self.best.doc) != before:
            return True
        if "order" in misses or not story.speech or self.left() <= 0:
            return False
        misses.append("order")
        hint = f"\nWhat somebody stumbled over in the version before:\n{ideas.said_of(self.seen.open)}"
        got = ideas.in_blocks(story, self.best.plan, {"what": self.best.plan.point}, hint)
        if got is None:
            return False
        ideas.keep_notes(story, self.best.plan, got[0])
        if promise.mismatch(story, got[0]):
            self._name(story, got[0])
        return self._duel([Version(self.dress(story, got[0]), {}, got[1])], self.seen.open, "")

    # -- the end
    def finish(self) -> dict:
        """What is still missing around the best version, and the honest account of how it was made."""
        story, v = self.story, self.best
        # a few short questions, without which it would be shown half done; not many minutes for a model that is gone
        story.until = time.monotonic() + (LAST_S if self.ended == "model" else max(LAST_S, 4 * story.slowest))
        if v.stuck:
            return self._account(dict(v.doc))
        self.say("Writing down what is left to know")
        plan, asks = v.plan, []
        if not any((n.get("seen") or {}).get("kind") == "missing" for n in plan.notes.values()):
            plan = story.wishes(plan)
        plan = chapters(story, review._reasons(story, plan))
        plan = review._reasons(story, plan)
        if self.fresh and self.seen.open:
            asks = helpful(story, plan, self.seen.open)
        still = [dict(f, kept=False, by="rules", did="still open") for f in review.faults(story, plan)]
        found = review._once([*self.found, *still])
        return self._account(self.document(plan, review=found, questions=review.questions(story, plan, asks, first=bool(asks))))

    def _account(self, doc: dict) -> dict:
        seen = self.seen if self.fresh else None
        weak = [{k: f[k] for k in ("check", "beat", "what")} for f in seen.open] if seen else []
        if not seen and not self.best.stuck:
            weak = [
                {k: f[k] for k in ("check", "beat", "what")} for f in judge.provable(self.story, self.best.plan) if f["matters"]
            ]
        doc["weak"] = weak[:WEAK_MOST] if seen or not self.best.stuck else doc.get("weak") or []
        doc["made"].pop("note", None)  # of a time when no model answered
        doc["made"] = {**doc["made"], "ideas": self.compared, "pairs": self.pairs, "near": self.near, "rounds": self.rounds, "bar": judge.bar(seen), "ended": self.ended,
                       "small": self.means.small, "saw_pictures": bool(seen and "pictures" in seen.answered)}  # fmt: skip
        return doc


ASK_TASK = """{video}

Somebody who saw this video for the first time stumbled here, and with what was recorded it could not be mended:
{faults}

{pictures}Which one or two questions to the maker would help most to mend it? Only what he or she alone knows or has: a missing \
explanation, a picture, which of two things is meant. Say "you", in one short plain sentence each, ending with a question \
mark. An empty list when no answer would help."""


def helpful(story: Story, plan: Plan, faults: list[dict]) -> list[str]:
    """At most two questions whose answer would mend what is still weak."""
    schema = _obj(questions={"type": "array", "maxItems": review.QUESTIONS_MOST, "items": _text(160)})
    names = judge.unknown(story)
    there = (
        f"These pictures are there already, and nobody knows what is on them: {', '.join(names[:12])}. When one of them is "
        "probably what is missing, ask which one shows it, not for a new one.\n\n"
        if names and any(f["check"] == "pictures" for f in faults)
        else ""
    )
    user = ASK_TASK.format(video=review.board_text(story, plan), faults=ideas.said_of(faults), pictures=there)
    got = story.ask("questions", user, schema, most=200)
    return [q for q in (" ".join(x.split()) for x in (got or {}).get("questions", [])) if review.askable(story, q)]


def chapters(story: Story, plan: Plan) -> Plan:
    """Chapters for a long video whose order is not the one they were made for."""
    groups = board.group(story.by_n, plan)
    seconds = sum(board._length(story.by_n, g) for g in groups)
    if plan.chapters or not story.speech or seconds + 20 < 2 * float(story.prof.get("plan.chapter_every", 120) or 120):
        return plan
    lines = "\n".join(story.beat_line(k, g, plan) for k, g in enumerate(groups, 1))
    row = _obj(first={"type": "integer", "minimum": 1, "maximum": len(groups)}, title=_text(44))
    task = f"The video, beat by beat:\n{lines}\n{CHAPTERS_TASK} first = the number of the beat it starts with."
    got = story.ask("chapters", task, _obj(chapters={"type": "array", "maxItems": 12, "items": row}), most=300)
    new = plan.copy()
    for c in (got or {}).get("chapters", []):
        if not text_problem(c["title"], story.source(), 44):
            new.chapters[groups[c["first"] - 1][0]] = c["title"].strip()
    if new.chapters and groups[0][0] not in new.chapters:
        return plan  # chapters begin with the video
    return new


# ------------------------------------------------------------------------------------------------------------- the door
def comparable(story: Story) -> bool:
    """Whether two storyboards can be told apart at all. Without speech the pictures are the whole video, and where nobody could
    look at them another order is only a guess: then the order the maker told stands."""
    return story.speech or any(s.get("shows") for r in story.look["files"] for s in r["shots"])


def strongest(maker: Maker, story: Story, plan: Plan, document: Callable[..., dict]) -> dict | None:
    """The best storyboard these recordings and this model give in the time there is; None: no model answered."""
    minutes = float(maker.prof.get("review.storyboard_minutes", 6.0) or 6.0)
    started = time.monotonic()
    if story.speech:
        story.hear_again()
    old = maker.earlier()
    old = old if old and old["made"].get("task", maker.task) == maker.task else None
    if old:
        maker.known.add(best.rev(old))
    work = Work(maker, story, document, means_of(story), started + 60 * minutes, old)
    maker.other = work.other
    if not work.ideas(plan):
        story.until = None
        return None
    maker.mark("ideas")
    work.run()
    doc = work.finish()
    story.until = None
    maker.seconds["improving"] = round(time.monotonic() - started, 2)
    if (there := work.other(doc)) is not None:
        maker.kept = True
        return there
    return doc


# --------------------------------------------------------------------------------------------------------- in words
ENDED = {
    "bar": "It ended because somebody who read it anew found nothing more that matters.",
    "time": "It ended because the time for it was over.",
    "rounds": "It ended after the last round it has for this model.",
    "tried": "It ended because nothing that was tried makes it better.",
    "model": "It ended because the model no longer answered everything.",
    "kept": "The storyboard you had is still the better one, so it stays.",
}


def told(doc: dict) -> list[str]:
    """How it was made, in plain sentences: how many ideas, how many rounds, why it ended, and what nobody could look at."""
    made = doc["made"]
    if made["by"] == "rules":
        return []  # the sketch says what it is at its top
    rows = [made["note"]] if made.get("note") else []
    if not made.get("ideas"):
        return rows
    n = len(made["ideas"])
    won = next((i for i in made["ideas"] if i["won"]), None)
    if n > 1 and not made.get("pairs", 1):
        rows.append(f"{n} versions were made, but they could not be compared: the model did not answer about them in time.")
    elif n > 1:
        rows.append(
            f"{n} versions were compared without knowing which is which" + (f"; this one won: {won['way']}." if won else ".")
        )
    else:
        rows.append("These recordings gave only one idea.")
    pairs, every = made.get("pairs"), n * (n - 1) // 2
    if pairs and pairs < every:
        rows.append(f"Only {pairs} of the {every} pairs could be compared.")
    if n > 1 and made.get("near"):
        rows.append("Some of them share the point, the opening or the order.")
    if made["rounds"]:
        rows.append(
            f"Read anew in {made['rounds']} round{'s' if made['rounds'] > 1 else ''}. {ENDED.get(made['ended'], '')}".strip()
        )
    else:
        rows.append(f"Nobody read it anew. {ENDED.get(made['ended'], '')}".strip() if made["ended"] != "kept" else ENDED["kept"])
    if made.get("small"):
        rows.append("The model is a small one: it was asked about a few parts at a time, one viewer compared, and nothing was "
                    "taken over from the versions that lost. A larger one can find more.")  # fmt: skip
    unread = [b["say"] for b in made.get("bar") or [] if b["state"] == "open" and b["check"] != "pictures"]
    if made["rounds"] and unread:
        rows.append("Nobody could check this: " + " ".join(unread))
    if not made.get("saw_pictures"):
        rows.append("The pictures themselves were not looked at, only what is said and what they are called.")
    return [r for r in rows if r]


def weak_lines(doc: dict) -> list[str]:
    """What is still weak, by part and time."""
    out = []
    for w in doc.get("weak") or []:
        b = doc["beats"][w["beat"] - 1] if 0 < w["beat"] <= len(doc["beats"]) else None
        out.append((f"Part {w['beat']} at {clock_text(b['plays']['from'])}: " if b else "") + w["what"])
    return out


__all__ = ["Means", "Work", "means_of", "strongest", "told", "weak_lines"]
