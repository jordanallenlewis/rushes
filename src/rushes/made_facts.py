"""What a finished file shows and plays that was generated: looked up once, when the file is made (#1063).

`look` answers for one file that goes into a video. Rushes writes a record beside everything it generates
(``<file>.json``; ``voiceover.json`` for a narrated take) and a mark inside it where the format has room for one, so a
file is known by its record, by its mark (a cut or converted copy keeps that in some programs), or, under a new name, by
its bytes. A file that may be a generated one, or a copy made from one, but cannot be matched is *unsure*, never clean.

For a picture that was made for the storyboard (`rushes.storyboard.made`) its own record is asked first, which also knows a
copy by its bytes. That record, or what a B-roll span says of a clip made from a prompt, brings along what is known of it:
which picture, the request, the service, the model and the seed (`Facts.details`). These say more about something that was
found, and never decide whether it counts.

The stages that finish a file ask for everything they put into it (`in_master`, `in_short`, `on_thumbnail`) and keep the
answer in the file's own record: ``generated`` in ``out/master.json``, in each item of ``out/shorts.json`` and
``out/thumbnails.json``. Nothing later looks at the take or at ``work/`` again (`rushes.generated_media` reads the records).

Pictures, clips and voices count. What Rushes draws (graphics, backgrounds, icons) and sound effects do not. Generated
music is unsure: sites differ on it, so the person is asked. A file without any trace of having been generated counts as
the person's own; Rushes cannot see that another program made it.

Invariants:
- What cannot be read, found or matched is unsure and never clean. Test: tests/test_generated_media.py::test_unsure_is_never_no
- A copy of a generated file that was cut, resized or converted is not clean while the original or its record lies beside
  it. Test: tests/test_generated_media.py::test_a_changed_copy_beside_its_original_is_not_clean
- What is known of a made picture never changes the answer, and is never there without it.
  Test: tests/test_generated_details.py::test_details_never_decide
- Looking never fails the stage that asks. Test: tests/test_generated_media.py::test_a_damaged_file_never_ends_a_run
"""

from __future__ import annotations

import hashlib
import importlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .media import AUDIO_EXT, VIDEO_EXT, probe
from .util import jload, log

if TYPE_CHECKING:
    from .pipeline import Ctx

KINDS = ("picture", "clip", "voice")
MARK = "rushes.generate"  # the PNG text chunk of ``rushes.generate``, and how the comment `mark` writes starts
STILL_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".avif", ".heic", ".tif", ".tiff"}
SOUND_EXT = AUDIO_EXT | {".aif", ".aiff", ".wma"}  # music may come as these too
UNKNOWN = "unknown"
MUSIC = "it plays generated music, and video sites do not agree on whether that counts"
# Stages whose overlays Rushes draws itself, or that show a recording that is looked at on its own (the camera).
DRAWN = frozenset({"graphics", "chapterstrip", "captions", "spokentype", "camoverlay", "layout"})
_COUNTS = {"image": "picture", "video_clip": "clip", "voice": "voice", "music": "music", "sfx": "", "backdrop": ""}


@dataclass
class Facts:
    """``found``: what it is (one of `KINDS`) by the thing itself, so one clip shown twice counts once. ``unsure``: why
    nobody can say. ``details``: what else is known of some of what was found (`_detail`), by the same thing."""

    found: dict[str, str] = field(default_factory=dict)
    unsure: list[str] = field(default_factory=list)
    details: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __iadd__(self, other: Facts) -> Facts:
        self.found |= other.found
        for thing, row in other.details.items():  # by the thing, not by its name: two projects may have the same names
            at = sorted({*self.details.get(thing, {}).get("at", []), *row.get("at", [])})
            self.details[thing] = {**row, **({"at": at} if at else {})}
        self.unsure += [why for why in other.unsure if why not in self.unsure]
        return self

    @property
    def generated(self) -> bool | None:
        """True, False, or None when nobody can say."""
        return True if self.found else None if self.unsure else False

    def record(self, file: Path) -> dict[str, Any]:
        """What the finished ``file`` keeps of it; its size tells later whether it is still this file."""
        known = {"details": list(self.details.values())} if self.details else {}
        return {"found": list(self.found.values()), "unsure": self.unsure, "bytes": Path(file).stat().st_size, **known}


