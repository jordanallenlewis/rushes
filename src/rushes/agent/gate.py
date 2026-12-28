"""What a Rushes tool may return to the agent program: its model is usually hosted, so a tool result is a disclosure.

``tools.call_tool`` passes every result of a started command through ``refusal`` after the command ended and before
anything is returned. The rule, by what the result can hold:

1. **Tools without a take** (``NO_TAKE``: contract, stages, doctor, devices, styles) always pass. They describe
   Rushes, this machine and the user's own profiles. ``NAMES`` (the list of projects) passes when its own text is clean.
   Any other tool must name its take, or its result is withheld.
2. **There is a transcript**, of the run (``work/sentences.json``), of its storyboard (``work/storyboard/work``) or of
   both: ``disclosure.refusal``, the check every hosted model
   call passes, over each whole transcript, the text of the result itself and the project's restrictions. One finding
   withholds every result of that take, also a state table.
   ``locked`` without data (another run holds the project) passes when its own text is clean: nothing was read.
3. **No transcript yet**: the pipeline must be able to start, so ``STATE_TOOLS`` (stage names,
   states, messages) and the error of any tool pass when their own text is clean, the project is not restricted, and
   the transcript file the take brings along (``transcript.json`` ...), if any, is clean too. Withheld: a successful
   result of any other tool (it is made of take text nobody checked), and everything while a transcribe that did not
   finish has left words behind (``LEFTOVERS``).
4. **The check itself fails** (an unreadable file, gitleaks failing): withheld.

The state looked at is the one after the command, so the run that writes the transcript is judged by that transcript.
A withheld result is an error envelope with the reason (sentence ids and rule names, never the text found); the
command has run, its files are in the run folder and the session goes on. ``scan.words`` entries are themselves words
the user wants kept private, so they are blanked in every result (``hide_words``), and the words hidden in one style of a
recording count for every style an agent uses it with (``hidden_words``).

Pictures (``pictures_refusal``) need the person's leave (``rushes mcp --pictures``), a transcript that passed, and the
text in each picture read and found clean, which takes the OCR extra: without it no picture leaves.

Not covered: files the agent program opens by itself (docs/explanation/agent-sessions.md).
"""

from __future__ import annotations

import contextlib
import functools
import json
import os
import re
import threading
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from ..contract import RushesError, envelope
from .child import AGENT_ENV

NO_TAKE = frozenset(
    {"rushes_contract", "rushes_stages", "rushes_doctor", "rushes_profile_show", "rushes_profile_validate"}
    | {
        "rushes_styles",
        "rushes_style_new",
        "rushes_style_change",
        "rushes_style_get",
        "rushes_style_from_video",
        "rushes_devices",
    }
)
NAMES = frozenset({"rushes_projects"})  # of no single take: only names, numbers and states, and those are read
STATE_TOOLS = frozenset({"rushes_run", "rushes_run_stage", "rushes_status", "rushes_project", "rushes_signoff"})
LEFTOVERS = ("words.json", "transcript.txt", "whisper*.json")  # transcribe writes these before work/sentences.json

