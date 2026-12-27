"""The layered timeline export (rushes#414): every decision on its own track, frame-exact in master time, written as
OpenTimelineIO JSON and Final Cut Pro 7 XML, packed in a zip with relative media paths."""

from __future__ import annotations

import json
import subprocess
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
import pytest
import soundfile as sf

from rushes import nle, overlays
from rushes.artifacts import write_artifact

FPS = 30.0
LEAD = 0.5  # held lead-in picture: master time = edit time + 15 frames
OFF = round(LEAD * FPS)


def _run(ctx_factory, profile="t", **over):
    ctx = ctx_factory(
        **({"render.export_timeline": "layered", "sound.library": "", "render.width": 320, "render.height": 180} | over)
    )
    ctx.outdir = ctx.outdir.with_name(profile)
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx.o("x").parent.mkdir(parents=True, exist_ok=True)
    src = ctx.take / "take.mp4"
    src.write_bytes(b"not really a video")
    write_artifact(
        ctx.w("ingest.json"), "ingest", {"main": str(src), "duration": 44.0, "width": 1920, "height": 1080, "fps": FPS}
    )
    pieces = [
        {"rush": "main", "src0": 1.0, "src1": 21.0, "out0": 0.0, "out1": 20.0, "f0": 0, "f1": 600, "sids": [0]},
        {"rush": "main", "src0": 24.0, "src1": 44.0, "out0": 20.0, "out1": 40.0, "f0": 600, "f1": 1200, "sids": [1]},
    ]
    edl = {"engine": "words", "fps": FPS, "out_fps": FPS, "source": str(src), "pieces": pieces, "runtime": 40.0}
    edl |= {"source_duration": 44.0, "cut_sentences": [], "kept_sentences": [0, 1], "chapters": [], "reject": []}
    write_artifact(ctx.w("edl.json"), "edl", edl | {"warnings": [], "lead_pad_s": LEAD, "master_offset_s": LEAD})
    clips = ctx.w("clips")
    clips.mkdir()
    for owner, oid, kind, a, b, box, fade in (
        ("broll", "broll-0001", "broll", 5.0, 9.0, (0, 0, 1, 1), (0.5, 0.5)),
        ("broll", "broll-0002", "broll", 8.0, 12.0, (0, 0, 1, 1), None),  # overlaps the first: a second B-roll track
        ("graphics", "gfx-001", "graphic", 2.0, 5.0, (0.05, 0.7, 0.4, 0.2), (0.2, 0.0)),
    ):
        f = clips / f"{oid}.mov"
        f.write_bytes(oid.encode())
        ctx.stage = owner
        layer = "base" if owner == "broll" else None
        overlays.register(ctx, oid, kind, a, b, box, f, 10, layer=layer, fade=fade)
    ctx.stage = None
    ctx.o("captions.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,500\nHello there\n\n2\n00:00:03,000 --> 00:00:04,000\nsecond line\n"
    )
    sf.write(str(ctx.w("voice_bus.wav")), np.zeros((48000 * 40, 1), np.float32), 48000, subtype="FLOAT")
    music = {"runs": [{"track": "calm-pad", "t0": 0.0, "t1": 40.0, "gain_db": -20.0}]}
    music["fades"] = [{"kind": "in", "t0": 0.0, "t1": 1.0}, {"kind": "out", "t0": 38.0, "t1": 40.0}]
    audio = {"steps": [], "gates": {}, "pass": True, "sound": {"levels": {"music": music}}}
    write_artifact(ctx.w("audio.json"), "audio", audio)
    ev = {"id": "sfx:0123456789", "kind": "graphic", "t": 2.0, "ref": "gfx-001", "key": ["graphic", "main", 3000]}
    ev |= {"asset": "whoosh-soft", "gain_db": -18.0, "span": [1.9, 2.6]}
    sfx = {"style": "subtle", "cap": 1, "mix": "work/mix_sfx.wav", "events": [ev], "skipped": [], "assets": []}
    write_artifact(ctx.w("sfx.json"), "sfx", sfx)
    mv = {"id": "move:0000000001", "kind": "punch-in", "f0": 300, "f1": 360, "out0": 10.0, "out1": 12.0}
    mv |= {"scale0": 1.0, "scale1": 1.2, "centre": [[0.5, 0.5], [0.5, 0.4]], "ease": "ease-in-out", "reason": "test"}
    moves = {"style": "subtle", "over_headroom": "cap", "max_upscale": 0.0, "headroom": 1.5, "fps": FPS, "frames": 1200}
    write_artifact(ctx.w("moves.json"), "moves", moves | {"moves": [mv], "cuts": [], "warnings": []})
    return ctx


