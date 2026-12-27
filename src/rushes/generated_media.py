"""The upload detail that says whether a video holds generated pictures, clips or a voice (#1063).

Three answers: *yes* (and what), *no* (everything the finished files show and play was looked at, and nothing in it was
generated) and *not known* (and why). What a file holds is noted once, when the file is made (`rushes.made_facts`):
in ``out/master.json``, ``out/shorts.json`` and ``out/thumbnails.json``. This module reads those notes and the person's
own choice (``publish.synthetic_media``), and nothing else.

``out/meta.json`` keeps the answer for the person who uploads by hand: ``status.containsSyntheticMedia`` (left out while
it is not known) and ``generated``: the answer, the person's choice, what was found and one plain sentence. The package
step writes "not known yet", every step that replaces the video or its thumbnail takes the answer back (`reopen`), and the
end of a run fills it in (`finish`). ``rushes publish`` answers from the same notes for the files it is about to send,
and does not upload while the answer is not known.

Invariants:
- Not known is never sent as no. Test: tests/test_generated_media.py::test_unsure_is_never_no
- The person's own choice comes first, also when only the run was told. Test: tests/test_generated_media.py::test_a_choice_by_hand_comes_first
- An answer that a person wrote into out/meta.json is theirs. Test: tests/test_generated_media.py::test_an_answer_written_into_the_file_is_the_persons
- Nothing that happens to the take or to ``work/`` after the file was made changes the answer. Test: tests/test_generated_media.py::test_the_answer_is_only_read_later
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .artifacts import read_artifact, write_artifact
from .contract import RushesError
from .made_facts import KINDS, Facts, beside, card, file_name, from_record, safely, sha256_of
from .util import jload, log

if TYPE_CHECKING:
    from .pipeline import Ctx
    from .profiles import Profile

KEY = "publish.synthetic_media"
AUTO = "auto"
YES, NO, NOT_KNOWN = "yes", "no", "not known"
FIELD = "containsSyntheticMedia"
SAY_IT = f"Say it yourself: --set {KEY}=true if it has generated pictures, clips or a voice, --set {KEY}=false if it has none."
LOCK = threading.Lock()  # the package step may write out/meta.json while the render takes the answer back


@dataclass(frozen=True)
class Choice:
    """What the person said: true, false or ``auto``. ``run``: to this one command (``--set``)
    or in ``out/meta.json`` itself, not in the profile."""

    value: bool | str = AUTO
    run: bool = False


def told(profile: Profile) -> Choice:
    """The choice this command was given."""
    value = profile.get(KEY, AUTO)
    return Choice(value if isinstance(value, bool) else AUTO, profile.source.get(KEY) == "--set")


def chosen(meta: dict, now: Choice) -> Choice:
    """The choice that counts for the finished files of ``meta``: this command's ``--set`` (``auto`` takes an earlier
    choice back), else what the person wrote into the file itself or told the run that made them by ``--set``, else the
    profile, else what it said then."""
    kept = meta.get("generated")
    if now.run:
        return now
    if isinstance(kept, dict):
        if (written := _written(meta.get("status"), kept)) is not None:
            return Choice(written, run=True)
        then = Choice(kept["asked"], kept.get("by_run") is True) if isinstance(kept.get("asked"), bool) else Choice()
    else:  # before Rushes looked by itself, true could only come from the person; false was also what nobody had set
        then = Choice(True, run=True) if _mark(meta.get("status")) else Choice()
    return then if then.run or now.value == AUTO else now


def _mark(status: Any) -> bool | None:
    """What stands in ``status.containsSyntheticMedia``; None: nothing. Raises for a word that is no yes and no no."""
    said = status.get(FIELD) if isinstance(status, dict) else None
    if said is None or isinstance(said, bool):
        return said
    words = {"true": True, "yes": True, "1": True, "false": False, "no": False, "0": False}
    if (word := str(said).strip().lower()) not in words:
        raise RushesError("usage", f"out/meta.json: status.{FIELD} is {said!r}", fix=f"write true or false there. {SAY_IT}")
    return words[word]


def _written(status: Any, kept: dict) -> bool | None:
    """The answer a person wrote into ``out/meta.json`` by hand: what `_with` wrote there no longer fits together. When
    nobody can tell which part was changed, a yes among them counts. None: nothing was changed."""
    sent = _mark(status)
    said = {YES: True, NO: False}.get(str(kept.get("answer")))
    was = kept.get("asked")
    if not isinstance(was, bool):  # not told: it was what the notes said
        shows = kept.get("thumbnail")
        was = True if kept.get("video") or shows is True else None if kept.get("unsure") or shows is None else False
    if sent is was and said is was:
        return None
    if said is not was and True in (sent, said, kept.get("asked")):
        return True
    return sent


def _sent(value: Any, outdir: Path) -> Path:
    """The file an upload takes: as meta.json names it, or in this run folder when that was moved."""
    path = Path(str(value))
    return path if path.is_absolute() and path.is_file() else Path(outdir) / "out" / file_name(value)


def _json(path: Path) -> dict:
    try:
        doc = jload(path)
    except (OSError, ValueError, RecursionError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _video(meta: dict, outdir: Path, short: dict | None) -> Facts:
    file = _sent((short or meta).get("file" if short else "video") or "master.mp4", outdir)
    if not file.is_file():
        return Facts(unsure=["the video is not finished yet"])
    return from_record((short or _json(Path(outdir) / "out" / "master.json")).get("generated"), file)


def _cards(outdir: Path) -> list[dict]:
    rows = _json(Path(outdir) / "out" / "thumbnails.json").get("items")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _noted(file: Path, row: dict | None) -> bool | None:
    """Whether the thumbnail ``file`` shows a generated picture, by its note; a file the notes do not describe (the
    person put their own there) by the record beside it. None: nobody can say."""
    if row is None or (row.get("sha256") and row["sha256"] != sha256_of(file)):
        return True if safely(lambda: beside(file)).found else None
    return card(row)


def _thumbnail(meta: dict, outdir: Path) -> tuple[bool | None, str]:
    if not meta.get("thumbnail"):
        return False, ""
    file, notes = _sent(meta["thumbnail"], outdir), Path(outdir) / "out" / "thumbnails.json"
    if not file.is_file():
        stages = _json(Path(outdir) / "state.json").get("stages")
        step = stages.get("thumbnails") if isinstance(stages, dict) else None
        step = step if isinstance(step, dict) else {}
        none = step.get("status") == "skipped" or (step.get("status") == "failed" and step.get("kind") != "interrupted")
        return (False, "") if none or _json(notes) else (None, "its thumbnail is not made yet")
    said = _noted(file, next((r for r in _cards(outdir) if file_name(r.get("file")) == file.name), None))
    return said, "" if said is not None else "nobody noted how its thumbnail was made"


def _others(meta: dict, outdir: Path) -> list[str]:
    """The thumbnails to choose from that show a generated picture, besides the one that is uploaded."""
    first = file_name(meta.get("thumbnail"))
    return [
        n for r in _cards(outdir) if card(r) and (n := file_name(r.get("file"))) != first and (Path(outdir) / "out" / n).is_file()
    ]


def _listed(names: list[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _named(found: list[str], thumbnail: bool | None) -> str:
    names = []
    for kind in KINDS:
        if n := found.count(kind):
            names.append(f"generated {kind}s" if n > 1 and kind != "voice" else f"a generated {kind}")
    return _listed(names + (["a generated picture in the thumbnail"] if thumbnail else []))


def answer(meta: dict, outdir: Path, choice: Choice, short: dict | None = None) -> dict:
    """``meta`` with the answer for the files it names. ``choice``: `chosen`. ``short``: the item of ``out/shorts.json``
    that is uploaded in place of the video (it has no thumbnail)."""
    video = _video(meta, outdir, short)
    thumbnail, why = (False, "") if short else _thumbnail(meta, outdir)
    found = list(video.found.values())
    named, unsure = _named(found, thumbnail), video.unsure + ([why] if why else [])
    if choice.value != AUTO:
        said, text = _by_hand(choice)
        text += f" It has {named}." if named and said == NO else ""
    elif named:
        said, text = YES, f"Marked as containing generated media: it has {named}."
    elif unsure:
        said, text = NOT_KNOWN, f"Not known whether it has generated media: {unsure[0]}. Check it before you upload."
    else:
        said, text = NO, ""
        if not short and (others := _others(meta, outdir)):
            one = len(others) == 1
            text = f"{_listed(others)} {'shows' if one else 'show'} a generated picture: say so on the video site if you use {'it' if one else 'one'}."
    found = [k for k in KINDS if k in found]
    return _with(meta, choice, {"answer": said, "video": found, "thumbnail": thumbnail, "text": text}, unsure)


def _by_hand(choice: Choice) -> tuple[str, str]:
    marked = choice.value is True
    return YES if marked else NO, f"{'Marked' if marked else 'Not marked'} as containing generated media, because you set it so."


def _with(meta: dict, choice: Choice, generated: dict, unsure: Sequence[str] = ()) -> dict:
    status = {k: v for k, v in (meta.get("status") or {}).items() if k != FIELD}
    generated |= {"asked": choice.value} | ({"by_run": True} if choice.run and choice.value != AUTO else {})
    generated |= {"unsure": list(unsure)} if unsure else {}
    if generated["answer"] != NOT_KNOWN:
        status[FIELD] = generated["answer"] == YES
    return {**meta, "status": status, "generated": generated}


def pending(meta: dict, choice: Choice) -> dict:
    """``meta`` before the video and its thumbnail are finished: only a choice by hand is known."""
    said, text = NOT_KNOWN, "Not known yet whether it has generated media: the run has not finished."
    if choice.value != AUTO:
        said, text = _by_hand(choice)
    return _with(meta, choice, {"answer": said, "video": [], "thumbnail": None, "text": text})


def start(path: Path, meta: dict, profile: Profile) -> None:
    """Write a new ``out/meta.json`` (the package step). A choice that only an earlier run was told ends here: the log says so."""
    now = told(profile)
    with LOCK:
        before = _json(path)
        _say_dropped(before, now)
        write_artifact(path, "meta", pending(meta, now))


def _say_dropped(before: dict, now: Choice) -> None:
    try:
        then = chosen(before, Choice())
    except RushesError as e:
        log(f"package: {e}: it is made anew")
        return
    if not now.run and then.value not in (AUTO, now.value) and (then.run or "generated" not in before):
        log(f"package: {KEY} was {str(then.value).lower()} for the run before, not for this one: {str(now.value).lower()}")


@contextlib.contextmanager
def replaced(ctx: Ctx) -> Iterator[None]:
    """An earlier ``out/meta.json`` is brought back over this one: like a new one (`start`), it says which choice ends."""
    path = ctx.outdir / "out" / "meta.json"
    before = _json(path)
    yield
    if before != (after := _json(path)):
        try:
            now = told(ctx.profile)
            _say_dropped(before, Choice(chosen(after, now).value, now.run))
        except RushesError:  # what was brought back holds an odd word: `finish` says so
            return


def reopen(ctx: Ctx) -> None:
    """A step is about to replace the video or its thumbnail: until the run ends, the old answer is nobody's."""
    with LOCK:
        _rewrite(ctx, lambda meta: pending(meta, chosen(meta, told(ctx.profile))))