PICTURES_ENV = "RUSHES_AGENT_PICTURES"  # "1": the person lets the agent program see pictures of the recordings
TARGET = "agent program"
HIDDEN = "(kept on this machine)"
FIX = (
    "go on without this result and tell the user; they can run the same `rushes` command in a terminal to read it, "
    "or take the finding out of the footage"
)
# Two reasons that go away by reading the recording to its end. ``OF_BOARD``: it was the storyboard's reading that stopped.
HALF_READ = "transcribe did not finish, so the words it left are unchecked"
UNREAD = "there is no work/sentences.json yet, so the take text in this result is unchecked"
NO_CHECK = "a file or a name of this project cannot be read: tell the person, who can look into its folder"
OF_BOARD = " (of the storyboard)"
READ_FIRST = {
    HALF_READ: "the recording is not read to its end: a run still reads it, or was stopped. Wait for it or run the video again, then ask again",
    HALF_READ
    + OF_BOARD: "the recording is not read to its end: that is still going on, or was stopped. Wait for it or make the storyboard again, then ask again",
    UNREAD: "the recording has not been read yet: make the storyboard, or run the video, then ask again",
}
# Cache keys and digests: 16, 32 or 64 hex digits with a letter. Their digit runs would read as phone numbers.
_DIGEST = re.compile(r"(?=[0-9]*[a-f])(?:[0-9a-f]{64}|[0-9a-f]{32}|[0-9a-f]{16})")
# A run id (rushes.events: local time, "-", 8 hex digits). Its time and a hex part that starts with digits read as a
# phone or card number (20261221T152738-04717cc9 holds "152738-0471"), so it is not text the take could leak.
_RUN_ID = re.compile(r"\d{8}T\d{6}-(?:[0-9a-f]{8}|unknown)")
# A decision id such as "cut:8ab4769d9f": about one in a hundred has only digits, which reads as a phone number.
# A clash makes one longer, equal decisions are numbered, and an option of a part puts its verb first ("drop:beat:...").
_DECISION_ID = re.compile(r"((?:drop:|keep:)?[a-z][a-z_-]*):[0-9a-f]{10,12}(?:-\d{1,3})?")
# The fields that hold such ids, or the digests that name an entry of the history. Free text is never in one of them.
_ID_FIELDS = frozenset({"id", "ref", "source", "decisions"})
_ENTRY_FIELDS = frozenset({"entry", "ops", "history", "op", "undo", "redo"})
# What the storyboard and its history call a change of one part: "beats/beat:8437217701/keep". Only this exact form.
_PART_ENTRY = re.compile(r"(?:(?:beats|order)/)?beat:[0-9a-f]{10}(?:/(?:keep|start|end|camera|seen|fit|type@[0-9]{1,8}))?")
_ENV_LOCK = threading.Lock()


@contextlib.contextmanager
def _agent_env() -> Iterator[None]:
    """Profiles resolve here as in the tool child, so a ``./profiles`` folder cannot swap the ``scan.words`` used."""
    with _ENV_LOCK:
        before = {k: os.environ.get(k) for k in AGENT_ENV}
        os.environ.update(AGENT_ENV)
        try:
            yield
        finally:
            for k, v in before.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def _strings(value: Any, field: str = "") -> Iterator[str]:
    if isinstance(value, dict):
        for k, v in value.items():
            # Thumbnail cache paths in state.files use a SHA-256 filename.
            if field == "files" and isinstance(v, dict) and v.get("stage") == "thumbnails":
                yield re.sub(r"^(work/thumbs/candidate-\d+/generated/[\w-]+/)[a-f0-9]{64}(?=\.png(?:\.json)?$)", r"\1", str(k))
            elif not _PART_ENTRY.fullmatch(str(k)):
                yield str(k)
            if isinstance(v, str):
                if _RUN_ID.fullmatch(v):
                    continue
                if (
                    field in ("inputs", "made_for")
                    or k
                    in {
                        "key",
                        "planned_key",
                        "asked_key",
                        "qa_inputs",
                        "edits",
                        "rev",
                        "digest",
                        "sha256",
                        "settings",
                        "vertical cuts",
                    }
                ) and _DIGEST.fullmatch(v):
                    continue
                if field == "inputs" or k == "input":
                    prefix, _, digest = v.rpartition(":")
                    if re.fullmatch(r"[\w.-]+(?::[\w-]+)?", prefix) and _DIGEST.fullmatch(digest):
                        yield prefix
                        continue
            yield from _strings(v, k)
    elif isinstance(value, (list, tuple)):
        for v in value:
            # A list of names keeps the name of its field; the digests of a list under "inputs" are not that.
            yield from _strings(v, field if isinstance(v, str) and field in _ID_FIELDS | _ENTRY_FIELDS else "")
    elif isinstance(value, str) and field in _ID_FIELDS and (made := _DECISION_ID.fullmatch(value)):
        yield made.group(1)
    elif isinstance(value, str) and field in _ENTRY_FIELDS and _DIGEST.fullmatch(value):
        return
    elif isinstance(value, str) and not _RUN_ID.fullmatch(value) and not _PART_ENTRY.fullmatch(value):
        yield value


