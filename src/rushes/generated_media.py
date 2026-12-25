"""Whether a finished video or its thumbnail holds generated pictures, clips or a voice, for the upload details (#1063).

Video sites ask for this when something generated looks real. What was made is written down where it was made: a B-roll
span and a drawn scene name their generated clip or pictures, ``voiceover.json`` lies beside a recording that Rushes
spoke, a thumbnail says whether its picture is generated. ``declared`` reads these and sets ``status.containsSyntheticMedia``
of ``out/meta.json``, with ``generated``: what it is, and one plain sentence for the person who uploads it.

The thumbnails are made after the package step wrote that file (they need its title), so the runner completes it at the
end of a run (``finish``), and ``rushes publish`` looks once more. Music, sound effects and drawn graphics do not count.

Invariants:
- Only what is in the video, or on the thumbnail that is uploaded, counts. Test: tests/test_generated_media.py::test_what_nobody_sees_or_hears_is_not_declared
- ``publish.synthetic_media`` true or false comes before what is found. Test: tests/test_generated_media.py::test_a_setting_by_hand_comes_first
- Each look starts from what is there now, never from an earlier answer. Test: tests/test_generated_media.py::test_a_later_run_without_it_takes_the_mark_back
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .artifacts import read_artifact, write_artifact
from .util import jload
from .voiceover import TAKE_VIDEO

if TYPE_CHECKING:
    from .pipeline import Ctx

AUTO = "auto"
NARRATION = "narration.wav"  # the same voice as in ``TAKE_VIDEO``, as a file of its own (rushes.voiceover)
KINDS = ("picture", "clip", "voice")


def _read(path: Path) -> dict:
    doc = jload(path) if path.is_file() else {}
    return doc if isinstance(doc, dict) else {}


def _kind(record: dict) -> str:
    return "picture" if record.get("capability") == "image" else "clip"


def _own_record(path: str) -> dict:
    """The record beside a file that ``rushes.generate`` made (``<file>.json``), also when it was put in by hand."""
    try:
        doc = json.loads(Path(f"{path}.json").read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) and doc.get("generated") is True else {}


def in_video(take: Path, outdir: Path) -> list[str]:
    """One word of ``KINDS`` for each generated thing the video shows or plays."""
    work = Path(outdir) / "work"
    stages = _read(Path(outdir) / "state.json").get("stages") or {}
    ran = lambda name: (stages.get(name) or {}).get("status") != "skipped"  # noqa: E731
    found = []
    for span in (_read(work / "broll.json").get("spans") or []) if ran("broll") else []:
        if record := span.get("generated") or _own_record(str(span.get("file") or "")):
            found.append(_kind(record))
    for scene in (_read(work / "scenes.json").get("scenes") or []) if ran("scenes") else []:
        found += ["picture" for p in scene.get("pictures") or [] if p.get("generated")]
    ingest = _read(work / "ingest.json")
    shot = [str(ingest.get("main") or ""), str(ingest.get("cam") or "")]
    shot += [str(Path(take) / str(c.get("file") or "")) for c in ingest.get("clips") or []]
    found += [_kind(record) for path in shot if (record := _own_record(path))]
    heard = {Path(p).name for p in [*shot, str(ingest.get("audio_file") or "")] if p}
    if heard & {TAKE_VIDEO, NARRATION} and _read(Path(take) / "voiceover.json").get("generated") is True:
        found.append("voice")
    return found


def on_thumbnail(outdir: Path, thumbnail: str | None) -> bool:
    """Whether the thumbnail that goes with the upload shows a generated picture."""
    if not thumbnail:
        return False
    name = Path(thumbnail).name
    items = _read(Path(outdir) / "out" / "thumbnails.json").get("items") or []
    return any(card.get("generated") is True for card in items if Path(str(card.get("file") or "")).name == name)


def _named(video: list[str], thumbnail: bool) -> str:
    names = []
    for kind in KINDS:
        if n := video.count(kind):
            names.append(f"generated {kind}s" if n > 1 and kind != "voice" else f"a generated {kind}")
    if thumbnail:
        names.append("a generated picture in the thumbnail")
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def sentence(video: list[str], thumbnail: bool, asked: bool | str) -> str:
    """What the package page says; empty when there is nothing to say."""
    named = _named(video, thumbnail)
    if asked is True:
        return "Marked as containing generated media, because you set it so."
    if asked is False:
        return f"Not marked as containing generated media, because you set it so. It has {named}." if named else ""
    return f"Marked as containing generated media: it has {named}." if named else ""


def declared(meta: dict, take: Path, outdir: Path, asked: Any) -> dict:
    """``meta`` with the mark and its sentence. ``asked``: ``publish.synthetic_media``."""
    asked = asked if isinstance(asked, bool) else AUTO
    video, thumbnail = in_video(take, outdir), on_thumbnail(outdir, meta.get("thumbnail"))
    marked = asked if isinstance(asked, bool) else bool(video or thumbnail)
    out = {k: v for k, v in meta.items() if k != "generated"}
    out["status"] = {**(meta.get("status") or {}), "containsSyntheticMedia": marked}
    if text := sentence(video, thumbnail, asked):
        out["generated"] = {"video": [k for k in KINDS if k in video], "thumbnail": thumbnail, "text": text}
    return out


def finish(ctx: Ctx) -> None:
    """Complete ``out/meta.json`` when the steps of a run have ended. A file that already says it is left alone."""
    path = ctx.o("meta.json")
    if not path.is_file():
        return
    meta = read_artifact(path, "meta")
    done = declared(meta, ctx.take, ctx.outdir, ctx.p("publish.synthetic_media", AUTO))
    if done != meta:
        write_artifact(path, "meta", done)