# what the plan above puts on each track: (start, frames) in master frames
PLAN = {
    "V1 cut": [(OFF, 600), (OFF + 600, 600)],
    "V2 B-roll": [(OFF + 150, 120)],
    "V2 B-roll 2": [(OFF + 240, 120)],
    "V4 graphics": [(OFF + 60, 90)],
    "Captions": [(30, 45), (90, 30)],
    "A1 voice": [(OFF, 1200)],
    "A3 SFX": [(OFF + 57, 21)],
}


def _spans(tl: nle.Layered) -> dict:
    return {t.name: [(c.start, c.frames) for c in t.clips] for t in tl.tracks}


def test_every_decision_family_on_its_own_track(ctx_factory):
    tl = nle.build(_run(ctx_factory))
    got = _spans(tl)
    for name, want in PLAN.items():
        assert got[name] == want, name
    music = next(t for t in tl.tracks if t.name == "A2 music")
    assert music.clips[0].start == OFF and sum(c.frames for c in music.clips) == 1200  # the bed, looped back to back
    assert music.clips[0].fade_in == 30 and music.clips[-1].fade_out == 60 and music.clips[0].gain_db == -20.0
    assert next(t for t in tl.tracks if t.name == "A3 SFX").clips[0].gain_db == -18.0
    v1 = tl.tracks[0].clips[0]
    assert v1.src_in == 30 and v1.media.endswith("take.mp4")
    keys = v1.keyframes
    assert keys[0] == (299, 1.0, 0.5, 0.5) and keys[-1] == (360, 1.0, 0.5, 0.5)  # at rest either side
    assert max(k[1] for k in keys) == pytest.approx(1.2) and any(k[3] == pytest.approx(0.4) for k in keys)
    gfx = next(t for t in tl.tracks if t.name == "V4 graphics").clips[0]
    assert gfx.fade_in == 6 and gfx.box == (0.05, 0.7, 0.4, 0.2)


def _otio_spans(doc: dict) -> dict:
    out = {}
    for tr in doc["tracks"]["children"]:
        at, spans = 0, []
        for it in tr["children"]:
            n = int(it["source_range"]["duration"]["value"])
            if it["OTIO_SCHEMA"].startswith("Clip"):
                spans.append((at, n))
            at += n
        out[tr["name"]] = spans
    return out


def test_otio_round_trip_matches_the_plan(ctx_factory):
    ctx = _run(ctx_factory)
    dst = nle.write_layered(ctx)
    assert dst == ctx.o(nle.LAYERED)
    doc = json.loads(dst.read_text())
    got = _otio_spans(doc)
    for name, want in PLAN.items():
        assert got[name] == want, name
    otio = pytest.importorskip("opentimelineio")  # the real reader, where it is installed
    tl = otio.adapters.read_from_file(str(dst))
    for tr in tl.tracks:
        clips = [c for c in tr if isinstance(c, otio.schema.Clip)]
        spans = [(round(tr.range_of_child(c).start_time.value), round(c.duration().value)) for c in clips]
        assert spans == _otio_spans(doc)[tr.name], tr.name
    assert [t.name for t in tl.tracks if t.kind == otio.schema.TrackKind.Audio][:2] == ["A1 voice", "A2 music"]


def test_layered_is_written_only_when_asked(ctx_factory):
    ctx = _run(ctx_factory, **{"render.export_timeline": True})
    ctx.o(nle.LAYERED).write_text("{}")  # an earlier layered export
    assert nle.write_layered(ctx) is None and not ctx.o(nle.LAYERED).exists()


def test_a_restricted_project_is_not_exported(ctx_factory, tmp_path):
    ctx = _run(ctx_factory)
    box = {"rush": "main", "t0": 2.0, "t1": 3.0, "x": 0, "y": 0, "w": 0.5, "h": 0.5}
    (ctx.take / "edits.json").write_text(json.dumps({"redact": [box]}))
    assert nle.write_layered(ctx) is None and not ctx.o(nle.LAYERED).exists()
    with pytest.raises(Exception, match="restricted"):
        nle.export_zip(ctx, "premiere", tmp_path / "x.zip")
    assert not (tmp_path / "x.zip").exists()


