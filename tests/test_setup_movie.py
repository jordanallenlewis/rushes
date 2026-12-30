"""First video proof, including the transcript-only route on a clean, offline computer."""

import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import first_setup, media, profiles, setup_movie

from .conftest import has_ffmpeg

MOVIE = "/api/setup/movie"


def test_hearing():
    words = json.loads((setup_movie.INTERVIEW / "setup.json").read_text(encoding="utf-8"))["words"]
    record = {"engine": "faster-whisper", "timing": "asr", "confirmed": "en", "words": len(words)}
    assert setup_movie.heard(record, words)
    assert setup_movie.heard(dict(record, engine="whisper.cpp", timing="aligned"), words)
    for bad in ({"engine": "sidecar"}, {"timing": "sidecar"}, {"confirmed": "es"}, {"from": "storyboard"}, {"words": 0}):
        assert not setup_movie.heard(record | bad, words)
    for i in (3, 12, 18):  # involved, missions, Jupiter
        for change in ({"w": "Tomorrow"}, {"unheard": True}, {"t0": 0.01}, {"t1": 6.6}):
            assert not setup_movie.heard(record, [*words[:i], words[i] | change, *words[i + 1 :]])


@pytest.fixture
def edit():
    return {
        "runtime": 5.7,
        "pieces": [
            {"src0": 0, "src1": 2.3, "out0": 0, "out1": 2.3, "f0": 0, "f1": 69},
            {"src0": 2.6, "src1": 4.2, "out0": 2.3, "out1": 3.9, "f0": 69, "f1": 117},
            {"src0": 4.7, "src1": 6.5, "out0": 3.9, "out1": 5.7, "f0": 117, "f1": 171},
        ],
    }


def test_gap(edit):
    assert setup_movie.gap_cut(edit)
    left, middle, right = edit["pieces"]
    for change in ({"src0": 2.3}, {"src0": 3}, {"out0": 4}, {"src1": 3.5}):
        assert not setup_movie.gap_cut(dict(edit, pieces=[left, middle | change, right]))
    assert not setup_movie.gap_cut(dict(edit, pieces=[left, right | {"out0": 2.3}]))
    assert not setup_movie.gap_cut(dict(edit, pieces=[left, middle, right | {"src1": 6.1}]))
    assert not setup_movie.gap_cut(dict(edit, runtime=6.5))


def test_receipts(tmp_path):
    request = dict(job="speech", model="small.en", revision="a", computer="helper")
    receipt = dict(request, verified=True)
    assert setup_movie.matches(receipt, request)
    for change in ({"verified": False}, {"model": "small"}, {"computer": "local"}, {"revision": "b"}, {"job": "align"}):
        assert not setup_movie.matches(receipt | change, request)
    rows = setup_movie._model_results([request], receipt, [], True, tmp_path)
    assert rows[0]["state"] == "skipped" and rows[0]["step"] == "computers"  # local run never counts for a helper
    local = request | {"computer": "local"}
    assert setup_movie._model_results([local], receipt, [], False, tmp_path)[0]["state"] == "failed"
    assert setup_movie._model_results([local | {"job": "face"}], {}, [], False, tmp_path)[0]["state"] == "skipped"


def test_cached_worker_or_fallback():
    state = {s: {} for s in ("transcribe", "cut", "plan", "captions", "render")}
    steps = [{"step": name} for name in state]
    ran = {"devices": [{"device": "CPU", "steps": steps}]}
    assert setup_movie._local_steps(ran, state).keys() == state.keys()
    cached = steps.pop()
    with pytest.raises(ValueError):
        setup_movie._local_steps(ran, state)
    ran["devices"].append({"device": "Worker: other", "steps": [cached]})
    with pytest.raises(ValueError):
        setup_movie._local_steps(ran, state)
    steps.append(cached)
    state["render"]["fallbacks"] = ["cpu"]
    with pytest.raises(ValueError):
        setup_movie._local_steps(ran, state)


def test_paired_proof(monkeypatch):
    from rushes import model_choices, paired_trial
    from rushes.serve.model_work import Task, Work
    from rushes.serve.setup_movie import _paired

    device = {"id": "one", "name": "Desk", "version": "1", "installed": {}}
    work = Work()
    calls = []

    def run(model, computer, backend, timed, cancel):
        calls.append(computer["id"])
        assert timed and not cancel.is_set()
        return {"seconds": 3, "load": 1, "ram": None, "graphics": None, "workload": "Checked the sample."}

    monkeypatch.setattr(paired_trial, "run", run)
    for job in ("speech", "depth", "matte"):
        model = next(m for m in model_choices.catalogue() if m.job == job)
        task = Task(model, device, "cuda", "use", state="passed", active=False)
        work.tasks[job] = task
        request = dict(job=job, model=model.model, revision=model.revision, computer=device["id"])
        row = {"state": "skipped"}
        for change in ({"computer": "other"}, {"revision": "old"}, {"model": "other"}):
            _paired(work, request | change, row)
            assert row == {"state": "skipped"}
        task.state = "failed"
        _paired(work, request, row)
        assert row == {"state": "skipped"}
        task.state = "passed"
        _paired(work, request, row)
        assert row["state"] == ("ok" if job == "depth" else "skipped")
        assert row["where"] == "Desk" and row["seconds"] == 3
        task.cancel.set()
        _paired(work, request, row)
    assert calls == ["one"] * 3


