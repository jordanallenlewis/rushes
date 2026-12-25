"""Which generated pictures, clips and voices a finished video shows, and whether its upload details say so (#1063).

Video sites ask for it when a generated picture looks real. ``found`` looks at what the run put into the video and into the
thumbnail that goes with it; ``declare`` writes the answer into ``out/meta.json``: ``status.containsSyntheticMedia`` and,
under ``generated``, what it is and one sentence for people. The thumbnails are made after the upload details, so the
runner completes that file at the end of a run, and ``rushes publish`` looks again before anything is sent.

Pictures count when a provider of ``[generate]`` made them, or when the file itself says that a model did
(``marked``). What Rushes draws from code (cards, icon scenes, a plain background) is no generated picture, nor is a
retouched face.

Invariants:
- A value set by hand (``publish.synthetic_media`` true or false) is never changed. Test: tests/test_made_media.py::test_a_setting_by_hand_comes_first
- Nothing generated, nothing declared and nothing said. Test: tests/test_made_media.py::test_a_plain_video_says_nothing
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .artifacts import read_artifact, write_artifact
from .timeline import master_offset_s
from .util import mmss

KEY = "publish.synthetic_media"
LOOK_BYTES = 1 << 20  # where files keep their marks: near the start or at the end
MARKS = (b"trainedAlgorithmicMedia", b"compositeWithTrainedAlgorithmicMedia")  # the press standard's word for it (IPTC, C2PA)
NAMED_MOST = 6
# the recording ``rushes voiceover`` writes, and its sound alone (a test keeps them equal). Listed here, not imported, so the
# code that makes voices stays out of every step's code fingerprint.
NARRATED = ("screen.mkv", "narration.wav")


def marked(path: Path) -> dict | None:
    """What a file says about itself when a model made it: ``{provider, model}``, or None. The record Rushes keeps beside
    what it makes, the one inside its pictures, or the mark other programs write."""
    path = Path(path)
    try:
        beside = json.loads(path.with_name(path.name + ".json").read_text(encoding="utf-8"))
        mine = isinstance(beside, dict) and beside.get("generated") is True and beside.get("provider") != "none"
        if mine and beside.get("sha256") in (None, hashlib.sha256(path.read_bytes()).hexdigest()):  # not of a file it replaced
            return {"provider": beside.get("provider"), "model": beside.get("model")}
    except (OSError, ValueError):
        pass
    try:
        with path.open("rb") as f:
            data = f.read(LOOK_BYTES)
            size = path.stat().st_size
            if size > LOOK_BYTES:
                f.seek(max(LOOK_BYTES, size - LOOK_BYTES))
                data += f.read(LOOK_BYTES)
    except OSError:
        return None
    if path.suffix.lower() == ".png" and b"rushes.generate" in data:
        own = _inside(path)
        if own is not None:
            return own if own["provider"] != "none" else None
    return {"provider": None, "model": None} if any(m in data for m in MARKS) else None


def _inside(path: Path) -> dict | None:
    from PIL import Image  # noqa: PLC0415

    try:
        with Image.open(path) as im:
            im.load()
            own = json.loads(im.info.get("rushes.generate") or "null")
    except (OSError, ValueError):
        return None
    return {"provider": own.get("provider"), "model": own.get("model")} if isinstance(own, dict) else None


def _read(path: Path, kind: str) -> Any:
    return read_artifact(path, kind, unwrap=False) if path.is_file() else {}


def found(take: Path, outdir: Path, thumbnail: str | None = None) -> list[dict]:
    """``[{what, name, at, provider}]`` in playing order: ``what`` is clip, picture, scene, recording, voice or thumbnail,
    ``at`` its second in the finished video. ``thumbnail``: the file that is uploaded with it; None: none is."""
    work, out = Path(outdir) / "work", []
    add = lambda what, name="", at=None, provider=None: out.append(  # noqa: E731
        {"what": what, "name": name, "at": at, "provider": provider}
    )
    edl, ing = _read(work / "edl.json", "edl"), _read(work / "ingest.json", "ingest")
    off = master_offset_s(edl) if edl else 0.0
    spans = _read(work / "broll.json", "broll").get("spans") or []
    for s in spans:
        if made := s.get("generated"):
            what = "picture" if made.get("capability") == "image" else "clip"
            add(what, _name(str(s["insert"])), round(float(s["out0"]) + off, 1), made.get("provider"))
    scenes = _read(work / "scenes.json", "scenes")
    for s in scenes.get("scenes") or []:
        if made := [p for p in s.get("pictures") or [] if p.get("generated")]:
            at = float(s["f0"]) / float(scenes.get("fps") or 30.0)
            add("scene", "", round(at + off, 1), made[0].get("provider"))
    out.sort(key=lambda x: x["at"])
    recordings = [ing.get("main"), ing.get("cam"), *(Path(take) / c["file"] for c in ing.get("clips") or [])]
    for f in dict.fromkeys(str(r) for r in recordings if r):
        if made := marked(Path(f)):
            add("recording", _name(Path(f).name), None, made["provider"])
    if (voice := _spoken(Path(take), ing)) is not None:
        add("voice", "", None, voice)
    if thumbnail:
        rows = _read(Path(outdir) / "out" / "thumbnails.json", "thumbnails").get("items") or []
        card = next((r for r in rows if Path(r["file"]).name == Path(thumbnail).name), None)
        shown = {str(s["insert"]) for s in spans if s.get("generated")}
        if card is not None and (made := _on_card(card, bool(shown))):
            add("thumbnail", "", None, made["provider"])
    return out


def _name(file: str) -> str:
    stem = Path(file).stem if "." in file else file
    return " ".join(stem.replace("_", " ").replace("-", " ").split())


def _spoken(take: Path, ing: dict) -> str | None:
    """Who spoke the narration when the voice of the video is the one ``rushes voiceover`` had made; None: a person."""
    try:
        doc = json.loads((take / "voiceover.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    heard = Path(str(ing.get("audio_file") or ing.get("main") or "")).name
    if not isinstance(doc, dict) or doc.get("generated") is not True or heard not in NARRATED:
        return None
    return next((str(x["provider"]) for x in doc.get("lines") or [] if x.get("provider")), "")


def _on_card(card: dict, broll_made: bool) -> dict | None:
    """The generated picture on a thumbnail, or None: a made scene or background, a frame of a generated clip, or a
    picture file that says so itself."""
    for scene in ((card.get("staged") or {}).get("scenes") or {}).values():
        if scene.get("generated"):
            return {"provider": scene.get("provider")}
    if card.get("staged"):
        return None
    used = set(str((card.get("concept_key") or {}).get("plate") or "").split(" + "))
    kinds = {p.get("kind") for p in card.get("plates") or [] if p.get("id") in used or len(card["plates"]) == 1}
    if "provider" in kinds or (broll_made and "broll" in kinds):
        return {"provider": None}
    source = card.get("subject_source") or {}
    return marked(Path(source["path"])) if source.get("kind") == "still" and source.get("path") else None


# --------------------------------------------------------------------------------------------------- what is declared
def by_hand(prof: Any) -> bool | None:
    """What somebody set, or None when it is left to Rushes ("auto")."""
    value = prof.get(KEY, "auto")
    return value if isinstance(value, bool) else None


def sentence(items: list[dict], hand: bool | None) -> str:
    """What the package page says, in one sentence; "" when there is nothing to say."""
    if not items:
        return "You marked this video as containing generated media." if hand else ""
    names = []
    for x in items:
        at = f" at {mmss(x['at'])}" if x["at"] is not None else ""
        names.append({
            "clip": f"the clip “{x['name']}”{at}", "picture": f"the picture “{x['name']}”{at}",
            "scene": f"the pictures in the drawn scene{at}", "recording": f"the recording “{x['name']}”",
            "voice": "the voice", "thumbnail": "the thumbnail",
        }[x["what"]])  # fmt: skip
    names = list(dict.fromkeys(names))
    if len(names) > NAMED_MOST:
        names = [*names[: NAMED_MOST - 1], f"{len(names) - NAMED_MOST + 1} more"]
    told = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    if hand is False:
        return f"You marked this video as not containing generated media, but this was generated: {told}."
    return f"{'You marked this video' if hand else 'This video is marked'} as containing generated media: {told}."


def declared(meta: dict, take: Path, outdir: Path, prof: Any, *, settled: bool = False) -> dict:
    """The upload details with what the video really shows. ``settled``: the run is over and its details are about to be
    sent, so what somebody decided for that run stays, and a mark that is there is never taken away."""
    items, hand = found(take, outdir, meta.get("thumbnail")), by_hand(prof)
    was, before = bool((meta.get("status") or {}).get("containsSyntheticMedia")), meta.get("generated") or {}
    if settled and hand is None:
        if before.get("by") == "you" or (was and not before):
            hand = was
        elif was and not items:  # the run's own files are gone
            items = [x for x in before.get("items") or [] if x["what"] != "thumbnail" or meta.get("thumbnail")]
    status = {**(meta.get("status") or {}), "containsSyntheticMedia": bool(items) if hand is None else hand}
    out = {k: v for k, v in meta.items() if k != "generated"} | {"status": status}
    if say := sentence(items, hand):
        out["generated"] = {"by": "rushes" if hand is None else "you", "items": items, "say": say}
    return out


def declare(ctx: Any) -> str:
    """Complete ``out/meta.json`` at the end of a run; what it says, or "". Untouched when nothing changes."""
    path = ctx.o("meta.json")
    if not path.is_file():
        return ""
    meta = read_artifact(path, "meta")
    new = declared(meta, ctx.take, ctx.outdir, ctx.profile)
    if new != meta:
        write_artifact(path, "meta", new)
    return (new.get("generated") or {}).get("say", "")
