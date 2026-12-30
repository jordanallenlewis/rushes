"""A fresh first edit of the bundled NASA interview. No project, network service or previous run is an input.

Invariants:
- Only new, correctly timed recognition can prove hearing. Test: tests/test_setup_movie.py::test_hearing
- Shorten a known hesitation and preserve the words around it. Test: tests/test_setup_movie.py::test_gap
- Never certify blank, truncated or silent output. Test: tests/test_setup_movie.py::test_export
- Transcript timing cannot count as a recognition result. Test: tests/test_setup_movie.py::test_untimed_recognition
- A selected model requires the requested computer and revision. Test: tests/test_setup_movie.py::test_receipts
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import numpy as np

from . import closed, devices, examples, languages, model_choices, model_trial, procs, profiles, settings, util
from .artifacts import read_artifact
from .contract import RushesError

INTERVIEW = examples.EXAMPLES_DIR / "example-interview"
SAMPLE_SHA256 = "4789902ac6c47422cc1a2d202b1f349227c2dec1be5339988ebdd1bf8ab09461"
SAMPLE_SECONDS = 6.5
PHRASES = re.compile(r"\binvolved\b.*\bmissions\b.*\bVenus\b.*\bJupiter\b", re.I)
FPS = 30
RATE = 16000
PLUGINS = {"graphics/cinetic": "Cinetic", "graphics/hyperframes": "HyperFrames", "graphics/bloodshot": "Bloodshot"}
CHECK_ERRORS = (OSError, ValueError, RuntimeError, RushesError, subprocess.SubprocessError, profiles.ProfileError)
PEOPLE = {"face", "landmarks", "matte", "thumbnail"}


def _row(step: str, what: str, state: str, text: str, **details) -> dict:
    return {"step": step, "what": what, "state": state, "text": text, "where": "This computer", **details}


def heard(record: dict, words: list[dict]) -> bool:
    """Check the words around the two hesitations. Matching text alone can come from a sidecar."""
    if (
        record.get("engine") not in ("faster-whisper", "whisper.cpp")
        or record.get("from")
        or record.get("timing") not in ("asr", "aligned")
    ):
        return False
    if languages.base(record.get("confirmed")) != "en" or record.get("words") != len(words):
        return False
    previous = 0.0
    found = set()
    for word in words:
        start, end = word["t0"], word["t1"]
        if not previous <= start < end <= SAMPLE_SECONDS or not word["w"].strip():
            return False
        previous = end
        if not word.get("unheard"):
            text = word["w"].lower().strip(" .,!?")
            if (
                (text == "involved" and 0.7 < end < 1.8)
                or (text == "missions" and 3.0 < end < 4.1)
                or (text == "jupiter" and 5.6 < end <= SAMPLE_SECONDS)
            ):
                found.add(text)
    return len(found) == 3


def gap_cut(edit: dict) -> bool:
    """Keep the opening, the missions and both planets. Only trim between those phrases."""
    pieces = edit["pieces"]
    pauses = ((2.08, 2.65), (3.95, 4.73))
    return (
        0 < edit["runtime"] < SAMPLE_SECONDS
        and len(pieces) > 1
        and pieces[0]["src0"] <= 0.35
        and pieces[-1]["src1"] >= 6.25
        and all(
            any(start <= a["src1"] < b["src0"] <= end for start, end in pauses) and abs(a["out1"] - b["out0"]) < 0.001
            for a, b in zip(pieces, pieces[1:])
        )
    )


def _ffmpeg(source: Path, *args: str | Path) -> bytes:
    return util.run(
        ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-threads", "2", "-i", source, *args],
        timeout=30,
        capture_output=True,
    ).stdout


def _frames(path: Path) -> np.ndarray:
    raw = _ffmpeg(path, "-vf", "scale=160:90,format=gray", "-threads", "1", "-f", "rawvideo", "-")
    return np.frombuffer(raw, np.uint8).reshape(-1, 90, 160).astype(np.int16)


def _sound(path: Path) -> np.ndarray:
    raw = _ffmpeg(path, "-vn", "-ar", str(RATE), "-ac", "1", "-f", "f32le", "-")
    return np.frombuffer(raw, "<f4")


def verified_export(movie: Path, reference: Path, source: Path, edit: dict, master: dict, captions: dict) -> bool:
    """Read the delivery from disk. Check the frames at each cut and the sound in every piece."""
    from . import audiolab, media

    info = media.probe(movie)
    video = media.video_stream(info)
    audio = media.audio_streams(info)
    if not video or not audio or (video["codec_name"], video["width"], video["height"]) != ("h264", 640, 360):
        return False
    expected = sum(p["f1"] - p["f0"] for p in edit["pieces"]) + master.get("bumper_frames", 0)
    seconds = expected / FPS
    if (
        expected != master["frames"]
        or seconds >= SAMPLE_SECONDS
        or any(abs(float(track.get("duration") or 0) - seconds) > 0.06 for track in (video, audio[0]))
    ):
        return False
    offset = master.get("intro_frames", 0)
    recorded, delivered = _frames(source), _frames(movie)
    if len(delivered) != expected or len(recorded) != SAMPLE_SECONDS * FPS:
        return False
    # Compare the interview against the source at each cut. A black frame or the wrong source fails even at a join.
    changes = []
    for piece in edit["pieces"]:
        n = piece["f1"] - piece["f0"]
        first = round(piece["src0"] * FPS)
        start = offset + piece["f0"]
        actual = delivered[start : start + n]
        original = recorded[first : first + n]
        if len(actual) != n or len(original) != n or np.any(actual.std(axis=(1, 2)) < 6):
            return False
        delta = np.abs(actual - original)
        if np.any(delta.mean(axis=(1, 2)) > 18):
            return False
        changes.append(delta)
    if master["captions_burned"]:
        # Verify contrast in the expected caption band during speech, not just the presence of an ASS file.
        delta = np.concatenate(changes)
        band = captions.get("placement", {}).get("band") or {"y": 0, "h": 1}
        top, end = int(band["y"] * 90), int((band["y"] + band["h"]) * 90) + 1
        for cue in captions["cues"]:
            frame = round((cue["t0"] + cue["t1"]) * FPS / 2)
            if frame >= len(delta) or np.count_nonzero(delta[frame, top:end] > 40) < 5:
                return False
    signal = _sound(movie)[round(offset * RATE / FPS) :]
    voice = _sound(reference)
    frames = edit["pieces"][-1]["f1"]
    if min(len(voice), len(signal)) < (frames - 1) * RATE / FPS:
        return False
    for piece in edit["pieces"]:
        part = slice(round(piece["f0"] * RATE / FPS), round(piece["f1"] * RATE / FPS))
        a, b = voice[part], signal[part]
        if not len(b) or not np.isfinite(b).all() or b.std() < 0.001 or abs(audiolab.lag_samples(a, b, RATE)) > RATE / (2 * FPS):
            return False
    return True


def _story(ctx, words: list[dict], captions: dict) -> bool:
    from .stages.plan import rules_topic
    from .storyboard import board, propose
    from .trims import is_filler

    file = {
        "name": "take.mp4",
        "path": str(ctx.take / "take.mp4"),
        "duration": SAMPLE_SECONDS,
        "language": "en",
        "role": "talk",
        "words": words,
        "shots": [],
        "problem": "",
    }
    look = {"files": [file]}
    units = board.units_of(look, ctx.profile)
    plan = propose.rules_plan(look, units, ctx.profile)
    plan.title = read_artifact(ctx.w("plan.json"), "plan")["topic"].strip()
    if not plan.title:
        # A hesitation in the middle of a phrase can leave the uncut transcript without a usable title.
        spoken = " ".join(w["w"] for w in words if not is_filler(w["w"]))
        plan.title, _ = rules_topic([spoken])
    story = board.lay_out(look, units, plan, ctx.profile)
    text = " ".join(b["heard"]["text"] for b in story["beats"] if b["keep"])
    if not 2 <= len(story["title"]) <= 150 or not PHRASES.search(text):
        return False
    if ctx.p("captions.mode") == "off":
        return True
    if languages.base(ctx.w("subtitle-language.txt").read_text(encoding="utf-8").strip()) != "en":
        return False
    cues = captions.get("cues", [])
    text = " ".join(cue["text"] for cue in cues)
    if not PHRASES.search(text):
        return False
    if ctx.p("captions.burn"):
        from . import caption_fonts, captions_place

        family = str(ctx.p("brand_values.font") or ctx.p("captions.font") or "Inter")
        font = captions_place.font_file(family, bool(ctx.p("captions.bold")))
        if not font or not caption_fonts.covers(Path(font), {ch for ch in text if not ch.isspace()}, ""):
            return False
    return all(0 <= c["t0"] < c["t1"] <= SAMPLE_SECONDS and c["text"].strip() for c in cues) and all(
        a["t1"] <= b["t0"] for a, b in zip(cues, cues[1:])
    )


def matches(receipt: dict, requested: dict) -> bool:
    """An installed package or the output of another computer is insufficient."""
    return bool(receipt.get("verified")) and all(receipt.get(k) == requested[k] for k in ("job", "computer", "model", "revision"))


def _plugin_result(eid: str, root: Path) -> dict:
    """Only a verified managed renderer can run. This does not grant access to any projects."""
    from . import plugin_install, plugin_inventory, plugin_render, plugin_samples

    started = time.monotonic()
    try:
        if not plugin_inventory.status(eid, work=root)["ready"]:
            return _row("extras", PLUGINS[eid], "skipped", "Check the installation first.")
        with plugin_install.use(eid), tempfile.TemporaryDirectory(dir=root) as folder:
            plugin = plugin_inventory.status(eid, work=root)
            if not plugin["managed"] or not plugin["ready"]:
                raise ValueError("The plugin changed.")
            # The installer decodes the rendered sample and rejects blank or malformed frames.
            plugin_render.sample(eid, plugin_samples.request(eid), Path(folder))
        return _row(
            "extras",
            PLUGINS[eid],
            "ok",
            "Drew a sample on this computer.",
            engine=eid,
            version=plugin["version"],
            digest=plugin["files_sha256"],
            seconds=round(time.monotonic() - started, 2),
        )
    except CHECK_ERRORS:
        return _row("extras", PLUGINS[eid], "failed", "Could not draw the sample.")


def _interview(root: Path) -> Path:
    """Give the edit and optional face checks a private copy of the same reviewed excerpt."""
    source = root / "person.mp4"
    shutil.copyfile(INTERVIEW / "setup.mp4", source)
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SAMPLE_SHA256:
            raise ValueError("The interview sample changed.")
    return source


def _person_check(model: model_choices.Model, interview: Path, folder: Path) -> str:
    """An empty detection output or a uniform alpha mask cannot prove a person was found."""
    from . import models
    from .engines import EngineCtx, face, matte, matte_birefnet, matte_mediapipe

    path = models.model_path(model.model)
    if model.job == "face":
        detector = {"face/yunet": face.yunet, "face/mediapipe": face.mediapipe}[model.engine]
        ctx = EngineCtx("cpu", folder, {"min_score": 0.6, "nms": 0.3}, lambda _: None, threads=2)
        result = detector.run(face.FaceReq(interview, 2, 640), ctx)
        rows = [json.loads(line) for line in result.path.read_text(encoding="utf-8").splitlines()]
        if (
            sum(
                any(
                    0 <= x < x + w <= 1 and 0 <= y < y + h <= 1 and w * h > 0.005 and 0.6 <= score <= 1
                    for x, y, w, h, score in row["boxes"]
                )
                for row in rows
            )
            < 2
        ):
            raise ValueError("No face across the sample.")
        return "Found a face across the interview."
    if model.job == "landmarks":
        from .stages.skin import _Landmarker

        with closing(_Landmarker(path)) as tracker:
            for i, frame in enumerate(matte.decode_range(interview, 0, 2, 2, 2, tail_clone=0)):
                points = tracker.detect(frame, i * 500)
                if (
                    points is None
                    or points.shape != (478, 2)
                    or not np.isfinite(points).all()
                    or np.ptp(points, axis=0).min() < 20
                ):
                    raise ValueError("No face positions.")
            if tracker.ts != 500:
                raise ValueError("Missing face frame.")
        return "Followed the face in the interview."
    engine = {"matte/birefnet": matte_birefnet.birefnet, "matte/mediapipe": matte_mediapipe.mediapipe_matte}[model.engine]
    param = "model" if model.engine == "matte/birefnet" else "mediapipe_model"
    ctx = EngineCtx("cpu", folder, {param: model.variant}, lambda _: None, threads=2)
    result = engine.run(matte.MatteReq(interview, 0, 2, 30, tail_clone=0), ctx)
    masks = list(matte.read_alpha(result.alpha, threads_=2))
    if len(masks) != 2 or not all(
        a.shape == (360, 640) and np.isfinite(a).all() and min((a > 0.8).mean(), (a < 0.2).mean()) > 0.03 for a in masks
    ):
        raise ValueError("Missing subject or background.")
    return "Separated the speaker from the background."


def _trial_result(job: str, request: dict, root: Path) -> dict:
    from . import sample_picture

    model = next((m for m in model_choices.catalogue() if m.job == job and m.model == request["model"]), None)
    if not model or model.revision != request["revision"]:
        return _row("speech", model_choices.JOBS[job], "failed", "The selected model changed.")
    started = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(dir=root) as folder:
            if job in PEOPLE:
                description = _person_check(model, root / "person.mp4", Path(folder))
            else:
                run, description, _ = sample_picture.prepare(model, "cpu", 2, Path(folder))
                run()
        return _row(
            "speech",
            model_choices.JOBS[job],
            "ok",
            description,
            model=model.model,
            revision=model.revision,
            engine=model.engine,
            seconds=round(time.monotonic() - started, 2),
        )
    except (*CHECK_ERRORS, ImportError, KeyError):
        return _row("speech", model_choices.JOBS[job], "failed", "Could not check this model on the sample.")


def _model_results(requests: list[dict], record: dict, words: list[dict], listened: bool, root: Path) -> list[dict]:
    from . import models

    rows = []
    for request in requests:
        job = request["job"]
        if request["computer"] != "local":
            rows.append(
                _row(
                    "computers",
                    model_choices.JOBS[job],
                    "skipped",
                    "The example stayed here.",
                    where="Paired computer",
                    paired_job=job,
                )
            )
            continue
        if job in PEOPLE and not (root / "person.mp4").is_file():
            rows.append(_row("speech", model_choices.JOBS[job], "skipped", "The interview example is missing."))
            continue
        if job not in ("speech", "align"):
            rows.append(_trial_result(job, request, root))
            continue
        if job == "speech":
            receipt = {**record, "verified": listened, "job": job, "computer": "local"}
        elif job == "align" and listened and record.get("timing") == "aligned" and any(w.get("aligned") for w in words):
            from . import align

            model = next((m for m in model_choices.catalogue() if m.job == job and m.model == align.MODEL_ID), None)
            try:
                verified = bool(model and models.model_path(model.model))
            except CHECK_ERRORS:
                verified = False
            receipt = dict(
                job=job,
                model=align.MODEL_ID,
                revision=model.revision if model else "",
                computer="local",
                verified=verified,
            )
        else:
            rows.append(_row("speech", model_choices.JOBS[job], "skipped", "No matching result."))
            continue
        if not matches(receipt, request):
            rows.append(_row("speech", model_choices.JOBS[job], "failed", "This model or computer did not run the check."))
        elif job != "speech":
            rows.append(
                _row(
                    "speech",
                    model_choices.JOBS[job],
                    "ok",
                    "Matched the words to the sound.",
                    model=receipt["model"],
                    revision=receipt["revision"],
                )
            )
    return rows


def _sample_profile(selected: profiles.Profile, data: dict) -> profiles.Profile:
    """Keep speech, caption and pacing choices. Never inherit footage, generators, external services or plugin grants."""
    from .feedback import subtitle_lock

    with profiles.as_if({}, kinds={"builtin"}):
        base = profiles.load(
            "builtin:talking-head",
            overrides=[
                "llm.provider=none",
                "models.auto_fetch_core=false",
                "hardware.remote=off",
                "hardware.threads=4",
                "hardware.parallel=2",
                "render.width=640",
                "render.height=360",
                "skin.enabled=false",
                "audio.denoise=off",
                "sound.music=none",
                "sound.ambience=none",
                "sound.sfx=off",
                "transcribe.sign_names=false",
            ],
        )
    keys = selected.subset(
        [
            "captions",
            "cut.max_pause",
            "cut.pre_roll",
            "cut.post_roll",
            "transcribe.engine",
            "transcribe.model",
            "transcribe.english_only",
            "transcribe.align",
            "transcribe.language",
            "transcribe.whisper_cpp_model",
            "hardware.accel",
            "hardware.encode",
            "brand_values.font",
            "brand_values.accent_color",
            "brand_values.text_color",
            "brand_values.outline_color",
        ]
    )
    for k, v in keys.items():
        base.values[k] = v
        base.source[k] = selected.source[k]
    if (
        data.get("language", "auto") != "auto"
        and selected.get("transcribe.language") == "auto"
        and not profiles._locked(["transcribe.language"], selected.get("locks") or [])
    ):
        base.values["transcribe.language"] = data["language"]
        base.source["transcribe.language"] = "--set"
    if "captions" in data and not subtitle_lock(selected.get("locks")):
        base.values.update({"captions.mode": "running" if data["captions"] else "off", "captions.burn": data["captions"]})
    return base


def _local_steps(ran: dict, state: dict) -> dict:
    """A cache hit is absent from devices.ran. A worker run cannot count for this local sample."""
    steps = {s["step"]: s for d in ran["devices"] if not d["device"].startswith("Worker:") for s in d["steps"]}
    for name in ("transcribe", "cut", "plan", "captions", "render"):
        if name not in steps or name not in state or steps[name].get("worker_reason") or state[name].get("fallbacks"):
            raise ValueError("Missing result or unexpected fallback.")
    return steps


def _run(folder: Path, source: Path, profile: profiles.Profile, transcript: bool) -> tuple[list[dict], dict, list[dict], Path]:
    from .pipeline import Ctx, run

    folder.mkdir()
    take = folder / "take.mp4"
    shutil.copyfile(source, take)
    if transcript:
        # An explicitly limited route. The recognition run never gets these words, this job's directory or its cache.
        shutil.copyfile(INTERVIEW / "setup.json", folder / "transcript.json")
        profile = replace(
            profile,
            values={**profile.values, "transcribe.engine": "sidecar", "transcribe.language": "en", "transcribe.align": "none"},
            model_decisions={},
        )
    ctx = Ctx(take=folder, outdir=folder / "_rushes" / "example", profile=profile)
    if not run(ctx, stop="render", force=True):
        raise ValueError("The sample edit failed.")
    record = read_artifact(ctx.w("transcribe.json"), "transcribe")
    edit = read_artifact(ctx.w("edl.json"), "edl")
    master = read_artifact(ctx.o("master.json"), "master")
    words = read_artifact(ctx.w("words.json"), "words")
    captions = read_artifact(ctx.w("captions.json"), "captions")
    movie = ctx.o("master.mp4")
    if not _story(ctx, words, captions):
        raise ValueError("The sample did not keep the interview.")
    if master["captions_burned"] != bool(ctx.p("captions.burn") and ctx.p("captions.mode") != "off"):
        raise ValueError("The captions were missing.")
    ran = devices.ran(ctx.outdir, {"cpu": {}, "gpus": []})
    steps = _local_steps(ran, util.jload(ctx.outdir / "state.json")["stages"])
    rows = []
    if ctx.p("hardware.encode") not in ("auto", master["encoder"]["accel"]):
        rows.append(_row("computers", "Chosen encoder", "failed", "A different encoder wrote the example."))
    if not transcript:
        if not heard(record, words):
            raise ValueError("The recognizer did not hear both phrases.")
        details = {k: record[k] for k in ("model", "revision", "digest", "version", "engine") if k in record}
        rows.append(
            _row(
                "speech",
                "Heard speech",
                "ok",
                "Heard the interview in English.",
                seconds=steps["transcribe"]["seconds"],
                **details,
            )
        )
        if len(edit["pieces"]) == 1:
            # Without alignment the recognizer usually leaves out hesitations. Preserve its own
            # verified receipt, but show where the timing for the cut came from.
            rows.append(_row("speech", "Example transcript", "skipped", "Used the interview transcript to time the cuts."))
            checks, _, _, timed = _run(folder.parent / "timed", source, profile, True)
            return rows + checks, record, words, timed
    if not gap_cut(edit):
        raise ValueError("The edit missed the hesitation or cut into speech.")
    if not verified_export(movie, ctx.w("voice_edit.wav"), source, edit, master, captions):
        raise ValueError("The movie did not play correctly.")
    rows.extend(
        [
            _row(
                "taste", "Made a storyboard", "ok", "Kept the sentence about Venus and Jupiter.", seconds=steps["plan"]["seconds"]
            ),
            _row("taste", "Shortened a hesitation", "ok", "Kept the words on both sides.", seconds=steps["cut"]["seconds"]),
            _row(
                "computers",
                "Exported with sound",
                "ok",
                "Checked the picture and sound across the cut.",
                seconds=steps["render"]["seconds"],
                engine=master["encoder"]["encoder"],
                version=util.ffmpeg_version().split(" Copyright")[0],
            ),
        ]
    )
    return rows, record, words, movie


def _edit(root: Path, data: dict, dirs: list[str]) -> dict:
    from . import model_decision, speech_model

    source = _interview(root)
    rows = []
    try:
        selected = profiles.load(data.get("profile", "talking-head"), dirs)
    except CHECK_ERRORS:
        selected = profiles.load("builtin:talking-head")
        rows.append(_row("taste", "Taste", "failed", "Could not open this taste. Used the built-in example."))
    profile = _sample_profile(selected, data)
    if selected.get("hardware.remote") == "on" or "remote" in selected.section("hardware.where").values():
        rows.append(_row("computers", "Paired computer", "skipped", "The example stayed here."))
    if selected.get("llm.provider") not in ("none", "auto"):
        rows.append(_row("speech", "Writing service", "skipped", "The example used built-in writing."))
    if selected.get("render.watermark"):
        rows.append(_row("taste", "Logo", "skipped", "The example uses no logo."))
    if selected.get("brand_values.font_dir") and profile.get("captions.burn"):
        rows.append(_row("taste", "Custom font", "skipped", "The example uses installed fonts."))
    wanted = data.get("models", [])
    result = None
    note = "Use a transcript or get speech tools."
    if data.get("speech", True):
        try:
            chosen = model_decision.apply(profile)
            speech = (chosen.model_decisions or {}).get("speech", {})
            if languages.base(chosen.get("transcribe.language")) not in ("auto", "en"):
                note = "The sample is in English. We need a recording in your language."
            elif speech.get("computer") not in (None, "", "local") or any(
                m["job"] == "speech" and m["computer"] != "local" for m in wanted
            ):
                note = "The example used a transcript here."
            elif chosen.get("transcribe.engine") not in ("none", "sidecar") and speech_model.state(chosen)["state"] == "ready":
                result = _run(root / "listen", source, chosen, False)
        except CHECK_ERRORS:
            rows.append(_row("speech", "Speech check", "failed", "Could not finish the edit with the selected tools."))
    if result is None:
        rows.append(_row("speech", "Example transcript", "skipped", note))
        try:
            result = _run(root / "transcript", source, profile, True)
        except CHECK_ERRORS:
            rows.append(_row("taste", "Taste", "failed", "Could not use this taste. Used the built-in example."))
            with profiles.as_if({}, kinds={"builtin"}):
                fallback = _sample_profile(profiles.load("builtin:talking-head"), data)
            fallback.values.update({"hardware.accel": "cpu", "hardware.encode": "cpu"})
            result = _run(root / "example", source, fallback, True)
    checks, record, words, movie = result
    rows += checks + _model_results(wanted, record, words, record["engine"] != "sidecar", root)
    rows += [_plugin_result(eid, root) for eid in data.get("features", [])]
    movie.replace(root / "example.mp4")
    return {
        "rows": rows,
        "ready": all(r["state"] == "ok" for r in rows),
        "seconds": round(float(read_artifact(movie.with_suffix(".json"), "master")["runtime"]), 2),
    }


def make(root: Path, destination: Path, data: dict, dirs: list[str]) -> dict:
    """A supervised, offline process. Keep the model store but start with a new edit cache."""
    dirs = [str(d.resolve()) for d in profiles.search_path(dirs)]
    with tempfile.TemporaryDirectory(dir=root, prefix=".rushes-check-", ignore_cleanup_errors=True) as folder:
        env = model_trial._environment(2)
        env.update(
            RUSHES_SETTINGS=str(settings.path().resolve()),
            RUSHES_DATA=str(util.user_data_dir().resolve()),
            RUSHES_CACHE=str(Path(folder) / "cache"),
            RUSHES_PROFILE_SEARCH="extra,user,builtin",
        )
        if "RUSHES_WHISPER_MODEL" in os.environ:
            env["RUSHES_WHISPER_MODEL"] = os.environ["RUSHES_WHISPER_MODEL"]
        with closed.closed_command([sys.executable, "-P", "-m", "rushes.setup_movie"]) as child:
            try:
                result = procs.run_group(
                    child.command,
                    cwd=folder,
                    env=env,
                    input_text=json.dumps([data, dirs]),
                    timeout=120,
                    encoding="utf-8",
                    errors="replace",
                )
            except subprocess.TimeoutExpired:
                raise RushesError("stage_failed", "The example took too long.", fix="Try again with fewer tools.") from None
        if result.returncode:
            raise RushesError(
                "stage_failed", "Rushes could not check the example.", fix="Check the video tools and project folder."
            )
        shutil.copyfile(Path(folder) / "example.mp4", destination)
        return util.jload(Path(folder) / "proof.json")


if __name__ == "__main__":
    sys.addaudithook(model_trial._offline)
    util.jsave("proof.json", _edit(Path.cwd(), *json.load(sys.stdin)))