@pytest.mark.parametrize("eid", setup_movie.PLUGINS)
def test_plugin_sample(eid, tmp_path, monkeypatch):
    from rushes import plugin_install, plugin_inventory, plugin_render

    present = {"ready": False, "managed": True, "version": "1", "files_sha256": "digest"}
    monkeypatch.setattr(plugin_inventory, "status", lambda ident, work: present)
    monkeypatch.setattr(plugin_install, "use", lambda ident: nullcontext())
    calls = []

    def draw(ident, req, scratch):
        assert ident == eid and scratch.parent == tmp_path
        calls.append(ident)
        if len(calls) == 1:
            raise ValueError("blank")

    monkeypatch.setattr(plugin_render, "sample", draw)
    assert setup_movie._plugin_result(eid, tmp_path)["state"] == "skipped"
    assert not calls
    present["ready"] = True
    assert setup_movie._plugin_result(eid, tmp_path)["state"] == "failed"
    row = setup_movie._plugin_result(eid, tmp_path)
    assert row["state"] == "ok" and row["digest"] == "digest" and row["engine"] == eid
    assert len(calls) == 2 and not list(tmp_path.iterdir())


def test_interview_only_when_reviewed(tmp_path, monkeypatch):
    source = setup_movie._interview(tmp_path)
    assert source.read_bytes() == (setup_movie.INTERVIEW / "setup.mp4").read_bytes()
    assert setup_movie.SAMPLE_SHA256 in (setup_movie.INTERVIEW / "MANIFEST.md").read_text(encoding="utf-8")
    # A wrong clip of the same size must not reach the renderer or a face check.
    (tmp_path / "setup.mp4").write_bytes(bytes(source.stat().st_size))
    monkeypatch.setattr(setup_movie, "INTERVIEW", tmp_path)
    with pytest.raises(ValueError, match="interview sample changed"):
        setup_movie._interview(tmp_path)


def test_person_checks(tmp_path, monkeypatch):
    from rushes import model_choices, models
    from rushes.engines import face, matte, matte_mediapipe

    (tmp_path / "person.mp4").touch()
    monkeypatch.setattr(models, "model_path", lambda _: tmp_path)
    faces = tmp_path / "faces.jsonl"
    boxes = [[0.2, 0.1, 0.3, 0.4, 0.95]]
    monkeypatch.setattr(face.yunet, "run", lambda req, ctx: SimpleNamespace(path=faces))
    monkeypatch.setattr(matte_mediapipe.mediapipe_matte, "run", lambda req, ctx: SimpleNamespace(alpha="alpha"))
    mask = np.ones((360, 640))
    monkeypatch.setattr(matte, "read_alpha", lambda *a, **kw: [mask, mask])

    def trial(job, engine):
        model = next(m for m in model_choices.catalogue() if m.job == job and m.engine == engine)
        request = {"job": job, "model": model.model, "revision": model.revision, "computer": "local"}
        return setup_movie._model_results([request], {}, [], False, tmp_path)[0]["state"]

    faces.write_text('{"boxes":[]}\n' * 2, encoding="utf-8")
    assert trial("face", "face/yunet") == "failed"
    faces.write_text((json.dumps({"boxes": boxes}) + "\n") * 2, encoding="utf-8")
    assert trial("face", "face/yunet") == "ok"
    assert trial("matte", "matte/mediapipe") == "failed"
    mask[:, :100] = 0
    assert trial("matte", "matte/mediapipe") == "ok"


@pytest.mark.parametrize("fault", ["none", "black", "truncated", "silent", "delayed", "captions", "picture"])
def test_export(fault, monkeypatch, edit):
    source, movie, voice = Path("recording.mp4"), Path("master.mp4"), Path("voice.wav")
    video = {"codec_type": "video", "codec_name": "h264", "width": 640, "height": 360, "duration": 5.7}
    audio = {"codec_type": "audio", "codec_name": "aac", "duration": 5.7}
    monkeypatch.setattr(media, "probe", lambda _: {"streams": [video, audio]})
    rng = np.random.default_rng(0)
    recorded = rng.integers(20, 180, (195, 90, 160), dtype=np.int16)
    out = np.concatenate([recorded[:69], recorded[78:126], recorded[141:]])
    reference = rng.standard_normal(round(5.7 * 16000))
    sound = reference.copy()
    if fault != "captions":
        out[30, 75:80, 20:140] += 60
    if fault == "black":
        out[90] = 0
    elif fault == "truncated":
        out = out[:-1]
    elif fault == "silent":
        sound[round(2.3 * 16000) : round(3.9 * 16000)] = 0
    elif fault == "delayed":
        sound = np.roll(sound, 800)
    elif fault == "picture":
        out[117] = recorded[126]
    monkeypatch.setattr(setup_movie, "_frames", lambda path: recorded if path == source else out)
    monkeypatch.setattr(setup_movie, "_sound", lambda path: reference if path == voice else sound)
    master = {"frames": 171, "captions_burned": True}
    captions = {"cues": [{"t0": 0.5, "t1": 1.5}]}
    assert setup_movie.verified_export(movie, voice, source, edit, master, captions) == (fault == "none")


