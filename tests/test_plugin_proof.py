"""Evidence from one approved graphic, its compositor input and the finished frames."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import features, plugin_proof, toolreport
from rushes.stages import qa
from rushes.storyboard import check, follow

from .test_toolreport import ALL, _put


@pytest.fixture
def drawing(ctx_factory):
    ctx = ctx_factory()
    ctx._shared["tool_ready"] = ALL
    clip = ctx.w("graphics") / "g.mov"
    clip.parent.mkdir(parents=True, exist_ok=True)
    clip.write_bytes(b"drawing")
    sha = hashlib.sha256(clip.read_bytes()).hexdigest()
    common = {
        "id": "graphics/hyperframes",
        "version": "1.2.3",
        "licence": "MIT",
        "adapter": 1,
        "computer": "local",
        "files_sha256": "a" * 64,
        "template_sha256": "c" * 64,
        "references": [],
        "input_sha256": "5" * 64,
    }
    key = "scene/plugin"
    choice = {
        **common,
        "reference_state": "none fit",
        "fallback": "recording",
        "duration": 2.0,
        "t": 0.5,
        "template": "phrase-card/clean",
        "kind": "phrase-card",
        "params": {"title": "One idea"},
        "reason": "Show one point.",
    }
    ask = {"id": "scene", "key": key, "words": [], "spans": [[0, 3]], "plugin": choice, "at": 0.5}
    ran = {
        **common,
        "backend": "cpu",
        "ask": key,
        "clip_sha256": sha,
        "result": "drawn",
        "output_sha256": sha,
        "request_sha256": "e" * 64,
        "f0": 15,
        "f1": 75,
        "frames": 60,
    }
    cue = {
        "ask": key,
        "engine": common["id"],
        "version": common["version"],
        "receipt": ran,
        "kind": choice["kind"],
        "template": choice["template"],
        "params": dict(choice["params"]),
        "frames": 60,
        "clip": str(clip),
        "id": "g",
        "box": {"x": 0, "y": 0, "w": 0.5, "h": 1},
        "out0": 0.5,
        "out1": 2.5,
        "f0": 15,
        "f1": 75,
    }
    read = plugin_proof.overlays([{**cue, "owner": "graphics", "kind": "graphic"}])
    master = {"overlay_ids": ["g"], "overlay_proof": read}
    result = {
        "ask": key,
        "suggested": common["id"],
        "used": common["id"],
        "licence": "MIT",
        "ready": True,
        "why": "",
        "reason": choice["reason"],
        "references": [],
    }
    doc = {"cues": [cue], "plugins": [result], "skipped": []}
    _put(ctx.outdir, "work/graphics.json", doc)
    _put(ctx.outdir, "work/overlays/graphics.json", {"overlays": [cue]})
    _put(ctx.outdir, "work/pins/graphics.json", {"asks": [ask]})
    _put(ctx.outdir, "out/master.json", master)
    ctx.o("master.mp4").write_bytes(b"master")
    edl = {"pieces": [{"src0": 0, "src1": 3, "f0": 0, "f1": 90}], "fps": 30}
    docs = {"graphics": doc, "master": master, "edl": edl, "ingest": {}}
    look = check._Look(
        follow.Clock(edl["pieces"], [], 30),
        docs,
        None,
        {},
        {"scene": {"n": 1, "title": "An idea"}},
        {"cut": []},
        "",
    )
    return SimpleNamespace(ctx=ctx, look=look, ask=ask, cue=cue, ran=ran, doc=doc, result=result, master=master)


@pytest.mark.parametrize("change", ["receipt", "clip", "request", "manifest", "pin", "master", "picture"])
def test_cache_requires_the_original_evidence(drawing, change):
    d = drawing
    run = d.ctx.outdir
    stage = "render" if change in {"master", "picture"} else "graphics"
    state = {"plugin_proof": plugin_proof.stamp(run, stage)}
    assert state["plugin_proof"] and plugin_proof.intact(run, stage, state)
    if change == "receipt":
        del d.cue["receipt"]
        _put(run, "work/graphics.json", d.doc)
    elif change == "clip":
        Path(d.cue["clip"]).write_bytes(b"swapped")
    elif change == "request":
        d.ran["request_sha256"] = "f" * 64
        _put(run, "work/graphics.json", d.doc)
    elif change == "manifest":
        (run / "work/overlays/graphics.json").unlink()
    elif change == "pin":
        _put(run, "work/pins/graphics.json", {})
    elif change == "master":
        _put(run, "out/master.json", {})
    else:
        (run / "out/master.mp4").write_bytes(b"edited")
    assert not plugin_proof.intact(run, stage, state)


def test_cache_checks_unpinned_receipts_too(drawing):
    d = drawing
    d.doc.pop("plugins")
    del d.cue["ask"]
    d.ran["ask"] = ""
    _put(d.ctx.outdir, "work/graphics.json", d.doc)
    stamp = plugin_proof.stamp(d.ctx.outdir, "graphics")
    assert stamp
    Path(d.cue["clip"]).unlink()
    assert not plugin_proof.intact(d.ctx.outdir, "graphics", {"plugin_proof": stamp})


@pytest.mark.parametrize(
    "change", ["receipt", "clip", "template", "input", "output", "record", "reference", "text", "box", "master", "time"]
)
def test_changed_drawing(drawing, change):
    d = drawing
    if change == "receipt":
        del d.cue["receipt"]
    elif change == "clip":
        Path(d.cue["clip"]).write_bytes(b"swapped")
    elif change == "template":
        d.ran["template_sha256"] = "d" * 64
    elif change == "input":
        d.ran["input_sha256"] = "b" * 64
    elif change == "output":
        d.ran["output_sha256"] = "f" * 64
    elif change == "record":
        d.look.docs["plugin_intact"] = False
    elif change == "reference":
        d.ran["references"] = ["unapproved"]
    elif change == "text":
        d.cue["params"]["title"] = "Two ideas"
    elif change == "box":
        d.cue["box"] = {"x": 0.5, "y": 0, "w": 0.5, "h": 1}
    elif change == "time":
        d.cue["f0"] += 5
    else:
        d.master.pop("overlay_proof")
    assert d.look.wrong("graphics", d.ask, "followed")


@pytest.mark.parametrize("pixels", ["visible", "painted over", "can't read"])
def test_samples_the_finished_picture(drawing, monkeypatch, pixels):
    d = drawing
    frame = np.zeros((100, 200, 3), dtype=np.float32)
    frame[:, :100] = 255
    frames = []

    def finished(f):
        frames.append(f)
        return frame if pixels == "visible" else None if pixels == "can't read" else 255 - frame

    d.look.film = SimpleNamespace(frame=finished)
    monkeypatch.setattr(check, "_rgba", lambda path, t: np.full((100, 100, 4), 255, dtype=np.float32))
    wrong = d.look.wrong("graphics", d.ask, "followed")
    assert len(frames) == 2 and all(15 <= f < 75 for f in frames)
    (row,) = d.look.plugins
    assert bool(wrong) == (pixels == "painted over")
    if pixels == "can't read":
        assert d.look.unsure and row["comparison"] == "Could not tell" and row["similarity"] is None
    else:
        assert row["similarity"] == (1 if pixels == "visible" else 0)


def test_approved_plugin_is_the_first_choice(drawing):
    d = drawing
    rows = toolreport.collect(d.ctx.outdir, d.ctx.p, ALL)
    (row,) = [r for r in rows if r["job"] == "motion graphics"]
    assert (row["ask"], row["best"], row["used"], row["status"]) == ("scene/plugin", "HyperFrames", "HyperFrames", "best")
    assert not toolreport.unexpected([row], d.ctx.p)
    _put(d.ctx.outdir, "out/qa.json", {"info": {"plugin_choices": [{**d.result, "comparison": "Visible"}]}})
    features.write(d.ctx.outdir, [], rows)
    (entry,) = json.loads(d.ctx.o("features.json").read_text())["plugin_choices"]
    assert entry["suggested"] == entry["used"] == "graphics/hyperframes"
    assert entry["comparison"] == "Visible" and entry["why"] == ""


def test_bloodshot_backend(drawing):
    d = drawing
    d.ran["backend"] = d.cue["backend"] = "gpu"
    assert plugin_proof.receipt_problem(d.cue)  # the title and phrase renderers can only use the processor
    d.ran["id"] = d.cue["engine"] = d.result["used"] = d.result["suggested"] = "graphics/bloodshot"
    assert not plugin_proof.receipt_problem(d.cue)
    _put(d.ctx.outdir, "work/graphics.json", d.doc)
    (row,) = toolreport._plugin_rows(d.ctx.outdir)
    assert row["used"] == row["best"] == "Bloodshot" and row["version"] == d.ran["version"]
    d.cue["backend"] = "cpu"
    assert plugin_proof.receipt_problem(d.cue)


@pytest.mark.parametrize("ready", [False, True])
def test_recording_requires_agreement_and_first_choice_gate(drawing, ready):
    d = drawing
    d.result.update(used="recording", why="Could not draw.", licence="", ready=ready)
    d.doc.update(cues=[], skipped=[{"ask": d.ask["key"], "reason": d.result["why"], "fallback": "recording"}])
    d.master.update(overlay_ids=[], overlay_proof={})
    _put(d.ctx.outdir, "work/graphics.json", d.doc)
    _put(d.ctx.outdir, "out/master.json", d.master)
    assert not d.look.wrong("graphics", d.ask, "adjusted")
    d.ask["plugin"]["fallback"] = "stop"
    assert d.look.wrong("graphics", d.ask, "adjusted")
    r = SimpleNamespace(ctx=d.ctx, info={}, gates={}, notices=[])
    qa.tools_family(r)
    assert r.gates["first_choice"] is (not ready)


def test_recording_only_keeps_its_key_while_unavailable(drawing, monkeypatch):
    from rushes import pipeline, plugin_inventory

    d = drawing
    local = {"ready": True, "files_sha256": d.ask["plugin"]["files_sha256"]}
    monkeypatch.setattr(plugin_inventory, "status", lambda eid, work: local)
    stage = pipeline.Stage("graphics", lambda ctx: None, [], [], [], "graphics")
    drawn = pipeline.cache_key(d.ctx, stage)
    assert pipeline.cache_key(d.ctx, stage, drawn=True) == drawn
    d.result.update(used="recording", why="Could not draw.")
    d.doc["cues"] = []
    _put(d.ctx.outdir, "work/graphics.json", d.doc)
    fallback = pipeline.cache_key(d.ctx, stage, drawn=True)
    assert fallback != drawn
    assert pipeline.cache_key(d.ctx, stage) == drawn  # the program is ready, try it again
    local["ready"] = False
    assert pipeline.cache_key(d.ctx, stage) == fallback
    local.update(ready=True, files_sha256="1" * 64)
    assert pipeline.cache_key(d.ctx, stage) == fallback


def test_hit_checks_the_clip_before_reuse(drawing, monkeypatch):
    from rushes import pipeline, plugin_inventory

    d = drawing
    local = {"ready": True, "files_sha256": d.ask["plugin"]["files_sha256"]}
    monkeypatch.setattr(plugin_inventory, "status", lambda eid, work: local)
    calls = []

    def draw(ctx):
        calls.append(1)
        Path(d.cue["clip"]).write_bytes(b"drawing")
        _put(ctx.outdir, "work/graphics.json", d.doc)

    stage = pipeline.Stage("graphics", draw, [], [], [], "graphics", writes=["work/graphics.json", "work/graphics/**"])
    assert pipeline.run_stage(d.ctx, stage)
    assert pipeline.run_stage(d.ctx, stage) and len(calls) == 1
    Path(d.cue["clip"]).write_bytes(b"swapped")
    assert pipeline.run_stage(d.ctx, stage) and len(calls) == 2
    assert Path(d.cue["clip"]).read_bytes() == b"drawing"


def test_the_panel_without_the_letters_fails(drawing, monkeypatch):
    d = drawing
    card = np.full((100, 100, 4), 255, dtype=np.float32)
    card[15:35, 8:80, :3] = 0
    d.look.film = SimpleNamespace(frame=lambda f: np.full((100, 200, 3), 255, dtype=np.float32))
    monkeypatch.setattr(check, "_rgba", lambda path, t: card)
    assert "does not show" in d.look.wrong("graphics", d.ask, "followed")
    assert d.look.plugins[0]["comparison"] == "Different"


@pytest.mark.parametrize("change", ["none", "recording", "overlay"])
def test_the_agreed_recording_is_checked_at_the_approved_words(drawing, monkeypatch, change):
    d = drawing
    d.result.update(used="recording", why="Could not draw.", licence="", ready=False)
    d.doc.update(cues=[], skipped=[{"ask": d.ask["key"], "reason": d.result["why"], "fallback": "recording"}])
    if change != "overlay":
        d.master.update(overlay_ids=[], overlay_proof={})
    d.look.docs["ingest"]["main"] = d.cue["clip"]
    frames = []
    d.look.film = SimpleNamespace(frame=lambda f: frames.append(f) or "finished")
    monkeypatch.setattr(d.look, "_recorded", lambda f: "recorded")
    monkeypatch.setattr(check, "details", lambda frame: (list(range(check.DETAIL)), None))
    monkeypatch.setattr(check, "spots", lambda x, y: (check.KNOWN if change == "none" else 0, None))
    wrong = d.look.wrong("graphics", d.ask, "adjusted")
    assert bool(wrong) == (change != "none")
    if change != "overlay":
        assert frames == [45]
        assert d.look.plugins[0]["comparison"] == ("Recording" if not wrong else "Different")