def sha256_of(path: Path) -> str:
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def safely(find: Callable[[], Facts]) -> Facts:
    """``find()``; when it fails, a warning and an unsure answer: an upload detail never costs a finished video."""
    try:
        return find()
    except Exception as e:  # noqa: BLE001
        log(f"WARNING: could not check for generated media ({type(e).__name__}: {e})")
        return Facts(unsure=["what went into it could not be read"])


def _detail(doc: dict, name: str) -> dict[str, Any]:
    """What is known of one made picture, as ``out/master.json`` and ``out/meta.json`` keep it. ``doc``: the ``generated``
    of a B-roll span, or a row that was kept earlier. What does not fit is left out: a detail never costs the answer."""
    said = lambda *keys: next((v for k in keys if isinstance(v := doc.get(k), str) and v), None)  # noqa: E731
    seed, times = doc.get("seed"), doc.get("at")
    at = [t for t in times if type(t) in (int, float)] if isinstance(times, list) else []
    kind = said("kind") or ("still" if doc.get("capability") == "image" else "clip")
    row = {
        "file": said("file") or name, "kind": kind if kind in ("clip", "still", "drawing") else "clip", "request": said("request", "prompt"),
        "service": said("service", "provider"), "name": said("name"), "model": said("model"), "seed": seed if type(seed) is int else None,
    }  # fmt: skip
    return row | ({"at": at} if at else {})


def _known(doc: dict, name: str, thing: str, *, shown: bool = True, heard: bool = False) -> Facts:
    """A picture or clip with its details (`_detail`). ``thing``: what it counts as (`Facts.found`)."""
    out = _counts(_kind_of(doc, Path("clip.mp4")), name, thing, shown, heard)
    if out.found:
        out.details[thing] = _detail(doc, name)
    return out


def _version(take: Path, name: str) -> str:
    """What a picture made for the storyboard of ``take`` counts as, whichever copy of it is shown."""
    return str(Path(take).resolve() / "_rushes" / ".made" / name)


# ------------------------------------------------------------------------------------------------------- one file
@dataclass(frozen=True)
class _Record:
    """A generated file as its record describes it. ``kind``: of `KINDS`, ``music``, `UNKNOWN` (several joined by ``+``:
    a voice over a made clip), or "" (drawn)."""

    kind: str
    file: Path
    size: int | None = None
    sha: str | None = None
    speaks: bool = False  # a voice, or damaged notes that can only be about one
    seconds: float | None = None


def _class(path: Path) -> str:
    ext = path.suffix.lower()
    return "still" if ext in STILL_EXT else "sound" if ext in SOUND_EXT else "video" if ext in VIDEO_EXT else ""


@lru_cache(maxsize=4096)
def _inside(path: Path, _size: int, _mtime_ns: int) -> str:
    try:
        info = probe(path)
    except Exception:  # noqa: BLE001 - no picture and no sound that anybody could show or play
        return ""
    if (name := str((info.get("format") or {}).get("format_name"))) == "image2" or name.endswith("_pipe"):
        return "still"
    kinds = {s.get("codec_type") for s in info.get("streams") or [] if not (s.get("disposition") or {}).get("attached_pic")}
    return "video" if "video" in kinds else "sound" if "audio" in kinds else ""


def _type(path: Path) -> str:
    """`_class` for a file that goes into a video: with an ending nobody listed (an intro.ts), what is inside it says."""
    if (named := _class(path)) or not path.is_file():
        return named
    return _inside(path, (s := path.stat()).st_size, s.st_mtime_ns)


def _kind_of(doc: dict, file: Path) -> str:
    if doc.get("capability") == "image" and doc.get("provider") == "none":
        return ""  # the plate Rushes draws itself when no image service is there
    by_type = {"still": "picture", "video": "clip"}.get(_class(file), UNKNOWN)
    return _COUNTS.get(str(doc.get("capability")), by_type)


def _entry(row: dict | None, kind: str, file: Path, speaks: bool = False) -> _Record:
    row = row if isinstance(row, dict) else {}
    long = row.get("duration_s")
    seconds = float(long) if isinstance(long, int | float) else None
    return _Record(kind, file, row.get("bytes"), row.get("sha256"), speaks or "voice" in kind, seconds)