def available_thumbnail(ctx: Ctx, meta: dict) -> dict:
    """The package and the pictures can finish in either order. Keep the choice for the final check."""
    choice = meta.get("thumbnail_choice")
    if type(choice) is not int or not 1 <= choice <= 12:
        return meta
    for n in (choice, 1):
        file = ctx.o(f"thumbnail_{n}.jpg")
        if file.is_file():
            return {**meta, "thumbnail": str(file)}
    return {**meta, "thumbnail": ""}


def finish(ctx: Ctx) -> None:
    """Complete ``out/meta.json`` when the steps of a run have ended. A file that already says it is left alone."""
    with LOCK:
        _rewrite(ctx, lambda meta: answer(available_thumbnail(ctx, meta), ctx.outdir, chosen(meta, told(ctx.profile))))


def _rewrite(ctx: Ctx, change: Any) -> None:
    """Never ends a run: a meta.json that cannot be completed keeps "not known yet" from the package step."""
    path = ctx.o("meta.json")
    if not path.is_file():
        return
    try:
        meta = read_artifact(path, "meta")
        done = change(meta)
        if done != meta:
            write_artifact(path, "meta", done)
    except Exception as e:  # noqa: BLE001 - an upload detail never costs finished work
        log(f"WARNING: out/meta.json does not say whether the video has generated media ({type(e).__name__}: {e})")
