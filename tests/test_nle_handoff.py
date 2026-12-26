"""Read back the decisions and the referenced files, without needing a destination editor."""

import asyncio
import io
import json
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from hypothesis import example, given, settings
from hypothesis import strategies as st

from rushes import nle
from rushes.artifacts import write_artifact
from rushes.render import camera

from .test_edges import _cut_ctx
from .test_nle_export import _fcpxml_spans, _otio_spans, _run
from .test_storyboard_bind import script
from .test_word_cuts import again, ref_of

SAMPLE = Path(__file__).resolve().parents[1] / "examples/sample-take/take.mp4"


def update(ctx, name, **fields):
    path = ctx.w(name + ".json")
    write_artifact(path, name, json.loads(path.read_text()) | fields)


def finish(ctx, width=1920, height=1080, frames=1215, **more):
    path = ctx.o("master.mp4")
    path.touch()
    write_artifact(
        ctx.o("master.json"),
        "master",
        dict(file=str(path), runtime=frames / 30, frames=frames, intro_frames=15, width=width, height=height, **more),
    )


def test_sample_export(sample_run, tmp_path):
    from rushes.nle_limits import INVENTORY
    from rushes.profiles import load

    ctx = nle.run_context(sample_run.take, sample_run.out, load("talking-head"))
    assert {f.stem for f in ctx.work.glob("*.json")} <= INVENTORY.keys()
    report = nle.export_zip(ctx, "resolve", tmp_path / "sample.zip")
    assert report["missing"] == report["withheld"] == []
    assert report["frames"] == json.loads(ctx.o("master.json").read_text())["frames"]
    with zipfile.ZipFile(report["file"]) as z:
        assert z.testzip() is None
        xml = ET.fromstring(z.read("timeline.fcpxml"))
        assert all(rep.get("src") in z.namelist() for rep in xml.iter("media-rep"))
        assert xml.find(".//asset-clip[@enabled='0']") is not None
        assert json.loads(z.read("timeline.otio"))["tracks"]["children"]


@pytest.mark.parametrize(
    "fps,base,ntsc",
    [
        (23.976, 24, True),
        (24, 24, False),
        (25, 25, False),
        (29.97, 30, True),
        (30, 30, False),
        (50, 50, False),
        (59.94, 60, True),
        (60, 60, False),
    ],
)
def test_rates_and_vertical_camera_math(ctx_factory, fps, base, ntsc):
    ctx = _run(ctx_factory)
    rate = Fraction(base * 1000, 1001) if ntsc else Fraction(base)
    update(ctx, "edl", out_fps=fps, runtime=float(1200 / rate))
    finish(ctx, 1080, 1920)
    tl = nle.build(ctx)
    fcp = ET.fromstring(nle.fcpxml(tl))
    seq = fcp.find(".//sequence")
    assert seq.get("audioLayout") == "stereo" and seq.get("audioRate") == "48k"
    fmt = fcp.find("resources/format")
    assert (fmt.get("width"), fmt.get("height")) == ("1080", "1920")
    assert Fraction(fmt.get("frameDuration")[:-1]) == 1 / rate
    xml = ET.fromstring(nle.xmeml(tl)).find("sequence")
    assert xml.findtext("rate/timebase") == str(base)
    assert xml.findtext("rate/ntsc") == str(ntsc).upper()
    assert xml.findtext("media/audio/numOutputChannels") == "2"
    assert xml.findtext("media/audio/format/samplecharacteristics/samplerate") == "48000"
    otio = json.loads(nle.otio_json(tl))
    assert otio["metadata"]["rushes"]["fps"] == float(rate)
    assert otio["metadata"]["rushes"]["channels"] == 2
    # The master is tall. A 1920x1080 source fits in 1080x607.5 canvas pixels before the zoom.
    moves = camera.move_segments(json.loads(ctx.w("moves.json").read_text())["moves"])
    fkeys = fcp.find(".//asset-clip[adjust-transform]/adjust-transform")
    basic = xml.find(".//effect[effectid='basic']")
    for i in (0, 1, 17, 31, 60, 61):
        ref = camera.zoom_box([0.2, 0.3, 0.1, 0.2], *camera.transform_at(moves, 299 + i))
        expected = ((ref[0] - 0.5) * 1080, (ref[1] - 0.5) * 607.5)
        sk = fkeys.findall("param[@name='scale']//keyframe")[i]
        pk = fkeys.findall("param[@name='position']//keyframe")[i]
        scale = float(sk.get("value").split()[0])
        x, y = map(float, pk.get("value").split())
        assert (x * 19.2 - 0.3 * 1920 * scale, -y * 19.2 - 0.2 * 1080 * scale) == pytest.approx(expected, abs=0.002)
        assert Fraction(pk.get("time")[:-1]) * rate == round(rate) + 299 + i
        scale = float(basic.findall("parameter[parameterid='scale']/keyframe/value")[i].text) / 100
        center = basic.findall("parameter[parameterid='center']/keyframe/value")[i]
        x, y = float(center.findtext("horiz")), float(center.findtext("vert"))
        assert (x * 1080 - 0.3 * 1920 * scale, y * 1920 - 0.2 * 1080 * scale) == pytest.approx(expected, abs=0.011)