def _emptied(doc: Any) -> bool:
    """A record of ours that lost what it said: nothing is left in it, or not whether the file was generated."""
    if not doc or not isinstance(doc, dict):
        return not doc
    ours = str(doc.get("schema")).startswith("rushes.") or "capability" in doc
    return ours and not isinstance(doc.get("generated"), bool)


def _records(folder: Path) -> list[_Record]:
    """Every generated file that ``folder`` has a record of, whether the file is still there or not."""
    out = []
    for path in sorted(p for p in folder.glob("*.json") if not p.name.startswith("._")):  # a Mac's notes on a file
        named = path.name == "voiceover.json"
        file = path.with_suffix("")  # talk.wav.json -> talk.wav
        if not named and not _class(file):
            if (left := _left_manifest(path)) is not None:
                out.append(left)
            continue
        try:
            doc = jload(path)
        except (OSError, ValueError):
            doc = None  # there is a record, and nobody can read it
        if named:
            kind = UNKNOWN if not isinstance(doc, dict) or _emptied(doc) else "voice" if doc.get("generated") is True else ""
            files = (doc.get("files") if isinstance(doc, dict) else None) or {}
            if kind:
                under = [k for k in doc.get("under") or [] if isinstance(k, str)] if isinstance(doc, dict) else []
                out.append(_entry(files.get("screen.mkv"), "+".join([kind, *under]), folder / "screen.mkv", True))
                out.append(_entry(files.get("narration.wav"), kind, folder / "narration.wav", True))
        elif _emptied(doc):
            out.append(_Record(UNKNOWN, file))
        elif isinstance(doc, dict) and doc.get("generated") is True:
            out.append(_entry(doc, _kind_of(doc, file), file))
    return out


@lru_cache(maxsize=4096)  # a folder can hold many long transcripts, and every file of a video asks about its folder
def _montage_of(path: Path, size: int, _mtime_ns: int) -> str | None:
    """The file an older montage manifest speaks of; None for any other JSON file."""
    try:
        doc = jload(path) if size < 1 << 22 else None
    except (OSError, ValueError, RecursionError):
        return None  # another program's file
    if not isinstance(doc, dict) or not {"clip", "steps", "gates"} <= doc.keys() or isinstance(doc.get("generated"), dict):
        return None
    return file_name(doc["clip"]) or "a montage.mp4"


def _left_manifest(path: Path) -> _Record | None:
    """The manifest of a montage from before the mark inside it, whose file has another name now or is gone."""
    try:
        stat = path.stat()
    except OSError:
        return None  # a link that leads nowhere
    if (clip := _montage_of(path, stat.st_size, stat.st_mtime_ns)) is None:
        return None
    film = path.with_name(clip)
    return None if film.is_file() else _Record(UNKNOWN, film)


def _marked(path: Path) -> str | None:
    """The kind a mark inside the file names; None without one."""
    kind = _type(path)
    try:
        if kind == "still":  # a PNG, whatever it is called now
            from PIL import Image, UnidentifiedImageError  # noqa: PLC0415

            try:
                with Image.open(path) as image:
                    text = image.info.get(MARK)
            except UnidentifiedImageError:
                return None
            except Image.DecompressionBombError:
                return UNKNOWN  # too large to look into
            if not text:
                return None
            try:
                doc = json.loads(text)
            except ValueError:
                return UNKNOWN  # only Rushes writes it, and it cannot be read
            if not isinstance(doc, dict) or not isinstance(doc.get("generated"), bool):
                return UNKNOWN
            return _kind_of(doc, path) if doc["generated"] else None
        if kind in ("video", "sound"):
            info = probe(path)
            for part in (info.get("format") or {}, *(info.get("streams") or [])):  # Ogg keeps it with the sound
                said = next((str(v) for k, v in (part.get("tags") or {}).items() if k.lower() == "comment"), "")
                if said.startswith(f"{MARK}: "):
                    named = said.removeprefix(f"{MARK}: ").split("+")
                    return "+".join(k if k in (*KINDS, "music") else UNKNOWN for k in named)
    except Exception:  # noqa: BLE001 - a file that does not open says nothing; the stage that uses it reports it
        return None
    return None


def _same_bytes(path: Path, record: _Record) -> bool:
    size = path.stat().st_size
    if record.file.is_file():
        return record.file.stat().st_size == size and sha256_of(record.file) == sha256_of(path)
    return record.sha is not None and record.size in (None, size) and record.sha == sha256_of(path)


