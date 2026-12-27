"""Which tool did each job in a run, and why the best one did not (out/features.json ``tools``).

The runner snapshots readiness before the first stage. QA and the final summary both use that snapshot and the
producer artifacts. A row records job, best, used, status, why, fix, ready and the version when the producer recorded
one. Status is best, fallback, off or idle (nothing to do). Explicit alternatives remain visible in the artifact.
Only unexpected fallbacks produce notices, and only those with a ready first choice fail the master check.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from . import __version__, crashed
from .cache import read_text_shared

Cfg = Callable[[str, Any], Any]  # a profile lookup: cfg("graphics.enabled", False)
Ready = dict[str, tuple[bool, str]]  # tool -> (can run here, how to get it)
INSTALL = "rushes tools install best"  # the one step that installs every first choice this computer can run
GENERATION_ON = "set generate.enabled = true"
PORTRAIT = "birefnet-portrait"  # thumbnails cut one still out, so they ask the best model on every computer


def machine(cfg: Cfg, section: Callable[[str], dict] | None = None) -> Ready:
    """Whether each first-choice tool can run on this machine, and the command or key that gets it. No network, no
    model load. ``section``: a profile's ``section(name)`` (its values are flat dotted keys, which ``cfg("generate")``
    does not gather); without it the section is looked up as one value."""
    from . import align, generate, models, tools  # noqa: PLC0415
    from .engines.graphics_cinetic import cinetic_status  # noqa: PLC0415
    from .mediapipe_runtime import NO_BUILD, mediapipe_available, mediapipe_builds, mediapipe_problem  # noqa: PLC0415
    from .util import find_deep_filter, find_normalizer  # noqa: PLC0415

    cin, hf = cinetic_status(), tools.hyperframes_status()
    asked = section("generate") if section else cfg("generate", {}) or {}
    generators = {p["id"]: p for p in generate.provider_status(asked)}
    there = {i for i, p in generators.items() if p["available"] or generate.installed(i, asked)}  # busy now is not missing

    def gen(*names: str, how: str) -> tuple[bool, str]:
        return any(n in i for i in there for n in names), how

    def makes(what: str, how: str) -> tuple[bool, str]:
        """Only a service this edit may use counts, whatever else is on the computer (``generate.enabled``, ``provider``)."""
        kind = generate.Capability(what)
        if generate.makers(kind, {"enabled": True, **asked}):
            return True, how
        return False, GENERATION_ON if generate.makers(kind, {**asked, "enabled": True}) else how

    matte = tools.birefnet_model(cfg("hardware.accel", "auto"), cfg("matte.params.model", "auto"), downloaded=True)
    own_model = matte not in (tools.birefnet_model(), PORTRAIT)  # named in the profile: the one step gets another
    get_matte = f"rushes models fetch {matte}" + (" (requires a download of its own)" if own_model else "")
    have_ort, have_ocr = (importlib.util.find_spec(m) is not None for m in ("onnxruntime", "rapidocr"))
    fetched = {m["id"] for m in models.listing() if m["status"] == "fetched"}
    blocked = align.readiness()
    get_mediapipe = mediapipe_problem() or (INSTALL if mediapipe_builds() else NO_BUILD)
    cpp_model = os.environ.get("RUSHES_WHISPER_MODEL") or cfg("transcribe.whisper_cpp_model", "")
    cpp = shutil.which(os.environ.get("RUSHES_WHISPER_BIN") or "whisper-cli")
    ready = {
        "faster-whisper": (
            importlib.util.find_spec("faster_whisper") is not None,
            f"{INSTALL}, or bring a transcript.json",
        ),
        "whisper.cpp": (
            bool(cpp and cpp_model and Path(cpp_model).expanduser().is_file()),
            "install whisper-cli and set transcribe.whisper_cpp_model",
        ),
        "CTC": (blocked is None, INSTALL if blocked else "check the transcript and re-run transcribe"),
        "YuNet": (have_ort and "yunet" in fetched, INSTALL),
        "MediaPipe": (mediapipe_available() and "mediapipe-face-landmarker" in fetched, get_mediapipe),
        "MediaPipe people finder": (
            mediapipe_available() and "mediapipe-selfie-multiclass" in fetched,
            get_mediapipe,
        ),
        "RapidOCR": (have_ort and have_ocr, INSTALL),
        "Cinetic": (bool(cin["ok"]), INSTALL),
        "HyperFrames": (bool(hf["ok"]), tools.INSTALL_CMD),
        "earshot": gen("earshot", how=INSTALL),
        "DeepFilterNet": (find_deep_filter() is not None, "rushes tools install deepfilternet"),
        "BiRefNet cut-out": (
            have_ort and matte in fetched,
            get_matte,
        ),
        "BiRefNet portrait": (have_ort and PORTRAIT in fetched, f"rushes models fetch {PORTRAIT}" if have_ort else INSTALL),
        "a local scene model": gen("flux2", how="rushes tools install best (requires a compatible GPU, docs/generate.md)"),
        "a video generator": makes("video-clip", "run WanGP and set generate.enabled = true (docs/how-to/wangp.md)"),
        "a music generator": makes("music", "set up a service that makes music (docs/generate.md)"),
        "an image service": makes("image", "set up an image service (docs/generate.md)"),
        "the chosen encoder": (True, "rushes doctor shows which encoders work"),
    }

    if (own := sound_maker(cfg)) not in ("", EARSHOT):
        reason = next((p.get("reason") for p in generators.values() if p["id"] == own), None)
        ready[own] = (own in there, reason or f'check generate.providers."{own}" (docs/generate.md)')
    if cfg("audio.chain", "voice") == "simple":
        ready["ffmpeg-normalize"] = (find_normalizer() is not None, INSTALL)
    return ready


def _load(outdir: Path, rel: str) -> dict:
    try:
        doc = json.loads(read_text_shared(Path(outdir) / rel))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _engine_version(outdir: Path, stage: str, engine: str | None) -> str | None:
    """The version of the engine a stage ran with, from the record of the run that did the work."""
    record = (_load(outdir, "state.json").get("stages") or {}).get(stage) or {}
    return next((str(e["version"]) for e in record.get("engines") or [] if e.get("engine") == engine and e.get("version")), None)


def _row(job: str, best: str, used: str | None, status: str, why: str = "", fix: str = "") -> dict:
    # a reason can hold what a program said: the folders of this computer are nobody's business in a report
    return {"job": job, "best": best, "used": used, "status": status, "why": crashed.plain(why), "fix": fix}


AGAIN = "check that the service answers, then run the step again with --force"


NOT_ALLOWED = {"ready": False}  # a rule of this edit said no: told, and never a tool that failed


def _stand_in(job: str, best: str, used: str, made: Iterable[dict]) -> dict | None:
    """The row for a job in which something was made before for another size, length or model; None when nothing was."""
    old = [m for m in made if m.get("stand_in")]
    if not old:
        return None
    failed = [m for m in old if not m.get("refused")]
    return _row(job, best, used, "fallback", str((failed or old)[0]["stand_in"]), AGAIN) | ({} if failed else NOT_ALLOWED)


def _generation_off(cfg: Cfg) -> str:
    """The setting that keeps this edit from having anything made, "" while it may."""
    if not cfg("generate.enabled", True):
        return "generate.enabled = false"
    return 'generate.provider = "none"' if cfg("generate.provider", "auto") == "none" else ""


ENGINE_NAMES = {"graphics/cinetic": "Cinetic", "graphics/hyperframes": "HyperFrames"}


def _graphics(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best, doc = "motion graphics", "Cinetic", _load(outdir, "work/graphics.json")
    cues = doc.get("cues") or []
    ids = _load(outdir, "out/master.json").get("overlay_ids")
    delivered = [c for c in cues if ids is None or c.get("id") in ids]
    engines = {str(c.get("engine") or doc.get("engine")) for c in delivered}
    version = ", ".join(sorted({str(c["version"]) for c in delivered if c.get("version")})) or None
    used = sorted(ENGINE_NAMES.get(e, e) for e in engines)
    if not cfg("graphics.enabled", False):
        return _row(job, best, None, "off", "graphics.enabled = false", "set graphics.enabled = true")
    lost = [
        s
        for s in doc.get("skipped", [])
        if s.get("cinetic_status") in ("blank", "failed", "unavailable")
        or (
            "cinetic_status" not in s
            and ("QA removed a blank cue" in s["reason"] or "QA found no non-blank frames" in s["reason"])
        )
    ]
    # the studio reads "left out" and "did not reach the master": a card that is missing is no card drawn by another tool
    failed, gone = [f"left out: {s['reason']}" for s in lost], [s.get("t") for s in lost]
    accepted = []
    for c in cues:
        label = c.get("id") or c.get("kind") or "card"
        if c.get("cinetic_status") == "unsupported" and c.get("engine_reason"):
            accepted.append(f"{label}: {c['engine_reason']}")
        elif ids is not None and c.get("id") not in ids:
            failed.append(f"{label} did not reach the master")
            gone.append(c.get("out0"))
        elif (c.get("engine") or doc.get("engine")) != "graphics/cinetic":
            reason = c.get("engine_reason")
            failed.append(f"{label}: {reason or 'no Cinetic result'}")
    if not cues and not failed:
        return _row(job, best, None, "idle", str(doc.get("reason") or "no card had a place to go"))
    engine = cfg("graphics.engine", "auto")
    if engine not in ("auto", "graphics/cinetic", "cinetic"):
        return _row(
            job, best, " and ".join(used) or None, "fallback", f"graphics.engine = {engine!r}", 'set graphics.engine = "auto"'
        ) | {"version": version}
    fix = ("check the card and re-run graphics and render" if ready[best][0] else ready[best][1]) if failed else ""
    return _row(
        job,
        best,
        " and ".join(used) or None,
        "fallback" if failed else "best" if best in used else "idle",
        "; ".join(failed + accepted),
        fix,
    ) | {"version": version, **({"at": min(at)} if (at := [t for t in gone if t is not None]) else {})}


EARSHOT = "earshot"


def sound_maker(cfg: Cfg) -> str:
    """Who makes the sound effects first in this edit: the service ``sound.sfx_source`` names, else the first one listed in
    ``generate.preference`` that makes sounds, else earshot or a better one on this computer. "" for the built-in sounds."""
    source = str(cfg("sound.sfx_source", "auto") or "auto")
    if source in ("pack", "none"):
        return ""
    if source in (EARSHOT, f"local:{EARSHOT}"):
        return EARSHOT
    from . import generate  # noqa: PLC0415

    listed = cfg("generate.preference", None) or []
    listed = [listed] if isinstance(listed, str) else [str(one) for one in listed]
    makers = generate.sound_providers(source, {"preference": listed})
    first = next(
        (m.id for m in makers if source != "auto" or m.id in listed or m.available()), EARSHOT if source == "auto" else ""
    )
    return EARSHOT if first == f"local:{EARSHOT}" else first


def _sfx(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "sound effects", sound_maker(cfg) or EARSHOT
    doc = _load(outdir, "work/sfx.json")
    events = doc.get("events") or []
    if str(cfg("sound.sfx", "off") or "off") in ("off", "none", "False"):
        return _row(job, best, None, "off", "sound.sfx is off", 'set sound.sfx = "subtle"')
    family = str(cfg("sound.sfx_family", "off") or "off")
    if family != "off" and not events:
        return _row(job, best, None, "idle", doc.get("reason") or "no picture event to sound")
    mine = {best, "local:earshot"} if best == EARSHOT else {best}
    skipped = doc.get("skipped") or []
    missed = [e for e in events + skipped if e.get("generation_failure")]
    failures = [e["generation_failure"] for e in missed if not e.get("generation_refused")]
    refusals = [e["generation_failure"] for e in missed if e.get("generation_refused")]
    for e in skipped:
        if (
            e.get("asset")
            and not e.get("generation_failure")
            and not ((e.get("generated") or {}).get("provider") in mine and e.get("reason"))
        ):
            failures.append(f"no recorded {best} result and placement reason")
    if not events:
        if failures:
            return _row(job, best, None, "fallback", "; ".join(failures))
        if refusals:
            return _row(job, best, None, "fallback", refusals[0], "see docs/generate.md") | NOT_ALLOWED
        reasons = [e["reason"] for e in skipped if (e.get("generated") or {}).get("provider") in mine and e.get("reason")]
        return _row(job, best, None, "idle", "; ".join(reasons) or "no picture event to sound")
    mix = _load(outdir, "out/master.json").get("mix", doc.get("mix"))
    if mix is not None and (mix != "work/mix_sfx.wav" or mix != doc.get("mix")):
        return _row(job, best, None, "fallback", "the effects mix did not reach the master", "re-run sfx and render")
    if family != "off":  # sounds of our own that belong together: asked for by name, so no second choice
        made = f"the {doc.get('family', family)} sound family"
        why, version = f"sound.sfx_family = {family!r}", f"rushes {__version__}"
        return _row(job, best, made, "fallback", why, 'set sound.sfx_family = "off"') | {"version": version}
    providers = {g["provider"]: g.get("version") for e in events if (g := e.get("generated")) and g.get("provider")}
    if providers:
        good = not missed and not failures and all((e.get("generated") or {}).get("provider") in mine for e in events)
        why = "" if good else "; ".join(dict.fromkeys(failures or refusals)) or f"{best} did not deliver every sound"
        return _row(job, best, " and ".join(sorted(providers)), "best" if good else "fallback", why) | {
            "version": ", ".join(str(v or "unknown") for v in providers.values()),
            **(NOT_ALLOWED if refusals and not failures else {}),
        }
    ok, how = ready.get(best, (False, ""))
    if not sound_maker(cfg):
        source = cfg("sound.sfx_source", "auto")
        return _row(job, best, "built-in sounds", "fallback", f"sound.sfx_source = {source!r}", 'set sound.sfx_source = "auto"')
    if refusals and not failures:
        return _row(job, best, "built-in sounds", "fallback", refusals[0], "see docs/generate.md") | NOT_ALLOWED
    away = "is not installed" if best == EARSHOT else "is not ready"
    why = ("; ".join(dict.fromkeys(failures)) or f"no {best} result recorded") if ok else f"{best} {away}"
    return _row(job, best, "built-in sounds", "fallback", why, "" if ok else how)


def _transcription(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "transcription", "faster-whisper"
    doc = _load(outdir, "work/transcribe.json")
    engine = doc.get("engine")
    requested = cfg("transcribe.engine", "auto")
    if requested == "whisper.cpp":
        best = requested
    if requested == "none":
        return _row(job, best, None, "off", "transcribe.engine = none")
    if not engine:
        return _row(job, best, None, "idle", "no transcription record")
    if engine == "none":
        return _row(job, best, None, "fallback", "no recogniser ran")
    if engine == "sidecar":
        return _row(job, best, engine, "idle", "the take supplied a transcript")
    if doc.get("words") == 0:
        heard = bool(doc.get("speech_gaps"))
        why = f"{engine} returned no words, though speech is heard" if heard else "no speech was heard"
        fix = "check the language (transcribe.language), or put a transcript.json in the project folder" if heard else ""
        return _row(job, best, None, "fallback" if heard else "idle", why, fix)
    # Automatic selection prefers a configured whisper.cpp binary and model.
    if requested == "auto" and engine == "whisper.cpp":
        best = engine
    if engine != best:
        return _row(job, best, engine, "fallback", f"{best} did not produce the transcript") | {"version": doc.get("version")}
    return _row(job, best, engine, "best") | {"version": doc.get("version")}


def _alignment(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "word alignment", "CTC"
    doc = _load(outdir, "work/transcribe.json")
    mode = cfg("transcribe.align", "auto")
    if mode == "none" or cfg("transcribe.engine", "auto") == "none":
        return _row(job, best, None, "off", "alignment or transcription is off")
    if doc.get("timing") == "aligned":
        quality = doc.get("alignment") or {}
        if quality.get("aligned") == 0:
            # it ran on every word and trusts none of them: that is the sound (a loudspeaker, an echo), not the tool
            why = "CTC ran, but the speech is too unclear for exact word times; the recogniser's times are used"
            return _row(job, best, None, "idle", why, "check the transcript, and cuts close to a word")
        return _row(job, best, best, "best") | {"version": quality.get("version")}
    issue = doc.get("align") or {}
    if issue:
        status = "fallback" if issue.get("rerun") else "idle"
        return _row(job, best, None, status, issue["problem"], issue["fix"])
    if mode == "ctc" and doc.get("words"):
        return _row(job, best, None, "fallback", "no aligned words were recorded")
    return _row(
        job, best, None, "idle", "exact word times supplied" if doc.get("timing") == "sidecar" else "no alignment requested"
    )


SHORT_NOW = "is free: close other programs"  # as ``rushes.generate.scene`` writes it
NO_LANDMARKS = "no face landmarks on any frame of the piece"  # as ``rushes.stages.skin`` writes it


def _skin(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "skin retouch", "MediaPipe"
    if not cfg("skin.enabled", False):
        return _row(job, best, None, "off", "skin.enabled = false")
    doc = _load(outdir, "work/skin.json")
    pieces = list((doc.get("pieces") or {}).values())
    failed = [p["skipped"] for p in pieces if str(p.get("skipped", "")).startswith("skin unavailable")]
    done = any(p.get("face_frames") and not p.get("skipped") for p in pieces)
    if failed:
        return _row(job, best, best if done else None, "fallback", failed[0]) | {"version": doc.get("version")}
    if done:
        master, mezz = _load(outdir, "out/master.json"), _load(outdir, "work/mezz.json")
        # the blur writes the pieces after the retouch, with the retouch in them
        lost = master.get("mezzanine_writer") not in (None, "skin", "bokeh") or not master.get("mezzanine_pieces", 1)
        if doc.get("role") != "cam" and mezz and lost:
            return _row(job, best, None, "fallback", "the retouched pieces did not reach the master", "re-run skin and render")
        return _row(job, best, best, "best") | {"version": doc.get("program") or doc.get("version")}
    if any(p.get("skipped") == NO_LANDMARKS for p in pieces):  # a turned head, or a tool that gives nothing back
        why = "MediaPipe found no face where one was tracked, so nothing was retouched"
        return _row(job, best, None, "fallback", why, "look at the face in Review, or set skin.enabled = false") | {
            "ready": False
        }
    return _row(job, best, None, "idle", doc.get("reason") or "no visible face needed retouching")


def _voice_delivered(outdir: Path) -> bool:
    if not (outdir / "out/master.json").exists():
        return True
    mix = _load(outdir, "out/master.json").get("mix")
    if mix in (None, "work/mix.wav"):  # None: a master from before the record existed, which proves nothing either way
        return True
    # SFX always starts with audio's mix.wav and writes mix_sfx.wav only for placed events.
    sfx = _load(outdir, "work/sfx.json")
    return mix == "work/mix_sfx.wav" and sfx.get("mix") == mix and bool(sfx.get("events"))


def _blur_delivered(outdir: Path, bokeh: dict) -> bool:
    if not (outdir / "out/master.json").exists():
        return True
    master = _load(outdir, "out/master.json")
    made = {key: p for key, p in bokeh["pieces"].items() if not p.get("skipped")}
    if bokeh.get("role") == "cam":
        # Only the full-frame layout clips are refreshed from blurred camera pieces.
        shown = master.get("overlay_ids") or []
        clips = [
            a["body"]
            for a in _load(outdir, "work/layout.json").get("appearances", [])
            if a.get("overlay") in shown and a.get("body")
        ]
        return all(
            p.get("output") and all(any(a <= start and end <= z for a, z in clips) for start, end in p["output"])
            for p in made.values()
        )
    mezz = _load(outdir, "work/mezz.json")
    files = {k: p for k, p in mezz.get("pieces", {}).items() if p.get("file")}
    return (
        master.get("mezzanine_writer") == mezz.get("writer") == "bokeh"
        and master.get("mezzanine_pieces") == len(files)
        and all(
            key in files and not files[key].get("passthrough") and files[key].get("frames") == piece["frames"]
            for key, piece in made.items()
        )
    )


def _denoise(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "voice clean-up", "DeepFilterNet"
    if cfg("audio.denoise", "auto") == "off":
        return _row(job, best, None, "off", "audio.denoise is off")
    audio = _load(outdir, "work/audio.json")  # the voice chain writes ``stages``, the simple chain a list of ``steps``
    if audio.get("no_speech"):
        return _row(job, best, None, "idle", "no speech in this edit")
    steps = [str(x) for x in audio.get("steps") or [] if str(x).startswith("denoise")]
    done = str((audio.get("stages") or {}).get("denoise") or "") or (steps[0] if steps else "")
    if ("DeepFilterNet" in done or "afftdn" in done) and not _voice_delivered(outdir):
        return _row(job, best, None, "fallback", "the voice mix did not reach the master", "re-run audio, sfx and render")
    if "DeepFilterNet" in done:
        return _row(job, best, best, "best") | {"version": audio.get("denoise_version")}
    if "afftdn" not in done and cfg("audio.denoise", "auto") == "deepfilternet":
        return _row(job, best, None, "fallback", "no denoised audio was recorded")
    if "afftdn" not in done:
        return _row(job, best, None, "idle", done or "the room was quiet enough")
    ok, how = ready[best]
    why = "DeepFilterNet is not installed"
    if ok:
        why, how = "DeepFilterNet produced no usable audio", "check deep-filter and re-run audio"
        if cfg("audio.denoise", "auto") == "afftdn":
            why, how = "audio.denoise = 'afftdn'", 'set audio.denoise = "auto"'
    return _row(job, best, "ffmpeg afftdn", "fallback", why, how) | {"version": audio.get("denoise_version")}


def _loudness(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "loudness", "ffmpeg-normalize"
    audio = _load(outdir, "work/audio.json")
    if audio.get("no_speech") and audio.get("stages", {}).get("master"):
        return _row(job, best, None, "idle", "the built-in master bus set loudness for an edit without speech")
    step = next((s for s in audio.get("steps", []) if s.startswith("loudness:")), "")
    if not step:
        return _row(job, best, None, "fallback", "no normalized mix was recorded")
    if not _voice_delivered(outdir):
        return _row(job, best, None, "fallback", "the finished mix did not reach the master", "re-run audio, sfx and render")
    if best in step:
        row = _row(job, best, best, "best")
    else:
        row = _row(job, best, "ffmpeg loudnorm", "fallback", "ffmpeg-normalize did not produce the mix")
    return row | {"version": audio.get("loudness_version")}


def _background(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "background blur", "BiRefNet cut-out"
    if not cfg("bokeh.enabled", False):
        return _row(job, best, None, "off", "bokeh.enabled = false", "set bokeh.enabled = true and matte.enabled = true")
    if not cfg("matte.enabled", False):
        why = "bokeh.enabled is true, but the cut-out it needs is off (matte.enabled = false)"
        return _row(job, best, None, "fallback" if ready[best][0] else "off", why, "set matte.enabled = true")
    bokeh, matte = _load(outdir, "work/bokeh.json"), _load(outdir, "work/matte.json")
    pieces = list((bokeh.get("pieces") or {}).values())
    if any(
        str(p.get("skipped")).startswith("no matte for this piece") or (not p.get("skipped") and not p.get("frames"))
        for p in pieces
    ):
        return _row(job, best, None, "fallback", "no cut-out reached the blur")
    if any(not p.get("skipped") and p.get("frames", 0) > 0 for p in pieces):
        if not _blur_delivered(outdir, bokeh):
            return _row(job, best, None, "fallback", "the blurred pieces did not reach the master", "re-run bokeh and render")
        engine = matte.get("engine")
        if engine == "matte/birefnet":
            return _row(job, best, engine, "best") | {"version": matte.get("version")}
        return _row(job, best, engine, "fallback", "no BiRefNet cut-out was used")
    return _row(job, best, None, "idle", str(bokeh.get("reason") or "no shot needed it"))


def _generated_inserts(cfg: Cfg) -> list[str]:
    return [n for n, i in (cfg("broll.inserts", {}) or {}).items() if str((i or {}).get("generate") or "").strip()]


def _insert_maker(cfg: Cfg, names: Iterable[str]) -> str:
    """What makes these inserts: a still picture is no job for a service that makes clips."""
    inserts = cfg("broll.inserts", {}) or {}
    stills = [(inserts[n] or {}).get("generate_as") == "still" for n in names]
    return "an image service" if stills and all(stills) else "a video generator"


def _broll(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    asked = _generated_inserts(cfg)
    job, best = "generated B-roll", _insert_maker(cfg, asked)
    if not asked:
        return _row(job, best, None, "idle", "no insert asks for a generated clip")
    if not cfg("broll.enabled", True):
        return _row(job, best, None, "off", "broll.enabled = false", "set broll.enabled = true")
    ingested = _load(outdir, "work/ingest.json").get("broll") or {}
    asked = [n for n in asked if not (ingested.get(n) or {}).get("file") or ingested[n].get("generated")]
    if not asked:
        return _row(job, best, None, "idle", "the take supplied the requested footage")
    ids = _load(outdir, "out/master.json").get("overlay_ids")
    plan = _load(outdir, "work/broll.json")
    spans = plan.get("spans") or []
    made = {s.get("insert"): s["generated"] for s in spans if s.get("generated") and (ids is None or s.get("overlay") in ids)}
    # Before placement a partial run can report what ingest produced. A master always needs a matching span.
    if not (outdir / "out/master.json").exists() and not (outdir / "work/broll.json").exists():
        made = {n: i["generated"] for n, i in ingested.items() if i.get("generated")}
    if _of_the_board(plan, cfg("broll.inserts", {}) or {}):
        return _row(job, best, None, "idle", "the approved storyboard shows other pictures")
    left_out = {
        n: why for n in asked if n not in made and (ingested.get(n) or {}).get("generated") and (why := _left_out(plan, n))
    }
    missing = set(asked) - made.keys() - left_out.keys()
    shown = [n for n in asked if n in made]
    used = ", ".join(sorted({made[n].get("provider") or best for n in shown}))
    old = _stand_in(job, best, used, (made[n] for n in shown))
    if old:
        by = _insert_maker(cfg, [n for n in shown if made[n].get("stand_in") and not made[n].get("refused")])
        old = {"ready": ready[by][0]} | old
    if missing and (off := _generation_off(cfg)):
        return _row(job, best, None, "off", off, GENERATION_ON)
    not_made = _load(outdir, "work/ingest.json").get("broll_not_made") or {}
    if lost := {n for n in missing if (ingested.get(n) or {}).get("generated")}:  # the service did its part
        why = f"{len(lost)} generated insert(s) did not reach the master"
        return _row(job, best, None, "fallback", why, "re-run broll and render") | {"ready": True}
    if broke := missing - not_made.keys():
        why = f"{len(broke)} requested generated insert(s) did not reach the master"
        ok, how = ready[_insert_maker(cfg, broke)]
        return _row(job, best, None, "fallback", why, AGAIN if ok else how) | {"ready": ok}
    if missing and not (old and old["ready"]):
        return _row(job, best, None, "fallback", str(not_made[min(missing)]), "see docs/generate.md") | NOT_ALLOWED
    if old:
        return old
    versions = ", ".join(sorted({made[n]["version"] for n in shown if made[n].get("version")})) or None
    if by_rule := {n: why for n, why in left_out.items() if HIDDEN not in why}:
        why = "; ".join(f"{n} was made and left out: {why}" for n, why in sorted(by_rule.items()))
        fix = "nothing is wrong with the service: change what the reason names, or take the insert out"
        return _row(job, best, used or None, "fallback", why, fix) | {"ready": False, "version": versions}
    if not shown:
        return _row(job, best, None, "idle", next(iter(left_out.values())))
    return _row(job, best, used, "best") | {"version": versions}


HIDDEN = "vetoed in review"  # as ``rushes.broll`` writes it


def _of_the_board(plan: dict, inserts: dict) -> bool:
    """The extra pictures are those of the approved storyboard, so nobody asks for the inserts of the profile."""
    by_name = set(plan.get("inserts") or {}) - set(inserts)  # its files are named in work/broll.json, and are no inserts
    return bool(by_name) or str(plan.get("reason") or "").startswith("the approved storyboard")


def _left_out(plan: dict, name: str) -> str:
    """Why the edit itself does not show this insert although its clip was made (work/broll.json), "" when it says nothing."""
    if any(s.get("insert") == name for s in plan.get("spans") or []):
        return ""
    whys = [str(d.get("reason") or "") for d in plan.get("dropped") or [] if d.get("insert") == name]
    whys = [w for w in whys if w]
    if whys:  # hidden in one place and left out by a rule in another: without the person it would be there
        return next((w for w in whys if HIDDEN in w), whys[0])
    if plan.get("reason"):
        return str(plan["reason"])
    return "its words are not in the edit" if "inserts" in plan else ""


FACES = {"face/yunet": "YuNet", "face/mediapipe": "MediaPipe"}


def _faces(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    """Who finds the speaker's face: framing, captions, cards, skin and thumbnails all go by it."""
    job, best = "face finding", "YuNet"
    rushes = list((_load(outdir, "work/analysis.json").get("rushes") or {}).values())
    if not rushes:
        return _row(job, best, None, "idle", "no picture was looked at")
    engines = {r.get("face_engine") for r in rushes}
    if None in engines:
        why = next((str(r["face_reason"]) for r in rushes if r.get("face_reason")), "no face engine ran")
        return _row(job, best, None, "fallback", why)
    used = " and ".join(sorted(FACES.get(e, e) for e in engines))
    version = ", ".join(sorted({v for e in engines if (v := _engine_version(outdir, "analyze", e))})) or None
    good = engines == {"face/yunet"}
    return _row(job, best, used, "best" if good else "fallback", "" if good else "YuNet did not look for the faces") | {
        "version": version
    }