@pytest.mark.parametrize("fmt", ["premiere", "resolve"])
def test_premiere_zip_xmeml_with_relative_media_and_srt(ctx_factory, tmp_path, fmt):
    ctx = _run(ctx_factory)
    info = nle.export_zip(ctx, fmt, tmp_path / "p.zip")
    assert info["missing"] == [] and info["captions"]
    z = zipfile.ZipFile(tmp_path / "p.zip")
    names = set(z.namelist())
    assert {"timeline.xml", "captions.srt", "media/take.mp4", "media/voice_bus.wav", "media/whoosh-soft.flac"} <= names
    root = ET.fromstring(z.read("timeline.xml").split(b"\n", 2)[2])  # past the XML declaration and DOCTYPE
    assert root.tag == "xmeml" and root.get("version") == "5"
    seq = root.find("sequence")
    assert seq.findtext("rate/timebase") == "30" and seq.findtext("rate/ntsc") == "FALSE"
    vids = seq.findall("media/video/track")
    auds = seq.findall("media/audio/track")
    got = {
        t.findtext("name"): [
            (int(c.findtext("start")), int(c.findtext("end")) - int(c.findtext("start"))) for c in t.findall("clipitem")
        ]
        for t in vids + auds
    }
    for name, want in PLAN.items():
        if name != "Captions":  # Premiere takes captions from the SRT sidecar
            assert got[name] == want, name
    for t in vids + auds:
        for c in t.findall("clipitem"):
            url = c.findtext("file/pathurl")
            if url is not None:
                assert url in names, url  # every path is relative and inside the zip
    first = vids[0].find("clipitem")
    assert first.findtext("in") == "30" and first.findtext("out") == "630"
    motion = first.find("filter/effect[effectid='basic']")
    scale = motion.find("parameter[parameterid='scale']")
    assert len(scale.findall("keyframe")) > 3 and max(
        float(k.findtext("value")) for k in scale.findall("keyframe")
    ) == pytest.approx(120)
    gfx = next(t for t in vids if t.findtext("name") == "V4 graphics").find("clipitem")
    centre = gfx.find("filter/effect[effectid='basic']/parameter[parameterid='center']/value")
    assert float(centre.findtext("horiz")) == pytest.approx(-0.25) and float(centre.findtext("vert")) == pytest.approx(0.3)
    assert gfx.find("filter/effect[effectid='opacity']") is not None
    music = next(t for t in auds if t.findtext("name") == "A2 music").find("clipitem")
    lv = music.find("filter/effect[effectid='audiolevels']/parameter")
    assert float(lv.findtext("value")) == pytest.approx(0.1, abs=1e-4)  # -20 dB


def test_otio_zip_for_kdenlive(ctx_factory, tmp_path):
    ctx = _run(ctx_factory)
    nle.export_zip(ctx, "kdenlive", tmp_path / "r.zip")
    z = zipfile.ZipFile(tmp_path / "r.zip")
    doc = json.loads(z.read("timeline.otio"))
    urls = [
        it["media_references"]["DEFAULT_MEDIA"].get("target_url")
        for tr in doc["tracks"]["children"]
        for it in tr["children"]
        if it["OTIO_SCHEMA"].startswith("Clip")
    ]
    assert all(u is None or (u.startswith("media/") and u in z.namelist()) for u in urls)
    assert _otio_spans(doc)["A3 SFX"] == PLAN["A3 SFX"]


def test_cli_export_writes_the_zip(ctx_factory, tmp_path, capsys):
    from rushes.cli import main

    ctx = _run(ctx_factory)
    rc = main(["export", str(ctx.take), "--format", "premiere", "--out", str(ctx.outdir), "--json"])
    assert rc == 0
    env = json.loads(capsys.readouterr().out)
    assert env["ok"] and env["data"]["file"].endswith("timeline-premiere.zip")
    assert zipfile.ZipFile(ctx.o("timeline-premiere.zip")).read("timeline.xml").startswith(b"<?xml")