@lru_cache(maxsize=4096)
def _length(path: Path, _size: int, _mtime_ns: int) -> float | None:
    try:
        return float(probe(path)["format"]["duration"])
    except Exception:  # noqa: BLE001 - nobody can say how long it is
        return None


def _seconds(path: Path) -> float | None:
    """How long a video or sound file plays; None when nobody can say."""
    return _length(path, (s := path.stat()).st_size, s.st_mtime_ns) if path.is_file() else None


def _may_come_from(file: Path, record: _Record, filmed: bool) -> bool:
    """Whether ``file``, which is not the generated file of ``record``, may be a copy made from it: cut, resized,
    converted, or a picture taken out of a clip. ``filmed``: a recording that the edit is cut from; one that plays longer
    than the generated file is no cut copy of it."""
    if (_class(record.file), _type(file)) not in (("still",) * 2, ("video",) * 2, ("sound",) * 2, ("video", "still")):
        return False
    if not filmed:
        return True
    if record.kind == "music":
        return False
    made, plays = record.seconds or _seconds(record.file), _seconds(file)
    return made is None or plays is None or plays <= made + 0.5


def _finished(path: Path) -> Facts | None:
    """For a file Rushes finished itself (an earlier master, Short or thumbnail, a montage): what its record says."""
    made = path.with_suffix(".json")  # rushes montage writes opener.json beside opener.mp4
    if _class(path) == "video" and made.is_file():
        try:
            doc = jload(made)
        except ValueError:  # its own first words tell a damaged manifest from the sidecar of another program
            start = made.read_bytes()[:64].lstrip(b"{ \r\n\t")
            if not start or start.startswith(b'"clip"'):
                return Facts(unsure=[f"{made.name} cannot be read"])
            doc = None
        if isinstance(doc, dict) and {"clip", "steps", "gates"} <= doc.keys():
            return from_record(doc.get("generated"), path)
    if path.parent.name != "out" or not (path.parent / "master.json").is_file():
        return None
    try:
        if path.name.startswith("thumbnail_"):
            rows = jload(path.parent / "thumbnails.json")["items"]
            row = next(r for r in rows if file_name(r["file"]) == path.name)
            said = card(row) if row.get("sha256") in (None, sha256_of(path)) else None
            return Facts(
                {str(path): "picture"} if said else {}, [f"nobody noted how {path.name} was made"] if said is None else []
            )
        if path.name.startswith("short_"):
            rows = jload(path.parent / "shorts.json")["items"]
            return from_record(next(r for r in rows if file_name(r["file"]) == path.name).get("generated"), path)
        master = path.parent / "master.mp4"  # the other pictures of a run show the video
        return from_record(jload(path.parent / "master.json").get("generated"), path if path == master else None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
        return Facts(unsure=[f"nobody noted how {path.name} was made"])


def file_name(path: object) -> str:
    """The last part of a path that any system wrote."""
    return str(path or "").replace("\\", "/").rpartition("/")[2]


def from_record(doc: Any, file: Path | None) -> Facts:
    """The facts a finished file's own record keeps, if it still is that file."""
    name = file_name(file) or "the video"
    if not isinstance(doc, dict) or not isinstance(doc.get("found"), list) or not isinstance(doc.get("unsure"), list):
        return Facts(unsure=[f"nobody noted what went into {name}"])
    if file is not None and (not file.is_file() or file.stat().st_size != doc.get("bytes")):
        return Facts(unsure=[f"{name} was changed after Rushes made it"])
    odd = [k for k in doc["found"] if k not in KINDS]
    told = doc.get("details") if {"picture", "clip"} & {k for k in doc["found"] if isinstance(k, str)} else None
    rows = [_detail(r, name) for r in told if isinstance(r, dict)] if isinstance(told, list) else []
    out = Facts({f"{file}#{n}": k for n, k in enumerate(doc["found"]) if k in KINDS}, [str(why) for why in doc["unsure"]])
    out.details = {f"{file}#{n} {r['file']}": r for n, r in enumerate(rows)}
    if odd:
        out += Facts(unsure=[f"the notes on {name} cannot be read"])
    return out


def _there(path: Path, take: Path | None) -> Path | None:
    """``path``, or the same file where the take folder lies now (it was moved)."""
    if path.is_file():
        return path
    if take is not None:
        parts = path.parts
        for n in range(1, len(parts)):  # the longest part of the path that the take still has
            if (moved := Path(take).joinpath(*parts[n:])).is_file():
                return moved
    return None


def mark(facts: Facts, *more: str) -> list[str]:
    """ffmpeg options that leave in a file Rushes builds what was generated in it, to know it without its record."""
    kinds = [*more, *sorted(set(facts.found.values())), *([UNKNOWN] if facts.unsure else [])]
    return ["-metadata", f"comment={MARK}: {'+'.join(dict.fromkeys(kinds))}"] if kinds else []


def _counted(kinds: str, name: str, shown: bool, heard: bool) -> Facts:
    out = Facts()
    for n, kind in enumerate(kinds.split("+")):
        out += _counts(kind, name, f"{name}#{n}" if n else name, shown, heard)
    return out


def _counts(kind: str, name: str, key: str, shown: bool, heard: bool) -> Facts:
    if kind == "" or (kind == "voice" and not heard) or (kind == "music" and not heard):
        return Facts()
    if kind == "music":
        return Facts(unsure=[MUSIC])
    if kind == UNKNOWN:
        return Facts(unsure=[f"the notes on {name} cannot be read"])
    if kind != "voice" and not shown:
        return Facts(unsure=[f"its sound comes from {name}, which was generated"])
    return Facts({key: kind})


def look(path: Path | str, take: Path | None = None, *, shown: bool = True, heard: bool = False, filmed: bool = False) -> Facts:
    """What was generated in one file of a video. ``shown``: its picture is seen. ``heard``: its sound is played.
    ``filmed``: it is a recording that the edit is cut from (`_may_come_from`)."""
    asked, name = Path(path), file_name(path)
    file = _there(asked, take)
    if file is None:
        return Facts(unsure=[f"{name} is no longer there to check"])
    if (made := _finished(file) or _finished(file.resolve())) is not None:
        kept = {k: v for k, v in made.found.items() if (heard if v == "voice" else shown)}
        told = {k: {n: v for n, v in row.items() if n != "at"} for k, row in made.details.items()} if shown else {}
        return Facts(kept, [why for why in made.unsure if heard or why != MUSIC], told)
    record, home = _for_storyboard(file, take)
    if record:
        return _known(record, name, _version(home, record["file"]), shown=shown, heard=heard)
    return beside(file, name, shown=shown, heard=heard, filmed=filmed)


def _for_storyboard(file: Path, take: Path | None) -> tuple[dict, Path]:
    """What `rushes.storyboard.made` knows of ``file``, and the take it was made for: a picture made for the storyboard of
    ``take`` or of the take the file lies in, or a copy of one under any name. It also knows what has no mark inside (a clip
    with signed content credentials) and what was deleted since."""
    # kept out of the static stage-code graph: with it a change to any page of the studio would make every video again
    made = importlib.import_module("rushes.storyboard.made")
    takes = [Path(take)] if take is not None else []
    for home in dict.fromkeys([*takes, *(p for p in file.absolute().parents if p not in takes)]):
        if made.folder(home).is_dir() and (record := made.origin_of(home, file)):
            return made.provenance(record), home
    return {}, file.parent


def beside(file: Path, name: str = "", *, shown: bool = True, heard: bool = False, filmed: bool = False) -> Facts:
    """What the records in the file's own folder and the mark inside it say of it (it is there)."""
    name = name or file.name
    home = file.resolve()  # a link in the take: the record lies beside the file itself
    records = _records(file.parent) + (_records(home.parent) if home.parent != file.parent.resolve() else [])
    for r in records:
        if r.file.name == file.name or r.file == home:
            counts = _counted(r.kind, name, shown, heard)
            if counts.found and r.sha and r.sha != sha256_of(file):  # another file now; made from that one, perhaps
                return Facts(unsure=[f"{name} was changed after it was generated"])
            return counts
    if (kind := _marked(file)) is not None:
        return _counted(kind, name, shown, heard)
    out = Facts()
    for r in records:
        counts = _counted(r.kind, name, shown, heard)
        if counts.generated is False:
            continue
        if _same_bytes(file, r):  # it was copied or renamed
            return counts
        if _may_come_from(file, r, filmed):
            may = "be made from" if r.file.is_file() else "be"
            out += Facts(unsure=[f"{name} may {may} {r.file.name}, which was generated"])
        elif r.speaks:  # it may have been mixed into this one: only the person knows
            out += Facts(unsure=[f"{name} may use the generated voice of {r.file.name}"])
    return out


def word(facts: Facts) -> str:
    """One word for a record: what it is, ``none``, or ``unknown``."""
    return next(iter(facts.found.values()), "none" if facts.generated is False else UNKNOWN)


def from_word(said: Any, name: str) -> Facts:
    if said in KINDS:
        return Facts({name: said})
    return Facts() if said == "none" else Facts(unsure=[f"nobody noted how {name} was made"])


# ------------------------------------------------------------------------------------------------ a finished file
def _doc(path: Path) -> dict:
    doc = jload(path)
    if not isinstance(doc, dict):
        raise ValueError(f"{path.name} is not an object")
    return doc


def of_span(span: dict, take: Path) -> Facts:
    """A B-roll span: what its stage noted, or the file itself for a span from before it did."""
    name = file_name(span.get("file")) or str(span.get("insert") or span.get("id") or "a clip")
    if isinstance(span.get("generated"), dict):
        at = {"at": [round(float(span["out0"]), 2)]} if type(span.get("out0")) in (int, float) else {}
        own = span["generated"].get("file")
        thing = _version(take, own) if isinstance(own, str) else name
        return _known(span["generated"] | at, str(span.get("insert") or name), thing)
    file, own = Path(str(span.get("file") or name)), Path(take) / str(span.get("insert") or "")
    if "made" in span:
        if span["made"] == UNKNOWN and file.is_file() and (why := look(file, take)).generated is None:
            return why  # the sentence for the person names the reason
        return from_word(span["made"], name)
    if "broll" in file.parts and file.name.startswith("still-"):  # made from a picture of the take, which has the record
        return look(own) if own.is_file() else Facts(unsure=[f"nobody noted how {name} was made"])
    out = look(file, take)
    if out.generated is False and not file.is_file() and file.parent.name != Path(take).name:
        return Facts(unsure=[f"{name} is no longer there to check"])  # only a file of the same name is
    return out


def of_recordings(ing: dict, take: Path, pieces: list[dict] | None = None) -> Facts:
    """The person's own recordings: the picture of the main and camera files, and the one file the voice comes from.
    Several clips joined into one count only where the edit keeps something of them."""
    out = Facts()
    sound = str(ing.get("audio_file") or "")
    clips = ing.get("clips") or []
    for c in clips:
        kept = pieces is None or any(float(p["src0"]) < float(c["t1"]) and float(c["t0"]) < float(p["src1"]) for p in pieces)
        if kept:
            out += look(Path(take) / str(c["file"]), heard=not sound, filmed=True)
    if not clips:
        out += look(str(ing["main"]), take, heard=not sound, filmed=True)
    if ing.get("cam"):
        out += look(str(ing["cam"]), take, filmed=True)
    if sound:
        out += look(sound, take, shown=False, heard=True, filmed=True)
    return out


def pictures_of(ing: dict, take: Path, at: float | None = None) -> Facts:
    """The recordings a thumbnail takes its frames from; of several joined clips the one at ``at`` (None: any)."""
    joined = [c for c in ing.get("clips") or [] if at is None or float(c["t0"]) <= at <= float(c["t1"])]
    clips = [str(Path(take) / str(c["file"])) for c in joined]
    out = Facts()
    for f in [*(clips or [str(ing["main"])]), *([str(ing["cam"])] if ing.get("cam") else [])]:
        out += look(f, take, filmed=True)
    return out


def _of_overlays(ctx: Ctx, overlays: Iterable[dict]) -> Facts:
    out = Facts()
    laid = list(overlays)
    of = lambda owner: [o for o in laid if o.get("owner") == owner]  # noqa: E731
    if rolls := of("broll"):
        spans = {s.get("overlay"): s for s in _doc(ctx.w("broll.json")).get("spans") or []}
        for o in rolls:
            span = spans.get(o["id"])
            out += of_span(span, ctx.take) if span else Facts(unsure=[f"nobody noted where {o['id']} comes from"])
    if drawn := of("scenes"):
        scenes = (
            {s.get("id"): s for s in _doc(ctx.w("scenes.json")).get("scenes") or []} if ctx.w("scenes.json").is_file() else {}
        )
        for o in drawn:
            if scene := scenes.get(o["id"]):
                out.found |= {str(p.get("file")): "picture" for p in scene.get("pictures") or [] if p.get("generated")}
            elif o.get("reason") == "by hand" and o.get("clip"):
                out += look(o["clip"], ctx.take)
            else:
                out += Facts(unsure=[f"nobody noted what {o['id']} shows"])
    if sources := of("cards"):
        cards = {c.get("overlay"): c for c in _doc(ctx.w("cards.json")).get("cards") or []}
        for o in sources:
            shot = cards.get(o["id"]) or {}
            if shot.get("capture_kind") != "network":  # a page from the web is a picture of that page
                out += from_word(shot.get("made"), f"the source card {o['id']}")
    folder = str(ctx.p("brand_values.templates_dir", "") or "")
    if folder and (of("graphics") or of("cards")):
        for f in sorted(p for p in Path(folder).rglob("*") if _class(p) in ("still", "video")):
            made = look(f, ctx.take)
            out += Facts(unsure=[f"your card templates hold {f.name}, which was generated"] if made.found else made.unsure)
    for o in laid:
        if o.get("owner") not in DRAWN | {"broll", "scenes", "cards"} and o.get("clip"):
            out += look(o["clip"], ctx.take)
    return out


def _music(ctx: Ctx) -> Facts:
    """The music under the video, as the sound step noted it."""
    if not ctx.w("audio.json").is_file():
        return Facts()
    doc, out = _doc(ctx.w("audio.json")), Facts()
    if (doc.get("generated_music") or {}).get("generated") is True:
        out += Facts(unsure=[MUSIC])
    tracks = [a for a in (doc.get("sound") or {}).get("assets") or [] if a.get("kind") == "music"]
    for a in tracks:
        if a.get("origin") != "pack":
            out += _of_track(a.get("made"))
    bed = any(str(s).startswith("music bed ") for s in doc.get("steps") or []) and not tracks and not out.unsure
    if "bed_made" in doc or bed:  # the simple chain keeps no list of its tracks
        out += _of_track(doc.get("bed_made"))
    return out


def track(path: Path | str) -> str:
    """One word for a music file, for ``work/audio.json``."""
    said = safely(lambda: look(path, shown=False, heard=True))
    return "music" if MUSIC in said.unsure else word(said)


def _of_track(said: Any) -> Facts:
    return Facts(unsure=[MUSIC]) if said == "music" else from_word(said, "its music")


def page(files: Iterable[Path]) -> str:
    """One word for what a source card shows of the person's own: a picture, or a local web page with its files."""

    def find() -> Facts:
        out = Facts()
        for f in files:
            if _class(Path(f)) in ("still", "video"):
                out += look(f)
        return out

    return word(safely(find))


def in_video(ctx: Ctx, overlays: Iterable[dict], *files: Path, pieces: list[dict] | None = None) -> Facts:
    """Everything a finished video shows and plays: the recordings, the music, ``overlays``, and other ``files`` (an
    intro, an outro, the mark in the corner)."""

    def find() -> Facts:
        out = of_recordings(_doc(ctx.w("ingest.json")), ctx.take, pieces)
        out += _of_overlays(ctx, overlays)
        out += _music(ctx)
        for f in files:
            out += look(f, ctx.take, heard=_type(Path(f)) == "video")
        return out

    return safely(find)


def of_files(files: Iterable[Path]) -> Facts:
    """Several files whose pictures one new file shows (``rushes montage``)."""

    def find() -> Facts:
        out = Facts()
        for f in files:
            out += look(f)
        return out

    return safely(find)


def card(row: dict) -> bool | None:
    """Whether a thumbnail (an item of ``out/thumbnails.json``) shows a generated picture; None when nobody noted it.
    One from before Rushes noted it still says so when its scene or its background was generated."""
    if "generated" in row:
        return row["generated"] if isinstance(row["generated"], bool) else None
    key, plates = row.get("concept_key"), row.get("plates")
    plate = str(key.get("plate") or "") if isinstance(key, dict) else ""
    rows = [p for p in plates if isinstance(p, dict)] if isinstance(plates, list) else []
    scene = any(p.get("kind") == "generated-scene" for p in rows)
    return True if row.get("staged") or scene or plate == "provider" or plate.startswith("provider + ") else None