def _named_ids(value: Any, field: str = "") -> Iterator[str]:
    """The decision ids in the fields that hold them."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _named_ids(v, k)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _named_ids(v, field if isinstance(v, str) else "")
    elif isinstance(value, str) and field in _ID_FIELDS and _DECISION_ID.fullmatch(value):
        yield value


def outgoing_text(env: dict, paths: tuple[str, ...] = ()) -> str:
    """Every string of the envelope (numbers are sizes, times and scores), without digests and without ``paths`` (the folders the agent itself named). The
    separator keeps a pattern from matching across two unrelated strings."""
    text = "\n|\n".join(_strings(env))
    for p in (*paths, *_named_ids(env)):  # a sentence may name a decision that stands beside it under its id
        text = text.replace(p, "")
    return text


def _own(tool: str, env: dict) -> dict:
    """The part of a result that can hold something of the take. What a public library says about its own pictures is not
    that, and its file numbers would read as phone numbers."""
    data = env.get("data")
    if tool != "rushes_footage" or not isinstance(data, dict):
        return env
    return {**env, "data": {k: v for k, v in data.items() if k not in ("results", "source", "files", "id", "file")}}


_ABOUT_A_KEY = frozenset({"key", "label", "about", "from"})  # what a row about a setting says beside its values


def _holds_words(key: Any) -> bool:
    return isinstance(key, str) and (key == "scan.words" or key.startswith("scan.words."))


def hide_words(value: Any) -> Any:
    """``value`` with the entries of ``scan.words`` blanked, in every form a setting is written: flat as in state.json,
    nested as in profile show, and as a row ``{"key": ..., "value": ...}`` as in profile explain."""
    if isinstance(value, dict):
        if _holds_words(value.get("key")):
            return {k: v if k in _ABOUT_A_KEY or not v else HIDDEN for k, v in value.items()}
        out = {k: HIDDEN if _holds_words(k) and v else hide_words(v) for k, v in value.items()}
        if isinstance(out.get("scan"), dict) and out["scan"].get("words"):
            out["scan"] = out["scan"] | {"words": HIDDEN}
        return out
    if isinstance(value, (list, tuple)):
        return [hide_words(v) for v in value]
    return value


def hidden_words(takes: list[Path], styles: Iterable[str] = ()) -> list[str]:
    """The words the person hid in the styles these recordings were used with, and in ``styles``: what is private in one
    project of a recording is private in the next one. A style that cannot be read raises ``ProfileError``."""
    from .. import profiles  # noqa: PLC0415

    names = set(styles)
    for take in takes:
        for folder in (take / "_rushes", take / "_rushes" / ".trash"):  # a project in the trash hides its words still
            with contextlib.suppress(OSError):
                names |= {p.name.partition("~")[0] for p in folder.iterdir() if p.is_dir()}
    out: list[str] = []
    with _agent_env():
        os.environ.pop("RUSHES_AGENT_GUARD", None)  # only read here: a style an agent may not run hides its words too
        for name in sorted(n for n in names if profiles.is_bare(n)):
            with contextlib.suppress(profiles.ProfileNotFound):  # no style of that name, or one that is gone
                words = profiles.load(name, validate_it=False).get("scan.words")
                out += [words] if isinstance(words, str) else [w for w in words or [] if isinstance(w, str)]
    return list(dict.fromkeys(w for w in out if w.strip()))


@functools.cache
def _known_names() -> frozenset[str]:
    """The names of settings and of the parts of an answer about them: no words of the person."""
    from .. import profiles  # noqa: PLC0415

    keys = profiles.load("talking-head", validate_it=False).values
    return frozenset({"key", "label", "about", "value", "from", *keys, *(p for k in keys for p in k.split("."))})


def hide_text(value: Any, words: list[str]) -> Any:
    """``value`` with these words blanked in every string and in the name of every entry the person named."""
    if not words:
        return value
    if isinstance(value, dict):
        return {k if k in _known_names() else hide_text(k, words): hide_text(v, words) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [hide_text(v, words) for v in value]
    if not isinstance(value, str):
        return value
    each = "|".join(re.escape(w.strip()) for w in sorted(words, key=len, reverse=True))
    return re.sub(rf"(?<!\w)(?:{each})(?!\w)", HIDDEN, value, flags=re.I)


def hide_in_style(env: dict, args: dict) -> dict:
    """An answer about styles, or an error of one, without the words the styles of the call hide."""
    from .. import profiles  # noqa: PLC0415

    words: list[str] = []
    for name in {str(args[k]) for k in ("name", "extends", "profile") if k in args}:
        with contextlib.suppress(profiles.ProfileError, OSError, ValueError):  # not to be read: its error names no value
            words += hidden_words([], {name})
    err = env.get("error")
    said = {k: hide_text(v, words) if k in ("message", "fix") else v for k, v in err.items()} if isinstance(err, dict) else err
    return {**env, "data": hide_text(env.get("data"), words), "warnings": hide_text(env.get("warnings"), words), "error": said}


def hide_names(env: dict, root: Path) -> dict:
    """The list of projects without those whose name holds a word the person hid in a style used here."""
    from ..detect import scan_text  # noqa: PLC0415

    data = env.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("takes"), list):
        return env
    words = hidden_words([root, *(root / t["take"] for t in data["takes"])])
    said = lambda name: scan_text(f"{name}\n{re.sub(r'[^0-9A-Za-z]+|_', ' ', name)}", False, False, words)  # noqa: E731
    if words and said(str(data.get("folder") or "")):
        env = {**env, "data": (data := {**data, "folder": HIDDEN})}
    kept = [t for t in data["takes"] if not words or not said(t["take"])]
    if len(kept) == len(data["takes"]):
        return env
    note = f"{len(data['takes']) - len(kept)} project(s) are left out: their names hold words the person hid. Ask them which to work on."
    return {**env, "data": {**data, "takes": kept}, "warnings": [*(env.get("warnings") or []), note]}


def count_links(tool: str, env: dict) -> dict:
    """An answer that names no project whose ``_rushes`` folder is a link: nothing in it was read, so nobody knows which
    words are hidden in its name. The warnings become a number, and an error says it without the path."""
    from ..cache import LINKED  # noqa: PLC0415

    told = list(env.get("warnings") or [])
    kept = [w for w in told if not (isinstance(w, str) and LINKED in w)]
    if n := len(told) - len(kept):
        note = f"{n} project(s) are left alone because their _rushes folder is a link. Ask the person."
        env = {**env, "warnings": [*kept, note]}
    err = env.get("error")
    if not isinstance(err, dict):
        return env
    if LINKED in str(err.get("message")):
        said = f"The _rushes folder of this project {LINKED}"
        return {
            **env,
            "error": {**err, "message": said, "fix": "Tell the person: only they can say what the link is for.", "file": None},
        }
    if tool in NAMES:  # its error may name any project of the folder
        fix = "Tell the person. `rushes project list` in that folder says more."
        return {**env, "error": {**err, "message": "The list of projects cannot be read.", "fix": fix, "file": None}}
    return env


_SAYS = frozenset({"error", "message", "fix", "why", "reason", "next", "note", "warning", "warnings", "detail", "hint"})


def without_folders(value: Any, root: Path, says: bool = False) -> Any:
    """``value`` with no path of the session folder, or of the person's home, in what it says of an error or a warning:
    what lies in the session folder is named from there. The other entries (where a result lies) stay."""
    if isinstance(value, dict):
        return {k: without_folders(v, root, says or k in _SAYS) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [without_folders(v, root, says) for v in value]
    if not says or not isinstance(value, str):
        return value
    return short_path(value, root)


def short_path(text: str, root: Path) -> str:
    """``text`` with the session folder and the home folder left out of every path in it."""
    for folder, inside, itself in ((root, "", "the session folder"), (Path.home(), "~/", "~")):
        parts = [re.escape(p) for p in re.split(r"[\\/]+", str(folder)) if p]
        if not parts:
            continue
        lead = r"(?:[\\/]+\?[\\/]+)?" if os.name == "nt" else "/"  # an error may write a path with doubled backslashes
        path = lead + r"[\\/]+".join(parts)
        flags = re.I if os.name == "nt" else re.NOFLAG
        text = re.sub(rf"(?<![\w.~-]){path}[\\/]+(?=[^\s'\"`])", lambda m, w=inside: w, text, flags=flags)
        text = re.sub(rf"(?<![\w.~-]){path}(?![\w-])[\\/]*", lambda m, w=itself: w, text, flags=flags)
    return text


def refusal(tool: str, args: dict, env: dict) -> str | None:
    """Why the agent may not see ``env``, the result of ``tool`` (None: it may). ``args`` are the confined arguments.
    Never raises: a check that fails refuses, and says only what kind of error it was."""
    if tool in NO_TAKE:
        return None
    if tool in NAMES:
        return _names_refusal(env)
    if "take" not in args:
        return "the tool names no take, so nothing can be checked"
    try:
        return _take_refusal(tool, args, env)
    except Exception as e:  # noqa: BLE001 - fail closed; the message could quote the take
        return f"the privacy check could not run ({type(e).__name__})"


def _names_refusal(env: dict) -> str | None:
    from ..detect import gitleaks_scan, scan_text  # noqa: PLC0415

    text = outgoing_text(env)
    found, state = gitleaks_scan(text)
    if found or state == "failed" or scan_text(text, True, True, []):
        return "a name in the list reads as a secret or as personal data"
    return None


def pictures_refusal(args: dict, pictures: list[Path]) -> str | None:
    """Why these pictures of a take may not go to the agent (None: they may). Each one is read as a whole, so its OCR
    coverage is complete. Never raises."""
    if os.environ.get(PICTURES_ENV) != "1":
        return "the person has not allowed pictures: they start the server with `rushes mcp --pictures`"
    try:
        return _pictures_refusal(args, pictures)
    except Exception as e:  # noqa: BLE001 - fail closed; the message could quote the picture
        return f"the check of the pictures could not run ({type(e).__name__})"


def _pictures_refusal(args: dict, pictures: list[Path]) -> str | None:
    from .. import disclosure  # noqa: PLC0415
    from ..stages.scan import _ocr_engine, ocr_lines  # noqa: PLC0415

    ctx = _ctx(args)
    checked = [c for c in (ctx, _board(ctx)) if (c.outdir / "work" / "sentences.json").exists()]
    if not checked:
        return "there is no transcript yet, so nothing says what the recording holds"
    engine = _ocr_engine()
    if engine is None:
        return 'the text in a picture cannot be read here, so it is unchecked: pip install "rushes[ocr]"'
    said = []
    for p in pictures:
        said.append(" ".join(ocr_lines(engine(str(p)), p)[0]))
    return next((why for c in checked if (why := disclosure.refusal(TARGET, c, text="\n|\n".join(said)))), None)


def _ctx(args: dict) -> Any:
    from .. import agent_rights, profiles  # noqa: PLC0415
    from ..pipeline import Ctx  # noqa: PLC0415

    with _agent_env():
        prof = profiles.load(args.get("profile", "talking-head"), None, args.get("hardware"), args.get("set"))
    take = Path(args["take"])
    outdir = Path(args["out"]) if "out" in args else take / "_rushes" / prof.name
    made_in = agent_rights.recorded(outdir, "state.json").get("profile")
    if more := hidden_words([take], {outdir.name, *([made_in] if isinstance(made_in, str) else [])}):
        own = prof.get("scan.words")
        prof.values["scan.words"] = list(dict.fromkeys([*(own if isinstance(own, list) else []), *more]))
    return Ctx(take=take, outdir=outdir, profile=prof, apply_take_profile=False)


def _board(ctx: Any) -> Any:
    """The storyboard of a run: a small run of its own, with its own transcript."""
    from ..pipeline import Ctx  # noqa: PLC0415

    return Ctx(take=ctx.take, outdir=ctx.outdir / "work" / "storyboard", profile=ctx.profile, apply_take_profile=False)


def _sent_ids(args: dict) -> list[str]:
    """The ids of decisions named in this call or saved in the take's feedback.json or thread.json: an answer that repeats one ("there is
    no cut:0123456789") tells nothing new, and one with only digits would read as a phone number."""
    try:
        saved = json.loads((Path(args["take"]) / "feedback.json").read_text(encoding="utf-8")).get("decisions")
    except (OSError, ValueError, AttributeError):
        saved = None
    try:
        said = json.loads((Path(args["take"]) / "thread.json").read_text(encoding="utf-8")).get("messages")
    except (OSError, ValueError, AttributeError):
        said = None
    rows = [args, *(d for d in [*(args.get("decisions") or []), *(saved or [])] if isinstance(d, dict))]
    rows += [{"id": m.get("decision")} for m in said or [] if isinstance(m, dict)]
    return [r["id"] for r in rows if isinstance(r.get("id"), str) and _DECISION_ID.fullmatch(r["id"])]