def test_layered_rekeys_the_render_only(ctx_factory):
    from rushes.pipeline import cache_key, load_stages

    stages = load_stages()
    ctx = _run(ctx_factory)
    keys = {}
    for value in (True, "layered"):
        ctx.profile.values["render.export_timeline"] = value
        keys[value] = cache_key(ctx, stages["cut"]), cache_key(ctx, stages["render"])
        ctx.profile.values["audio.duck_attack"] = 0.1
        assert (cache_key(ctx, stages["render"]) != keys[value][1]) == (value == "layered")
        del ctx.profile.values["audio.duck_attack"]
    assert keys[True][0] == keys["layered"][0]  # the cut, and so everything after it, stays
    assert keys[True][1] != keys["layered"][1]  # the render writes the layered file


def _fcpxml_spans(root: ET.Element, fps: float) -> dict:
    """Record frames of every clip per Rushes track (the ``timeline_track`` of its note): a spine item at its offset, a connected
    clip at its parent's offset plus its own offset in the parent's local time (counted from the parent's start)."""
    from fractions import Fraction

    def frames(v: str | None) -> int:
        n = Fraction((v or "0s").removesuffix("s")) * Fraction(fps)
        assert n.denominator == 1, v  # every time sits on a frame boundary
        return int(n)

    out: dict = {}

    def add(el: ET.Element, at: int) -> None:
        track = json.loads(el.findtext("note") or "{}").get("timeline_track")
        if track:
            out.setdefault(track, []).append((at, frames(el.get("duration"))))

    for item in root.find("library/event/project/sequence/spine"):
        at = frames(item.get("offset"))
        add(item, at)
        for child in item:
            if child.get("lane") is not None:
                add(child, at + frames(child.get("offset")) - frames(item.get("start")))
    return {k: sorted(v) for k, v in out.items()}


def test_fcp_zip_fcpxml_round_trip_with_relative_media(ctx_factory, tmp_path):
    ctx = _run(ctx_factory, **{"render.width": 1920, "render.height": 1080})
    info = nle.export_zip(ctx, "fcp", tmp_path / "f.zip")
    assert info["timeline"] == "timeline.fcpxml" and info["missing"] == []
    z = zipfile.ZipFile(tmp_path / "f.zip")
    names = set(z.namelist())
    assert {"timeline.fcpxml", "captions.srt", "media/take.mp4", "media/whoosh-soft.flac"} <= names
    root = ET.fromstring(z.read("timeline.fcpxml").split(b"\n", 2)[2])  # past the XML declaration and DOCTYPE
    assert root.tag == "fcpxml" and root.get("version") == "1.9"
    fmt = root.find("resources/format")
    assert (fmt.get("frameDuration"), fmt.get("width"), fmt.get("height")) == ("1/30s", "1920", "1080")
    for rep in root.iter("media-rep"):
        assert rep.get("src") in names, rep.get("src")  # every path is relative and inside the zip
    got = _fcpxml_spans(root, FPS)
    for name, want in PLAN.items():  # captions too: FCPXML has a caption element
        assert got[name] == want, name
    first = root.find("library/event/project/sequence/spine/asset-clip")
    assert first.get("start") == "1s" and first.get("srcEnable") == "video"  # the voice is A1's, not the camera's
    keys = first.findall("adjust-transform/param[@name='scale']/keyframeAnimation/keyframe")
    assert len(keys) > 3 and max(float(k.get("value").split()[0]) for k in keys) == pytest.approx(1.2)
    assert keys[0].get("time") == "329/30s"  # in the clip's own time: its start (30) plus the clip frame (299)
    pos = [k.get("value") for k in first.findall("adjust-transform/param[@name='position']/keyframeAnimation/keyframe")]
    assert any(float(p.split()[1]) == pytest.approx(-12.0) for p in pos)  # centre 0.4 at 1.2x: picture down 12 %, y up
    clips: dict = {}  # the first clip of each track
    for c in root.iter():
        if c.findtext("note"):
            clips.setdefault(json.loads(c.findtext("note"))["timeline_track"], c)
    gfx = clips["V4 graphics"]
    x, y = (float(v) for v in gfx.find("adjust-transform").get("position").split())
    assert x == pytest.approx(-0.25 * 1920 / 1080 * 100) and y == pytest.approx(-30.0)  # % of the frame height
    assert gfx.find("adjust-blend/param[@name='amount']/keyframeAnimation") is not None
    music = clips["A2 music"]
    vol = music.find("adjust-volume")
    assert vol.get("amount") == "-20dB" and vol.find("param/fadeIn").get("duration") == "1s"
    assert int(music.get("lane")) < 0 and music.get("audioRole") == "music"
    assert clips["A3 SFX"].get("audioRole") == "effects" and clips["A1 voice"].get("srcEnable") == "audio"
    cap = clips["Captions"]
    assert cap.tag == "caption" and "".join(cap.find("text").itertext()) == "Hello there"