def test_profile_has_no_external_actions():
    source = profiles.load(
        "talking-head",
        overrides=[
            "hardware.remote=on",
            "llm.provider=auto",
            "models.auto_fetch_core=true",
            "captions.lines=2",
            "captions.position=0.75",
            "transcribe.language=fr",
        ],
    )
    prefs = source.values.copy()
    checked = setup_movie._sample_profile(source, {"language": "en"})
    assert source.values == prefs
    assert checked.get("hardware.remote") == "off"
    assert checked.get("llm.provider") == "none"
    assert not checked.get("models.auto_fetch_core")
    assert checked.get("transcribe.language") == "fr"
    assert checked.get("captions.lines") == 2 and checked.get("captions.position") == 0.75
    assert not checked.get("plugins.allow")


@pytest.fixture
def studio(tmp_path):
    from .test_serve_api import AUTH, make_client

    root = tmp_path / "projects"
    root.mkdir()
    client = make_client(root)
    client.headers.update(AUTH)
    return client


def test_owner(studio):
    for bad in ({"profile": "../x"}, {"url": "bad"}, {"models": [{"job": "face"}]}, {"features": ["bad"]}, {"speech": 1}):
        assert studio.post(MOVIE, json=bad).status_code == 400
    forwarded = {"X-Forwarded-For": "elsewhere"}
    assert studio.post(MOVIE, json={}, headers=forwarded).status_code == 403
    assert studio.get(MOVIE + "/key", headers=forwarded).status_code == 403
    assert studio.get(MOVIE + "/key").status_code == 404


def test_stale(studio, monkeypatch):
    def make(_root, dst, *args):
        first_setup.save({"revision": 0, "step": "speech", "choices": {"speech": "deferred"}})
        dst.write_bytes(b"data")
        return {"rows": [{"step": "speech", "state": "ok"}]}

    monkeypatch.setattr(setup_movie, "make", make)
    assert studio.post(MOVIE, json={}).status_code == 409
    assert not first_setup.read_state()["proof"]


@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_real_offline_movie(studio, tmp_path):
    result = studio.post(MOVIE, json={"speech": False, "captions": True, "language": "auto", "profile": "talking-head"})
    assert result.status_code == 200, result.text
    data = result.json()["data"]
    assert not data["ready"] and 5 < data["seconds"] < 6.5
    assert [r["state"] for r in data["rows"] if r["step"] == "taste"] == ["ok", "ok"]
    assert first_setup.read_state()["proof"]["speech"]["checks"] == ["skipped"]
    path = MOVIE + "/" + data["key"]
    response = studio.get(path, headers={"Range": "bytes=0-99"})
    assert response.status_code == 206 and response.headers["content-type"] == "video/mp4"
    assert b"ftyp" in response.content and response.headers["cache-control"] == "no-store"
    assert not list((tmp_path / "projects").iterdir())
    assert studio.post(MOVIE, json={"release": data["key"]}).status_code == 200
    assert studio.get(path).status_code == 404


@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_untimed_recognition(tmp_path, monkeypatch):
    """The recognizer heard the sentence but left the filler sounds out. The transcript only times the cuts."""
    from rushes import languages
    from rushes.stages import transcribe

    script = json.loads((setup_movie.INTERVIEW / "setup.json").read_text(encoding="utf-8"))
    spoken = [w for w in script["words"] if w["w"] != "uh"]

    def hear(ctx, wav, engine, align):
        assert not (ctx.take / "transcript.json").exists() and wav.is_file()
        assert engine == "whisper.cpp" and align == "none"
        return {"words": spoken, "gaps": [], "record": languages.decision("en"), "ran": {}}

    monkeypatch.setattr(transcribe, "hear", hear)
    selected = profiles.load("talking-head", overrides=["transcribe.engine=whisper.cpp", "transcribe.align=none"])
    profile = setup_movie._sample_profile(selected, {"language": "en"})
    rows, record, words, movie = setup_movie._run(tmp_path / "listen", setup_movie._interview(tmp_path), profile, False)
    assert movie.is_file() and setup_movie.heard(record, words)
    assert len(words) == len(spoken)
    assert [(row["what"], row["state"]) for row in rows if row["step"] == "speech"] == [
        ("Heard speech", "ok"),
        ("Example transcript", "skipped"),
    ]
