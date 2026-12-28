"""What to do now, with every answer: the list ``next`` beside each envelope of ``rushes mcp``.

An agent program that has only the tools finds its way by their answers. So each one ends with the next step as a tool
call with its arguments, the recommended one first::

    {"tool": "rushes_storyboard_approve", "args": {"take": "harbour", "seen": "5382c45c"}, "why": "..."}
    {"tool": "rushes_say", "args": {"take": "harbour"}, "fill": ["text"], "why": "..."}   what the agent has to choose
    {"ask_person": "..."}                                                                   only the person can go on

After a failure it is the call that repairs it, or that finds the right name. The steps come from the call and its
answer, and from where the project stands (``project_desk.show``, the same function as ``rushes project show``). Nothing
here runs a step or allows one: every call is checked again when it is made.

Invariants:
- Every answer has a next step, and its calls fit the schemas. Test: tests/test_agent_next.py::test_every_answer_has_a_next_step_that_can_be_called
- Nothing of a project is in the steps after a withheld answer. Test: tests/test_agent_next.py::test_a_withheld_answer_says_only_what_the_agent_knows
- The same failure again and again leads to the person, not in a circle. Test: tests/test_agent_next.py::test_a_failure_that_stays_goes_to_the_person
- An argument the server refused is neither used nor said again. Test: tests/test_agent_next.py::test_what_was_refused_is_neither_opened_nor_said_again
- A name the person hid (``scan.words``) is never offered. Test: tests/test_agent_next.py::test_a_name_the_person_hid_is_never_said
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from ..setkeys import SAFE_SET_KEYS
from ..signoff import BESIDE
from . import gate
from .tools import BACKGROUND, GUIDE_TASKS, NO_TEXT, refused_args, required_guide, sendable, short, tool_table

WAIT_S = 50  # the longest rushes_progress may hold an answer
PATIENCE = 10  # so often a run of somebody else is waited for before the person is asked
PATIENCE_S = 180  # and at least so long, unless it asks without waiting at all
TIRED = 3  # so often the same call may fail the same way before the person is asked
RUN_ARGS = ("take", "profile", "hardware", "set", "out", "hands_on")
CHANGE_WAYS = "To change something, ask in plain words, or read every decision with its id and judge it."


@cache
def schemas() -> dict[str, dict]:
    return {t["name"]: t["inputSchema"] for t in tool_table()}


def step(tool: str, args: dict, why: str, fill: tuple[str, ...] = ()) -> dict:
    return {
        "tool": tool,
        "args": {k: v for k, v in args.items() if v is not None},
        "why": why,
        **({"fill": list(fill)} if fill else {}),
    }


def ask(what: str) -> dict:
    return {"ask_person": what}


@dataclass
class Memory:
    """What one connection did: enough to not send it round in a circle."""

    waits_for_guide: dict[str, dict] = field(default_factory=dict)  # guide -> the call that needs it
    run_args: dict[str, dict] = field(default_factory=dict)  # project -> how it was run last
    looked: dict[str, str] = field(default_factory=dict)  # project -> the draft that was looked at
    blind: set[str] = field(default_factory=set)  # projects whose draft came without its pictures
    answered: set[tuple[str, str]] = field(default_factory=set)  # (project, question): offered once is enough
    broken: list[str] = field(default_factory=list)  # answers this module could not read (a fault of its own; the tests look)
    since: dict[str, float] = field(default_factory=dict)  # project -> when it was found busy
    waits: Counter = field(default_factory=Counter)  # project -> how often it was busy with somebody else's run
    judged: set[str] = field(default_factory=set)  # runs whose end was counted: reading it again is no new failure
    failures: Counter = field(default_factory=Counter)  # (tool, what was asked and how it failed) -> how often


class Guide:
    """``root``: the session folder. ``unread(task)``: the next unread skill of a guide of this connection, or None.
    ``jobs()``: the background runs, newest last."""

    def __init__(self, root: Path, memory: Memory, unread: Callable[[str], str | None], jobs: Callable[[], list[dict]]):
        self.root, self.memory, self.unread, self.jobs = root, memory, unread, jobs
        self._shown: dict[str, dict] = {}  # where a project stands, during one answer
        self._tool = ""
        self._again = False  # the end of a run that was read before
        self._waits = False  # the step is to look again later
        self._unseen = False  # a look whose pictures stayed on this computer

    # ------------------------------------------------------------------------------------------------------ the answer
    def after(self, tool: str, args: dict, env: dict) -> list[dict]:
        """The steps after this answer. Never raises and never leaves the agent without one."""
        self._shown.clear()
        self._tool, self._waits = tool, False
        given, bad = args, refused_args(tool, args, self.root)
        args = {k: v for k, v in args.items() if k not in bad}  # what was refused is never used, and never said again
        self._unseen = tool == "rushes_look" and any("stay on this computer" in str(w) for w in env.get("warnings") or [])
        try:
            got = self._after(tool, args, env, given)
        except Exception as e:  # noqa: BLE001 - the answer itself is there; the way on is then the general one
            self.memory.broken.append(f"{tool}: {e!r}")
            got = []
        got = got or self._somewhere(args)
        same = (got[0].get("tool"), got[0].get("args")) == (tool, given) and "fill" not in got[0]
        if not env.get("ok") and same and not self._waits:
            got = [ask("This cannot be read or done as it is: tell the person what error.message says."), *got[1:]]
        return self._with_guide(got)[:6]

    def _after(self, tool: str, args: dict, env: dict, given: dict) -> list[dict]:
        """``given``: the arguments as they came; ``args``: those of them the server takes."""
        if tool in BACKGROUND and "job" in (env.get("data") or {}):
            return self._job(env["data"])
        self._note(tool, given, env)
        if not env.get("ok"):
            return self._failed(tool, args, env, given)
        for key in [k for k in self.memory.failures if k[0] == tool]:
            del self.memory.failures[key]  # it works now
        done = getattr(self, "done_" + tool.removeprefix("rushes_"), None)
        return done(args, env.get("data") or {}) if done else self._stand(args)

    def _note(self, tool: str, args: dict, env: dict) -> None:
        refused = (env.get("error") or {}).get("kind") in ("usage", "profile_invalid", "bad_input")
        if tool == "rushes_run" and isinstance(args.get("take"), str) and not refused and self._valid(tool, args):
            self.memory.run_args[self._key(args)] = {k: args[k] for k in RUN_ARGS if k in args}
        if tool == "rushes_storyboard_make" and env.get("ok"):  # a new storyboard asks anew
            self.memory.answered = {(p, q) for p, q in self.memory.answered if p != self._key(args)}

    def _with_guide(self, steps: list[dict]) -> list[dict]:
        """The first call that needs a guide nobody has read yet comes after the reading, also behind a question to the
        person: what they answer is then done with it."""
        i = next((i for i, s in enumerate(steps) if "tool" in s), None)
        task = required_guide(steps[i]["tool"], steps[i]["args"]) if i is not None else None
        part = self.unread(task) if task else None
        if i is None or task is None or part is None:
            return [*steps[: (i or 0) + 1], *(self._guided(s) for s in steps[(i or 0) + 1 :])]
        self.memory.waits_for_guide[task] = steps[i]
        why = f"{steps[i]['tool']} needs this guide first. Read on until its next is null."
        return [
            *steps[:i],
            step("rushes_guide", {"task": task, "skill": part}, why),
            steps[i],
            *map(self._guided, steps[i + 1 :]),
        ]

    def _guided(self, s: dict) -> dict:
        """A step that is not the first says itself that it needs a guide."""
        task = required_guide(s["tool"], s["args"]) if "tool" in s else None
        return {**s, "why": f"{s['why']} (Read the {task} guide first.)"} if task and self.unread(task) else s

    def reading(self, tool: str, args: dict) -> list[dict]:
        """The steps where a call came before its guide was read: the guide, then the call."""
        return self._with_guide([step(tool, args, "Then make this call again.")])

    # ---------------------------------------------------------------------------------------------------- the project
    def _key(self, args: dict) -> str:
        return json.dumps([str(self._folder(args) or args.get("take")), args.get("profile", "talking-head"), args.get("out")])

    @staticmethod
    def _own(args: dict) -> dict:
        return {k: args[k] for k in ("take", "profile") if k in args}

    def _folder(self, args: dict) -> Path | None:
        """The project folder a call names, when it is one of this session."""
        take = args.get("take")
        if not isinstance(take, str) or not take:
            return None
        try:
            path = (self.root / take).resolve()
            there = path.is_relative_to(self.root) and path.is_dir()
        except (ValueError, OSError):
            return None
        return path if there and (path != self.root or self._root_is_project()) else None

    def _root_is_project(self) -> bool:
        """Whether the session folder can be worked on itself: it holds recordings or a project."""
        from ..project_desk import sources  # noqa: PLC0415

        return (self.root / "_rushes").is_dir() or bool(sources(self.root))

    def _show(self, args: dict) -> dict | None:
        """Where the project of a call stands, as ``rushes project show`` says it."""
        from .. import agent_rights, profiles, project_desk  # noqa: PLC0415

        folder, key = self._folder(args), self._key(args)
        if folder is None or key in self._shown:
            return self._shown.get(key)
        if refused_args("rushes_run", {k: args[k] for k in ("profile", "out") if k in args}, self.root):
            return None  # the call was refused for it, and nothing is read by it either
        with gate._agent_env():  # noqa: SLF001 - the style as the tools read it, and the rights of an agent
            prof = profiles.load(args.get("profile", "talking-head"))
            run = (self.root / args["out"]).resolve() if "out" in args else folder / "_rushes" / prof.name
            fits = agent_rights.hands_on_fits(prof)
            self._shown[key] = {**project_desk.show(folder, prof, run), "hands_on_fits": fits}
        return self._shown[key]

    def _running(self, args: dict) -> dict | None:
        """The background run of this connection that works on the project now."""
        folder = self._folder(args)
        mine = [j for j in self.jobs() if j["state"] in ("running", "paused") and j.get("take")]
        return next((j for j in reversed(mine) if folder and (self.root / j["take"]).resolve() == folder), None)

    def _run(self, args: dict, why: str, **more: Any) -> dict:
        """A run as this project was run last. The first one is hands-on where the sign-offs are the agent's to give."""
        d = self._show(args) or {}
        may = d.get("agent_may_sign") is not False
        base = {**self._own(args), "hands_on": True if may else None, **self.memory.run_args.get(self._key(args), {})}
        if d.get("hands_on_fits") is False:  # a lock of the person's style says who is asked
            base.pop("hands_on", None)
        return step("rushes_run", {**base, **more, "background": True}, why)

    def _stand(self, args: dict) -> list[dict]:
        """The next step of the project a call was about."""
        if job := self._running(args):
            return self._job(job)
        d = self._show(args)
        if d is None:
            return self._somewhere(args)
        own, now = self._own(args), d["step"]
        may = d["agent_may_sign"] is not False
        if now != "wait":
            self.memory.waits.pop(self._key(args), None)
            self.memory.since.pop(self._key(args), None)
        if now == "wait":
            self.memory.waits[self._key(args)] += 1
            since = time.monotonic() - self.memory.since.setdefault(self._key(args), time.monotonic())
            looks = self.memory.waits[self._key(args)]
            self._waits = True
            if looks > PATIENCE and (since > PATIENCE_S or looks > 4 * PATIENCE):
                return [
                    ask(
                        "A run that this connection did not start still holds the project. It may be paused: ask the person to look in the studio."
                    )
                ]
            return [
                step(
                    "rushes_project",
                    {**own, "action": "show"},
                    "A run works on this project that this connection did not start. Wait half a minute, then look again.",
                )
            ]
        if now == "add":
            return self._footage(own)
        if now == "make":
            return [step("rushes_storyboard_make", {**own, "background": True}, d["next"])]
        if now == "approve":
            return [step("rushes_storyboard", own, d["next"])]
        if now == "fix":
            return self._repair(args, d, shown=self._tool == "rushes_project")
        if now == "draft":
            return [self._run(args, d["next"], tier="draft")]
        if now == "sign":
            return self._sign(args, d) if may else [self._person_signs(d)]
        if now == "run":
            return [self._run(args, d["next"])]
        return self._finished(args, d)

    @staticmethod
    def _person_signs(d: dict) -> dict:
        open_ = ", ".join(r["group"] for r in d["signoff"] if r["state"] != "signed") or "the storyboard"
        rows = [r for r in d["signoff"] if r["state"] != "signed"]
        if rows and all(r["state"] == "stale" and set(r.get("changed") or ["?"]) <= set(BESIDE) for r in rows):
            what = ", ".join(rows[0]["changed"])
            return ask(
                f"The person signed this edit, and your run would make it differently ({what}). Run it again without settings of your own, or tell the person what is different and ask them to sign {open_} again in the studio."
            )
        return ask(f"The sign-off here is the person's. Ask them to look and to sign {open_} in the studio; then go on.")

    def _sign(self, args: dict, d: dict) -> list[dict]:
        own, row = self._own(args), next(r for r in d["signoff"] if r["state"] != "signed")
        look = step("rushes_look", {**own, "of": "draft"}, "Look at the draft before you sign.")
        if self.memory.looked.get(self._key(args)) != d["draft"]["at"]:
            return [look, step("rushes_review_pack", own, "Every decision of this edit, with its words and its id.")]
        blind = self._key(args) in self.memory.blind and row["group"] != "cut"
        unseen = " You have not seen a picture of it: say so in the note, or ask the person to look." if blind else ""
        about = {
            "cut": "what is said and what was taken out",
            "look": "picture and sound",
            "package": "title, captions and graphics",
        }
        return [
            step(
                "rushes_signoff",
                {**own, "action": row["group"]},
                f"If the {row['group']} is good ({about[row['group']]}), sign it.{unseen}",
                ("note",),
            ),
            *self._changes(own, "If it is not: "),
        ]

    @staticmethod
    def _changes(own: dict, start: str = "") -> list[dict]:
        return [
            step("rushes_say", own, f"{start}ask for a change in plain words.", ("text",)),
            step("rushes_review_pack", own, f"{start}read every decision with its id, then judge it with rushes_feedback."),
        ]

    def _finished(self, args: dict, d: dict) -> list[dict]:
        own = self._own(args)
        folder = self._folder(args)
        home = folder.relative_to(self.root).as_posix() if folder else d["take"]
        out = [
            ask(
                f"The video is ready: {'' if home == '.' else home + '/'}_rushes/{d['profile']}/out/master.mp4. Tell the person, and ask whether anything should change. {CHANGE_WAYS}"
            )
        ]
        return [
            *out,
            *self._changes(own),
            step("rushes_versions", {**own, "action": "list"}, "The versions there are, to compare or to go back."),
        ]

    def _repair(self, args: dict, d: dict, *, shown: bool = False) -> list[dict]:
        """After a step that failed. ``shown``: the agent has just read why."""
        own, stop = self._own(args), d["stopped"]
        checked = any(o["path"] == "out/qa.json" for o in d.get("outputs", []))
        if stop["stage"] == "qa" and checked and self._tool != "rushes_qa_result":
            return [
                step("rushes_qa_result", own, "The check of the finished video found something. Read what, and how to repair it.")
            ]
        again = self._run(args, "Do what the fix says first. Then run again: the finished steps are kept.")
        if shown or self._tool == "rushes_qa_result":
            return [
                again,
                ask(
                    f"If you cannot do it yourself, tell the person: the step {stop['stage']} failed, with the reason and the fix."
                ),
            ]
        why = f"The step {stop['stage']} failed: stopped.why and stopped.fix say why and what to do."
        return [step("rushes_project", {**own, "action": "show"}, why), again]

    def _footage(self, own: dict) -> list[dict]:
        from ..project_desk import sources  # noqa: PLC0415
        from ..serve.home import new_name_ok  # noqa: PLC0415

        loose = [r["name"] for r in sources(self.root) if new_name_ok(r["name"]) and not (self.root / r["name"]).is_symlink()]
        loose = [n for n in loose if not (self.root / own["take"] / n).exists()][:50]
        if loose and self._sayable(loose, own):
            return [
                step(
                    "rushes_project",
                    {"take": own["take"], "action": "add", "file": loose},
                    "The recordings in the session folder. Leave out what does not belong in this video.",
                )
            ]
        return [
            step(
                "rushes_project",
                {"take": own["take"], "action": "add"},
                "Copy recordings from the session folder into the project.",
                ("file",),
            ),
            ask("Rushes names no recording in the session folder that can be added. Ask the person which files to use."),
        ]

    def _sayable(self, names: list[str], args: dict) -> bool:
        """Whether names read from the disk may go to the agent: the check the list of projects passes, and the words
        the person hid in the style of the call or of a project of the same recordings. What cannot be checked may not."""
        from .. import profiles  # noqa: PLC0415
        from ..detect import scan_text  # noqa: PLC0415

        if any(sendable(n) != n for n in names):
            return False
        text = "\n|\n".join([*names, *(re.sub(r"[\W_]+", " ", n) for n in names)])  # blue_heron-2.mp4 is two words and more
        if gate._names_refusal({"data": {"names": text}}) is not None:  # noqa: SLF001
            return False
        styles = {args.get("profile", "talking-head")}
        for take in {args.get("take"), *names}:
            home = self._folder({"take": take})
            if home is not None and (home / "_rushes").is_dir():
                styles |= {p.name for p in (home / "_rushes").iterdir() if p.is_dir() and not p.name.startswith((".", "_"))}
        with gate._agent_env():  # noqa: SLF001
            for style in sorted(styles):
                if refused_args("rushes_run", {"profile": style}, self.root):
                    continue
                try:
                    words = profiles.load(style).get("scan.words")
                except profiles.ProfileNotFound:
                    continue  # a folder that is no project, or a style that is gone
                except (profiles.ProfileError, OSError, ValueError):
                    return False
                if words and scan_text(text, False, False, words):
                    return False
        return True

    def _somewhere(self, args: dict | None = None) -> list[dict]:
        if self._tool == "rushes_projects":
            return [
                ask(
                    "The list of projects cannot be read: tell the person what error.message says, or ask which project to work on."
                )
            ]
        return [step("rushes_projects", {}, "See which projects there are.")]

    # -------------------------------------------------------------------------------------------- after what went well
    def done_projects(self, args: dict, d: dict) -> list[dict]:
        from ..project_desk import sources  # noqa: PLC0415

        there: list[dict] = []
        for t in d["takes"]:
            if len(there) == 3:
                break
            if NO_TEXT in t["take"] or not self._sayable([t["take"]], {}):
                continue  # a call cannot name a folder that is no text, and a hidden name is not said
            styles = [r["profile"] for r in t["projects"]]
            own = {
                "take": f"./{t['take']}" if t["take"].startswith("-") else t["take"],
                "profile": styles[0] if styles and "talking-head" not in styles else None,
            }
            there.append(step("rushes_project", {**own, "action": "show"}, f"Where {t['take']} stands and what comes next."))
        name = next(n for n in ["my-video", *(f"my-video-{k}" for k in range(2, 1000))] if not (self.root / n).exists())
        new = step("rushes_project", {"take": name, "action": "new"}, "Start a project. The name is yours to choose.")
        example = step("rushes_project", {"take": name, "action": "example"}, "Start with the sample recording, to try Rushes.")
        here = [
            step("rushes_project", {"take": ".", "action": "show"}, "Or work in the session folder itself: see where it stands.")
        ]
        if (self.root / "_rushes").is_dir():
            return [*here, *there, new, example]
        loose = bool(sources(self.root))
        return [*there, new, example, *(here if loose else [])] if there or loose else [new, example]

    def done_project(self, args: dict, d: dict) -> list[dict]:
        do, take = args.get("action"), args.get("take")
        if do == "delete":
            return [
                step(
                    "rushes_project",
                    {"take": take, "action": "trash"},
                    "It is in the trash. This lists it with the id to bring it back.",
                ),
                *self._somewhere(),
            ]
        if do == "trash":
            back = [
                step("rushes_project", {"take": take, "action": "restore", "id": r["trash_id"]}, f"Bring {r['name']} back.")
                for r in d["trash"][:2]
            ]
            return [*back, *self._somewhere()]
        if do == "hide":
            return [*self._somewhere(), step("rushes_project", {"take": take, "action": "unhide"}, "Show it in the list again.")]
        return self._stand(args)

    def done_storyboard_make(self, args: dict, d: dict) -> list[dict]:
        return [
            step("rushes_storyboard", self._own(args), "Read the storyboard: its parts, why they are there, and its questions.")
        ]

    def done_storyboard(self, args: dict, d: dict) -> list[dict]:
        own, state = self._own(args), d["approval"]
        steps = []
        key = self._key(args)
        open_ = [q for q in d["questions"] if (key, q["id"]) not in self.memory.answered]
        if state["state"] != "approved" and open_:
            self.memory.answered |= {(key, q["id"]) for q in open_}
            answers = []
            for q in open_:
                pick = next((o for o in q["options"] if o["recommended"]), None)
                if pick or q["options"]:
                    answers.append({"do": "answer", "question": q["id"], "option": pick["id"] if pick else "you_decide"})
            why = "These questions are open: " + " ".join(q["ask"] for q in open_)
            why += " Here are the recommended answers. Choose your own where you know better."
            steps.append(step("rushes_storyboard_edit", {**own, "changes": answers or [{"do": "decide_rest"}]}, why))
        change = step(
            "rushes_storyboard_edit", own, "Change it: the order, the opening, what is in, the words, the pictures.", ("changes",)
        )
        if state["state"] == "approved":
            return [*self._stand(args), change]
        if (self._show(args) or {}).get("agent_may_sign") is False:
            return [*steps, ask("The approval of this storyboard is the person's. Ask them to look at it in the studio."), change]
        good = step(
            "rushes_storyboard_approve",
            {**own, "seen": state["seen"]},
            "If it is good as you read it, approve it. The video then follows it.",
        )
        return [*steps, good, change]

    def done_storyboard_edit(self, args: dict, d: dict) -> list[dict]:
        own = self._own(args)
        if d.get("make_again"):
            return [
                step(
                    "rushes_storyboard_make",
                    {**own, "background": True},
                    "What the video is for changed. Make the storyboard again to use it.",
                ),
                step("rushes_storyboard", own, "Or keep this one, and read it."),
            ]
        return [
            step("rushes_storyboard", own, "Read it as it is now, then approve it."),
            step("rushes_edits", {**own, "action": "undo"}, "Take these changes back."),
        ]

    def done_storyboard_picture(self, args: dict, d: dict) -> list[dict]:
        own = self._own(args)
        if args.get("action") == "plan" and args.get("part"):
            make = {**own, "action": "make", "part": args["part"], "background": True}
            return [
                step(
                    "rushes_storyboard_picture",
                    make,
                    "Choose a ready, allowed service and check the request first.",
                    ("service", "request"),
                )
            ]
        if rows := d.get("pictures"):
            return [
                *(
                    step("rushes_look", {**own, "file": row["file"]}, "Compare this version and check its doubts.")
                    for row in rows[-4:]
                ),
                step("rushes_storyboard_edit", own, "Use do picture with the chosen file, part and starting word.", ("changes",)),
            ]
        return [step("rushes_storyboard", own, "Read the storyboard and see what each part shows.")]

    def done_storyboard_page(self, args: dict, d: dict) -> list[dict]:
        why = f"Show it: do page with page {d['id']}, the part, the words of the line to mark and the word it lands on."
        return [step("rushes_storyboard_edit", self._own(args), why, ("changes",))]

    def done_footage(self, args: dict, d: dict) -> list[dict]:
        own, do = self._own(args), args.get("action")
        board = step("rushes_storyboard", own, "Read the storyboard: its parts and what each one shows.")
        find = {**own, "action": "find", "part": args.get("part")}
        if do == "words":
            if d["words"]:
                return [step("rushes_footage", {**find, "words": d["words"]}, "Ask the libraries. Only these words are sent.")]
            return [step("rushes_footage", find, "Nothing in this part to search with. Name what should be seen.", ("words",))]
        if do == "find":
            fill = () if args.get("part") else ("part",)
            use = [
                step(
                    "rushes_footage",
                    {**find, "action": "use", "id": r["id"]},
                    "Show this one on the part, with its source.",
                    fill,
                )
                for r in d["results"][:2]
            ]
            previews = [
                step(
                    "rushes_footage",
                    {**find, "action": "preview", "id": r["id"], "video": bool(r.get("preview"))},
                    "Save a preview without changing the storyboard.",
                )
                for r in d["results"][:2]
            ]
            return [*use, *previews, step("rushes_footage", find, "Or search with other words.", ("words",))]
        if do == "preview":
            save = {**find, "action": "save", "id": args["id"]}
            return [step("rushes_footage", save, "Keep this file and see which seconds fit.", () if save["part"] else ("part",))]
        if do == "save":
            use_it = {**find, "action": "use", "id": args["id"], "word": args.get("word"), "seconds": args.get("seconds")}
            return [
                step("rushes_footage", {**use_it, "start": s.get("from")}, "Show it on the part with its source.")
                for s in d["stretches"] or [{}]
            ]
        if do == "use":
            look = step(
                "rushes_look", {**own, "of": "storyboard", "part": args["part"]}, "Look at the part with its new picture."
            )
            return [look, step("rushes_edits", {**own, "action": "undo"}, "Take it off again."), board]
        return [board]

    def done_storyboard_approve(self, args: dict, d: dict) -> list[dict]:
        if args.get("action") == "withdraw":
            return [step("rushes_storyboard", self._own(args), "Read it, change it and approve it again.")]
        return self._stand(args)

    def done_run(self, args: dict, d: dict) -> list[dict]:
        own = self._own(args)
        if args.get("tier") == "draft" or d.get("tier") == "draft":
            return [step("rushes_look", {**own, "of": "draft"}, "Look at the draft.")]
        ahead = self._stand(args)
        if "ask_person" in ahead[0] and "ready" in ahead[0]["ask_person"]:
            return [step("rushes_qa_result", own, "The video is made. Read its check.")]
        return ahead

    def done_run_stage(self, args: dict, d: dict) -> list[dict]:
        return self._stand(args)

    def done_look(self, args: dict, d: dict) -> list[dict]:
        own = self._own(args)
        if d["of"] == "draft":
            now = self._show(args) or {}
            if now.get("draft"):
                self.memory.looked[self._key(args)] = now["draft"]["at"]
            (self.memory.blind.add if self._unseen else self.memory.blind.discard)(self._key(args))
            if self._unseen:
                read = "You did not get the pictures: warnings says why. Judge it by its decisions: every cut with its words, the captions, the graphics."
                return [step("rushes_review_pack", own, read), *self._stand(args)]
            return self._stand(args) if now.get("step") == "sign" else [*self._changes(own), *self._stand(args)]
        if d["of"] == "storyboard":
            return [step("rushes_storyboard", own, "Its words, its questions and the version to approve.")]
        if d["of"] == "recording":
            return self._stand(args)
        return [s for s in self._stand(args) if s.get("tool") != "rushes_look"]

    def done_signoff(self, args: dict, d: dict) -> list[dict]:
        return self._stand(args)

    def done_qa_result(self, args: dict, d: dict) -> list[dict]:
        own = self._own(args)
        if d.get("current") is False:
            return [self._run(args, "This check is about an older video. Run it again.")]
        if d.get("pass"):
            return [
                step("rushes_look", {**own, "of": "video"}, "The check passed. Look at the finished video."),
                step("rushes_look", {**own, "of": "thumbnails"}, "Look at the thumbnails."),
            ]
        bad = ", ".join(map(str, d.get("failed") or [])) or "see gates"
        base = self._run(args, "")["args"]
        base.pop("set", None)
        return [
            step(
                "rushes_run",
                base,
                f"The check failed: {bad}. failed_checks says how to repair it. Run again with the settings that do.",
                ("set",),
            ),
            step("rushes_review_pack", own, "Every decision with its id, to change the one that fails."),
            ask(f"If it cannot be repaired here, tell the person what the check found: {bad}."),
        ]

    def done_review(self, args: dict, d: dict) -> list[dict]:
        return [step("rushes_review_pack", self._own(args), "Every decision with its id, to judge it."), *self._stand(args)]

    def done_review_pack(self, args: dict, d: dict) -> list[dict]:
        own = self._own(args)
        judge = step(
            "rushes_feedback", own, "Reject or change decisions by their id. What you leave out stays as it is.", ("decisions",)
        )
        say = step("rushes_say", own, "Or ask for a change in plain words.", ("text",))
        ahead = self._stand(args)
        return [*ahead[:1], judge, say] if ahead[0].get("tool") == "rushes_signoff" else [judge, say, *ahead[:1]]

    def done_feedback(self, args: dict, d: dict) -> list[dict]:
        own = self._own(args)
        if args.get("action") == "show" and not d.get("decisions") and not d.get("notes"):
            return self._changes(own)
        return [step("rushes_feedback_apply", own, "Apply what is saved. It says which decisions did not fit.")]

    def done_feedback_apply(self, args: dict, d: dict) -> list[dict]:
        own = self._own(args)
        odd = d.get("conflicts") or (d.get("for_agent") or {}).get("unmapped")
        again = step(
            "rushes_review_pack",
            own,
            "Some verdicts did not fit: a decision changed or is gone. Read the decisions again and judge them anew.",
        )
        if args.get("dry_run") is True:
            return [again] if odd else [step("rushes_feedback_apply", own, "Nothing was changed yet. Apply it.")]
        if odd and not d.get("edits_changed"):
            return [again]
        return [*self._changed(args, d), *([again] if odd else [])]

    def _changed(self, args: dict, d: dict) -> list[dict]:
        if job := self._running(args):
            return self._job(job)
        if d.get("edits_changed", d.get("rerun_from")):
            return [
                self._run(args, "Make the changed video."),
                step("rushes_edits", {**self._own(args), "action": "undo"}, "Take this change back."),
            ]
        return self._stand(args)

    def done_say(self, args: dict, d: dict) -> list[dict]:
        own = self._own(args)
        if args.get("action") == "show":
            return [step("rushes_say", own, "Ask for a change.", ("text",)), *self._stand(args)]
        if (d.get("reply") or {}).get("status") == "applied":
            return self._changed(args, {"edits_changed": True})
        return [
            step(
                "rushes_review_pack",
                own,
                "Nothing was changed; reply.text says why. Find the decision and its id, then say it about that id or judge it with rushes_feedback.",
            ),
            step("rushes_say", own, "Or say it in other words.", ("text",)),
        ]

    def done_edits(self, args: dict, d: dict) -> list[dict]:
        own, do = self._own(args), args.get("action")
        if d.get("ask"):
            return [
                step(
                    "rushes_edits",
                    {**own, "action": do, "what": args.get("what"), "together": True},
                    "Later changes need this one. Nothing was changed yet: this undoes them together.",
                ),
                step("rushes_edits", {**own, "action": "list"}, "See the changes first."),
            ]
        if args.get("dry_run") is True:
            return [step("rushes_edits", {k: v for k, v in args.items() if k != "dry_run"}, "Nothing was changed yet. Do it.")]
        if do == "shorts" and not args.get("what"):
            choose = step(
                "rushes_edits", {**own, "action": "shorts"}, "Make exactly these Shorts: first-last for each.", ("what",)
            )
            return [*self._stand(args), choose]
        if do == "list" and d.get("changes"):
            return [*self._stand(args), step("rushes_edits", {**own, "action": "undo"}, "Take the last change back.")]
        return self._stand(args)

    def done_versions(self, args: dict, d: dict) -> list[dict]:
        own, do = self._own(args), args.get("action")
        if do == "list" and len(d["versions"]) > 1:
            two = sorted(v["n"] for v in d["versions"])[-2:]
            return [step("rushes_versions", {**own, "action": "compare", "versions": two}, "What changed between the last two.")]
        if do == "compare":
            older = min(args["versions"])
            go_back = step(
                "rushes_versions",
                {**own, "action": "revert", "versions": [older]},
                f"Go back to version {older}, if it was better.",
            )
            if any(v.get("n") == older and v.get("may_go_back") is False for v in (d.get("a") or {}, d.get("b") or {})):
                go_back = ask(f"Only the person can go back to version {older}: it does not have their sign-off.")
            return [*self._stand(args), go_back, step("rushes_look", {**own, "version": older}, f"Look at version {older}.")]
        return self._stand(args)

    def done_styles(self, args: dict, d: Any) -> list[dict]:
        do, name = args["action"], args.get("name")
        new = step(
            "rushes_style_new",
            {"extends": name if do == "explain" else None},
            "Make a style of your own on top of one.",
            ("name",),
        )
        if do in ("list", "search"):
            rows = d.get("styles" if do == "search" else "profiles") if isinstance(d, dict) else d
            if do == "search":
                look = [step("rushes_styles", {"action": "look", "name": r["id"]}, "Look at this one.") for r in (rows or [])[:2]]
                return [*look, step("rushes_styles", {"action": "list"}, "The styles that are on this computer.")]
            return [step("rushes_styles", {"action": "explain"}, "What a style sets.", ("name",)), new, *self._somewhere()]
        if do == "look":
            return [
                step("rushes_style_get", {"style": d["id"]}, "Get this style, to use it by its name."),
                step("rushes_styles", {"action": "search"}, "Look for another one."),
            ]
        change = step("rushes_style_change", {"name": name}, "Change it, if it is a style of the person's own.", ("text",))
        return [*self._somewhere(), change, new] if do == "explain" else [change, *self._somewhere()]

    def done_style_new(self, args: dict, d: dict) -> list[dict]:
        return [
            step("rushes_style_change", {"name": args["name"]}, "Say in plain words what the videos should be like.", ("text",)),
            *self._use(args["name"]),
        ]

    def done_style_change(self, args: dict, d: dict) -> list[dict]:
        if "text" in args and not d.get("rows", True):
            return [
                step(
                    "rushes_style_change",
                    {"name": args["name"]},
                    "No setting fits these words, so nothing was written. Say it in other words, or give exact settings.",
                    ("text",),
                ),
                step("rushes_styles", {"action": "explain", "name": args["name"]}, "The settings there are."),
            ]
        if "text" in args and args.get("save") is not True:
            return [
                step(
                    "rushes_style_change",
                    {**args, "save": True},
                    "Nothing is written yet. If these settings are what you meant, save them.",
                ),
                step("rushes_style_change", {"name": args["name"]}, "Or say it in other words.", ("text",)),
            ]
        return [
            *self._use(args["name"]),
            step("rushes_styles", {"action": "history", "name": args["name"]}, "Its earlier versions, to go back."),
        ]

    def done_style_get(self, args: dict, d: dict) -> list[dict]:
        return self._use(d["profile"])

    def done_style_from_video(self, args: dict, d: dict) -> list[dict]:
        asked = [r["id"] for r in d.get("rows", []) if r.get("ask")]
        if saved := d.get("saved"):
            left = ask("Nobody answered: " + ", ".join(saved["open"]) + ". They stay as they were.") if saved["open"] else None
            return [*([left] if left else []), *self._use(saved["name"])]
        own = {k: args[k] for k in ("video",) if k in args}
        fill = (*(() if own else ("video",)), "name", *(("answers",) if asked else ()))
        save = step("rushes_style_from_video", own, "Make a style of it.", fill)
        return [ask("These could not be read well, ask what they are: " + ", ".join(asked) + "."), save] if asked else [save]

    @staticmethod
    def _use(name: str) -> list[dict]:
        return [
            step(
                "rushes_storyboard_make",
                {"profile": name, "background": True},
                "Use it for a video: name the project and this profile, in every call about it.",
                ("take",),
            ),
            step("rushes_projects", {}, "See which projects there are."),
        ]

    def done_profile_show(self, args: dict, d: dict) -> list[dict]:
        return [
            step(
                "rushes_styles",
                {"action": "explain", "name": args.get("name", "talking-head")},
                "The same settings with what each one does.",
            ),
            *self._somewhere(),
        ]

    done_profile_validate = done_profile_show

    def done_guide(self, args: dict, d: dict) -> list[dict]:
        if d.get("next"):
            return [step("rushes_guide", {"task": d["task"], "skill": d["next"]}, "The next part of this guide.")]
        if waits := self.memory.waits_for_guide.pop(d["task"], None):
            # where the person's sign-off is next, being content with what one read is a way on too
            theirs = [s for s in self._stand(waits["args"]) if "to sign" in s.get("ask_person", "")]
            return [{**waits, "why": f"The guide is read. Now do this: {waits['why']}"}, *theirs]
        return self._somewhere()

    def done_doctor(self, args: dict, d: dict) -> list[dict]:
        return self._somewhere()

    # ------------------------------------------------------------------------------------------------- background runs
    def _job(self, j: dict) -> list[dict]:
        job = {"job": j["job"]}
        if j["state"] == "paused":
            return [
                step("rushes_job", {**job, "do": "resume"}, "The run is paused. Let it go on."),
                step("rushes_job", {**job, "do": "stop"}, "Or stop it: the finished steps are kept."),
            ]
        return [
            step("rushes_progress", {**job, "wait": WAIT_S}, "Wait for it. Ask again until it is over."),
            step("rushes_job", {**job, "do": "stop"}, "Stop it: the finished steps are kept."),
        ]

    def progress(self, args: dict, d: dict, started: Callable[[str], tuple[str, dict]]) -> list[dict]:
        """After ``rushes_progress`` and ``rushes_job``. ``started``: the tool and the arguments of a job."""
        if "jobs" in d:
            going = [j for j in d["jobs"] if j["state"] in ("running", "paused")]
            last = going or d["jobs"][-1:]
            return self._job(last[-1]) if last else self._somewhere()
        if d["state"] in ("running", "paused"):
            return self._job(d)
        tool, own = started(d["job"])
        if d["state"] == "stopped":
            if tool == "rushes_storyboard_make":
                return self._with_guide(
                    [
                        step(tool, {**own, "background": True}, "It was stopped. Make it again when you want to go on."),
                        *self._somewhere(),
                    ]
                )
            return self._with_guide(
                [
                    step(tool, {**own, "background": True}, "It was stopped, and the finished steps are kept. Go on with this."),
                    *self._changes(self._own(own)),
                ]
            )
        if not d.get("result"):
            return self.after("rushes_status", own, {"ok": True, "data": {}})
        self._again = d["job"] in self.memory.judged
        self.memory.judged.add(d["job"])
        try:
            return self.after(tool, own, d["result"])
        finally:
            self._again = False

    # ----------------------------------------------------------------------------------------------- after what failed
    def _failed(self, tool: str, args: dict, env: dict, given: dict) -> list[dict]:
        err, data = env.get("error") or {}, env.get("data") or {}
        kind, said, kept = err.get("kind"), str(err.get("message") or ""), bool(data.get("withheld"))
        if kind == "locked" or kept and any(why in said for why in gate.READ_FIRST):
            if job := self._running(args):
                return self._job(job)
            if kept and (self._show(args) or {}).get("running"):  # a run of somebody else still reads the recording
                return self._stand(args)
        stage = data.get("failed_step") if kept else err.get("stage")
        what = self._key(args) if kept else {k: v for k, v in given.items() if k != "background"}
        said_so = json.dumps([what, kind, stage], sort_keys=True, default=str)
        same = (tool, hashlib.sha256(said_so.encode()).hexdigest())
        self.memory.failures[same] += 0 if self._again else 1
        times = self.memory.failures[same]
        if not self._valid(tool, given):
            tired = [ask("The same call was refused again and again. Tell the person what you wanted to do.")]
            return [*(tired if times >= TIRED else []), *self.wrong_call(tool, given)]
        if held := self._held(args, data):
            if times < TIRED or "ask_person" in held[0]:
                return held
            return [
                ask("The final video waits, and running it again changes nothing. Ask the person to look at the project."),
                *held,
            ]
        bad = [k for k in given if k not in args]
        if times >= TIRED and kept:
            step_ = f"The step {stage} failed" if stage else "This was kept on this computer"
            return [
                ask(
                    f"{step_} {times} times in the same way. Its reason stays on this computer, because nobody checked the words in it. Ask the person to open the project in the studio, which shows the reason, and how to go on."
                ),
                *self._somewhere(),
            ]
        if times >= TIRED and kind != "locked":  # that another run works is no failure, however often one asks
            return [
                ask(f"This failed {times} times in the same way. Tell the person what error.message says, and ask how to go on."),
                *(self._look_up(tool, args) if not bad else self._somewhere()),
            ]
        if kept:
            return self._withheld(args, said, stage)
        if bad and not (tool == "rushes_project" and bad == ["file"]):
            return self._without(tool, args, bad, given)
        if kind == "locked" and "take" in args:
            return [
                step(
                    "rushes_project",
                    {"take": args.get("take"), "action": "show"},
                    "Another run holds this project. Wait half a minute, then see whether it is over.",
                )
            ]
        if tool != "rushes_style_change" and "is not allowed for agent tools" in said:
            left = [x for x in args.get("set", []) if not self._allowed(x)]
            good = [x for x in args.get("set", []) if self._allowed(x)] or None
            return [
                step(
                    tool,
                    {**args, "set": good},
                    f"The same without {', '.join(map(short, left[:5]))}: that setting is the person's.",
                )
            ]
        if kind == "interrupted":
            return self._stand(args)
        if kind == "engine_unavailable" and tool in ("rushes_styles", "rushes_style_get"):
            return [
                step("rushes_styles", {"action": "list"}, "Shared styles cannot be reached now. These are on this computer."),
                *self._somewhere(),
            ]
        if kind in ("missing_tool", "engine_unavailable", "licence_blocked"):
            return [
                ask("Something is missing on this computer: error.fix says what. Only the person can install or allow it."),
                step("rushes_doctor", {}, "What this computer can do."),
            ]
        if kind == "bad_input" and not err.get("stage"):
            return [
                ask("Something on this computer is in the way: error.message says what. Tell the person."),
                *self._somewhere(),
            ]
        if kind == "profile_invalid" and args.get("hardware") and str(args["hardware"]) in said:
            return [
                step(
                    tool,
                    {k: v for k, v in args.items() if k != "hardware"},
                    "The same without `hardware`: Rushes chooses by itself.",
                )
            ]
        if kind == "profile_invalid" and args.get("hands_on") and "blocked_by_lock: review." in said:
            why = "The same without `hands_on`: this style says itself who is asked, and the person locked that."
            return [step(tool, {k: v for k, v in args.items() if k != "hands_on"}, why)]
        if kind == "profile_invalid" and args.get("set") and "--set" in said:
            return [
                step(
                    tool,
                    {k: v for k, v in args.items() if k != "set"},
                    "One of the values in `set` does not fit: error.message says which.",
                    ("set",),
                )
            ]
        if kind == "profile_invalid":
            return [
                step("rushes_styles", {"action": "list"}, "The names of the styles there are."),
                step("rushes_styles", {"action": "explain"}, "What a style sets.", ("name",)),
            ]
        if kind in ("stage_failed", "gate_failed", "bad_input") and err.get("stage"):
            d = self._show(args)
            return self._repair(args, {**d, "stopped": {"stage": err["stage"]}}) if d else self._somewhere()
        if (
            "take" in args
            and self._folder(args) is None
            and not (tool == "rushes_project" and args.get("action") in ("new", "example"))
        ):
            return self._no_take(tool, args)
        if any(w in said for w in ("an agent cannot", "an agent session cannot")):
            return [ask(f"Only the person can do this. {err.get('fix') or ''}".strip()), *self._stand(args)]
        return self._look_up(tool, args)

    @staticmethod
    def _allowed(item: str) -> bool:
        return item.partition("=")[0].strip() in SAFE_SET_KEYS

    @staticmethod
    def _valid(tool: str, args: dict) -> bool:
        import jsonschema  # noqa: PLC0415

        return tool in schemas() and jsonschema.Draft202012Validator(schemas()[tool]).is_valid(args)

    def _held(self, args: dict, data: dict) -> list[dict]:
        """A run that waits for somebody is no failure."""
        if "held" in (data.get("stages") or {}).values() and "(stale: settings changed)" in str(data.get("error") or ""):
            own = {k: v for k, v in self._run(args, "")["args"].items() if k != "set"}
            self.memory.run_args.pop(self._key(args), None)
            return [
                step("rushes_run", own, "The person signed this edit with other settings. This makes the video they signed."),
                ask(
                    "Or tell the person which settings you would change, and ask them to run it with those and to sign it again."
                ),
            ]
        return self._stand(args) if "held" in (data.get("stages") or {}).values() else []

    def _without(self, tool: str, args: dict, bad: list[str], given: dict) -> list[dict]:
        """The call without the arguments that were refused (a path outside the session, a file where a name belongs)."""
        if bad == ["take"] and not (tool == "rushes_project" and args.get("action") in ("new", "example")):
            return self._no_take(tool, given)
        fill = tuple(k for k in bad if k not in ("out", "dest", "hardware"))
        about = {
            "take": "a folder in the session folder",
            "out": "a folder in the session folder that is in no other project",
            "dest": "it has to lie in the session folder",
            "hardware": "Rushes chooses by itself",
            "style": "person/name, as search shows it",
        }
        named = (
            "person/name, as search shows it"
            if tool == "rushes_styles" and args.get("action") == "look"
            else "the bare name of a style"
        )
        why = "The same without " + ", ".join(f"`{k}` ({named if k == 'name' else about.get(k, named)})" for k in bad) + "."
        first = []
        if "take" in fill and tool != "rushes_project":
            first = self._somewhere()
        elif "style" in fill or "name" in fill and tool == "rushes_styles" and args.get("action") == "look":
            first = [step("rushes_styles", {"action": "search"}, "The styles people share, each with its name.")]
        elif fill and "take" not in fill:
            first = [step("rushes_styles", {"action": "list"}, "The names of the styles there are.")]
        return [*first, step(tool, args, why, fill)]

    def _withheld(self, args: dict, said: str, stage: str | None) -> list[dict]:
        own = self._own(args)
        if any(why in said for why in gate.READ_FIRST):
            failed = f"The step {stage} failed. Try it once more: " if stage else ""
            make = step(
                "rushes_storyboard_make",
                {**own, "background": True},
                f"{failed}{'t' if failed else 'T'}his reads the recording and makes the storyboard.",
            )
            run = self._run(args, f"{failed}{'t' if failed else 'T'}his reads the recording and makes the video.")
            return [run, make] if gate.HALF_READ in said and gate.OF_BOARD not in said else [make, run]
        if "check could not run" in said:
            return [
                ask(
                    "Rushes could not check this answer, so it stays here: a file or a name of this project cannot be read. Tell the person."
                ),
                *self._somewhere(),
            ]
        return [
            ask(
                "Rushes keeps this answer on this computer: error.message says why. Tell the person. They can read it in the studio, or take what was found out of the footage."
            ),
            *self._somewhere(),
        ]

    def _no_take(self, tool: str, args: dict) -> list[dict]:
        there = sorted(p.name for p in self.root.iterdir() if p.is_dir() and not p.is_symlink() and p.name[0] not in "._-")
        near = difflib.get_close_matches(short(args["take"]).strip("./").rpartition("/")[2], there, n=1, cutoff=0.6)
        near = near if near and self._sayable(near, {k: v for k, v in args.items() if k != "take"}) else []
        args = {k: v for k, v in args.items() if k not in refused_args(tool, args, self.root)}
        same = [step(tool, {**args, "take": near[0]}, f"There is no such project. Did you mean {near[0]}?")] if near else []
        return [*same, *self._somewhere()]

    def _look_up(self, tool: str, args: dict) -> list[dict]:
        """A wrong id, an old version, a name that is not there: the call that lists the right ones."""
        own, do = self._own(args), args.get("action")
        board = step(
            "rushes_storyboard",
            own,
            "The storyboard as it is now: its parts, questions and pictures with their names, and the version to approve.",
        )
        pack = step("rushes_review_pack", own, "The decisions as they are now, each with its id and its rev.")
        show = step("rushes_project", {**own, "action": "show"}, "Where the project stands, its recordings and its outputs.")
        if tool == "rushes_style_change" and ("settings" in args or "restore" in args):
            history = "restore" in args
            why = "Its earlier versions, each with its number." if history else "Its settings, with what each one takes."
            return [step("rushes_styles", {"action": "history" if history else "explain", "name": args["name"]}, why)]
        if tool == "rushes_guide":
            known = args.get("task") in GUIDE_TASKS
            return [
                step(
                    "rushes_guide",
                    {"task": args["task"]} if known else {},
                    "Its first part names the others.",
                    () if known else ("task",),
                )
            ]
        found = {
            "rushes_storyboard_edit": [board],
            "rushes_storyboard_approve": [board],
            "rushes_storyboard_page": [
                step(
                    "rushes_storyboard_page",
                    own,
                    "A screenshot of the page takes its place, if the person gives one.",
                    ("screenshot",),
                ),
                board,
            ],
            "rushes_footage": [board],
            "rushes_feedback": [pack],
            "rushes_feedback_apply": [step("rushes_feedback", own, "Save your verdicts first.", ("decisions",)), pack],
            "rushes_say": [pack],
            "rushes_edits": [step("rushes_edits", {**own, "action": "list"}, "The changes there are, each with its id.")],
            "rushes_versions": [
                step("rushes_versions", {**own, "action": "list"}, "The versions that are kept, each with its number.")
            ],
            "rushes_style_change": [
                step("rushes_styles", {"action": "list"}, "The names of the styles there are."),
                step("rushes_style_new", {}, "Make one of your own first: a built-in style is never changed.", ("name",)),
            ],
            "rushes_style_new": [step("rushes_styles", {"action": "list"}, "The names that are taken.")],
            "rushes_style_from_video": [
                step("rushes_projects", {}, "See what is in the session folder."),
                step("rushes_styles", {"action": "list"}, "The names that are taken."),
            ],
            "rushes_style_get": [
                step("rushes_styles", {"action": "search"}, "The styles people share."),
                step("rushes_styles", {"action": "list"}, "The names that are taken."),
            ],
            "rushes_styles": [step("rushes_styles", {"action": "search" if do == "look" else "list"}, "The names there are.")],
            "rushes_progress": [step("rushes_progress", {}, "The runs of this connection.")],
            "rushes_job": [step("rushes_progress", {}, "The runs of this connection.")],
        }.get(tool)
        if found:
            return found if tool not in ("rushes_progress", "rushes_job") or self.jobs() else self._somewhere()
        if tool == "rushes_look":
            if "version" in args:
                return [step("rushes_versions", {**own, "action": "list"}, "The versions that are kept, each with its number.")]
            if args.get("of") == "storyboard" or "part" in args and args.get("of") not in ("thumbnails", "vertical"):
                return [board]
            if args.get("of") == "recording" or "file" in args:
                return [show]
            if "at" in args:
                return [
                    step(
                        "rushes_look",
                        {**own, "of": args.get("of")},
                        "The whole of it on one sheet, with the times and its length in seconds.",
                    )
                ]
            return self._stand(args)
        if tool == "rushes_project":
            if do == "restore":
                return [
                    step(
                        "rushes_project", {"take": args.get("take"), "action": "trash"}, "What is in the trash, each with its id."
                    )
                ]
            if do == "add":
                return self._footage(own)
            if do == "rename" and "name" not in args:
                return [step("rushes_project", {**own, "action": "rename"}, "Say the new name.", ("name",))]
            if do in ("new", "example") and self._folder(args) is None:
                return [
                    step("rushes_project", {"action": do}, "Choose another name: letters, digits, spaces, - and _.", ("take",))
                ]
            if do in ("new", "example"):
                return [
                    step("rushes_project", {"take": args["take"], "action": "show"}, "It is there already: see where it stands."),
                    step("rushes_project", {"action": do}, "Or start one with another name.", ("take",)),
                ]
            return [show]
        return self._stand(args) if "take" in args else self._somewhere()

    def wrong_call(self, tool: str, args: dict) -> list[dict]:
        """A call that does not fit the schema, or a tool that is not there."""
        known = schemas()
        if tool not in known:
            tool = short(tool)
            near = difflib.get_close_matches(tool if tool.startswith("rushes_") else f"rushes_{tool}", known, n=2, cutoff=0.5)
            return [
                *(step(n, {}, "Did you mean this tool?", tuple(known[n].get("required", []))) for n in near),
                *self._somewhere(),
            ]
        good, bad = fits(args, known[tool])
        for k in refused_args(tool, good, self.root):
            bad[k] = good.pop(k)
        need = [k for k in known[tool].get("required", []) if k not in good]
        fill = tuple(dict.fromkeys([*need, *(k for k in bad if k in known[tool]["properties"])]))
        why = "The same call without what was wrong" + (f"; fill in {', '.join(fill)}." if fill else ".")
        if set(fill) == {"take"} or "take" in fill:
            return [*self._somewhere(), step(tool, good, why, fill)]
        return [step(tool, good, why, fill)]


def fits(args: dict, schema: dict) -> tuple[dict, dict]:
    """(the arguments that fit the schema by themselves, with a mistyped name put right; those that do not)."""
    import jsonschema  # noqa: PLC0415

    props, good, bad = schema["properties"], {}, {}
    for k, v in args.items():
        name = (
            k
            if k in props
            else next(iter(difflib.get_close_matches(short(k), [p for p in props if p not in args], n=1, cutoff=0.6)), None)
        )
        if name is not None and jsonschema.Draft202012Validator(props[name]).is_valid(v):
            good[name] = v
        else:
            bad[k] = v
    return good, bad
