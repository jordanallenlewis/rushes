"""What a finished file shows and plays that was generated: looked up once, when the file is made (#1063).

`look` answers for one file that goes into a video. Rushes writes a record beside everything it generates
(``<file>.json``; ``voiceover.json`` for a narrated take) and a mark inside it where the format has room for one, so a
file is known by its record, by its mark (a cut or converted copy keeps that in some programs), or, under a new name, by
its bytes. A file that may be a generated one, or a copy made from one, but cannot be matched is *unsure*, never clean.

The stages that finish a file ask for everything they put into it (`in_master`, `in_short`, `on_thumbnail`) and keep the
answer in the file's own record: ``generated`` in ``out/master.json``, in each item of ``out/shorts.json`` and
``out/thumbnails.json``. Nothing later looks at the take or at ``work/`` again (`rushes.generated_media` reads the records).

Pictures, clips and voices count. What Rushes draws (graphics, backgrounds, icons) and sound effects do not. Generated
music is unsure: sites differ on it, so the person is asked. A file without any trace of having been generated counts as
the person's own; Rushes cannot see that another program made it.

Invariants:
- A damaged Rushes record is unsure and never clean. Test: tests/test_generated_media.py::test_unsure_is_never_no
- An unmarked MP4 with XMP or signed credentials needs a record. Test: tests/test_generated_media.py::test_a_generated_clip_with_content_credentials_or_xmp_is_kept
- Unrelated sidecars say nothing. Test: tests/test_generated_media.py::test_another_programs_sidecar_does_not_mark_or_block_an_upload
- A copy of a generated file that was cut, resized or converted is not clean while the original or its record lies beside
  it. Test: tests/test_generated_media.py::test_a_changed_copy_beside_its_original_is_not_clean
- Looking never fails the stage that asks. Test: tests/test_generated_media.py::test_a_damaged_file_never_ends_a_run
"""

from __future__ import annotations

import hashlib
import json
import os
import re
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
OUTPUT = re.compile(r"(master|(short|thumbnail)_\d+)(\.part)*\.\w+")  # what a run puts into ``out/``, finished or not
MUSIC = "it plays generated music, and video sites do not agree on whether that counts"
# Stages whose overlays Rushes draws itself, or that show a recording that is looked at on its own (the camera).
DRAWN = frozenset({"graphics", "chapterstrip", "captions", "spokentype", "camoverlay", "layout"})
_COUNTS = {
    "image": "picture",
    "video-clip": "clip",
    "video_clip": "clip",
    "voice": "voice",
    "music": "music",
    "sfx": "",
    "backdrop": "",
}


@dataclass
class Facts:
    """``found``: what it is (one of `KINDS`) by the thing itself, so one clip shown twice counts once. ``unsure``: why
    nobody can say."""

    found: dict[str, str] = field(default_factory=dict)
    unsure: list[str] = field(default_factory=list)

    def __iadd__(self, other: Facts) -> Facts:
        self.found |= other.found
        self.unsure += [why for why in other.unsure if why not in self.unsure]
        return self

    @property
    def generated(self) -> bool | None:
        """True, False, or None when nobody can say."""
        return True if self.found else None if self.unsure else False

    def record(self, file: Path) -> dict[str, Any]:
        """What the finished ``file`` keeps of it; its size tells later whether it is still this file."""
        return {"found": list(self.found.values()), "unsure": self.unsure, "bytes": Path(file).stat().st_size}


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