def _scene_used_cut_out(scene: dict) -> bool:
    if "cut_out_frames" not in scene:
        return scene.get("cut_out") is True
    frames = scene["cut_out_frames"]
    return type(frames) is int and frames > 0


def _camera_idle(camera: dict) -> bool:
    if camera.get("overlays") != []:
        return False
    if groups := camera.get("groups"):
        return isinstance(groups, list) and all(isinstance(g, dict) and g.get("corner") == "hidden" for g in groups)
    if pieces := camera.get("pieces"):
        return isinstance(pieces, dict) and all(isinstance(p, dict) and p.get("skipped") for p in pieces.values())
    return str(camera.get("reason") or "").startswith("needs a camera rush")


def _speaker(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "speaker cut-out", "BiRefNet cut-out"
    if not cfg("matte.enabled", False):
        return _row(job, best, None, "off", "matte.enabled = false")
    doc = _load(outdir, "work/matte.json")
    pieces = list((doc.get("pieces") or {}).values())
    made = [p for p in pieces if p.get("frames") and not p.get("skipped")]
    if not made:
        why = doc.get("reason") or next((p["skipped"] for p in pieces if p.get("skipped")), "no part of the video needed one")
        return _row(job, best, None, "idle", str(why))
    camera = _load(outdir, "work/camoverlay.json")
    shown = _load(outdir, "out/master.json").get("overlay_ids") or []
    cut = {o.get("id") for o in camera.get("overlays") or [] if o.get("style") == "cutout"}
    camera_used = bool(cut) and cut <= set(shown)
    bokeh = _load(outdir, "work/bokeh.json")
    blurred = cfg("bokeh.enabled", False) and any(
        p.get("frames") and not p.get("skipped") for p in (bokeh.get("pieces") or {}).values()
    )
    scenes = _load(outdir, "work/type.json").get("scenes")
    words = isinstance(scenes, list) and any(
        isinstance(scene, dict) and scene.get("id") in shown and _scene_used_cut_out(scene) for scene in scenes
    )
    if not (camera_used or words or (blurred and _blur_delivered(outdir, bokeh))):
        skipped = cfg("stages.skip", []) or []
        effects = {
            "spokentype": (cfg("graphics.type", {}) or {}).get("where", "off") != "off",
            "bokeh": cfg("bokeh.enabled", False),
            "camoverlay": cfg("camoverlay.enabled", False)
            and cfg("camoverlay.style", "rounded") == "cutout"
            and not _camera_idle(camera),
        }
        active = [name for name, on in effects.items() if on and name not in skipped]
        if not active:
            return _row(job, best, None, "idle", "No effect in this edit needs the speaker's cut-out.")
        why = "The records do not show that the speaker's cut-out reached the finished video."
        # After a resume, the old plan can suggest a step to retry but cannot prove which effects used the cut-out.
        consumers = {name for p in made for name in p.get("consumers") or []}
        step = next((name for name in active if name in consumers), active[0])
        return _row(job, best, None, "fallback", why, f"re-run {step} and render")
    engine = doc.get("engine")
    good = engine == "matte/birefnet"
    return _row(job, best, engine, "best" if good else "fallback", "" if good else "BiRefNet did not make the cut-out") | {
        "version": doc.get("version")
    }


def _screen_text(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "private text on screen", "RapidOCR"
    if not (cfg("scan.enabled", True) and cfg("scan.ocr", False)):
        return _row(job, best, None, "off", "scan.ocr = false")
    coverage = _load(outdir, "work/scan.json").get("coverage") or {}
    states = set((coverage.get("ocr") or {}).values())
    if not states:
        return _row(job, best, None, "idle", "no picture was read")
    if states != {"sampled"}:
        return _row(job, best, None, "fallback", "the picture could not be read, so private text may still be in it")
    read = next((str(r["detector"]) for r in coverage.get("records") or [] if str(r.get("detector")).startswith("rapidocr ")), "")
    return _row(job, best, best, "best") | {"version": read.removeprefix("rapidocr ").split(",")[0] or None}


def _signs(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "names on signs", "RapidOCR"
    if not cfg("transcribe.sign_names", True):
        return _row(job, best, None, "off", "transcribe.sign_names = false")
    signs = _load(outdir, "work/transcribe.json").get("signs") or {}
    if signs.get("missed"):
        again = "rushes run <take> --from transcribe --force, or set transcribe.sign_names = false"
        return _row(job, best, None, "fallback", str(signs["missed"]), again if signs.get("broke") else "")
    if signs.get("unread"):
        return _row(job, best, None, "idle", str(signs["unread"]))
    if signs:
        return _row(job, best, best, "best") | {"version": signs.get("version")}
    return _row(job, best, None, "idle", "no spoken name to look for")


def _music(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "generated music", "a music generator"
    if cfg("audio.music", "") or not str(cfg("audio.music_generate", "") or "").strip():
        return _row(job, best, None, "idle", "no music was asked for")
    audio = _load(outdir, "work/audio.json")
    made = audio.get("generated_music") or {}
    if not made.get("provider"):
        if off := _generation_off(cfg):
            return _row(job, best, None, "off", off, GENERATION_ON)
        if audio.get("music_refused"):
            return _row(job, best, None, "fallback", str(audio["music_refused"]), "see docs/generate.md") | NOT_ALLOWED
        fix = AGAIN if ready[best][0] else ""
        failed = str(audio.get("music_failed") or "")
        if made.get("skipped") and not failed:  # the service answered: the same words get the same music again
            fix = "ask for other music (audio.music_generate), or name a file in audio.music"
        return _row(job, best, None, "fallback", failed or str(made.get("skipped") or "no music was made"), fix)
    if not _voice_delivered(outdir):
        return _row(
            job, best, None, "fallback", "the mix with the music did not reach the master", "re-run audio, sfx and render"
        )
    if row := _stand_in(job, best, str(made["provider"]), [made]):
        return row
    return _row(job, best, str(made["provider"]), "best") | {"version": made.get("version")}


def _pictures(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "pictures in drawn scenes", "an image service"
    if not cfg("scenes.enabled", False) or cfg("scenes.style", "icons") == "icons":
        return _row(job, best, None, "off", "no scene asks for made pictures")
    shown = _load(outdir, "out/master.json").get("overlay_ids")
    scenes = [s for s in _load(outdir, "work/scenes.json").get("scenes") or [] if shown is None or s.get("id") in shown]
    if not scenes:
        return _row(job, best, None, "idle", "no scene is in the video")
    if missed := [s for s in scenes if "pictures" not in s and not s.get("only_drawn")]:
        if off := _generation_off(cfg):
            return _row(job, best, None, "off", off, GENERATION_ON)
        failed = [s for s in missed if not s.get("refused")]
        why = str((failed or missed)[0].get("style_why") or "no picture was made")
        return _row(job, best, "drawn icons", "fallback", why) | ({} if failed else NOT_ALLOWED)
    asked = [p for s in scenes for p in s.get("pictures") or [] if p.get("generated", True)]  # Rushes draws a map and a vehicle
    if not asked:
        why = next((str(s["style_why"]) for s in scenes if s.get("style_why")), "Rushes draws everything in them itself")
        return _row(job, best, None, "idle", why)
    who = {(str(p.get("provider") or best), str(p.get("version") or "")) for p in asked}
    if row := _stand_in(job, best, ", ".join(sorted({w for w, _ in who})), asked):
        return row
    return _row(job, best, ", ".join(sorted({w for w, _ in who})), "best") | {
        "version": ", ".join(sorted({v for _, v in who if v})) or None
    }


def _people(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "people behind large words", "MediaPipe people finder"
    if (cfg("graphics.type", {}) or {}).get("where", "off") == "off":
        return _row(job, best, None, "off", "no large words are asked for")
    people = _load(outdir, "work/type.json").get("people") or {}
    if people.get("missed"):
        return _row(job, best, "faces and movement", "fallback", str(people["missed"]))
    if people.get("engine"):
        return _row(job, best, best, "best") | {"version": people.get("version")}
    return _row(job, best, None, "idle", "no scene needed it")


def _export(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "video export", "the chosen encoder"
    encoder = _load(outdir, "out/master.json").get("encoder") or {}
    if not encoder.get("encoder"):
        return _row(job, best, None, "idle", "no video was written")
    failed = encoder.get("failed") or []
    return _row(
        job,
        best,
        encoder["encoder"],
        "fallback" if failed else "best",
        f"{', '.join(failed)} stopped with an error on this computer" if failed else "",
    ) | {"version": encoder.get("version")}


def cutout_row(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "thumbnail cut-out", "BiRefNet portrait"
    items = _load(outdir, "out/thumbnails.json").get("items") or []
    if not cfg("thumbnails.count", 3):
        return _row(job, best, None, "off", "thumbnails.count = 0")
    made = [i["cutout"] for i in items if i.get("cutout")]
    engines = {str(c.get("engine")) for c in made}
    lost = [str(i["face_reason"]) for i in items if i.get("face_reason") and str(i["face_reason"]) not in NO_PERSON]
    rushes = (_load(outdir, "work/analysis.json").get("rushes") or {}).values()
    if not made and any(r.get("face_engine", "") is None for r in rushes):
        return _row(job, best, None, "idle", "nobody looked for a face (see face finding)")
    if set(lost) == {HARD_FRAME} and any(not i.get("face_reason") for i in items if i.get("cutout")):
        lost = []
    if lost and set(lost) == {HARD_FRAME}:  # the tool ran: another picture is the way out, not another install
        fix = "pick another frame (thumbnails.subject_still, or the thumbnail's frame in edits.json)"
        return _row(job, best, "whole pictures", "fallback", HARD_FRAME, fix) | {"ready": False}
    if lost and not made:
        return _row(job, best, "whole pictures", "fallback", lost[0])
    if not made:
        return _row(job, best, None, "idle", "no person to cut out")
    good = engines == {"matte/birefnet"} and not lost
    why = "" if good else lost[0] if lost else "BiRefNet did not cut the person out"
    models = sorted({" ".join(str(c[k]) for k in ("model", "version") if c.get(k)) for c in made if c.get("model")})
    return _row(job, best, ", ".join(sorted(engines)), "best" if good else "fallback", why) | {
        "version": ", ".join(models) or None
    }


NO_PERSON = ("no face near the picked frame", "no face", "no face in the take", "no analysis", "no person in this concept")
HARD_FRAME = "the matte found no subject on this frame"  # of one picture among others this is the picture, not the tool


def wants_scene(cfg: Cfg) -> bool:
    return (
        cfg("generate.provider", "auto") in ("auto", "local:flux2-klein")
        and cfg("thumbnails.provider_plate", True)
        and bool(cfg("thumbnails.count", 3))
        and cfg("thumbnails.style", "auto") not in ("poster", "band")
    )


def thumbnail_row(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best, doc = "thumbnails", "a local scene model", _load(outdir, "out/thumbnails.json")
    staged = doc.get("staged") or {}
    if not wants_scene(cfg):
        return _row(job, best, None, "off", "staged scenes are disabled")
    if not doc.get("items"):
        return _row(job, best, None, "idle", "no thumbnails in this run")
    if "staged" not in doc:  # nobody presents the video: the stage takes whole pictures and never asks for a scene
        return _row(job, best, None, "idle", "whole pictures of the footage, because nobody presents this video")
    if staged.get("used") and any(i.get("staged") for i in doc["items"]):
        scenes = [scene for item in doc["items"] for scene in (item.get("staged") or {}).get("scenes", {}).values()]
        names = sorted({s["provider"] for s in scenes if s.get("provider")})
        versions = sorted({s["version"] for s in scenes if s.get("version")})
        if row := _stand_in(job, best, ", ".join(names) or "staged scenes", scenes):
            return row
        return _row(job, best, ", ".join(names) or "staged scenes", "best") | {"version": ", ".join(versions) or None}
    ok, how = ready[best]
    why = str(staged.get("reason") or "staged scenes did not run")
    if SHORT_NOW in why:  # it is installed, and something else had the memory: told, and no reason to stop
        fix = "close other programs, then re-run thumbnails"
        return _row(job, best, "frames from the video", "fallback", why, fix) | {"ready": False}
    if staged.get("refused"):
        return _row(job, best, "frames from the video", "fallback", why, "see docs/generate.md") | NOT_ALLOWED
    return _row(job, best, "frames from the video", "fallback", why, "" if ok else how)


JOBS = (
    *(_transcription, _alignment, _signs, _faces, _speaker, _screen_text, _skin, _background, _graphics, _people, _pictures),
    *(_sfx, _denoise, _music, _broll, _export, thumbnail_row, cutout_row),
)
AFTER_QA = (thumbnail_row, cutout_row)

# Every kind of engine and every kind of generated media, with the job above that tells which one ran, or why no row is
# needed. A new kind without a line here fails tests/test_toolreport.py::test_every_family_has_a_job_or_a_reason.
FAMILIES = {
    "asr": "transcription",
    "face": "face finding",
    "matte": "speaker cut-out",
    "graphics": "motion graphics",
    "encode": "video export",
}
NO_ROW = {
    "depth": "The profile names the engine, and a named engine that cannot run stops the edit.",
    "skin": "The same retouch on another device, not a second choice.",
    "bokeh": "The same blur on another device, not a second choice.",
    "matte_finish": "Part of the cut-out, on this computer or a paired one.",
    "qa_alpha": "A check of the cut-out, not part of the video.",
    "audiotag": "For learning a style. No edit uses it.",
}
GENERATED = {
    "image": "pictures in drawn scenes",
    "video-clip": "generated B-roll",
    "music": "generated music",
    "sfx": "sound effects",
}
NOT_IN_A_RUN = {"voice": "`rushes voiceover` makes the voice before an edit and stops when it cannot."}


def requests(cfg: Cfg, *, after_qa: bool = True) -> list[tuple[str, str, str]]:
    """Jobs for which the profile wants the first choice, with their stages."""
    jobs = {}
    engine = cfg("transcribe.engine", "auto")
    if engine in ("auto", "faster-whisper", "whisper.cpp"):
        jobs["transcribe"] = ("transcription", "whisper.cpp" if engine == "whisper.cpp" else "faster-whisper")
    if cfg("skin.enabled", False):
        jobs["skin"] = ("skin retouch", "MediaPipe")
    if cfg("graphics.enabled", False) and cfg("graphics.engine", "auto") in ("auto", "graphics/cinetic", "cinetic"):
        jobs["graphics"] = ("motion graphics", "Cinetic")
    if (
        cfg("sound.sfx", "off") not in ("off", "none", False)
        and (cfg("sound.sfx_family", "off") or "off") == "off"
        and (maker := sound_maker(cfg))
    ):
        jobs["sfx"] = ("sound effects", maker)
    if cfg("audio.denoise", "auto") in ("auto", "deepfilternet"):
        jobs["audio"] = ("voice clean-up", "DeepFilterNet")
    if (
        cfg("bokeh.enabled", False)
        and cfg("matte.enabled", False)
        and cfg("matte.engine", "matte/birefnet") in ("auto", "matte/birefnet")
    ):
        jobs["bokeh"] = ("background blur", "BiRefNet cut-out")
    generation = not _generation_off(cfg)
    if generation and cfg("broll.enabled", True) and (asked := _generated_inserts(cfg)):
        jobs["broll"] = ("generated B-roll", _insert_maker(cfg, asked))
    if after_qa and wants_scene(cfg):
        jobs["thumbnails"] = ("thumbnails", "a local scene model")
    skipped = set(cfg("stages.skip", []) or [])
    if "matte" in skipped:
        skipped.add("bokeh")
    result = [(stage, *pair) for stage, pair in jobs.items() if stage not in skipped]
    more = [
        ("analyze", "face finding", "YuNet", cfg("face.engine", "auto") in ("auto", "face/yunet", "yunet")),
        ("matte", "speaker cut-out", "BiRefNet cut-out", cfg("matte.enabled", False)
         and cfg("matte.engine", "matte/birefnet") in ("auto", "matte/birefnet", "birefnet")),
        ("scan", "private text on screen", "RapidOCR", cfg("scan.enabled", True) and cfg("scan.ocr", False)),
        ("transcribe", "names on signs", "RapidOCR", cfg("transcribe.sign_names", True) and engine != "none"),
        ("audio", "generated music", "a music generator", generation
         and str(cfg("audio.music_generate", "") or "").strip() and not cfg("audio.music", "")),
        ("scenes", "pictures in drawn scenes", "an image service", generation and cfg("scenes.enabled", False)
         and cfg("scenes.style", "icons") != "icons"),
        ("spokentype", "people behind large words", "MediaPipe people finder",
         (cfg("graphics.type", {}) or {}).get("where", "off") != "off"),
        ("render", "video export", "the chosen encoder", True),
        ("thumbnails", "thumbnail cut-out", "BiRefNet portrait", after_qa and cfg("thumbnails.count", 3)
         and cfg("matte.engine", "matte/birefnet") in ("auto", "matte/birefnet", "birefnet")),
    ]  # fmt: skip
    result += [(stage, job, tool) for stage, job, tool, wanted in more if wanted and stage not in skipped]
    if engine != "none" and "transcribe" not in skipped and cfg("transcribe.align", "auto") != "none":
        result.append(("transcribe", "word alignment", "CTC"))
    if cfg("audio.chain", "voice") == "simple" and "audio" not in skipped:
        result.append(("audio", "loudness", "ffmpeg-normalize"))
    return result


# only the step itself can tell whether there is something to do: it says so then
ASKED_LATE = ("names on signs", "people behind large words", "thumbnail cut-out")


def install_step(how: str) -> str:
    """The one action for a tool: the step that installs every first choice when it covers this one too, else ``how``."""
    installs = how.startswith(("rushes tools install", "rushes models fetch")) and "(requires" not in how
    return INSTALL if installs else how


def missing_line(job: str, tool: str, ready: Ready) -> str:
    return f"{job}: {tool} is not ready; {ready[tool][1]}"


def missing_tools(cfg: Cfg, ready: Ready, stages: list[str], *, settled: tuple[str, ...] = ()) -> dict:
    """What the run says before it starts (``run_start``): each job whose first choice is missing, and the one step that
    installs all of them this computer can run. ``maybe``: only the step itself can tell whether the job comes up.
    ``settled``: jobs this take has an answer for (its own transcript). Empty when nothing is missing."""
    sure = not_ready(cfg, ready, stages)
    rows = [r for r in not_ready(cfg, ready, stages, late=True) if r[1] not in settled]
    jobs = [
        {"job": job, "tool": tool, "fix": ready[tool][1], **({} if (stage, job, tool) in sure else {"maybe": job in ASKED_LATE})}
        for stage, job, tool in rows
    ]
    one = INSTALL if any(install_step(ready[tool][1]) == INSTALL for _, _, tool in rows) else ""
    return {"jobs": jobs, "fix": one} if jobs else {}


def preflight(cfg: Cfg, ready: Ready, stages: list[str]) -> list[str]:
    return [missing_line(job, tool, ready) for _, job, tool in not_ready(cfg, ready, stages)]


def not_ready(cfg: Cfg, ready: Ready, stages: list[str], *, late: bool = False) -> list[tuple[str, str, str]]:
    """(stage, job, tool) of the jobs in these stages whose first choice cannot run here. ``late``: also those a step
    may find it does not need."""
    return [
        (stage, job, tool)
        for stage, job, tool in requests(cfg)
        if stage in stages
        and not ready[tool][0]
        # a service chosen by name is the person's own affair before the start; the result says when it did not deliver
        and not (job == "generated B-roll" and cfg("generate.provider", "auto") not in ("auto", "local:wangp"))
        # Auto can use a supplied transcript or exact times. Only transcribe can tell whether a tool is needed.
        and (
            late
            or not (job == "transcription" and cfg("transcribe.engine", "auto") == "auto")
            and not (job == "word alignment" and cfg("transcribe.align", "auto") == "auto")
            and job not in ASKED_LATE
        )
    ]


def unexpected(rows: list[dict], cfg: Cfg) -> list[dict]:
    """Keep deliberate alternatives in the audit trail, quiet in the UI and QA."""
    wanted = {
        (job, tool) for _, job, tool in requests(cfg, after_qa=any(r["job"] in ("thumbnails", "thumbnail cut-out") for r in rows))
    }
    return [r for r in rows if r["status"] == "fallback" and (r["job"], r["best"]) in wanted]


def collect(
    outdir: Path, cfg: Cfg, ready: Ready | None = None, section: Callable[[str], dict] | None = None, *, after_qa: bool = True
) -> list[dict]:
    """One row per job. QA must never read a concurrent or stale thumbnail artifact."""
    have = machine(cfg, section) if ready is None else ready
    wanted = {(job, tool) for _, job, tool in requests(cfg, after_qa=after_qa)}
    rows = []
    jobs = (*JOBS, _loudness) if cfg("audio.chain", "voice") == "simple" else JOBS
    for job in jobs:
        if job in AFTER_QA and not after_qa:
            continue
        row = job(Path(outdir), cfg, have)
        ok, how = have.get(row["best"], (False, ""))
        if row["status"] == "fallback" and not row["fix"]:
            row["fix"] = how
        if row["status"] == "fallback" and row["used"] and (row["job"], row["best"]) not in wanted:
            row["chosen"] = True  # the profile asks for another tool: told, and no reason to look
        rows.append({"ready": ok, **row})  # a job that knows better than the machine says so itself
    return rows


def attention(rows: list[dict]) -> list[dict]:
    """The rows a person should see: the first choice was ready and something else did the job, or the profile asked for
    a result nothing could make."""
    return [r for r in rows if r["status"] == "fallback" and (r["ready"] or r["used"] is None)]


def line(row: dict) -> str:
    """One row in words, for the log."""
    did = {"best": row["used"], "fallback": row["used"] or "not done", "off": "off", "idle": "nothing to do"}[row["status"]]
    if row.get("version"):
        did = f"{did} ({row['version']})"
    why = f" ({row['why']})" if row["why"] else ""
    return f"{row['job']}: {did}{why}" + (f"; {row['fix']}" if row["status"] == "fallback" and row["fix"] else "")


def failed_check(info: dict) -> list[dict]:
    """The ``first_choice`` gate as the report shows it: the sentence and the fix."""
    from .failed_checks import failed_checks  # noqa: PLC0415

    return failed_checks(["first_choice"], {"first_choice": info})
