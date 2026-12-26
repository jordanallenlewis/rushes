"""What else is in an MP4 besides its picture, its sound and its signed content credentials.

A generated clip that is signed can only stay signed when no byte of it changes (`rushes.generate._normalise_media`), and a
file that somebody else wrote may only stay as it is when nothing else in it reaches the steps that open it later. `besides`
answers whether both go together. It knows the parts such a file is made of, and everything it does not know counts as
something else. It does not check the signature: that says who made the clip, not that opening it is safe.

Two places can still hold more than they should, and no step reads either: the credentials themselves, whose text is not read
or checked, and bytes that no picture uses inside a block of picture data or inside another part it knows.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import BinaryIO

from ..media import probe

CONTENT = bytes.fromhex("d8fec3d61b0e483c92975828877ec481")  # the box in an MP4 that holds signed content credentials
_SAMPLES = "sgpd sbgp sdtp"
# which parts may lie in which; "" is the file itself
PARTS = {
    parent: {p.encode("latin-1").ljust(4) for p in parts.split()}
    for parent, parts in {
        "": "ftyp styp free skip wide mdat moov moof mfra sidx uuid",
        "moov": "mvhd iods trak mvex udta free",
        "trak": "tkhd edts mdia free",
        "edts": "elst",
        "mdia": "mdhd hdlr minf",
        "minf": "vmhd smhd hdlr dinf stbl",
        "dinf": "dref",
        "dref": "url",
        "stbl": f"stsd stts ctts cslg stss stps stsc stsz stz2 stco co64 {_SAMPLES}",
        "mvex": "mehd trex",
        "moof": "mfhd traf",
        "traf": f"tfhd tfdt trun {_SAMPLES}",
        "mfra": "tfra mfro",
        "udta": "meta",
        "meta": "hdlr ilst free",
        "ilst": "\xa9too",
    }.items()
}
FIRST = {"dref": 8, "meta": 4}  # what stands before the parts inside
MOST = 100_000  # parts; a clip of ten minutes has a few thousand
# what the program that wrote the file leaves in every one: its name, a date, letters for the kind of file. A long text, an
# address or a link is somebody's own
USUAL = {"major_brand", "minor_version", "compatible_brands", "creation_time", "language", "handler_name", "vendor_id", "encoder"}
DATED = r"(?: Created on: \d\d/\d\d/\d{4}\.)?"  # some services write it behind their name
SHORT_NAME = re.compile(
    rf"[\x00-\x1f]?[A-Za-z0-9 ._,+()\[\]-]{{0,48}}{DATED}|[A-Za-z0-9]{{0,80}}|\d{{4}}-\d\d-\d\dT[\d:.]{{8,15}}Z"
)
BRANDS = re.compile(rb"[A-Za-z0-9 ]{0,160}")  # the kinds of file it says it is, four letters each
UNREADABLE = "a part that cannot be read"


def besides(path: Path, options: tuple[str, ...]) -> str:
    """What else is in ``path``, in a few plain words; empty when there is nothing. ``options``: how ffprobe may open it. A
    file that does not open at all has nothing in it for anybody: the check of every clip refuses it (`_media_ok`)."""
    try:
        info = probe(path, *options, "-show_chapters")
    except Exception:  # noqa: BLE001 - ffprobe says no in many ways
        return ""
    kinds = []
    for s in info.get("streams") or []:
        cover = (s.get("disposition") or {}).get("attached_pic")
        kinds.append("cover" if cover else s.get("codec_type"))
    if sorted(map(str, kinds)) not in (["video"], ["audio", "video"]) or info.get("chapters"):
        return "more than one picture and one sound"
    for part in (info.get("format") or {}, *(info.get("streams") or [])):
        for key, value in (part.get("tags") or {}).items():
            if key not in USUAL or not SHORT_NAME.fullmatch(str(value)):
                return "a note"
    with path.open("rb") as f:
        return _parts(f, "", 0, path.stat().st_size, Counter())


def _parts(f: BinaryIO, parent: str, at: int, end: int, seen: Counter[bytes]) -> str:
    while at < end:
        f.seek(at)
        head = f.read(8)
        size, kind, inside = int.from_bytes(head[:4], "big"), head[4:], at + 8
        if size == 1:
            size, inside = int.from_bytes(f.read(8), "big"), at + 16
        elif size == 0 and not parent:
            size = end - at  # the last one, up to the end of the file
        seen[kind] += 1
        if len(head) < 8 or size < inside - at or at + size > end or seen.total() > MOST:
            return UNREADABLE
        named = size <= 4096 and BRANDS.fullmatch(f.read(size - 8)[8:]) if kind in (b"ftyp", b"styp") else at > 0
        if not named or (at == 0 and kind != b"ftyp"):
            return UNREADABLE  # it could be taken for a file of another kind, such as a play list
        if seen[b"uuid"] > 1 or seen[b"mdat"] > max(1, min(seen[b"moof"], seen[b"traf"])):
            return "a second block of data"  # a clip in pieces has one for each
        if kind not in PARTS[parent] or (kind == b"uuid" and f.read(16) != CONTENT):
            return "a part that Rushes does not know"
        if kind in (b"free", b"skip", b"wide") and _written(f, inside, at + size):
            return "a note in an empty place"
        if kind == b"url " and (size != 12 or f.read(4) != b"\0\0\0\1"):
            return "a link to another file"
        name = kind.decode("latin-1")
        if name in PARTS and (found := _parts(f, name, inside + FIRST.get(name, 0), at + size, seen)):
            return found
        at += size
    return "" if at == end else UNREADABLE


def _written(f: BinaryIO, at: int, end: int) -> bool:
    f.seek(at)
    while at < end and (chunk := f.read(min(1 << 20, end - at))):
        if chunk.count(0) != len(chunk):
            return True
        at += len(chunk)
    return False
