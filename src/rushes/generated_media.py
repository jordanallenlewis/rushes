"""The upload detail that says whether a video holds generated pictures, clips or a voice (#1063).

Three answers: *yes* (and what), *no* (everything the finished files show and play was looked at, and nothing in it was
generated) and *not known* (and why). What a file holds is noted once, when the file is made (`rushes.generated_facts`):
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
- Nothing that happens to the take or to ``work/`` after the file was made changes the answer. Test: tests/test_generated_media.py::test_the_answer_is_only_read_later
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .artifacts import read_artifact, write_artifact
from .generated_facts import KINDS, Facts, beside, card, file_name, from_record, sha256_of
from .util import jload, log

if TYPE_CHECKING:
    from .pipeline import Ctx

KEY = "publish.synthetic_media"
AUTO = "auto"
YES, NO, NOT_KNOWN = "yes", "no", "not known"
FIELD = "containsSyntheticMedia"
SAY_IT = f"Say it yourself: --set {KEY}=true if it has generated pictures, clips or a voice, --set {KEY}=false if it has none."
LOCK = threading.Lock()  # the package step may write out/meta.json while the render takes the answer back


def chosen(meta: dict, value: Any, by_hand_now: bool = False) -> bool | str:
    """The person's choice: the profile's or ``--set`` true or false, else the one the run was told and wrote down.
    ``by_hand_now``: this very command was given ``value``, so an ``auto`` takes the earlier choice back."""
    if isinstance(value, bool):
        return value
    if by_hand_now:
        return AUTO
    kept = meta.get("generated")
    if isinstance(kept, dict):
        return kept["asked"] if isinstance(kept.get("asked"), bool) else AUTO
    # before Rushes looked by itself, true could only come from the person; false was also what nobody had set
    return True if (meta.get("status") or {}).get(FIELD) is True else AUTO


def _sent(value: Any, outdir: Path) -> Path:
    """The file an upload takes: as meta.json names it, or in this run folder when that was moved."""
    path = Path(str(value))
    return path if path.is_absolute() and path.is_file() else Path(outdir) / "out" / file_name(value)


def _json(path: Path) -> dict:
    try:
        doc = jload(path)
    except (OSError, ValueError):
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
        return True if beside(file).found else None
    return card(row)


def _thumbnail(meta: dict, outdir: Path) -> tuple[bool | None, str]:
    if not meta.get("thumbnail"):
        return False, ""
    file, notes = _sent(meta["thumbnail"], outdir), Path(outdir) / "out" / "thumbnails.json"
    if not file.is_file():
        stages = _json(Path(outdir) / "state.json").get("stages")
        step = stages.get("thumbnails") if isinstance(stages, dict) else None
        off = isinstance(step, dict) and step.get("status") == "skipped"
        return (False, "") if off or _json(notes) else (None, "its thumbnail is not made yet")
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


def answer(meta: dict, outdir: Path, asked: bool | str, short: dict | None = None) -> dict:
    """``meta`` with the answer for the files it names. ``asked``: `chosen`. ``short``: the item of ``out/shorts.json``
    that is uploaded in place of the video (it has no thumbnail)."""
    video = _video(meta, outdir, short)
    thumbnail, why = (False, "") if short else _thumbnail(meta, outdir)
    found = list(video.found.values())
    named, unsure = _named(found, thumbnail), video.unsure + ([why] if why else [])
    if isinstance(asked, bool):
        said = YES if asked else NO
        text = f"{'Marked' if asked else 'Not marked'} as containing generated media, because you set it so."
        text += f" It has {named}." if named and not asked else ""
    elif named:
        said, text = YES, f"Marked as containing generated media: it has {named}."
    elif unsure:
        said, text = NOT_KNOWN, f"Not known whether it has generated media: {unsure[0]}. Check it before you upload."
    else:
        said, text = NO, ""
        if not short and (others := _others(meta, outdir)):
            one = len(others) == 1
            text = f"{_listed(others)} {'shows' if one else 'show'} a generated picture: say so on the video site if you use {'it' if one else 'one'}."
    kept = {"answer": said, "asked": asked, "video": [k for k in KINDS if k in found], "thumbnail": thumbnail}
    return _with(meta, kept | ({"unsure": unsure} if unsure else {}) | {"text": text})


def _with(meta: dict, generated: dict) -> dict:
    status = {k: v for k, v in (meta.get("status") or {}).items() if k != FIELD}
    if generated["answer"] != NOT_KNOWN:
        status[FIELD] = generated["answer"] == YES
    return {**meta, "status": status, "generated": generated}


def pending(meta: dict, asked: Any) -> dict:
    """``meta`` before the video and its thumbnail are finished: only a choice by hand is known."""
    asked = asked if isinstance(asked, bool) else AUTO
    said = NOT_KNOWN if asked == AUTO else YES if asked else NO
    text = "Not known yet whether it has generated media: the run has not finished."
    if asked != AUTO:
        text = f"{'Marked' if asked else 'Not marked'} as containing generated media, because you set it so."
    return _with(meta, {"answer": said, "asked": asked, "video": [], "thumbnail": None, "text": text})


def reopen(ctx: Ctx) -> None:
    """A step is about to replace the video or its thumbnail: until the run ends, the old answer is nobody's."""
    with LOCK:
        _rewrite(ctx, lambda meta: pending(meta, chosen(meta, ctx.p(KEY, AUTO), _by_hand(ctx))))


def finish(ctx: Ctx) -> None:
    """Complete ``out/meta.json`` when the steps of a run have ended. A file that already says it is left alone."""
    with LOCK:
        _rewrite(ctx, lambda meta: answer(meta, ctx.outdir, chosen(meta, ctx.p(KEY, AUTO), _by_hand(ctx))))


def _by_hand(ctx: Ctx) -> bool:
    return ctx.profile.source.get(KEY) == "--set"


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