def test_cli_export_offers_final_cut(ctx_factory, capsys):
    from rushes.cli import main

    ctx = _run(ctx_factory)
    assert main(["export", str(ctx.take), "--format", "fcp", "--out", str(ctx.outdir), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["file"].endswith("timeline-fcp.zip")
    from rushes import privacy

    assert "timeline-fcp.zip" in privacy.EXPORTS  # a restricted project removes it with the others


@pytest.mark.parametrize("fps", [29.97, 30.0])
@pytest.mark.parametrize("fmt", list(nle.FORMATS))
def test_finished_master_round_trip(ctx_factory, tmp_path, fps, fmt):
    from fractions import Fraction

    rate = Fraction(30000, 1001) if fps == 29.97 else Fraction(30)
    outro = tmp_path / "end.mov"
    outro.touch()
    ctx = _run(ctx_factory, **{"render.outro": str(outro), "render.width": 320, "render.height": 180})
    edl = json.loads(ctx.w("edl.json").read_text())
    edl.update(out_fps=fps, runtime=float(1200 / rate))
    write_artifact(ctx.w("edl.json"), "edl", edl)
    master = ctx.o("master.mp4")
    master.touch()
    frames = 17 + 1200 + 9 + 51
    write_artifact(
        ctx.o("master.json"),
        "master",
        {
            "file": str(master),
            "runtime": float(frames / rate),
            "frames": frames,
            "intro_frames": 17,
            "tail_pad_frames": 9,
        },
    )
    audio = json.loads(ctx.w("audio.json").read_text())
    music = audio["sound"]["levels"]["music"]
    music["runs"] = [{"track": "calm-pad", "t0": a, "t1": b} for a, b in [(0, 4), (3, 7)]]
    music["fades"] = [{"kind": "crossfade", "t0": 3, "t1": 4}]
    write_artifact(ctx.w("audio.json"), "audio", audio)
    info = nle.export_zip(ctx, fmt, tmp_path / "edit.zip")
    with zipfile.ZipFile(info["file"]) as z:
        data = z.read(info["timeline"])
        if fmt == "kdenlive":
            mlt = ET.fromstring(z.read("timeline.kdenlive"))
        assert b"media/master.mp4" in data and b"media/end.mov" in data
        assert str(tmp_path).encode() not in data
    expected = _spans(nle.build(ctx))
    expected["V6 styled captions"] = [(30, 90)]
    if fmt == "kdenlive":
        expected["V5 baked moves"] = [(317, 60)]
    assert expected["V1 cut"] == [(0, 17), (17, 600), (617, 600), (1217, 9), (1226, 51)]
    assert expected["A1 voice"] == [(17, 1200), (1226, 51)]
    assert expected["A2 music"] == [(17, 120)]
    assert expected["A2 music 2"] == [(107, 120)]
    assert info["frames"] == frames
    if fmt == "fcp":
        root = ET.fromstring(data)
        assert Fraction(root.find("resources/format").get("frameDuration")[:-1]) == 1 / rate
        got = _fcpxml_spans(root, rate)
    elif fmt in ("premiere", "resolve"):
        seq = ET.fromstring(data).find("sequence")
        assert seq.findtext("rate/ntsc") == ("TRUE" if fps == 29.97 else "FALSE")
        expected.pop("Captions")
        got = {
            t.findtext("name"): [
                (int(c.findtext("start")), int(c.findtext("end")) - int(c.findtext("start"))) for c in t.findall("clipitem")
            ]
            for t in seq.findall("media/*/track")
        }
    else:
        doc = json.loads(data)
        assert doc["metadata"]["rushes"]["fps"] == float(rate)
        assert _otio_spans(doc) == expected
        expected.pop("Captions")  # native subtitles live in the matching ASS file
        profile = mlt.find("profile")
        assert Fraction(int(profile.get("frame_rate_num")), int(profile.get("frame_rate_den"))) == rate
        got = {}
        for track in mlt.findall("tractor"):
            if name := track.findtext("property[@name='kdenlive:track_name']"):
                playlist = track.find("track").get("producer")
                at = 0
                got[name] = []
                for entry in mlt.find(f"playlist[@id='{playlist}']"):
                    if entry.tag == "blank":
                        at += int(entry.get("length"))
                    else:
                        length = int(entry.get("out")) - int(entry.get("in")) + 1
                        got[name].append((at, length))
                        at += length
    assert got == expected


def test_missing_media_stays_relative(ctx_factory, tmp_path):
    ctx = _run(ctx_factory)
    src = ctx.take / "take.mp4"
    src.unlink()
    for fmt in nle.FORMATS:
        info = nle.export_zip(ctx, fmt, tmp_path / "edit.zip")
        assert str(src) in info["missing"]
        with zipfile.ZipFile(info["file"]) as z:
            assert str(tmp_path).encode() not in z.read(info["timeline"])
    assert str(tmp_path) not in nle.write_layered(ctx).read_text()


def test_otio_move_fallback_is_a_disabled_master_slice(ctx_factory, tmp_path):
    ctx = _run(ctx_factory)
    master = ctx.o("master.mp4")
    master.touch()
    write_artifact(ctx.o("master.json"), "master", {"file": str(master), "runtime": 40.5, "intro_frames": 15, "frames": 1215})
    info = nle.export_zip(ctx, "kdenlive", tmp_path / "edit.zip")
    with zipfile.ZipFile(info["file"]) as z:
        doc = json.loads(z.read("timeline.otio"))
    assert _otio_spans(doc)["V5 baked moves"] == [(315, 60)]
    track = next(t for t in doc["tracks"]["children"] if t["name"] == "V5 baked moves")
    clip = track["children"][-1]
    assert not track["enabled"]
    assert clip["source_range"]["start_time"]["value"] == 315
    assert clip["media_references"]["DEFAULT_MEDIA"]["target_url"] == "media/master.mp4"


def test_layered_preserves_default_cut_bytes(tmp_path):
    from rushes.stages.cut import build_edl

    from .test_edges import TAKE, VOICE, _cut_ctx

    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 9.02)
    build_edl(ctx)
    cut = ctx.o("timeline.otio") if ctx.o("timeline.otio").exists() else ctx.o("timeline.edl")
    original = cut.read_bytes()
    assert original and nle.write_layered(ctx) is None
    ctx.profile.values["render.export_timeline"] = "layered"
    build_edl(ctx)
    assert nle.write_layered(ctx).is_file()
    assert cut.read_bytes() == original


def test_media_on_another_drive_has_no_relative_path(tmp_path, monkeypatch):
    from rushes import nle

    media = tmp_path / "raw" / "take.mp4"
    assert nle._relative(str(media), tmp_path / "out") == "../raw/take.mp4"

    def other_drive(*_):
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr(nle.os.path, "relpath", other_drive)
    assert nle._relative(str(media), tmp_path / "out") is None


def test_music_ducks_across_loops(ctx_factory, tmp_path):
    bed = tmp_path / "short.wav"
    sf.write(bed, np.zeros(2 * 8000), 8000)
    ctx = _run(ctx_factory, **{"audio.music": str(bed)})
    write_artifact(ctx.w("words_out.json"), "words_out", [[1.5, 2.5, "hello"]])
    audio = json.loads(ctx.w("audio.json").read_text())
    audio["stages"] = {"music": {"gain_db": -8, "duck_db": 12, "fade_out": [39, 40]}}
    write_artifact(ctx.w("audio.json"), "audio", audio)
    tl = nle.build(ctx)
    music = next(t for t in tl.tracks if t.name == "A2 music")
    first, second = music.clips[:2]
    assert first.start == OFF and first.volume[0] == (0, -8)
    assert first.volume[-1] == (60, -20) and second.volume[0] == (0, -20)
    assert second.volume[-1][1] > -10
    assert music.clips[-1].fade_out == 30
    otio = json.loads(nle.otio_json(tl))
    track = next(t for t in otio["tracks"]["children"] if t["name"] == "A2 music")
    keys = track["children"][1]["metadata"]["rushes"]["volume_keyframes"]
    assert keys[-1] == {"frame": 60, "gain_db": -20}
    xml = ET.fromstring(nle.xmeml(tl))
    levels = xml.findall(".//audio/track[name='A2 music']/clipitem")[0].findall("filter/effect/parameter/keyframe")
    assert float(levels[-1].findtext("value")) == pytest.approx(0.1)
    fcp = ET.fromstring(nle.fcpxml(tl))
    k = fcp.find(".//asset-clip[@audioRole='music']/adjust-volume/param/keyframeAnimation")
    assert k[-1].attrib == {"time": "2s", "value": "-20dB"}


def test_kdenlive_project(ctx_factory, tmp_path):
    ctx = _run(ctx_factory, **{"render.width": 320, "render.height": 180})
    audio = json.loads(ctx.w("audio.json").read_text())
    audio["sound"]["levels"]["music"]["duck_db"] = 9
    write_artifact(ctx.w("audio.json"), "audio", audio)
    write_artifact(ctx.w("words_out.json"), "words_out", [[4, 6, "hello"]])
    info = nle.export_zip(ctx, "kdenlive", tmp_path / "k.zip")
    with zipfile.ZipFile(info["file"]) as z:
        root = ET.fromstring(z.read("timeline.kdenlive"))
        for resource in root.findall("chain/property[@name='resource']"):
            assert resource.text in z.namelist()
        caps = root.findtext(".//property[@name='av.filename']")
        assert b"Hello there" in z.read(caps)
        tracks = {t.findtext("property[@name='kdenlive:track_name']"): t for t in root.findall("tractor")}
        assert tracks["V6 styled captions"].find("track").get("hide") == "both"
        lane = tracks["A2 music"].find("track").get("producer")
        playlist = root.find(f"playlist[@id='{lane}']")
        assert playlist.find("blank").get("length") == str(OFF)
        assert sum(int(c.get("out")) - int(c.get("in")) + 1 for c in playlist.findall("entry")) == 1200
        keys = playlist.findtext("entry/filter/property[@name='level']")
        assert keys.startswith("0=-100") and "=-29.00" in keys and "=-20.00" in keys


@pytest.mark.parametrize("fmt", ["premiere", "resolve", "fcp", "kdenlive"])
def test_caption_picture(ctx_factory, tmp_path, fmt):
    import pysubs2

    ctx = _run(ctx_factory, **{"render.width": 160, "render.height": 90})
    subs = pysubs2.SSAFile()
    subs.append(pysubs2.SSAEvent(start=500, end=1500, text="Hello there"))
    subs.save(str(ctx.w("captions.ass")))
    info = nle.export_zip(ctx, fmt, tmp_path / "cap.zip")
    with zipfile.ZipFile(info["file"]) as z:
        assert b"Hello there" in z.read("captions.srt")
        data = z.read(info["timeline"])
        assert b"media/captions.mov" in data
        if fmt == "kdenlive":
            doc = json.loads(data)
            t = next(t for t in doc["tracks"]["children"] if t["name"] == "V6 styled captions")
            assert not t["enabled"] and _otio_spans(doc)[t["name"]] == [(OFF, 1200)]
        elif fmt == "fcp":
            clip = ET.fromstring(data).find(".//asset-clip[@name='Styled captions']")
            assert clip.get("enabled") == "0"
        else:
            clip = ET.fromstring(data).find(".//clipitem[name='Styled captions']")
            assert clip.findtext("enabled") == "FALSE" and int(clip.findtext("start")) == OFF
        if fmt == "resolve":
            movie = z.extract("media/captions.mov", tmp_path)
            raw = subprocess.check_output(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-i",
                    movie,
                    "-vf",
                    "select=not(mod(n\\,30)),alphaextract",
                    "-fps_mode",
                    "passthrough",
                    "-frames:v",
                    "2",
                    "-pix_fmt",
                    "gray",
                    "-f",
                    "rawvideo",
                    "-",
                ]
            )
            assert not any(raw[: 160 * 90]) and max(raw[160 * 90 :]) > 200