def test_music_levels_follow_the_speech_in_all_writers(ctx_factory):
    ctx = _run(ctx_factory)
    write_artifact(ctx.w("words.json"), "words", [{"w": "Here", "t0": 3.0, "t1": 4.0, "i": 0}])
    music = {
        "runs": [
            {"track": "calm-pad", "t0": 0, "t1": 7, "gain_db": -10},
            {"track": "calm-pad", "t0": 6, "t1": 10, "gain_db": -10},
        ],
        "duck_db": 12,
        "fades": [{"kind": "crossfade", "t0": 6, "t1": 7}],
    }
    update(ctx, "audio", sound={"levels": {"music": music}})
    tl = nle.build(ctx)
    songs = [t.clips[0] for t in tl.tracks if t.name.startswith("A2")]
    assert songs[0].fade_out == songs[1].fade_in == 30
    assert songs[0].volume[0] == (0, -10)
    assert min(db for f, db in songs[0].volume if 60 <= f <= 90) == pytest.approx(-22, abs=0.01)
    assert songs[1].volume[-1][1] == pytest.approx(-10, abs=0.01)
    fcp = ET.fromstring(nle.fcpxml(tl))
    mixed = fcp.findall(".//asset-clip[@audioRole='music']/adjust-volume/param/keyframeAnimation")
    assert len(mixed) == 2
    gains = [{round(Fraction(k.get("time")[:-1]) * 30): float(k.get("value")[:-2]) for k in m} for m in mixed]
    assert min(v for f, v in gains[0].items() if 60 <= f <= 90) == pytest.approx(-22, abs=0.01)
    assert gains[0][195] == pytest.approx(-13.01, abs=0.02)
    assert gains[1][15] == pytest.approx(gains[0][195], abs=0.001)
    xml = ET.fromstring(nle.xmeml(tl))
    level = xml.find(".//track[name='A2 music']//parameter[parameterid='level']")
    vals = [float(k.findtext("value")) for k in level.findall("keyframe") if 60 <= int(k.findtext("when")) <= 90]
    assert min(vals) == pytest.approx(10 ** (-22 / 20), abs=0.0001)
    tracks = json.loads(nle.otio_json(tl))["tracks"]["children"]
    clip = next(t for t in tracks if t["name"] == "A2 music")["children"][-1]
    assert min(k["gain_db"] for k in clip["metadata"]["rushes"]["volume_keyframes"]) == -22


