"""One recording per line (#904): spoken once, joined without a new encode, and any of them replaced alone."""

import json

import numpy as np
import pytest
import soundfile as sf

from rushes import made_facts, profiles
from rushes.contract import RushesError
from rushes.idea import script, speak
from rushes.media import audio_streams, count_frames, probe, video_stream
from tests.idea_help import ctx_of, profile, said

LINES = ["The village sleeps.", "One window is lit, and it smells of bread.", "Then the sun comes up."]


@pytest.fixture
def made(tmp_path):
    take = tmp_path / "take"
    take.mkdir()

    def build(voice=True, lines=LINES, **values):
        ctx = ctx_of(take, profile(tmp_path, voice=voice, **values))
        doc = (
            script.load(take)
            if script.there(take)
            else script.save(take, script.numbered(script.new("Bread", lines=[{"say": ln} for ln in lines])))
        )
        return ctx, doc, speak.make(ctx, doc)

    build.take, build.tmp = take, tmp_path
    return build


def stamps(take):
    return {p.name: p.stat().st_mtime_ns for p in take.glob("line-*.mov")}


def test_every_line_is_a_recording_with_its_words(made):
    ctx, doc, got = made()
    assert [r["file"] for r in got["lines"]] == ["line-0100.mov", "line-0200.mov", "line-0300.mov"] and got["voice"] == "cli:test"
    for r in got["lines"]:
        f = made.take / r["file"]
        pr = probe(f)
        frames = count_frames(f)
        assert frames == round(r["seconds"] * 30) and len(audio_streams(pr)) == 1
        assert abs(float(audio_streams(pr)[0]["duration"]) - frames / 30) < 0.002  # sound and picture end together
        assert (video_stream(pr)["width"], video_stream(pr)["height"]) == (640, 360)
        assert r["say"] in f.with_suffix(".srt").read_text(encoding="utf-8")
        assert made_facts.look(f, heard=True).found and "voice" in made_facts.look(f, heard=True).found.values()
    joined = (made.take / "transcript.srt").read_text(encoding="utf-8")
    assert [joined.index(ln) for ln in LINES] == sorted(joined.index(ln) for ln in LINES)
    first = got["lines"][0]["seconds"]
    starts = json.loads((speak.folder(made.take) / "starts.json").read_text())
    assert starts["line-0200.mov"] == pytest.approx(first, abs=1e-3)


def test_all_lines_have_one_format_and_are_joined_as_they_are(made):
    from rushes.stages.ingest import _format_of

    made()
    formats = [_format_of(probe(p)) for p in sorted(made.take.glob("line-*.mov"))]
    assert formats[0] == formats[1] == formats[2]


def test_only_the_changed_line_is_spoken_again(made):
    ctx, doc, _ = made()
    before = stamps(made.take)
    assert said(made.tmp) and sorted(said(made.tmp)) == sorted(LINES)
    script.change(doc, [{"do": "say", "line": 2, "text": "One window is lit."}])
    script.save(made.take, doc)
    assert not speak.current(ctx, doc)
    _, _, got = made()
    after = stamps(made.take)
    assert got["made"] == ["line-0200.mov"] and [n for n in before if before[n] != after[n]] == ["line-0200.mov"]
    assert sorted(said(made.tmp)) == sorted([*LINES, "One window is lit."])
    assert speak.current(ctx, doc)
    assert made()[2]["made"] == []  # and nothing at all the next time


def test_a_line_that_goes_takes_its_files_along(made):
    _, doc, _ = made()
    script.change(doc, [{"do": "remove", "line": 1}])
    script.save(made.take, doc)
    assert made()[2]["removed"] == ["line-0100.mov"]
    assert not list(made.take.glob("line-0100*"))


def test_a_file_of_the_person_stays(made):
    _, doc, _ = made()
    theirs = made.take / "line-0200.mov"
    theirs.write_bytes((made.take / "line-0100.mov").read_bytes())
    mark = theirs.read_bytes()
    _, _, got = made()
    assert theirs.read_bytes() == mark and got["made"] == [] and "by hand" in got["notices"][0]
    assert [r["by"] for r in got["lines"]] == ["voice", "person", "voice"]
    script.change(doc, [{"do": "remove", "line": 2}])
    script.save(made.take, doc)
    made()
    assert (made.take / "kept-line-0200.mov").read_bytes() == mark