def test_after_hook_and_internal_hold_do_not_shift_the_voice(ctx_factory, tmp_path):
    intro = tmp_path / "intro.mov"
    intro.touch()
    ctx = _run(ctx_factory, **{"render.intro": str(intro)})
    edl = json.loads(ctx.w("edl.json").read_text())
    edl["intro"] = {
        "place": "after_hook",
        "at_frame": 600,
        "frames": 30,
        "requested": "after_hook",
        "fallback": False,
        "reason": "test",
        "duration": 1.0,
    }
    edl["pieces"][0]["hold"] = [[180, 195]]
    edl["pieces"][1].update(f0=630, out0=21, src0=25)
    write_artifact(ctx.w("edl.json"), "edl", edl)
    master = ctx.o("master.mp4")
    master.touch()
    write_artifact(
        ctx.o("master.json"),
        "master",
        {
            "file": str(master),
            "runtime": 40.5,
            "frames": 1215,
            "intro_frames": 15,
            "timeline_intro_frames": 30,
        },
    )
    tl = nle.build(ctx)
    assert _spans(tl)["V1 cut"] == [(0, 15), (15, 180), (195, 15), (210, 405), (615, 30), (645, 570)]
    assert tl.tracks[0].clips[2].src_in == 195 and tl.tracks[0].clips[4].media == str(intro)
    assert _spans(tl)["A1 voice"] == [(15, 1200)]