def test_holds_dissolves_markers_titles_links_and_handles(ctx_factory):
    ctx = _run(ctx_factory)
    pieces = json.loads(ctx.w("edl.json").read_text())["pieces"]
    pieces[0].update(hold=[[0, 2], [90, 95]], reason="Keep the opening", speed=0.5)
    update(ctx, "edl", pieces=pieces, chapters=[{"title": "Next", "t": 20.0}], fade_out_s=0.5)
    update(
        ctx, "moves", dissolves=[dict(id="cover:1234567890", kind="dissolve", piece=1, f=600, frames=6, reason="Join the shots")]
    )
    write_artifact(ctx.w("decisions.json"), "decisions", {"decisions": [{"id": "42", "reason": "Use this take", "piece": 1}]})
    overlays = ctx.w("overlays/graphics.json")
    doc = json.loads(overlays.read_text())
    doc["overlays"][0]["params"] = {"title": "Fish & chips"}
    write_artifact(overlays, "overlays", doc)
    finish(ctx)
    tl = nle.build(ctx)
    assert [(c.start, c.frames, c.src_in, c.speed) for c in tl.tracks[0].clips[1:5]] == [
        (15, 2, 31, 0),
        (17, 88, 31, 0.5),
        (105, 5, 74, 0),
        (110, 505, 78, 0.5),
    ]
    assert tl.frames == 1215
    raw_voice = next(t for t in tl.tracks if t.name == "A4 untreated voice")
    assert [(c.start, c.frames) for c in raw_voice.clips] == [(15, 600), (615, 600)]
    assert tl.tracks[-1].name == "A5 finished mix" and not tl.tracks[-1].enabled
    fcp = ET.fromstring(nle.fcpxml(tl))
    assert fcp.find(".//transition").get("duration") == "1/5s"
    assert fcp.find(".//chapter-marker").get("value") == "Next"
    assert {"Use this take", "Join the shots", "Keep the opening"} <= {m.get("value") for m in fcp.iter("marker")}
    title = fcp.find(".//title[@enabled='0']")
    assert title.findtext("text/text-style") == "Fish & chips"
    assert _fcpxml_spans(fcp, 30)["V6 titles"] == [(75, 90)]
    assert [child.tag for child in title] == ["text", "text-style-def", "note", "adjust-transform"]
    assert fcp.find(".//asset[@name='take.mp4']").get("duration") == "44s"
    maps = fcp.findall(".//spine/asset-clip/timeMap")
    assert [k.get("value") for k in maps[0]] == ["31/30s", "31/30s"]
    assert [k.get("value") for k in maps[1]] == ["31/30s", "5/2s"]
    assert fcp.find(".//asset-clip[@name='Finished video']").get("enabled") == "0"
    xml = ET.fromstring(nle.xmeml(tl))
    assert xml.findtext(".//transitionitem/start") == "612" and xml.findtext(".//transitionitem/end") == "618"
    assert xml.findtext(".//marker[name='Next']/in") == "615"
    assert xml.findtext(".//file[name='take.mp4']/duration") == "1320"
    assert xml.findtext(".//generatoritem/effect/parameter/value") == "Fish & chips"
    assert xml.findtext(".//parameter[parameterid='speed']/value") == "0"
    raw = xml.find(".//track[name='A4 untreated voice']")
    assert raw.findtext("enabled") == "FALSE"
    pic = xml.findall(".//track[name='V1 cut']/clipitem")[1]
    assert raw.find("clipitem").get("id") in [k.text for k in pic.findall("link/linkclipref")]
    assert xml.findall(".//video/track")[-1].findtext("enabled") == "FALSE"
    stack = json.loads(nle.otio_json(tl))["tracks"]
    items = stack["children"][0]["children"]
    assert items[1]["effects"][0]["OTIO_SCHEMA"] == "FreezeFrame.1"
    assert items[2]["effects"][0]["time_scalar"] == 0.5
    assert items[2]["media_references"]["DEFAULT_MEDIA"]["available_range"]["duration"]["value"] == 1320
    assert next(it for it in items if it["OTIO_SCHEMA"] == "Transition.1")["in_offset"]["value"] == 3
    assert any(m["name"] == "Next" and m["marked_range"]["start_time"]["value"] == 615 for m in stack["markers"])


def test_caption_alpha_and_portable_resolve_archive(ctx_factory, tmp_path):
    import pysubs2

    ctx = _run(ctx_factory)
    finish(ctx, 160, 90)
    subs = pysubs2.SSAFile()
    subs.append(pysubs2.SSAEvent(start=100, end=900, text="Hello"))
    subs.save(str(ctx.w("captions.ass")))
    source = ctx.take / ("Café " + "A" * 120 + ".mp4")
    (ctx.take / "take.mp4").rename(source)
    update(ctx, "ingest", main=str(source))
    sf.write(ctx.w("voice.wav"), np.zeros((44100, 2)), 44100)
    target = tmp_path / "café session.zip"
    report = nle.export_zip(ctx, "resolve", target)
    assert report["open_first"] == "timeline.fcpxml" and report["size"] == target.stat().st_size
    moved = tmp_path / ("Été 2026 " + "x" * 90)
    with zipfile.ZipFile(target) as z:
        z.extractall(moved)
        assert "timeline.fcpxml first" in z.read("README.txt").decode()
    xml = ET.parse(moved / "timeline.fcpxml")
    otio = json.loads((moved / "timeline.otio").read_text())
    refs = {r.get("src") for r in xml.iter("media-rep")}
    assert all(u.startswith("media/") and len(u) < 100 and (moved / u).is_file() for u in refs)
    assert str(tmp_path) not in json.dumps(otio) and str(tmp_path) not in (moved / "timeline.fcpxml").read_text()
    assert {
        item["media_references"]["DEFAULT_MEDIA"]["target_url"]
        for t in otio["tracks"]["children"]
        for item in t["children"]
        if item["OTIO_SCHEMA"] == "Clip.2" and "target_url" in item["media_references"]["DEFAULT_MEDIA"]
    } == refs
    assert xml.find(".//asset[@name='voice.wav']").get("audioRate") == "44100"
    assert xml.find(".//asset[@name='voice.wav']").get("audioChannels") == "2"
    picture = xml.find(".//asset-clip[@name='Caption picture']")
    assert picture.get("enabled") == "0"
    assert not next(t for t in otio["tracks"]["children"] if t["name"] == "V7 caption picture")["enabled"]
    alpha = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(moved / "media/caption-picture.mov"),
            "-vf",
            "alphaextract",
            "-frames:v",
            "20",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    assert max(alpha[: 160 * 90]) == 0 and max(alpha[-160 * 90 :]) > 100 and min(alpha[-160 * 90 :]) == 0