def _sidecar(path: Path) -> dict | None:
    """A Rushes record, even if damaged. Neither a media file's name nor a 'generated' key identifies one."""
    from .cache import read_text_shared  # noqa: PLC0415

    try:
        doc = json.loads(read_text_shared(path, encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        # A truncated record may still say whose it is. Never take an answer from it.
        text = e.doc if isinstance(e, json.JSONDecodeError) else e.object.decode("utf-8", errors="replace")
        doc = dict(re.findall(r'"(schema|capability)"\s*:\s*"([^"]+)"', text))
    except (ValueError, RecursionError):
        doc = None
    except OSError:
        return {}  # could not check it
    if path.name == "voiceover.json":
        if not isinstance(doc, dict) or not doc:
            return {}  # a damaged narration record
        if "schema" not in doc and "generated" in doc:  # older narrations have just the answer
            return doc
        return doc if str(doc.get("schema")).startswith("rushes.voiceover/") else None
    if isinstance(doc, dict):
        if str(doc.get("schema")).startswith("rushes.generated-asset/"):
            return doc
        if "schema" not in doc and str(doc.get("capability")) in _COUNTS:
            return doc
    return None


def _records(folder: Path) -> tuple[_Record, ...]:
    """Every generated file that ``folder`` has a record of, whether the file is still there or not."""
    files = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if not entry.name.endswith(".json") or entry.name.startswith("._"):
                continue
            try:
                stat = entry.stat()
            except OSError:
                continue  # a link that leads nowhere
            files.append((entry.name, stat.st_size, stat.st_mtime_ns, stat.st_ino))
    return _read_records(folder, folder.stat().st_mtime_ns, tuple(sorted(files)))


@lru_cache(maxsize=8)
def _read_records(folder: Path, _mtime_ns: int, notes: tuple[tuple[str, int, int, int], ...]) -> tuple[_Record, ...]:
    """Cache whole folders, even with thousands of transcripts. The folder time catches a renamed montage,
    the individual file times catch records edited in place."""
    out = []
    for name, size, *_ in notes:
        path = folder / name
        named = path.name == "voiceover.json"
        file = path.with_suffix("")  # talk.wav.json -> talk.wav
        if not named and not _class(file):
            if (left := _left_manifest(path, size)) is not None:
                out.append(left)
            continue
        doc = _sidecar(path)
        if doc is None or doc.get("generated") is False:
            continue
        if named:
            kind = "voice" if doc.get("generated") is True else UNKNOWN
            files = doc.get("files") or {}
            under = [k for k in doc.get("under") or [] if isinstance(k, str)]
            out.append(_entry(files.get("screen.mkv"), "+".join([kind, *under]), folder / "screen.mkv", True))
            out.append(_entry(files.get("narration.wav"), kind, folder / "narration.wav", True))
        elif doc.get("generated") is True:
            out.append(_entry(doc, _kind_of(doc, file), file))
        else:
            out.append(_Record(UNKNOWN, file))
    return tuple(out)


def _left_manifest(path: Path, size: int) -> _Record | None:
    """The manifest of a montage from before the mark inside it, whose file has another name now or is gone."""
    try:
        doc = jload(path) if size < 1 << 22 else None
    except (OSError, ValueError, RecursionError):
        return None  # another program's file
    if not isinstance(doc, dict) or not {"clip", "steps", "gates"} <= doc.keys() or isinstance(doc.get("generated"), dict):
        return None
    film = path.with_name(file_name(doc["clip"]) or "a montage.mp4")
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
                    named = said.splitlines()[0].removeprefix(f"{MARK}: ").split("+")
                    return "+".join(k if k in (*KINDS, "music") else UNKNOWN for k in named)
            if path.suffix.lower() == ".mp4":
                from .generate import _labelled  # noqa: PLC0415

                if any(k.lower() == "xmp" for k in info.get("format", {}).get("tags", {})) or _labelled(path):
                    return UNKNOWN  # Rushes leaves these files untouched
    except Exception:  # noqa: BLE001 - a file that does not open says nothing; the stage that uses it reports it
        return None
    return None


def _candidate_hash(record: _Record, size: int) -> str | None:
    """The hash to compare against, only for a possible byte-for-byte copy."""
    if record.file.is_file():
        return sha256_of(record.file) if record.file.stat().st_size == size else None
    return record.sha if record.size in (None, size) else None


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
    if (kind := _class(path)) in ("video", "still") and made.is_file():
        try:
            doc = jload(made)
        except json.JSONDecodeError as e:  # a damaged montage manifest still names its clip
            if kind == "video" and e.doc.lstrip("{ \r\n\t").startswith('"clip"'):
                return Facts(unsure=[f"{made.name} cannot be read"])
            doc = None
        except (ValueError, RecursionError):
            doc = None
        listed = isinstance(doc, dict) and doc.get("sources_shown") is not None  # a reel, or a copy of a run's output
        if isinstance(doc, dict) and ({"clip", "steps", "gates"} <= doc.keys() or (listed and "generated" in doc)):
            return from_record(doc.get("generated"), path)
    if path.parent.name != "out":
        return None
    if not (path.parent / "master.json").is_file():  # a run that was stopped, or its video is not made yet
        ours = OUTPUT.fullmatch(path.name) and (path.parent.parent / "work").is_dir()
        if not ours:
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


def finished(path: Path) -> Facts | None:
    """What the record of a file says that Rushes finished (`_finished`); None for any other file. Never fails."""
    found: list[Facts | None] = []
    said = safely(lambda: found.append(_finished(Path(path))) or Facts())
    return found[0] if found else said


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
    out = Facts({f"{file}#{n}": k for n, k in enumerate(doc["found"]) if k in KINDS}, [str(why) for why in doc["unsure"]])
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
        return Facts(kept, [why for why in made.unsure if heard or why != MUSIC])
    return beside(file, name, shown=shown, heard=heard, filmed=filmed)


def beside(file: Path, name: str = "", *, shown: bool = True, heard: bool = False, filmed: bool = False) -> Facts:
    """What the records in the file's own folder and the mark inside it say of it (it is there)."""
    name = name or file.name
    home = file.resolve()  # a link in the take: the record lies beside the file itself
    records = _records(file.parent) + (_records(home.parent) if home.parent != file.parent.resolve() else ())
    for r in records:
        if r.file.name == file.name or r.file == home:
            counts = _counted(r.kind, name, shown, heard)
            if counts.found and r.sha and r.sha != sha256_of(file):  # another file now; made from that one, perhaps
                return Facts(unsure=[f"{name} was changed after it was generated"])
            return counts
    kind = _marked(file)
    out = _counted(kind, name, shown, heard) if kind is not None else Facts()
    if kind not in (None, UNKNOWN):
        return out
    size, digest = file.stat().st_size, None
    for r in records:
        counts = _counted(r.kind, name, shown, heard)
        if counts.generated is False:
            continue
        if other := _candidate_hash(r, size):
            digest = digest or sha256_of(file)  # once, however many records could match
            if digest == other:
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
        return Facts({name: _kind_of(span["generated"], Path("clip.mp4"))})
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
            made = look(f)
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