def _take_refusal(tool: str, args: dict, env: dict) -> str | None:
    from .. import disclosure, profiles  # noqa: PLC0415
    from ..pipeline import load_state  # noqa: PLC0415
    from ..privacy import restricted  # noqa: PLC0415

    try:
        ctx = _ctx(args)
    except profiles.ProfileError:
        if (env.get("error") or {}).get("kind") == "profile_invalid":
            return None  # the command stopped at the same profile, before it opened the take
        raise
    text = outgoing_text(_own(tool, env), (str(ctx.outdir), str(ctx.take), *_sent_ids(args)))
    if (env.get("error") or {}).get("kind") == "locked" and not env.get("data"):
        rules, state = disclosure._text_hits(ctx, text)  # noqa: SLF001
        if not rules and state != "failed":
            return None  # the command stopped at the door of a busy project, before it read anything
    transcripts = []
    for c in (ctx, _board(ctx)):
        work = c.outdir / "work"  # not ctx.work, which creates the folder
        transcript = (work / "sentences.json").exists()
        if any(next(work.glob(n), None) for n in LEFTOVERS):
            # A failed retry can leave the previous sentences alongside new, unchecked words. The pipeline records
            # "running" before it starts, so a run folder with no transcribe record was not written by a retry.
            status = load_state(c)["stages"].get("transcribe", {}).get("status")
            if not transcript or status not in (None, "done"):
                return HALF_READ if c is ctx else HALF_READ + OF_BOARD
        if transcript:
            transcripts.append(c)
    if transcripts:
        return next((why for c in transcripts if (why := disclosure.refusal(TARGET, c, text=text))), None)

    if env.get("ok") and tool not in STATE_TOOLS:
        return UNREAD
    if why := _sidecar_refusal(ctx):
        return why
    rules, state = disclosure._text_hits(ctx, text)  # noqa: SLF001
    if rules or state == "failed":
        return f"the result holds secrets or personal data ({', '.join(rules) or 'gitleaks failed'})"
    boxes = "edits.json has redaction boxes" if ctx.edits().get("redact") else None
    if why := restricted(ctx) if (ctx.outdir / "work").is_dir() else boxes:
        return f"the project is restricted ({why})"
    return None