def test_studio_checks_exports_and_blocks_a_stale_zip(ctx_factory, tmp_path):
    from rushes.cache import RunLock

    from .test_serve_api import AUTH, make_client

    ctx = _run(ctx_factory, profile="talking-head")
    ctx.o("captions.srt").unlink()
    (ctx.take / "take.mp4").unlink()
    endpoint = "/api/takes/take/export?profile=talking-head"
    dst = ctx.o("timeline-resolve.zip")
    with make_client(tmp_path) as client:
        client.headers.update(AUTH)
        assert client.post(endpoint, json={"format": "unknown"}).status_code == 400
        plan = client.get(endpoint + "&format=resolve").json()
        assert plan["ok"], plan
        assert plan["data"]["missing"] == ["take.mp4"]
        assert "timeline.xml" in plan["data"]["steps"][1] and not dst.exists()
        with RunLock(ctx.outdir):
            assert client.post(endpoint, json={"format": "resolve"}).status_code == 409
        result = client.post(endpoint, json={"format": "resolve"}).json()
        assert result["ok"], result["error"]
        assert result["data"]["file"] == "out/timeline-resolve.zip"
        assert result["data"]["size"] == dst.stat().st_size
        download = "/media/take/talking-head/file/timeline-resolve.zip?download=1"
        assert client.get(download).content == dst.read_bytes()
        assert client.get(endpoint + "&format=resolve&progress=1").json()["data"] == {}
        outside = tmp_path / "outside.mp4"
        outside.write_bytes(b"outside")
        (ctx.take / "take.mp4").symlink_to(outside)
        assert client.post(endpoint, json={"format": "resolve"}).status_code == 400
        assert dst.read_bytes() == client.get(download).content
        ctx.w("scan.json").write_text('{"dropped_sentences": [0]}')
        for response in (client.get(endpoint + "&format=resolve"), client.post(endpoint, json={"format": "resolve"})):
            assert "hidden" in response.json()["error"]["fix"]
        assert client.get(download).status_code == 404


def test_agent_can_check_and_save_a_project(ctx_factory, tmp_path):
    from rushes.agent import tools

    ctx = _run(ctx_factory, profile="talking-head")
    ctx.o("captions.srt").unlink()
    write_artifact(ctx.w("sentences.json"), "sentences", [])
    (ctx.outdir / "state.json").write_text(json.dumps({"profile_values": {"render.intro": str(ctx.take / "opening.mp4")}}))
    args = {"take": "take", "profile": "talking-head", "format": "fcp"}
    dst = ctx.o("timeline-fcp.zip")
    tool = "rushes_export_timeline"
    assert not tools.call_tool(tool, args | {"zip": "other.zip"}, root=tmp_path)["ok"]
    check = tools.call_tool(tool, args | {"check": True}, root=tmp_path)
    assert check["ok"], check["error"]
    assert "timeline.fcpxml" in check["data"]["steps"][1] and not dst.exists()
    assert any(p.endswith("opening.mp4") for p in check["data"]["missing"])
    result = tools.call_tool(tool, args, root=tmp_path)
    assert result["ok"], result["error"]
    assert result["data"]["size"] == dst.stat().st_size
    assert "timeline.fcpxml" in zipfile.ZipFile(dst).namelist()
