"""Exercise real verified plugins through profile selection, stage output and overlay registration."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from rushes import media, overlays
from rushes.artifacts import read_artifact
from rushes.engines.graphics import check_clip
from rushes.pipeline import load_stages, run_stage
from rushes.plugin_catalogue import digest
from rushes.plugin_inventory import status

from .test_graphics import FPS, _ctx, _rgba
from .test_graphics_phrase import _sent

CINETIC = "graphics/cinetic"
HYPERFRAMES = "graphics/hyperframes"
BLOODSHOT = "graphics/bloodshot"


def _bright_text(frame: np.ndarray) -> np.ndarray:
    return np.all(frame[..., :3] > 180, axis=2) & (frame[..., 3] > 220)


@pytest.mark.node
@pytest.mark.parametrize("eid", [CINETIC, HYPERFRAMES])
def test_managed_card(ctx_factory, eid):
    installs = {key: status(key) for key in (CINETIC, HYPERFRAMES)}
    if not all(info["ready"] for info in installs.values()):
        pytest.skip("needs both verified copies in Settings → Plugins")
    options = {"graphics.engine": eid, "hardware.accel": "cpu", "plugins.allow": [eid]}
    if eid == CINETIC:
        options["graphics.title_card"] = {"template": "title-card/clean", "title": "Find your rhythm", "hold": 2.5}
        ctx = _ctx(ctx_factory, runtime=10.0, **options)
        # Opening titles start settled. Move this one a second into the edit to test word arrivals.
        edit = {"schema": "rushes.edits/2", "graphics": [{"kind": "title-card", "t": 0.0, "time": 1.0}]}
        (ctx.take / "edits.json").write_text(json.dumps(edit), encoding="utf-8")
    else:
        options["graphics.phrase_cards"] = True
        transcript = Path(__file__).resolve().parents[1] / "examples" / "sample-take" / "transcript.json"
        words = [w for w in json.loads(transcript.read_text(encoding="utf-8"))["words"] if 31 <= w["t0"] < 32]
        ctx = _ctx(ctx_factory, runtime=50, words=words, sentences=[_sent(0, words)], **options)

    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    (cue,) = doc["cues"]
    (overlay,) = [o for o in overlays.load(ctx) if o["owner"] == "graphics"]
    (engine,) = ctx.state["stages"]["graphics"]["engines"]
    assert engine["isolation"] == "subprocess" and engine["backend"] == "cpu"
    assert engine["engine"] == doc["engine"] == cue["engine"] == eid
    assert engine["version"] == cue["version"] == installs[eid]["version"]
    receipt = engine["ran"]
    assert receipt["files_sha256"] == installs[eid]["files_sha256"]
    assert status(eid)["ready"]  # a render must leave all installed files untouched

    clip = Path(overlay["clip"])
    assert overlay["id"] == cue["id"] and clip == Path(cue["clip"])
    n = cue["f1"] - cue["f0"]
    trim = cue.get("auto_trim", {})
    head = trim.get("head_frames", 0)
    assert cue["frames"] == n == receipt["frames"] - head
    if not trim:
        assert digest(clip) == receipt["output_sha256"]
    check_clip(clip, n)
    info = media.probe_media(clip)
    video = media.video_stream(info)
    assert media.fps_of(video) == FPS and not media.audio_streams(info)
    assert (video["width"], video["height"]) == (round(cue["box"]["w"] * 1280), round(cue["box"]["h"] * 720))

    if eid == CINETIC:
        assert cue["kind"] == "title-card" and cue["params"]["title"] == "Find your rhythm"
        assert cue["f0"] - head == FPS and receipt["frames"] == 75
        first, last = 9, 30
    else:
        assert cue["kind"] == "phrase-card" and cue["params"]["title"] == "Long silences"
        assert cue["network"] in ("namespace", "settings")
        onsets = [round(float(t) * FPS) for t in cue["params"]["onsets"].split(",")]
        assert [cue["f0"] - head + t for t in onsets] == [round(w["t0"] * FPS) for w in words]
        first, last = onsets[1] - 1, onsets[1] + 10

    earlier = _rgba(clip, first - head)
    settled = _rgba(clip, last - head)
    alpha = settled[..., 3]
    assert alpha.min() == 0 and alpha.max() == 255
    # Both templates use a #15181d panel. Partially transparent edges should keep that colour
    # within codec rounding. Premultiplication here would darken them on light footage.
    edges = settled[(alpha > 32) & (alpha < 196), :3]
    assert len(edges) > 10
    assert np.median(np.abs(edges - [21.0, 24.0, 29.0])) < 5
    # The last word's actual pixels should arrive after the first word's.
    left, right = np.hsplit(_bright_text(earlier), 2)
    assert left.sum() > 20
    assert np.hsplit(_bright_text(settled), 2)[1].sum() > right.sum() + 100


@pytest.mark.e2e
@pytest.mark.parametrize(
    "plugins,scene",
    [
        pytest.param([CINETIC, HYPERFRAMES], "cards", marks=pytest.mark.node, id="cards"),
        pytest.param([CINETIC, HYPERFRAMES], "scenes", marks=pytest.mark.node, id="scenes"),
        pytest.param([BLOODSHOT], "layers", id="layers"),
        pytest.param([BLOODSHOT], "orbit", id="orbit"),
    ],
)
def test_plugins_in_one_approved_edit(tmp_path, monkeypatch, capsys, plugins, scene):
    """From local sketch to the finished master, with no global plugin grant and no network or models."""
    import os
    import shutil
    import socket

    from rushes import origin, plugin_install, util
    from rushes.cli import main

    from .conftest import SAMPLE, SAMPLE_ARGS, _blocked

    if BLOODSHOT in plugins:
        if not (film := os.getenv("RUSHES_TEST_BLOODSHOT")):
            pytest.skip("needs the film archive for this system")
        cached = util.user_data_dir() / "downloads/bloodshot" / status(BLOODSHOT)["files"]["name"]
        cached.parent.mkdir(parents=True)
        shutil.copyfile(film, cached)
    elif not all(status(eid)["ready"] for eid in plugins):
        pytest.skip("needs both verified copies in Settings → Plugins")
    take = tmp_path / "sample-take"
    take.mkdir()
    for name in ("take.mp4", "transcript.json"):
        shutil.copyfile(SAMPLE / name, take / name)
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    calls = []
    refuse = _blocked(calls)
    for fn in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, fn, refuse(fn))
    for fn in ("create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, fn, refuse(fn))
    args = [*SAMPLE_ARGS, "--set", "review.storyboard=ask"]
    if BLOODSHOT in plugins:
        # An explicit request for this take also works in the default taste, with automatic cards off.
        plugin_install.install(BLOODSHOT)
        brief = "Add a 3D orbit." if scene == "orbit" else "Add a 3D animation. Layer order 3, 1, 2."
        args += ["--set", f"style.notes={brief}"]
    else:
        brief = (
            "Add a title card with waves. Show “Long silences” as I say it over a night landscape."
            if scene == "scenes"
            else "Add a title card. Show “Long silences” as I say it."
        )
        args += [
            "--set",
            "graphics.enabled=true",
            "--set",
            'graphics.title_card={template="title-card/clean", title="Find your rhythm", hold=2.5}',
            "--set",
            f"style.notes={brief}",
        ]

    def check(*argv):
        capsys.readouterr()
        with origin.acting(origin.PERSON):
            code = main([*argv, "--json"])
        result = json.loads(capsys.readouterr().out)
        assert code == 0, result["error"]
        return result["data"]

    proposal = check("storyboard", "make", str(take), "--sketch", *args)
    picks = [
        {"do": "plugin", "part": i, "to": "use", "id": b["plugin_offer"]["id"]}
        for i, b in enumerate(proposal["beats"], 1)
        if b.get("plugin_offer")
    ]
    assert [p["id"] for p in picks] == plugins
    check("storyboard", "edit", str(take), "--profile", "talking-head", "--do", json.dumps(picks))
    check("storyboard", "approve", str(take), "--profile", "talking-head")
    check("run", str(take), *args)
    run = take / "_rushes" / "talking-head"
    qa = json.loads((run / "out/qa.json").read_bytes())
    evidence = qa["info"]["storyboard_match"]["plugins"]
    assert [row["used"] for row in evidence] == plugins
    assert all(row["comparison"] == "Visible" and row["suggested"] == row["used"] for row in evidence)
    assert json.loads((run / "out/features.json").read_bytes())["plugin_choices"] == evidence
    cues = read_artifact(run / "work/graphics.json", "graphics")["cues"]
    if BLOODSHOT in plugins:
        (cue,) = cues
        assert cue["backend"] == cue["receipt"]["backend"] == "cpu"
        assert cue["version"] == evidence[0]["version"] == status(BLOODSHOT)["version"]
        if scene == "orbit":
            assert cue["template"] == "orbit/clean" and 30 <= cue["frames"] <= 150
            assert cue["box"] == {"x": 0, "y": 0, "w": 1, "h": 1}
        else:
            assert cue["params"]["order"] == "312" and cue["frames"] == 90
    if scene == "scenes":
        assert [c["template"] for c in cues] == ["title-card/waves", "phrase-card/night"]
        assert [c["params"]["title"] for c in cues] == ["Find your rhythm", "Long silences"]
        assert all(c["box"] == {"x": 0, "y": 0, "w": 1, "h": 1} for c in cues)
    clips = [Path(c["clip"]) for c in cues]
    times = [p.stat().st_mtime_ns for p in clips]
    check("run", str(take), *args)
    assert [p.stat().st_mtime_ns for p in clips] == times
    assert not calls