def test_studio_checks_saves_and_blocks_old_download(ctx_factory, tmp_path):
    from .test_serve_api import AUTH, make_client

    ctx = _run(ctx_factory)
    ctx.outdir.rename(ctx.outdir.with_name("talking-head"))
    (ctx.take / "take.mp4").unlink()
    import httpx

    from .test_serve_api import BASE

    async def exercise():
        transport = httpx.ASGITransport(app=make_client(tmp_path).app)
        async with httpx.AsyncClient(transport=transport, base_url=BASE) as api:
            url = "/api/takes/take/export?profile=talking-head&format=resolve"
            assert (await api.get(url)).status_code == 401
            check = (await api.get(url, headers=AUTH)).json()["data"]
            assert check["missing"] == ["take.mp4"] and check["limits"] and len(check["steps"]) == 3
            assert (await api.get(url + "&progress=1", headers=AUTH)).json()["data"] == {"done": 0, "total": 0}
            assert (await api.post(url.replace("resolve", "unknown"), headers=AUTH, json={})).status_code >= 400
            response = await api.post(url, headers=AUTH, json={})
            assert response.status_code == 200, response.text
            body = response.json()["data"]
            assert body["missing"] == ["take.mp4"] and body["file"] == "timeline-resolve.zip"
            download = "/media/take/talking-head/file/timeline-resolve.zip?download=1"
            data = (await api.get(download, headers=AUTH)).content
            assert body["size"] == len(data)
            assert zipfile.ZipFile(io.BytesIO(data)).read("timeline.fcpxml")
            (ctx.take / "edits.json").write_text(json.dumps({"redact": [dict(rush="main", t0=0, t1=1, x=0, y=0, w=1, h=1)]}))
            blocked = (await api.get(url, headers=AUTH)).json()["data"]
            assert "finished video" in blocked["blocked"] and blocked["missing"] == []
            assert (await api.post(url, headers=AUTH, json={})).status_code >= 400
            assert (await api.get(download, headers=AUTH)).status_code == 403

    asyncio.run(exercise())