def _sidecar_refusal(ctx: Any) -> str | None:
    from .. import disclosure  # noqa: PLC0415
    from ..stages.transcribe import _sidecar, read_sidecar  # noqa: PLC0415

    side = _sidecar(ctx.take)
    if side is None:
        return None
    try:
        words = read_sidecar(side)
    except Exception:  # noqa: BLE001 - its message could quote the file
        return f"the take's {side.name} could not be read, so it is unchecked"
    rules, state = disclosure._text_hits(ctx, " ".join(w["w"] for w in words))  # noqa: SLF001
    if rules or state == "failed":
        return (
            f"local discovery found secrets or personal data in the take's {side.name} ({', '.join(rules) or 'gitleaks failed'})"
        )
    return None


def withheld(env: dict, why: str) -> dict:
    """The envelope the agent gets instead: whether the command worked, the step that failed, why its result stays here,
    what to do."""
    from ..pipeline import STAGE_NAMES  # noqa: PLC0415

    err = RushesError(
        "gate_failed",
        f"result withheld from the agent: {why}",
        fix=NO_CHECK if "check could not run" in why else READ_FIRST.get(why, FIX),
    )
    data: dict[str, Any] = {"withheld": True, "command_ok": bool(env.get("ok"))}
    if (stage := (env.get("error") or {}).get("stage")) in STAGE_NAMES:
        data["failed_step"] = stage  # the name of a step says nothing of the recording; its message may
    return envelope(str(env.get("command")), False, data, err)
