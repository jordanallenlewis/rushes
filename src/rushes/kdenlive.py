"""Kdenlive's MLT project. Its OTIO importer drops volume automation, track visibility and caption text.

Invariants:
- Playlists have inclusive source out points. Hidden pictures and music levels survive import.
  Test: tests/test_nle_export.py::test_kdenlive_project
"""

from __future__ import annotations

import json
import math
import uuid
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from .media import fps_rational
from .nle import Clip, Layered, _levels


def _prop(el: ET.Element, name: str, value: object) -> None:
    ET.SubElement(el, "property", name=name).text = str(value)


def _volume(entry: ET.Element, c: Clip) -> None:
    if not (c.volume or c.gain_db or c.fade_in or c.fade_out):
        return
    fx = ET.SubElement(entry, "filter")
    _prop(fx, "mlt_service", "volume")
    _prop(fx, "kdenlive_id", "volume")
    keys = {min(f, c.frames - 1): 20 * math.log10(max(1e-5, gain)) for f, gain in _levels(c)}
    _prop(fx, "level", ";".join(f"{f}={v:.2f}" for f, v in keys.items()) or f"{c.gain_db:g}")


def write(z: ZipFile, tl: Layered, urls: dict[str, str]) -> None:
    """Each timeline track is a pair of playlists, the second reserved for Kdenlive's same-track transitions."""
    fps = fps_rational(tl.fps)
    root = ET.Element("mlt", LC_NUMERIC="C", producer="main_bin", version="7.30.0")
    ET.SubElement(
        root,
        "profile",
        description=f"{tl.width}x{tl.height} {tl.fps:g} FPS",
        colorspace="709",
        width=str(tl.width),
        height=str(tl.height),
        progressive="1",
        frame_rate_num=str(fps.numerator),
        frame_rate_den=str(fps.denominator),
        sample_aspect_num="1",
        sample_aspect_den="1",
        display_aspect_num=str(tl.width),
        display_aspect_den=str(tl.height),
    )
    end = str(tl.frames - 1)
    black = ET.SubElement(root, "producer", id="black", out=end)
    _prop(black, "resource", "black")
    _prop(black, "mlt_service", "color")
    _prop(black, "kdenlive:playlistid", "black_track")
    ids = {m: str(i) for i, m in enumerate(urls, 4)}
    for m, uid in ids.items():
        chain = ET.SubElement(root, "chain", id=f"clip{uid}")
        _prop(chain, "resource", urls[m])
        _prop(chain, "mlt_service", "avformat")
        _prop(chain, "kdenlive:id", uid)
        _prop(chain, "kdenlive:folderid", -1)

    audio = [t for t in tl.tracks if t.kind == "audio"]
    tracks = [*reversed(audio), *(t for t in tl.tracks if t.kind == "video")]
    for i, t in enumerate(tracks, 1):
        playlist = ET.SubElement(root, "playlist", id=f"lane{i}")
        at = 0
        for c in t.clips:
            if not c.media:
                continue
            if c.start > at:
                ET.SubElement(playlist, "blank", length=str(c.start - at))
            span = {"in": str(c.src_in), "out": str(c.src_in + c.frames - 1)}
            entry = ET.SubElement(playlist, "entry", {"producer": f"clip{ids[c.media]}", **span})
            _prop(entry, "kdenlive:id", ids[c.media])
            if t.kind == "audio":
                _volume(entry, c)
            at = c.end
        ET.SubElement(root, "playlist", id=f"mix{i}")
        track = ET.SubElement(root, "tractor", id=f"track{i}")
        _prop(track, "kdenlive:track_name", t.name)
        if t.kind == "audio":
            _prop(track, "kdenlive:audio_track", 1)
        for name in ("lane", "mix"):
            hide = "video" if t.kind == "audio" else "audio"
            ET.SubElement(track, "track", producer=f"{name}{i}", hide=hide if t.enabled else "both")

    seq = "{" + str(uuid.uuid5(uuid.NAMESPACE_URL, str(list(urls.values())))) + "}"
    timeline = ET.SubElement(root, "tractor", id=seq, out=end)
    _prop(timeline, "kdenlive:uuid", seq)
    _prop(timeline, "kdenlive:control_uuid", seq)
    _prop(timeline, "kdenlive:clipname", "Rushes")
    _prop(timeline, "kdenlive:producer_type", 17)
    _prop(timeline, "kdenlive:id", 3)
    _prop(timeline, "kdenlive:folderid", 2)
    _prop(timeline, "kdenlive:maxduration", tl.frames)
    _prop(timeline, "kdenlive:sequenceproperties.activeTrack", len(audio))
    if tl.captions:
        import pysubs2  # noqa: PLC0415

        # Kdenlive looks beside the project for its sequence's editable subtitle document.
        name = f"timeline.kdenlive{seq}.ass"
        cues = pysubs2.load(str(tl.captions))
        cues.info.update(PlayResX=str(tl.width), PlayResY=str(tl.height))
        z.writestr(name, cues.to_string("ass"))
        _prop(timeline, "kdenlive:sequenceproperties.subtitlesList", json.dumps([{"file": name, "id": 0, "name": "Captions"}]))
    ET.SubElement(timeline, "track", producer="black")
    for i in range(1, len(tracks) + 1):
        ET.SubElement(timeline, "track", producer=f"track{i}")
    for i, t in enumerate(tracks, 1):
        tr = ET.SubElement(timeline, "transition")
        _prop(tr, "a_track", 0)
        _prop(tr, "b_track", i)
        _prop(tr, "mlt_service", "mix" if t.kind == "audio" else "qtblend")
        _prop(tr, "internal_added", 237)
        _prop(tr, "always_active", 1)
        if t.kind == "audio":
            _prop(tr, "sum", 1)
    if tl.captions:
        subtitles = ET.SubElement(timeline, "filter")
        _prop(subtitles, "mlt_service", "avfilter.subtitles")
        _prop(subtitles, "av.alpha", 1)
        _prop(subtitles, "internal_added", 237)
        _prop(subtitles, "av.filename", name)
    bin_ = ET.SubElement(root, "playlist", id="main_bin")
    _prop(bin_, "kdenlive:folder.-1.2", "Sequences")
    _prop(bin_, "kdenlive:sequenceFolder", 2)
    _prop(bin_, "kdenlive:docproperties.version", "1.1")
    _prop(bin_, "kdenlive:docproperties.profile", f"rushes-{tl.width}x{tl.height}-{tl.fps:g}")
    _prop(bin_, "kdenlive:docproperties.activetimeline", seq)
    _prop(bin_, "xml_retain", 1)
    ET.SubElement(bin_, "entry", producer=seq)
    for uid in ids.values():
        ET.SubElement(bin_, "entry", producer=f"clip{uid}")
    main = ET.SubElement(root, "tractor", id="main", out=end)
    _prop(main, "kdenlive:projectTractor", 1)
    ET.SubElement(main, "track", producer=seq, out=end)
    z.writestr("timeline.kdenlive", ET.tostring(root, encoding="utf-8", xml_declaration=True))