def test_mcp_editor_export_and_file_progress(ctx_factory, tmp_path, capsys):
    from rushes.agent import tools
    from rushes.agent.jobs import _steps
    from rushes.cli import main
    from rushes.contract import RushesError

    ctx = _run(ctx_factory)
    dst = ctx.outdir.with_name("talking-head")
    ctx.outdir.rename(dst)
    args = {"take": "take", "profile": "talking-head", "format": "resolve"}
    tool = "rushes_editor_export"
    for override in ({"zip": "any.zip"}, {"out": "elsewhere"}, {"take": "../outside"}, {"events": "file"}, {"format": "unknown"}):
        with pytest.raises(RushesError):
            tools.argv_for(tool, args | override, tmp_path)
    assert main(tools.argv_for(tool, args | {"check": True}, tmp_path)) == 0
    assert json.loads(capsys.readouterr().out)["data"]["limits"]
    assert not (dst / "out/timeline-resolve.zip").exists()
    events = tmp_path / "steps"
    assert main([*tools.argv_for(tool, args, tmp_path), "--events", str(events)]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert Path(report["file"]).stat().st_size == report["size"]
    assert _steps(events)["steps_done"] == report["media"]
    assert _steps(events)["now"] == [{"step": "export", "part_done": 1}]
    write_artifact(
        dst / "work/scan.json",
        "scan",
        {"enabled": True, "hits": [], "review": [], "prohibited": [[1, 2, "scan"]], "dropped_sentences": [0]},
    )
    assert main(tools.argv_for(tool, args, tmp_path)) != 0
    assert "restricted" in json.loads(capsys.readouterr().out)["error"]["message"]


def test_original_insert_keeps_speed_hold_and_handles(ctx_factory):
    ctx = _run(ctx_factory)
    path = ctx.take / "extra.mp4"
    path.touch()
    source = dict(file=str(path), duration=6.0, width=640, height=360, fps=30, frames=180, has_audio=False, muted=True)
    update(ctx, "ingest", broll={"scene": source})
    span = dict(
        id="broll:1234567890",
        key=["scene", 5000],
        insert="scene",
        phrase="scene",
        src=5,
        f0=150,
        f1=270,
        out0=5,
        out1=9,
        layout="screen",
        playback="restart",
        overrun="slow",
        reason="Show the scene",
        clip_f0=20,
        clip_f1=70,
        speed=0.5,
        overlay="broll-0001",
    )
    write_artifact(ctx.w("broll.json"), "broll", {"spans": [span]})
    tl = nle.build(ctx)
    originals = next(t for t in tl.tracks if t.name == "V2 original inserts")
    assert not originals.enabled
    assert [(c.start, c.frames, c.src_in, c.speed) for c in originals.clips] == [(165, 100, 20, 0.5), (265, 20, 69, 0)]
    xml = ET.fromstring(nle.fcpxml(tl))
    asset = xml.find(".//asset[@name='extra.mp4']")
    assert asset.get("duration") == "6s"
    assert xml.find(f".//format[@id='{asset.get('format')}']").get("width") == "640"
    assert len(xml.findall(".//asset-clip[@name='extra.mp4'][@enabled='0']/timeMap")) == 2
    assert ET.fromstring(nle.xmeml(tl)).findtext(".//file[name='extra.mp4']/duration") == "180"
    tracks = json.loads(nle.otio_json(tl))["tracks"]["children"]
    track = next(t for t in tracks if t["name"] == originals.name)
    assert [c["effects"][0]["time_scalar"] for c in track["children"] if c["effects"]] == [0.5, 0]


def test_zoom_and_speaker_position_for_type_are_composed(ctx_factory, monkeypatch):
    from rushes.render.aside import Framing
    from rushes.stages import render

    ctx = _run(ctx_factory)
    finish(ctx)
    monkeypatch.setattr(render, "load_framing", lambda _: [Framing(308, 350, 308, 350, 0, 0, 0.2, 0.08, 1.25)])
    tl = nle.build(ctx)
    clip = tl.tracks[0].clips[1]
    moves = camera.move_segments(json.loads(ctx.w("moves.json").read_text())["moves"])
    f = 330
    box = camera.zoom_box([0.4, 0.45, 0.1, 0.1], *camera.transform_at(moves, f))
    _, s, x, y = next(k for k in nle._transform(clip) if k[0] == clip.src_in + f)
    assert (0.5 + x - 0.1 * s, 0.5 + y - 0.05 * s) == pytest.approx(((box[0] - 0.2) * 1.25, (box[1] - 0.08) * 1.25))


def test_corner_camera_survives_all_writers(ctx_factory):
    ctx = _run(ctx_factory)
    update(ctx, "ingest", cam=str(SAMPLE), picture_end={"cam": 51 + 1 / 30})
    pip = dict(size=0.25, margin=0.05, corner="top-right", offset=0.2)
    write_artifact(ctx.w("picture.json"), "picture", dict(layout="pip", width=1920, height=1080, pip=pip))
    tl = nle.build(ctx)
    expected = [(15, 600), (615, 600)]
    fcp = ET.fromstring(nle.fcpxml(tl))
    assert _fcpxml_spans(fcp, 30)["V3 camera"] == expected
    clips = ET.fromstring(nle.xmeml(tl)).findall(".//track[name='V3 camera']/clipitem")
    assert [(int(c.findtext("start")), int(c.findtext("in"))) for c in clips] == [(15, 36), (615, 726)]
    doc = json.loads(nle.otio_json(tl))
    assert _otio_spans(doc)["V3 camera"] == expected
    track = next(t for t in doc["tracks"]["children"] if t["name"] == "V3 camera")
    assert track["children"][-1]["metadata"]["rushes"]["box"] == pytest.approx(dict(x=0.7, y=96 / 1080, w=0.25, h=0.25))


def test_delayed_picture_holds_the_last_recorded_frame(ctx_factory):
    ctx = _run(ctx_factory)
    src = str(SAMPLE)
    update(ctx, "ingest", main=src, duration=51.033333, video_delays={"main": dict(video_delay_ms=200, source="override")})
    piece = dict(rush="main", src0=48, src1=51, out0=0, out1=3, f0=0, f1=90)
    update(ctx, "edl", pieces=[piece], source=src, runtime=3, source_duration=51.033333)
    finish(ctx, frames=105)
    tl = nle.build(ctx)
    fcp = ET.fromstring(nle.fcpxml(tl))
    assert Fraction(fcp.find(".//asset[@name='take.mp4']").get("duration")[:-1]) * 30 == 1531
    assert _fcpxml_spans(fcp, 30)["V1 cut"] == [(0, 15), (15, 85), (100, 5)]
    assert [pt.get("value") for pt in fcp.findall(".//spine/asset-clip/timeMap/timept")] == ["51s", "51s"]
    xml = ET.fromstring(nle.xmeml(tl))
    assert xml.findtext(".//file[name='take.mp4']/duration") == "1531"
    cut = xml.findall(".//track[name='V1 cut']/clipitem")
    assert [(c.findtext("in"), c.findtext("end")) for c in cut[1:]] == [("1446", "100"), ("1530", "105")]
    assert cut[-1].findtext(".//parameter[parameterid='speed']/value") == "0"
    otio = json.loads(nle.otio_json(tl))
    last = otio["tracks"]["children"][0]["children"][-1]
    assert last["effects"][0]["OTIO_SCHEMA"] == "FreezeFrame.1"
    assert last["source_range"]["start_time"]["value"] == 1530
    assert last["media_references"]["DEFAULT_MEDIA"]["available_range"]["duration"]["value"] == 1531
    assert _otio_spans(otio)["A4 untreated voice"] == [(15, 90)]


def test_fade_continues_across_the_picture_hold(ctx_factory):
    ctx = _run(ctx_factory)
    update(ctx, "ingest", picture_end={"main": 1531 / 30}, offsets={"main": 0.2})
    piece = dict(rush="main", src0=48, src1=51, out0=0, out1=3, f0=0, f1=90)
    update(ctx, "edl", pieces=[piece], runtime=3, fade_out_s=0.4)
    finish(ctx, frames=105)
    tl = nle.build(ctx)
    fcp = ET.fromstring(nle.fcpxml(tl)).findall(".//spine/asset-clip")
    xml = ET.fromstring(nle.xmeml(tl)).findall(".//track[name='V1 cut']/clipitem")
    items = json.loads(nle.otio_json(tl))["tracks"]["children"][0]["children"]
    for i, first, last in [(1, 78, 85), (2, 85, 90)]:
        expected = [(90 - f) / 12 for f in range(first, last + 1)]
        keys = fcp[i].findall("adjust-blend//keyframe")
        assert [float(k.get("value")) for k in keys] == pytest.approx(expected)
        keys = xml[i].findall(".//parameter[parameterid='opacity']/keyframe")
        assert [float(k.findtext("value")) / 100 for k in keys] == pytest.approx(expected, abs=1e-6)
        meta = items[i]["metadata"]["rushes"]
        assert meta["fade_out_frames"] == last - first
        assert [meta["frame"] + k["frame"] for k in meta["opacity_keyframes"]] == [15 + f for f in range(first, last + 1)]
        assert [k["opacity"] for k in meta["opacity_keyframes"]] == pytest.approx(expected)


def test_shot_reason_stays_at_the_start_even_when_held(ctx_factory):
    ctx = _run(ctx_factory)
    pieces = json.loads(ctx.w("edl.json").read_text())["pieces"]
    pieces[0].update(hold=[[0, 2], [90, 95]], reason="Keep the opening")
    pieces[1].update(reason="Keep the pause")
    update(ctx, "edl", pieces=pieces)
    update(ctx, "ingest", picture_end={"main": 24})
    tl = nle.build(ctx)
    assert tl.tracks[0].clips[-1].speed == 0
    assert [m for m in tl.markers if m.text.startswith("Keep")] == [
        nle.Marker(15, "Keep the opening"),
        nle.Marker(615, "Keep the pause"),
    ]


def test_recorded_picture_end_applies_to_both_cameras(ctx_factory):
    ctx = _run(ctx_factory)
    ctx.w("voice.wav").touch()
    update(ctx, "ingest", cam=str(ctx.take / "cam.mp4"), picture_end={"main": 43.5, "cam": 24})
    pip = dict(size=0.25, margin=0.05, corner="top-right", offset=0)
    write_artifact(ctx.w("picture.json"), "picture", dict(layout="pip", width=1920, height=1080, pip=pip))
    tl = nle.build(ctx)
    main, cam = tl.tracks[:2]
    assert [(c.src_in, c.frames, c.speed) for c in main.clips[1:]] == [(720, 585, 1), (1304, 15, 0)]
    assert [(c.src_in, c.frames, c.speed) for c in cam.clips[1:]] == [(719, 600, 0)]
    assert tl.lengths[cam.clips[0].media] == 720
    assert tl.lengths[main.clips[0].media] == 1305
    assert tl.lengths[str(ctx.w("voice.wav"))] == 1320


def test_unknown_last_frame_leaves_the_cut_alone_and_warns(ctx_factory):
    ctx = _run(ctx_factory)
    update(ctx, "ingest", offsets={"main": 0.2})
    tl = nle.build(ctx)
    assert any("last frame" in note and "take.mp4" in note for note in tl.notes)
    assert [(c.src_in, c.frames) for c in tl.tracks[0].clips] == [(36, 600), (726, 600)]


def test_bumpers_fit_even_when_the_main_picture_is_cropped(ctx_factory):
    path = str(SAMPLE)
    ctx = _run(ctx_factory, **{"render.intro": path, "render.outro": path})
    finish(ctx, 360, 640, frames=1245)
    write_artifact(ctx.w("picture.json"), "picture", dict(layout="single", width=360, height=640, fit="crop"))
    tl = nle.build(ctx)
    fcp = ET.fromstring(nle.fcpxml(tl))
    asset = fcp.find(".//asset[media-rep][@name='take.mp4']")
    fmt = fcp.find(f"./resources/format[@id='{asset.get('format')}']")
    assert (fmt.get("width"), fmt.get("height")) == ("640", "360")
    clips = fcp.findall(f".//spine/asset-clip[@ref='{asset.get('id')}']")
    assert [c.find("adjust-transform").get("scale") for c in clips] == ["0.5625000 0.5625000"] * 2
    assert tl.tracks[0].clips[1].fit == pytest.approx(640 / 1080)


def test_unknown_bumper_size_keeps_the_original_and_warns(ctx_factory, tmp_path):
    ctx = _run(ctx_factory, **{"render.outro": str(tmp_path / "ending.mov")})
    finish(ctx, 360, 640, frames=1245)
    check = nle.preflight(ctx, "resolve")
    assert "ending.mov" in check["missing"]
    assert any("ending.mov" in msg and "size" in msg for msg in check["limits"])
    assert nle.build(ctx).tracks[0].clips[-1].fit == 1


@pytest.mark.parametrize("fmt", nle.FORMATS)
def test_watermark_limit_before_and_after_saving(ctx_factory, tmp_path, fmt):
    ctx = _run(ctx_factory)
    finish(ctx)
    assert not any("watermark" in s.lower() for s in nle.preflight(ctx, fmt)["limits"])
    ctx.profile.values["render.watermark"] = True
    check = nle.preflight(ctx, fmt)
    (warning,) = [s for s in check["limits"] if "watermark" in s.lower()]
    assert "finished video" in warning and "layer" in warning
    report = nle.export_zip(ctx, fmt, tmp_path / "project.zip")
    assert warning in report["limits"] + report["notes"]
    with zipfile.ZipFile(report["file"]) as z:
        assert warning in z.read("README.txt").decode()


def test_word_cuts_at_the_join_in_all_writers(ctx_factory):
    ctx = _run(ctx_factory)
    word = dict(
        anchor="trim:main:21100-21300",
        id="trim:1234567890",
        rush="main",
        reason="filler",
        w0=1,
        w1=1,
        t0=21.1,
        t1=21.3,
        words=["um"],
        action="cut",
        cut0=21,
        cut1=24,
    )
    kept = word | dict(action="keep", words=["er"])
    hand = dict(ref="words:2", words=["well"], t0=22, t1=23, w0=2, w1=2, cut0=21, cut1=24, join="quiet")
    write_artifact(ctx.w("trims.json"), "trims", dict(timing="aligned", kinds=["filler"], items=[word, kept], hand=[hand]))
    tl = nle.build(ctx)
    xml = ET.fromstring(nle.xmeml(tl))
    names = {m.findtext("name") for m in xml.findall(".//marker[in='615']")}
    assert any("filler" in s and "um" in s for s in names)
    assert any("well" in s for s in names)
    assert len(names) == 2
    fcp = ET.fromstring(nle.fcpxml(tl))
    assert {m.get("value") for m in fcp.findall(".//spine/asset-clip[@offset='41/2s']/marker[@start='24s']")} == names
    stack = json.loads(nle.otio_json(tl))["tracks"]
    assert {m["name"] for m in stack["markers"] if m["marked_range"]["start_time"]["value"] == 615} == names


@pytest.mark.parametrize(
    "line,index",
    [("Well we caught the train.", 0), ("We caught the train yesterday.", 4), ("We, um, caught the train.", 1)],
)
@pytest.mark.parametrize("duration,gap", [(0.3, 0.1), (0.4, 0.15)])
def test_manual_word_cut_has_one_marker(tmp_path, line, index, duration, gap):
    words, spans = script([line], word=duration, gap=gap)
    ctx = _cut_ctx(tmp_path, words, spans, spans[-1][1] + 1)
    update(ctx, "transcribe", timing="aligned")
    ctx.profile.values["cut.fillers"] = "remove"
    edl, _ = again(ctx, [ref_of(ctx, index)])
    assert not edl["reject"] and index in edl["trimmed_words"]
    tl = nle.build(ctx)
    body = [c for c in tl.tracks[0].clips if "piece" in c.meta]
    frame = body[-1].end - 1 if index == len(words) - 1 else body[index].start
    assert [m for m in tl.markers if m.text.startswith("Removed")] == [
        nle.Marker(frame, f"Removed “{words[index][0]}” (by hand)")
    ]
    assert not any("word" in s and "marker" in s for s in tl.notes)


@settings(max_examples=25, deadline=None)
@example(600, 3200)
@given(st.integers(200, 950), st.integers(2950, 3800))
def test_word_markers_follow_the_joins_with_restored_spans(tmp_path_factory, before, after):
    words, spans = script(["Well we caught the train."])
    ctx = _cut_ctx(tmp_path_factory.mktemp("take"), words, spans, 4)
    keep = [f"main:0-{before}", f"main:{after}-4000"]
    edl, _ = again(ctx, [ref_of(ctx, 0), ref_of(ctx, -1)], keep_spans=keep)
    assert not edl["reject"]
    lead, speech, tail = edl["pieces"]
    assert not lead["sids"] and speech["sids"] and not tail["sids"]
    tl = nle.build(ctx)
    assert [m for m in tl.markers if m.text.startswith("Removed")] == [
        nle.Marker(speech["f0"], "Removed “Well” (by hand)"),
        nle.Marker(tail["f0"], "Removed “train.” (by hand)"),
    ]
    assert not any("word" in s and "marker" in s for s in tl.notes)


def test_repeated_word_join_warns_without_guessing(ctx_factory):
    ctx = _run(ctx_factory)
    pieces = json.loads(ctx.w("edl.json").read_text())["pieces"]
    repeat = [dict(p, out0=p["out0"] + 40, out1=p["out1"] + 40, f0=p["f0"] + 1200, f1=p["f1"] + 1200) for p in pieces]
    update(ctx, "edl", pieces=pieces + repeat, runtime=80, trimmed_words=[2], edges={"first_word_t0": 24})
    hand = dict(ref="word:main:22000-23000", words=["then"], t0=22, t1=23, w0=2, w1=2)
    write_artifact(ctx.w("trims.json"), "trims", dict(timing="sidecar", kinds=[], items=[], hand=[hand]))
    tl = nle.build(ctx)
    assert not any("Removed" in m.text for m in tl.markers)
    assert len([s for s in tl.notes if "word" in s and "marker" in s]) == 1


def test_unplaced_hand_cut_without_cut_points_warns(ctx_factory):
    ctx = _run(ctx_factory)
    hand = dict(ref="word:main:3000-4000", words=["well"], t0=3, t1=4, w0=2, w1=2)
    absent = dict(ref="word:main:22000-23000", words=["then"], t0=22, t1=23, w0=8, w1=8)
    write_artifact(ctx.w("trims.json"), "trims", dict(timing="sidecar", kinds=[], items=[], hand=[hand, absent]))
    tl = nle.build(ctx)
    assert not any("Removed" in m.text for m in tl.markers)
    assert len([s for s in tl.notes if "word" in s and "marker" in s]) == 1


def test_unplaced_word_cut_warns_without_guessing(ctx_factory):
    ctx = _run(ctx_factory)
    hand = dict(ref="words:2", words=["well"], t0=3, t1=4, w0=2, w1=2, cut0=3, cut1=4)
    write_artifact(ctx.w("trims.json"), "trims", dict(timing="sidecar", kinds=[], items=[], hand=[hand]))
    assert any("word" in s and "marker" in s for s in nle.preflight(ctx, "fcp")["limits"])
    assert not any("well" in m.text for m in nle.build(ctx).markers)
