"""Layer-1 contract of the timeline family (DESIGN 8.3): the OpenTimelineIO export is built and written as
components/registry.yaml states."""

from __future__ import annotations

import sys
import types

import pytest

from rushes import contracts
from rushes.stages.cut import write_otio

CONTRACT = contracts.invocation("opentimelineio")
FPS = 30.0
PIECES = [{"src0": 1.0, "src1": 3.0, "f0": 0}, {"src0": 5.0, "src1": 6.0, "f0": 75}]
INTRO = {"place": "after_hook", "at_frame": 60, "frames": 15}


class Node:
    """Stands in for any OpenTimelineIO object: keeps what it was made with."""

    def __init__(self, what, /, *args, **kw):
        self.what, self.args, self.kw, self.children = what, args, kw, []
        self.tracks = self

    def append(self, item):
        self.children.append(item)


@pytest.fixture
def written(monkeypatch, tmp_path):
    """Runs write_otio with a recorder in place of the library; returns (timeline, path, adapter keywords)."""
    seen: list = []
    make = lambda what: lambda *a, **kw: Node(what, *a, **kw)  # noqa: E731
    schema = types.SimpleNamespace(**{k: make(k) for k in ("Timeline", "Track", "Gap", "Clip", "ExternalReference")})
    otio = types.SimpleNamespace(
        schema=schema,
        opentime=types.SimpleNamespace(RationalTime=lambda v, r: (v, r), TimeRange=lambda s, d: (s, d)),
        adapters=types.SimpleNamespace(write_to_file=lambda tl, path, **kw: seen.append((tl, path, kw))),
    )
    monkeypatch.setitem(sys.modules, "opentimelineio", otio)
    assert write_otio(PIECES, FPS, "/take/main.mp4", tmp_path / "timeline.otio", INTRO, "/take/sting.mp4", 0.5)
    (call,) = seen
    return call


def clips(timeline) -> list[tuple]:
    (track,) = timeline.children
    out = []
    for item in track.children:
        media = item.kw.get("media_reference")
        out.append((item.what, media.kw["target_url"] if media else None, item.kw["source_range"]))
    return out


def span(start: float, length: float) -> tuple:
    return ((start * FPS, FPS), (length * FPS, FPS))


def test_the_export_honours_the_contract(written):
    timeline, path, kwargs = written
    assert contracts.kwarg_mismatches(timeline.kw, CONTRACT["timeline"]) == []
    (track,) = timeline.children
    assert track.kw == CONTRACT["track"]  # no kind: the schema's default is a video track
    assert path.endswith(CONTRACT["suffix"]) and kwargs == {}
    # the held lead-in, then each piece in source time; the sting sits where the edit puts it
    assert clips(timeline) == [
        ("Gap", None, span(0, 0.5)),
        ("Clip", "/take/main.mp4", span(1.0, 2.0)),
        ("Clip", "/take/sting.mp4", span(0, 15 / FPS)),
        ("Clip", "/take/main.mp4", span(5.0, 1.0)),
    ]


@pytest.mark.parametrize("key", ["timeline", "track"])
def test_a_mutated_name_fails_the_contract(written, key):
    timeline = written[0]
    got = timeline.kw if key == "timeline" else timeline.children[0].kw
    assert contracts.kwarg_mismatches({}, CONTRACT[key]) and contracts.kwarg_mismatches(got | {"name": "x"}, CONTRACT[key])


def test_the_real_library_accepts_the_call(tmp_path):
    """Skipped where the optional package is absent; otherwise the file is written and read back."""
    otio = pytest.importorskip("opentimelineio")
    path = tmp_path / "timeline.otio"
    assert write_otio(PIECES, FPS, "/take/main.mp4", path, INTRO, "/take/sting.mp4", 0.5)
    timeline = otio.adapters.read_from_file(str(path))
    (track,) = timeline.tracks
    assert track.kind == otio.schema.TrackKind.Video
    assert [item.source_range.duration.value for item in track] == [15.0, 60.0, 15.0, 30.0]