def test_a_line_that_fails_stops(made):
    with pytest.raises(RushesError) as e:
        made(lines=["All is well.", "This CANNOT be said."])
    assert e.value.kind == "engine_unavailable" and "CANNOT" in e.value.message
    assert not list(made.take.glob("line-*"))


def test_no_voice_is_a_silent_film(made):
    _, _, got = made(voice=False)
    assert got["voice"] == "" and "silent" in got["notices"][0]
    y, _ = sf.read(str(_wav(made)))
    assert not y.any() and got["lines"][1]["seconds"] > got["lines"][0]["seconds"]
    assert not made_facts.look(made.take / "line-0100.mov", heard=True).found


def _wav(made):
    from rushes.util import run

    out = made.tmp / "a.wav"
    run(["ffmpeg", "-v", "error", "-y", "-i", made.take / "line-0100.mov", "-map", "0:a:0", out])
    return out


def test_your_own_recording_of_a_line(made):
    _, doc, _ = made()
    mine = made.tmp / "me.wav"
    sf.write(str(mine), (0.2 * np.sin(np.arange(2 * 44100) * 0.03)).astype(np.float32), 44100)
    own = lambda line, file: speak.own_recording(made.take, line, file)  # noqa: E731
    script.change(doc, [{"do": "record", "line": 3, "file": str(mine)}], own)
    script.save(made.take, doc)
    _, _, got = made()
    assert got["made"] == ["line-0300.mov"] and got["lines"][2]["by"] == "person"
    assert not made_facts.look(made.take / "line-0300.mov", heard=True).found  # a person's voice is no made one
    mine.unlink()  # the project has its own copy
    assert made()[2]["made"] == []
    script.change(doc, [{"do": "speak", "line": 3}])
    script.save(made.take, doc)
    assert made()[2]["lines"][2]["by"] == "voice"


def test_a_lost_recording_stops_the_other_lines_before_speech(made, monkeypatch):
    doc = script.new("Bread", lines=[{"say": text} for text in LINES])
    doc["lines"][-1]["record"] = "own-0300-0123abcd.wav"
    script.save(made.take, doc)
    monkeypatch.setattr(speak.generate, "voice_ready", lambda ctx: pytest.fail("The voice was asked too soon"))
    with pytest.raises(RushesError, match="own-0300-0123abcd.wav"):
        made()


def test_a_film_of_your_own_keeps_its_picture(made):
    from rushes.util import run

    _, doc, _ = made()
    film = made.tmp / "me.mp4"
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=320x240:r=25:d=2",
            "-i",
            _wav(made),
            "-shortest",
            film,
        ]
    )
    script.change(doc, [{"do": "record", "line": 1, "file": str(film)}], lambda ln, f: speak.own_recording(made.take, ln, f))
    script.save(made.take, doc)
    made()
    out = made.tmp / "f.png"
    run(["ffmpeg", "-v", "error", "-y", "-i", made.take / "line-0100.mov", "-frames:v", "1", out])
    from PIL import Image

    r, g, b = Image.open(out).convert("RGB").getpixel((320, 180))
    assert r > 200 and g < 40 and b < 40 and Image.open(out).size == (640, 360)
    assert script.filmed(doc["lines"][0])


def test_own_recordings_that_are_none(made, tmp_path):
    (tmp_path / "x.txt").write_text("x")
    for name in ("x.txt", "gone.wav"):
        with pytest.raises(RushesError):
            speak.own_recording(made.take, {"n": 100}, str(tmp_path / name))


def test_two_silent_lines_are_two_recordings(made):
    """The storyboard keeps what it knows of a file under its content: one line showed the words of the other."""
    from rushes.cache import rush_hash

    made(voice=False, lines=["Rain falls down.", "It fills up.", "The end is near."])  # the last one is longer anyway
    a, b = (rush_hash(made.take / f"line-0{n}00.mov", made.tmp / "memo.json") for n in (1, 2))
    assert a != b


def test_every_line_has_room_to_rest(made):
    """The film ended while its last drawing was still being drawn. Any line can become the last one, so all have the room,
    and a line that is added leaves the others as they are."""
    _, doc, got = made(lines=["Rain falls down.", "Rain falls here."])
    room = profiles.load("idea").get("cut.tail")
    rows = speak.Ledger(made.take).rows
    assert len(rows) == 2 and all(r["seconds"] - r["span"][1] >= room for r in rows.values())
    script.change(doc, [{"do": "add", "text": "Rain falls there."}])
    script.save(made.take, doc)
    assert made()[2]["made"] == ["line-0300.mov"]
