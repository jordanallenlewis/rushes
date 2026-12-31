"""render: the master (ADR 0006, DESIGN 10.15).

Fast path (``render.fastpath``) when no mezzanine stage is enabled and no overlay is registered: the v0.1 single pass.
Window path otherwise: per-piece mezzanine (written by the last enabled pixel-changing stage, ``pipeline.mezzanine_writer``)
or source reads with the picture plan, composite windows split where the overlay set changes, captions last per window,
lossless FFV1 parts joined with explicit durations, one delivery encode. Both are frame-exact: the master has
``sum(f1 - f0) = round(runtime * fps)`` frames, checked here (a mismatch fails the stage with ``gate_failed``).

Invariants:
- A 9:16 crop follows a detected speaker across cuts on both render paths. Test: tests/test_render_windows.py::test_portrait_master_follows_the_face_across_cuts
- Record the mix and overlays carried by the master. Test: tests/test_toolreport.py::test_master_must_carry_the_result
- Record the overlays that play over the held last picture too. Test: tests/test_render_timing.py::test_an_end_card_after_the_edit_is_in_the_master_record
- Fail rendering if the recorded effects mix is missing. Test: tests/test_sound_stage.py::test_sfx_master_missing_means_a_rerun_and_render_never_falls_back
- Record whether anything in the master was generated. Test: tests/test_generated_media.py::test_a_real_run_notes_it_in_the_finished_files
- Exclude the effects record from cache inputs when effects are off. Test: tests/test_sound_stage.py::test_render_key_ignores_sfx_record_and_code_when_sfx_is_off
- Plain stretches between sparse cards can go straight to the encoder. Test: tests/test_render_several.py::test_sparse_cards_do_not_send_the_whole_film_through_temporary_files
- Cards of one size keep their positions and the picture behind them. Test: tests/test_render_several.py::test_downscaling_keeps_card_positions_and_transparency
"""

from __future__ import annotations

import importlib
import shutil
from bisect import bisect_left
from dataclasses import replace
from pathlib import Path

from .. import caption_fonts, exposure_match, made_facts, mezzanine, nle, plugin_proof
from .. import join_style as J
from .. import overlays as overlays_mod
from .. import redact as redact_mod
from ..artifacts import read_artifact, write_artifact
from ..contract import RushesError
from ..failed_checks import failed_checks
from ..fonts import BOLD, BUNDLED, INTER_DIR, REGULAR
from ..footage import owed
from ..hardware import EncoderChoice, mezzanine_encoder, mezzanine_pix_fmt
from ..media import (
    Colour,
    audio_streams,
    count_frames,
    fps_rational,
    keyframe_gap_s,
    output_colour,
    probe,
    read_from_the_start,
    source_frame,
    video_stream,
)
from ..pipeline import MEZZANINE_KEYS, Ctx, StageFailed, mezzanine_writer, stage
from ..render import fastpath, hwdec, several, watermark
from ..render.aside import Framing
from ..render.camera import Seg
from ..render.compose import (
    Source,
    WindowSources,
    _esc,
    card_box,
    compose_window,
    concat_windows,
    conform_bumper,
    direct_picture,
    edge_fades,
    encode_delivery,
    held_runs,
    hold_frame,
    join_audio,
    runs_past,
    soften_part_join,
)
from ..render.moves_io import load_dissolves, load_segments, moves_input
from ..render.windows import Window, limit_runs, split_range, split_windows
from ..shorts_reframe import CropPath, crop_path, sendcmd_lines
from ..storyboard import approve, pins
from ..timeline import Piece, from_dicts, intro_frame_range, output_fps, to_output, video_offset_s, video_tail_clone_frames
from ..util import log
from .captions import faces_in_output
from .picture import load_plan

RENDER_DIR = "render"  # work/render/: window parts, the joined picture, filter scripts
MAX_RUNS = 8  # pieces (open decoders) per window part


def caption_fontsdir(ctx: Ctx) -> str:
    """The primary caption font directory: the brand's own faces, else the folder of a face that comes with Rushes."""
    face = BUNDLED.get(str(ctx.p("brand_values.font") or "").casefold())
    folder = str(ctx.p("brand_values.font_dir") or "")
    if folder and (face is None or Path(folder).expanduser().is_dir()):
        return folder
    return str(face.parent if face else INTER_DIR)


def burn_fontsdir(ctx: Ctx, folder: Path | None = None) -> str:
    """libass accepts one folder. Include the same Inter fallback used for measurement, and the named face of Rushes where the
    brand's folder does not have it. A brand folder is copied into ``folder`` (the render's own scratch by default; a stage that runs beside the render names one of its own)."""
    from ..captions_place import font_file  # noqa: PLC0415

    # A separate renderer with its own scratch folder (Shorts) uses its own subtitles.
    pack = caption_fonts.header(ctx.w("captions.ass"))[0] if folder is None else ""
    if pack:
        faces = caption_fonts.installed(pack)
        if not faces:
            raise StageFailed("The caption font is no longer installed.", fix=f"rushes models fetch {pack}")
        brand = faces
    else:
        brand = Path(caption_fontsdir(ctx)).expanduser()
    if brand == INTER_DIR or not brand.is_dir():
        return str(INTER_DIR)
    folder = folder or ctx.w(RENDER_DIR) / "fonts"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    for face in brand.iterdir():
        if face.is_file() and face.suffix.lower() in {".ttf", ".otf", ".ttc"}:
            shutil.copyfile(face, folder / face.name)
    family = str(ctx.p("brand_values.font") or "")
    ours = [(family, False, BUNDLED[family.casefold()])] if family.casefold() in BUNDLED else []
    for name, bold, face in (("Inter", False, REGULAR), ("Inter", True, BOLD), *ours):
        if font_file(name, bold, str(brand)) == str(face):
            target = folder / face.name
            while target.exists():
                target = target.with_name("fallback-" + target.name)
            shutil.copyfile(face, target)
    return str(folder)


def _without_intro_gap(windows: list[Window], intro: dict | None, fps: float) -> list[Window]:
    """Split composite windows around an after-hook sting and leave its frames for the conformed intro part."""
    span = intro_frame_range({"intro": intro})
    if span is None:
        return windows
    a, b = span
    out = []
    for w in windows:
        for x, y in ((w.f0, min(w.f1, a)), (max(w.f0, b), w.f1)):
            if y > x:
                out.append(Window(x / fps, y / fps, x, y, w.overlays))
    return out


def load_overlays(ctx: Ctx) -> list[dict]:
    """Registered overlays that are clip-composited; caption metadata is already rendered by libass."""
    return overlays_mod.composited(overlays_mod.load(ctx))


def _drawings(ctx: Ctx, items: list[dict]) -> dict:
    """The exact drawings this video is made with. One that was taken away since is named, by the storyboard where it is on it."""
    try:
        return plugin_proof.overlays(items)
    except FileNotFoundError as e:
        lost = approve.missing(ctx, "graphics") if pins.asks(ctx, "graphics") else []
        said = " ".join(lost) or f"The drawing {Path(e.filename).name} is no longer in the project folder."
        raise StageFailed(said, kind="gate_failed", fix="Try again. Rushes then draws it again.") from e


def master_audio(ctx: Ctx, strict: bool = True) -> Path:
    """The audio the master carries: the sfx stage's ``work/mix_sfx.wav`` when its record names it (SFX placed), else
    the audio stage's ``work/mix.wav`` (no SFX: exactly the audio a run without the sfx stage delivers). ``strict``:
    a named file that is missing fails (the render); otherwise its path is returned (the cache key: a miss)."""
    rec = ctx.w("sfx.json")
    if rec.exists() and "sfx" not in (ctx.p("stages.skip") or []):
        mix = str(read_artifact(rec, "sfx").get("mix") or "")
        if mix.startswith("work/") and mix != "work/mix.wav":
            if strict and not (ctx.outdir / mix).exists():  # never a silent fallback to the master without its SFX
                raise StageFailed(
                    f"{mix} is missing, but work/sfx.json says the master carries it",
                    fix="rushes run --from sfx",
                    detail="The finished sound mix is missing. Recreate the sound effects.",
                )
            return ctx.outdir / mix
    return ctx.w("mix.wav")


def fill_tail(audio: Path, dst: Path) -> Path:
    """Carry quiet room air through a silent hold or end card, leaving the mix and speech untouched."""
    import numpy as np
    import soundfile as sf

    from ..audio import soundpack
    from ..trims import envelope

    info = sf.info(audio)
    with sf.SoundFile(audio) as f:
        sr = f.samplerate
        start = max(0, len(f) - 20 * sr)
        f.seek(start)
        tail = f.read(dtype="float32", always_2d=True)
    live = np.flatnonzero(envelope(tail, sr) > -75)
    first = (int(live[-1]) + 1) * round(sr * 0.01) if live.size else 0
    n = len(tail) - first
    if n < sr * 0.03:
        return audio
    air = soundpack.render("room-air")[:n, : tail.shape[1]].copy()
    air *= 10 ** (-60 / 20) / np.sqrt(np.mean(air**2))
    ramp = round(sr * 0.02)
    air[:ramp] *= np.linspace(0, 1, ramp)[:, None]
    dst.parent.mkdir(parents=True, exist_ok=True)
    with sf.SoundFile(audio) as f:  # r+ refuses WAVs with a LIST (string) header; copied in blocks: two hours are 3 GB
        with sf.SoundFile(dst, "w", sr, f.channels, info.subtype, format=info.format) as out:
            for block in f.blocks(20 * sr, frames=start + first, dtype="float32", always_2d=True):
                out.write(block)
            out.write(tail[first:] + air)
    return dst


def load_moves(ctx: Ctx) -> list[Seg]:
    """The camera moves of work/moves.json as renderer segments (``stages.moves.load_segments``)."""
    return load_segments(ctx)


def load_framing(ctx: Ctx) -> list[Framing]:
    """How the speaker is framed while large type stands beside them (work/type.json); empty without it."""
    from ..bigtype.saved import load  # noqa: PLC0415

    doc = load(ctx) or {}
    return [
        Framing(
            int(s["f0"]), int(s["f1"]), int(sc["f0"]), int(sc["f1"]), int(sc["lead"]), int(sc["tail"]), *map(float, s["view"])
        )
        for sc in doc.get("scenes") or []
        for s in sc["shots"]
        if [round(float(v), 6) for v in s["view"]] != [0.0, 0.0, 1.0]
    ]


def _upright(width: int | None, height: int | None) -> bool:
    """A 9:16 picture. A draft rounds its width to an even number, up to one pixel off. An unset size keeps the recording's."""
    return bool(width and height) and abs(width * 16 - height * 9) <= 16


def _inputs(ctx: Ctx) -> list[Path]:
    fixed = ["edl.json", "picture.json", "captions.ass", "ingest.json", "redact.json"]
    if _upright(ctx.p("render.width"), ctx.p("render.height")):
        fixed.append("analysis.json")
    master = master_audio(ctx, strict=False)  # sfx.json keys the render only when it carries SFX (mix_sfx.wav)
    audio = [master] + ([ctx.w("sfx.json")] if master != ctx.w("mix.wav") else [])
    if mezzanine_writer(ctx):  # keyed on the writer's manifest, never on what happens to sit in work/mezz
        fixed.append(mezzanine.MANIFEST)
    if load_framing(ctx):  # the speaker moved aside for large type
        fixed.append("type.json")
    fixed += [p.name for p in moves_input(ctx)]  # only when a move is placed: off leaves the render key as it was
    clips = []
    try:
        clips = [Path(o["clip"]) for o in load_overlays(ctx) if o.get("clip")]
    except Exception:  # noqa: BLE001 - a broken manifest is reported by the stage itself
        clips = []
    bumpers = [Path(v).expanduser() for v in (ctx.p("render.intro"), ctx.p("render.outro")) if v]
    try:
        mark = watermark.from_ctx(ctx)
    except StageFailed:  # reported by the stage itself
        mark = None
    marks = [mark.image] if mark else []
    return (
        [ctx.w(f) for f in fixed] + audio + overlays_mod.files(ctx) + clips + bumpers + marks + [ctx.take / "edits.json"]
    )  # edits.json: redaction boxes are scan's (redact.json), keyed above


def _key_values(ctx: Ctx, values: dict) -> dict:
    """A picture nobody knew counts as unknown in the finished video until it is rendered with its source known; every
    other render keeps its key."""
    lost = owed.lost(owed.of_run(ctx.outdir, ctx.p)) if ctx is not None else []
    return {**values, "lost": lost} if lost else values


def _delivery_choices(ctx: Ctx) -> list[EncoderChoice]:
    return fastpath.delivery_choices(ctx)


def _gate_fail(ctx: Ctx, gate: str, message: str, value: float, limit: float) -> None:
    """A render gate failed: the master on disk is not publishable. qa.json says so (publish refuses), then fail."""
    res = {"pass": False, "gates": {gate: False}, "failed": [gate], "warned": [], "info": {gate: message}}
    checks = failed_checks([gate], {})
    checks[0].update(value=value, limit=limit)
    res["failed_checks"] = checks
    write_artifact(ctx.o("qa.json"), "qa", res | {"file": "master.mp4"})
    ctx.events.gate(gate, False)
    raise StageFailed(
        message,
        kind="gate_failed",
        fix=checks[0]["fix"],
        failed_checks=checks,
        detail=checks[0]["sentence"],
        reportable=gate == "render.frame_count",
    )


def lead_pad_frames(edl: dict, fps: float) -> int:
    """Frames of the held first picture the render puts in front of the edit (``edl.json`` ``lead_pad_s``)."""
    return max(0, round(float(edl.get("lead_pad_s") or 0.0) * fps))


def _tail_pad(
    wl: Window, tail_n: int, sources: WindowSources, overlays: list[dict], enc: EncoderChoice, one: Path, hold: Path
) -> tuple[list[tuple[Path, int]], set[str]]:
    """The held last picture after the edit (``tail_n`` frames after window ``wl``, the edit's last), as parts, and the
    ids of the overlays seen in it. An overlay that runs on past the edit, or starts after it (an end card that waits for
    the last word), plays over the held picture: the hold is then composed like the windows, on the last picture without
    those overlays."""
    on = split_range(wl.f1, wl.f1 + tail_n, sources.fps, [o for o in overlays if str(o["id"]) in sources.overlays])
    carried = {i for w in on for i in w.overlays}
    last = replace(wl, out0=wl.out1 - 1 / sources.fps, f0=wl.f1 - 1, overlays=tuple(i for i in wl.overlays if i not in carried))
    compose_window(last, sources, None, enc, one)
    hold_frame(one, hold, tail_n, sources.fps, enc, sources.col)
    if not carried:
        return [(hold, tail_n)], carried
    held = replace(
        sources,
        base=[(wl.f1, Source(str(hold), 0, tail_n))],  # the held picture, under the overlays that run on
        pre=[],
        cam_pre=[],
        match=[],
        cam_match=[],
        fit="pad",  # the held frame is already the output size
        cam=None,
        pip=None,
        redact={},
        base_size=None,
        post=[],
        moves=[],
        dissolves={},
        framing=[],
    )
    parts = []
    for k, w in enumerate(on):
        dst = one.with_name(f"tail_pad_{k:02d}.mkv")
        compose_window(w, held, None, enc, dst)
        parts.append((dst, w.frames))
    return parts, carried


def mix_covers_tail(mix: Path, fps: float, edit_frames: int, tail_n: int) -> bool:
    """The finished mix runs on past the edit through the held tail: the audio stage extends it there when a bed (music,
    ambience) carries on under the end card (``audio.json`` ``tail``); otherwise it ends with the edit."""
    import soundfile as sf

    info = sf.info(str(mix))
    return info.frames / info.samplerate * fps >= edit_frames + tail_n - 0.5


def tail_pad_frames(edl: dict, fps: float) -> int:
    """Frames of the held last picture the render puts after the edit (``edl.json`` ``tail_pad_s``)."""
    return max(0, round(float(edl.get("tail_pad_s") or 0.0) * fps))


def _bumpers(ctx: Ctx) -> list[tuple[str, Path]]:
    out = []
    for role in ("intro", "outro"):
        v = ctx.p(f"render.{role}")
        if v:
            p = Path(v).expanduser()
            if not p.exists():
                raise StageFailed(
                    f"{role} clip not found: {p}",
                    fix=f"fix render.{role} or set it to an empty string",
                    detail=f"Check that the selected {role} clip is still available.",
                )
            out.append((role, p))
    return out


def _generated(ctx: Ctx, edl: dict) -> made_facts.Facts:
    """What the new master shows and plays that was generated, noted now, while everything that went in is there."""

    def find() -> made_facts.Facts:
        mark = watermark.from_ctx(ctx)
        files = [p for _, p in _bumpers(ctx)] + ([mark.image] if mark else [])
        return made_facts.in_video(ctx, load_overlays(ctx), *files, pieces=edl["pieces"])

    return made_facts.safely(find)


def portrait_filters(path: CropPath, y: int, fps: float, cmds: Path, width: int, height: int) -> list[str]:
    """Apply the same face crop to an upright master and to a Short, before overlays and captions."""
    cw, ch = path.crop
    cmds.parent.mkdir(parents=True, exist_ok=True)
    cmds.write_text(sendcmd_lines(path.x, fps, "crop@rf"), encoding="utf-8")
    return [
        "format=yuv444p",
        f"sendcmd=f='{_esc(cmds)}'",
        f"crop@rf=w={cw}:h={ch}:x={int(path.x[0])}:y={y}",
        f"scale={width}:{height}:flags=lanczos",
        "setsar=1",
    ]


def _portrait(
    ctx: Ctx, ing: dict, plan: dict, pieces: list[Piece], moves: list[Seg], fps: float
) -> tuple[tuple[int, int] | None, list[str]]:
    """Follow the main camera's face after moves. Keep the normal fit for a screen or a missing track."""
    from ..engines.face import display_size  # noqa: PLC0415

    w, h = plan["width"], plan["height"]
    if plan.get("fit") != "crop" or not _upright(w, h) or ing.get("cam") or not ctx.w("analysis.json").exists():
        return None, []
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    main = analysis["rushes"].get("main", {})
    faces = main.get("faces") or []
    if not faces:
        return None, []
    sw, sh = display_size(Path(ing["main"]))
    if sw * h <= sh * w:
        return None, []
    cuts = [p.f0 for p in pieces]
    for scene in main.get("scenes", []):
        t = scene["t"]
        # The proxy rounds to the nearest sample (analyze.cut_span). Keep the first face of
        # the new shot out of the previous one, even if the edit removes the change itself.
        i = bisect_left(faces, t, key=lambda s: s["t"])
        if i and t - faces[i - 1]["t"] < 0.5 / analysis["fps"]:
            faces[i - 1]["t"] = t
        if (out := to_output(pieces, t)) is not None:
            cuts.append(round(out * fps))
    samples = faces_in_output(analysis, pieces, segs=moves)["samples"]
    if not samples:
        return None, []
    for s in samples:  # match the frame rounding of the cuts, including at fractional frame rates
        s["t"] = round(s["t"] * fps) / fps
    path = crop_path(pieces[-1].f1, fps, sw, sh, samples, cuts, cuts)
    return (sw, sh), portrait_filters(path, 0, fps, ctx.w(RENDER_DIR) / "portrait.crop", w, h)


def _direct(ctx: Ctx, todo: several.Plan, sources: WindowSources) -> bool:
    """A forward read saves work when most of the recording goes straight to the finished picture."""
    if todo.jobs < 2 or not sources.base or sources.hwdec or sources.redact or sources.cam or sources.pre or sources.match:
        return False
    if sources.moves or sources.dissolves or sources.framing or sources.post or ctx.p("render.keep_mezzanine"):
        return False
    cards = [w for w in todo.windows if w.overlays]
    frames = sum(w.frames for w in todo.windows)
    if len(cards) < 2 or sum(w.frames for w in cards) * 2 >= frames:
        return False
    end = output = 0
    for at, run in sources.base:
        if run.hold or run.start < end or at != output or run.path != sources.base[0][1].path:
            return False
        end = run.start + run.frames
        output += run.frames
    last = sources.base[-1][1]
    if output != frames or end > 2 * frames or runs_past(last.path, end, last.tail_clone, sources.fps):
        return False
    encode = importlib.import_module("rushes.engines.encode")
    return not encode.worker_configured() and ctx.p("hardware.where.render") != "remote"


def window_path(
    ctx: Ctx,
    ing: dict,
    edl: dict,
    plan: dict,
    ass: Path | None,
    writer: str | None,
    colour: Colour,
    *,
    dst: Path | None = None,
    choices: list[EncoderChoice] | None = None,
    audio_bitrate: str | None = None,
    frame_range: tuple[int, int] | None = None,
) -> dict:
    """Mezzanine/source pieces -> windows (overlays, captions last) -> FFV1 parts (+ bumper parts) -> one encode.

    ``dst`` (default ``out/master.mp4``), ``choices`` (default the profile's delivery encoders) and ``audio_bitrate``
    (default ``render.audio_bitrate``) let the draft tier (``rushes.draft``) render the same windows to its own proxy.
    ``frame_range`` renders only that original output-frame interval (showcase); overlays, captions and moves keep
    their original timestamps while its delivery starts at zero."""
    master = dst or ctx.o("master.mp4")
    fps = output_fps(edl, ing)
    r = fps_rational(fps)
    f = float(r)
    pieces = from_dicts(edl["pieces"], fps)
    off = video_offset_s(ing, "main")
    main_tail = video_tail_clone_frames(ing, "main", fps)
    base: list[tuple[int, Source]] = []
    mezz_used = 0
    try:  # work/mezz only when a writer is enabled, and only the pieces its manifest lists
        mezz = mezzanine.resolve(ctx, writer, pieces, fps) if writer else {}
    except RushesError as e:
        raise StageFailed(e.message, fix=e.fix, detail="Check the video export settings.") from None
    for k, p in enumerate(pieces):
        if p.frames <= 0:
            continue
        m = mezz.get(k)
        if m is not None:
            got = count_frames(m)
            if got != p.frames:
                raise StageFailed(
                    f"mezzanine {m.name} has {got} frames; piece {k} needs exactly {p.frames}",
                    kind="gate_failed",
                    fix=f"re-run the {writer} stage: every per-piece writer produces f1 - f0 frames at the output rate",
                    detail="A processed clip no longer matches the length of the original.",
                    reportable=True,
                )
            base += held_runs(p.f0, str(m), 0, p.frames, p.hold)
            mezz_used += 1
        else:
            base += held_runs(p.f0, ing["main"], source_frame(p.src0, off, fps), p.frames, p.hold, main_tail)
    cam = None
    if plan.get("pip") and ing.get("cam"):
        co = float(plan["pip"].get("offset", 0.0))
        cam_tail = video_tail_clone_frames(ing, "cam", fps)
        cam = [
            run
            for p in pieces
            if p.frames > 0
            for run in held_runs(p.f0, ing["cam"], source_frame(p.src0, co, fps), p.frames, p.cam_hold, cam_tail)
        ]
    overlays = load_overlays(ctx)
    drawings = _drawings(ctx, overlays)
    vs = video_stream(probe(ing["main"])) or {}
    src_pix = vs.get("pix_fmt")
    # window parts are always lossless FFV1; render.mezzanine only governs what the pixel stages write
    enc = mezzanine_encoder("ffv1", mezzanine_pix_fmt(src_pix))
    moves = load_moves(ctx)
    base_size, post = _portrait(ctx, ing, plan, pieces, moves, f)
    sources = WindowSources(
        warn=lambda text: ctx.events.notice("warning", text),
        fps=fps,
        rate=f"{r.numerator}/{r.denominator}",
        width=int(plan["width"]),
        height=int(plan["height"]),
        pix_fmt=enc.pix_fmt or "yuv420p",
        base=base,
        overlays={str(o["id"]): o for o in overlays},
        pre=list(plan.get("pre") or []),
        cam_pre=list(plan.get("cam_pre") or []),
        match=exposure_match.timeline(plan, "main", pieces, fps),
        cam_match=exposure_match.timeline(plan, "cam", pieces, fps),
        fit=plan.get("fit", "pad"),
        cam=cam,
        pip=plan.get("pip") if cam else None,
        fontsdir=burn_fontsdir(ctx) if ass else None,
        colour=colour,
        moves=moves,
        base_size=base_size,
        post=post,
        dissolves=load_dissolves(ctx),
        framing=load_framing(ctx),
    )
    rd = ctx.w(RENDER_DIR)
    for old in [
        *rd.glob("window_*"),
        *rd.glob("intro*"),
        *rd.glob("outro*"),
        *rd.glob("joined*"),
        *rd.glob("audio*"),
        *rd.glob("tail_pad*"),
    ]:
        old.unlink()
    boxes = redact_mod.load(ctx)
    sources.src_size = redact_mod.frame_size(ing["main"]) if boxes else (0, 0)  # decoded (rotated) size, like OCR's
    if cam and any(b.get("rush") == "cam" for b in boxes):
        sources.cam_size = redact_mod.frame_size(ing["cam"])
    blur = redact_mod.as_windows(boxes, *sources.src_size)
    sources.redact = {str(o["id"]): o for o in blur}
    intro_decision = edl.get("intro")
    windows = split_windows(float(edl["runtime"]), fps, [*overlays, *blur])
    windows = _without_intro_gap(windows, intro_decision, fps)
    windows = limit_runs(windows, [p.f0 for p in pieces], fps, int(MAX_RUNS))  # bounded decoders per window
    selected = None
    if frame_range is not None:
        lo, hi = (int(value) for value in frame_range)
        total = round(float(edl["runtime"]) * fps)
        lo, hi = max(0, lo), min(total, hi)
        if hi <= lo:
            raise StageFailed(
                f"render range {lo}-{hi} is empty",
                kind="gate_failed",
                detail="Choose a range that includes some of the recording.",
            )
        selected = (lo, hi)
        windows = [
            Window(max(lo, w.f0) / fps, min(hi, w.f1) / fps, max(lo, w.f0), min(hi, w.f1), w.overlays)
            for w in windows
            if w.f0 < hi and lo < w.f1
        ]
    edit_frames = sum(w.frames for w in windows)
    if selected and not edit_frames:
        raise StageFailed(
            f"render range {selected[0]}-{selected[1]} contains only the configured intro",
            kind="gate_failed",
            detail="Choose a range that includes some of the recording.",
        )
    planned = len(windows)
    # When all base pieces come from the mezzanine, the original's keyframes do not limit how we split them.
    main_mb = _picture_mb(vs)
    recordings = {}
    if any(s.path == ing["main"] for _, s in base):
        recordings[ing["main"]] = main_mb
    if cam:
        recordings[ing["cam"]] = _picture_mb(video_stream(probe(ing["cam"])) or {})
    sources.hwdec = hwdec.exact(ctx, list(recordings))
    gap_s = max((keyframe_gap_s(p) for p in recordings), default=0.0)
    for name in sorted({Path(p).name for p in recordings if read_from_the_start(p)}):
        text = f"{name} was cut without encoding it again, so it is read from its start for every piece, which takes longer"
        log(f"render: {text}")
        ctx.events.notice("notice", f"{text}. Converted once with a video program it is faster.")
    todo = several.plan(ctx, windows, sources, {"": main_mb, **recordings}, gap_s)
    windows = todo.windows  # the long ones in parts
    direct = None
    share = 0.8
    extra = selected or _bumpers(ctx) or lead_pad_frames(edl, fps) or tail_pad_frames(edl, fps)
    if not (writer or ass or extra) and _direct(ctx, todo, sources):
        downscale = int(vs.get("width") or 0) * int(vs.get("height") or 0) > sources.width * sources.height
        box = card_box(windows, sources) if downscale and src_pix == "yuv420p" else None
        todo = replace(todo, direct=True, card_box=box)
        share = sum(w.frames for w in windows if w.overlays) / edit_frames
    rd.mkdir(parents=True, exist_ok=True)
    try:
        parts = several.compose_all(ctx, todo, sources, ass, enc, rd, (0.0, share))
    except several.UnverifiedCard:
        text = "A card may show the recording behind it, so Rushes will blend them together."
        log(text)
        ctx.events.notice("notice", text)
        todo = replace(todo, card_box=None)
        parts = several.compose_all(ctx, todo, sources, ass, enc, rd, (share, share))
    if todo.direct:
        direct = direct_picture(windows, sources, todo.card_box)
    mix = master_audio(ctx)
    timeline_frames = round(float(edl["runtime"]) * f)
    spans: list[list[int]] = []
    for w in windows:
        if spans and spans[-1][1] == w.f0:
            spans[-1][1] = w.f1
        else:
            spans.append([w.f0, w.f1])
    audio_segments: list[tuple] = [(mix, hi - lo, lo) for lo, hi in spans] if selected else [(mix, timeline_frames)]
    shown = {oid for w in windows for oid in w.overlays}
    bumper_frames = intro_frames = timeline_intro_frames = 0
    inserts: list[Path] = []
    tail_n = 0 if selected else tail_pad_frames(edl, fps)
    if tail_n and windows:  # the speech runs straight on in the source: hold the last picture after the last word
        one, hold = rd / "tail_pad_one.mkv", rd / "tail_pad.mkv"
        wl = windows[-1]
        held, held_ids = _tail_pad(wl, tail_n, sources, overlays, enc, one, hold)
        parts += held
        shown |= held_ids
        bumper_frames += tail_n
        if mix_covers_tail(mix, fps, timeline_frames, tail_n):  # a music bed carries on under the hold (audio stage)
            audio_segments[-1] = (mix, timeline_frames + tail_n)
        else:  # silence, filled with room air (fill_tail)
            audio_segments.append((None, tail_n))
    for role, clip in [] if selected else _bumpers(ctx):  # a selected edit range never includes delivery bumpers
        insert_part = rd / f"{role}.mkv"
        n = conform_bumper(clip, sources, enc, insert_part)
        inserts.append(insert_part)
        bumper_frames += n
        if role == "intro":
            if intro_decision and intro_decision.get("place") == "after_hook":
                planned = int(intro_decision["frames"])
                if n != planned:
                    raise StageFailed(
                        f"conformed intro has {n} frames; the EDL planned {planned}",
                        kind="gate_failed",
                        fix="re-run cut so the intro duration and output frame rate are current",
                        detail="A processed clip no longer matches the length of the original.",
                        reportable=True,
                    )
                a, b = intro_frame_range(edl) or (0, 0)
                k = sum(w.f1 <= a for w in windows)
                parts.insert(k, (rd / f"{role}.mkv", n))
                timeline_intro_frames = n
            else:
                intro_frames = n
                parts.insert(0, (rd / f"{role}.mkv", n))
                audio_segments.insert(0, (clip, n))
        else:
            parts.append((rd / f"{role}.mkv", n))
            audio_segments.append((clip, n))
    pad_n = 0 if selected else lead_pad_frames(edl, fps)
    if pad_n and windows and not intro_frames:  # no room before the first word, and no user intro in front of the edit
        one, hold = rd / "intro_pad_one.mkv", rd / "intro_pad.mkv"
        w0 = windows[0]  # its first frame, plan and overlays included, without captions: held, in front of the edit
        compose_window(replace(w0, out1=w0.out0 + 1 / fps, f1=w0.f0 + 1), sources, None, enc, one)
        hold_frame(one, hold, pad_n, fps, enc, sources.col)
        bumper_frames += pad_n
        intro_frames = pad_n
        parts.insert(0, (hold, pad_n))
        audio_segments.insert(0, (None, pad_n))
    mark = watermark.from_ctx(ctx)  # the stings' spans before the soft joins below rename their parts
    mark_skip = watermark.skip_ranges(parts, inserts, f) if mark else []
    mark_chain = watermark.chain(mark, sources.width, sources.height, mark_skip) if mark else None
    transition_s = 0.0 if selected else J.join_s(ctx.p, "bumper")  # transitions.bumper, else the render key
    insert_edges: list[dict] = []
    if transition_s > 0 and inserts:
        serial = 0
        for insert in inserts:
            i = next((j for j, (path, _n) in enumerate(parts) if path == insert), -1)
            for edge in (i, i + 1):
                if edge <= 0 or edge >= len(parts):
                    continue
                pa, na = parts[edge - 1]
                pb, nb = parts[edge]
                da, db = rd / f"soft_{serial:02d}_a.mkv", rd / f"soft_{serial:02d}_b.mkv"
                mixed = soften_part_join(pa, na, pb, nb, round(transition_s * fps / 2), fps, enc, sources.col, da, db)
                parts[edge - 1], parts[edge] = (da, na), (db, nb)
                boundary = sum(n for _p, n in parts[:edge])
                insert_edges.append({"frame": boundary, "transition_frames": 2 * mixed, "hard": False})
                serial += 1
    elif inserts:
        for insert in inserts:
            i = next((j for j, (path, _n) in enumerate(parts) if path == insert), -1)
            for edge in (i, i + 1):
                if 0 < edge < len(parts):
                    insert_edges.append({"frame": sum(n for _p, n in parts[:edge]), "transition_frames": 0, "hard": True})
    audio = mix
    if selected or bumper_frames:
        ch = int((audio_streams(probe(audio)) or [{}])[0].get("channels") or 1)
        audio = rd / ("audio_range.wav" if selected else "audio_full.wav")
        join_audio(audio_segments, fps, audio, ch)
    if not selected:
        audio = fill_tail(audio, rd / "tail.wav")
    listing = rd / "joined.ffconcat"
    concat_windows(parts, fps, listing)
    frames = edit_frames + bumper_frames
    # the edit's fade-up / fade-down shapes the edit only, never a bumper beside it; where the insert crossfade already
    # softens that join, it is left out (a dip to black inside the dissolve)
    roles = {role for role, _clip in ([] if selected else _bumpers(ctx))}
    intro_before = "intro" in roles and not timeline_intro_frames  # an after-hook sting sits inside the edit
    fade_in = float(edl.get("fade_in_s") or 0) if not selected or selected[0] == 0 else 0.0
    fade_out = float(edl.get("fade_out_s") or 0) if not selected or selected[1] == timeline_frames else 0.0
    if transition_s > 0:
        fade_in = 0.0 if intro_before else fade_in
        fade_out = 0.0 if "outro" in roles else fade_out
    dst, used, last = master, None, None
    fades = edge_fades(
        fade_in,
        fade_out,
        intro_frames / f,
        (edit_frames if selected else timeline_frames) / f,
        intro=intro_before,
        outro="outro" in roles,
    )
    bitrate = audio_bitrate or ctx.p("render.audio_bitrate", "384k")
    tries = choices or _delivery_choices(ctx)
    # one piece over every attempt: a GPU encode that falls back to CPU starts its count again, which the piece (and
    # the stage's high-water mark) keeps from running the fraction backwards
    with ctx.events.piece(piece=None, pieces=None, before=0, frames=frames, total=frames, span=(share, 1.0)):
        if choices is None and not direct:  # the worker takes a full set of parts (#702)
            used = _remote_delivery(ctx, parts, audio, dst, fps, frames, bitrate, colour, fades, mark, mark_skip, sources, tries)
        pending = [] if used is not None else list(tries)
        while pending:
            choice = pending.pop(0)
            log(f"render: delivery encode with {choice.encoder} ({choice.accel})")
            try:
                encode_delivery(
                    listing,
                    audio,
                    choice,
                    dst,
                    fps=fps,
                    frames=frames,
                    audio_bitrate=bitrate,
                    colour=colour,
                    fades=fades,
                    mark=mark_chain,
                    direct=direct,
                    # Resizing runs alongside the decoder and encoder, each with its own threads.
                    filter_threads=max(1, min(4, ctx.compute_threads() // 2)),
                )
                used = {"accel": choice.accel, "encoder": choice.encoder, "args": list(choice.cargs)}  # what ran
                break
            except StageFailed as e:
                if direct:
                    text = "Rushes could not verify the pictures from the recording, so it will make each piece separately."
                    log(text)
                    ctx.events.notice("warning", text)
                    direct = None
                    parts = several.compose_all(
                        ctx, replace(todo, direct=False, card_box=None), sources, ass, enc, rd, (share, share)
                    )
                    concat_windows(parts, fps, listing)
                    pending.insert(0, choice)
                    continue
                last = e
                log(
                    f"render: {choice.encoder} failed; "
                    + ("falling back to CPU" if choice.accel != "cpu" else "no fallback left")
                )
    if used is None:
        raise last or StageFailed("delivery encode failed", detail="The finished video could not be saved.")
    if drawings != _drawings(ctx, overlays):
        raise StageFailed("A drawing changed during the render.", kind="gate_failed", fix="Run graphics and render again.")
    ctx.events.progress(fraction=1.0, frames=frames, message="delivery encode")
    result = {
        "encoder": used,
        "path": "windows",
        "windows": planned,
        "overlay_ids": sorted(shown),
        "overlay_proof": {k: v for k, v in drawings.items() if k in shown},
        "mix": f"work/{mix.name}",
        "mezzanine": enc.encoder,
        "mezzanine_writer": writer,
        "mezzanine_pieces": mezz_used,
        "frames": frames,
        "bumper_frames": bumper_frames,
        "intro_frames": intro_frames,
        "tail_pad_frames": tail_n,
        "timeline_intro_frames": timeline_intro_frames,
        "parts_bytes": sum(p.stat().st_size for p, _ in parts),  # the next run reckons its space with it (workfiles)
        "intro_place": (intro_decision or {}).get("place", "start"),
        "insert_edges": insert_edges,
        "bumper_transition_s": transition_s,
    }
    if selected:
        result["frame_range"] = list(selected)
    return result


def _picture_mb(vs: dict) -> float:
    """What a decoder of this stream holds per picture, in MB (AV1's holds half as many again)."""
    one = several.picture_mb(int(vs.get("width") or 1920), int(vs.get("height") or 1080), str(vs.get("pix_fmt") or "yuv420p"))
    return one * (1.5 if vs.get("codec_name") == "av1" else 1.0)


def _remote_delivery(
    ctx: Ctx,
    parts: list[tuple[Path, int]],
    audio: Path,
    dst: Path,
    fps: float,
    frames: int,
    bitrate: str,
    colour: Colour,
    fades: list[str],
    mark: watermark.Mark | None,
    mark_skip: list[tuple[float, float]],
    sources: WindowSources,
    tries: list[EncoderChoice],
) -> dict | None:
    """The delivery encode on the remote worker's encoder when `rushes.engines.encode.lane` sends it there: the encoder
    that ran, or None (this machine encodes). A worker that fails hands the encode back here, said in the run (#84)."""
    encode_api = importlib.import_module("rushes.engines.encode")  # transport code: outside render's code key
    frames_api = importlib.import_module("rushes.engines.frames")
    bound, why = encode_api.lane(ctx)
    if bound is None:
        if str(ctx.profile.get("hardware.where.render", "auto") or "auto") == "remote":  # chosen, not possible: said
            msg = f"render: the remote worker was chosen for the delivery encode, but {why}; it encodes here"
            log(f"WARNING: {msg}")
            ctx.events.notice("warning", msg, stage=ctx.stage)
        return None
    req = encode_api.request(
        parts, audio, fps=fps, frames=frames, codec=str(ctx.p("hardware.codec", "h264")),
        quality=int(ctx.p("hardware.quality", 20)), audio_bitrate=bitrate, colour=colour, fades=fades, mark=mark,
        size=(sources.width, sources.height), skip=mark_skip,
    )  # fmt: skip
    log(f"render: delivery encode on the remote worker ({why})")
    try:
        return encode_api.run_remote(bound, req, ctx, dst)
    except RushesError as e:
        if not frames_api.may_fall_back(ctx, e):
            raise
        frames_api.fell_back(ctx, bound, e, tries[0].accel, 1)
        return None


def fast_path(ctx: Ctx, ing: dict, edl: dict, plan: dict, ass: Path | None, colour: Colour) -> dict:
    fps = output_fps(edl, ing)
    pieces = from_dicts(edl["pieces"], fps)
    inputs = [["-i", ing["main"]]]
    cam = bool(plan.get("pip") and ing.get("cam"))
    if cam:
        inputs.append(["-i", ing["cam"]])
    moves = load_moves(ctx)
    _, post = _portrait(ctx, ing, plan, pieces, moves, fps)
    graph = fastpath.video_graph(
        pieces,
        fps,
        plan,
        ass,
        burn_fontsdir(ctx) if ass else None,
        cam,
        video_offset_s(ing, "main"),
        colour,
        moves,
        load_dissolves(ctx),
        edge_fades(float(edl.get("fade_in_s") or 0), float(edl.get("fade_out_s") or 0), 0.0, float(edl["runtime"])),
        main_tail_clone=video_tail_clone_frames(ing, "main", fps),
        portrait=post,
        cam_tail_clone=video_tail_clone_frames(ing, "cam", fps),
        mark=watermark.chain(mark, plan["width"], plan["height"]) if (mark := watermark.from_ctx(ctx)) else None,
    )
    frames = sum(p.frames for p in pieces if p.frames > 0)
    with ctx.events.piece(piece=None, pieces=None, before=0, frames=frames, total=frames):  # one long encode
        mix = master_audio(ctx)
        audio = fill_tail(mix, ctx.w(RENDER_DIR) / "tail.wav")
        used = fastpath.encode(ctx, graph, inputs, audio, fps, frames, ctx.o("master.mp4"), colour)
    ctx.events.progress(fraction=1.0, frames=frames, message="single-pass encode")
    return {
        "encoder": used,
        "path": "fast",
        "mix": f"work/{mix.name}",
        "overlay_ids": [],
        "frames": frames,
        "bumper_frames": 0,
        "intro_frames": 0,
    }


def _picture_ends_early(ing: dict, edl: dict, plan: dict) -> bool:
    fps = output_fps(edl, ing)
    pieces = from_dicts(edl["pieces"], fps)
    for role in ["main"] + (["cam"] if plan.get("pip") and ing.get("cam") else []):
        offset = video_offset_s(ing, "main") if role == "main" else plan["pip"]["offset"]
        runs = fastpath.piece_starts(pieces, fps, offset, role=role)
        last = max((a + (1 if any(held) else n) for a, n, *held in runs), default=0)
        if runs_past(ing[role], last, video_tail_clone_frames(ing, role, fps), fps):
            return True
    return False


def in_source_order(pieces: list[dict]) -> bool:
    """The fast path decodes once, forward: pieces must start in increasing source order."""
    return all(float(a["src0"]) < float(b["src0"]) for a, b in zip(pieces, pieces[1:]))


@stage(
    "render",
    edits=("redact?",),
    version=7,
    key_values=_key_values,
    reads=[
        *(
            "render",
            "hardware.accel",
            "hardware.encode",
            "hardware.codec",
            "hardware.quality",
            "hardware.where.render",  # the remote worker's encoder, when chosen for it (#702)
            "captions.burn",
            "captions.mode",
            "brand_values.font",
            "brand_values.font_dir",
            "brand_values.templates_dir",  # whether a card template holds a generated picture
            "brand_values.logo",  # the watermark's image when render.watermark_image is empty
        ),
        *("cache.range_max_gb", *MEZZANINE_KEYS, "transitions.bumper"),
    ],
    inputs=_inputs,
    outputs=["out/master.mp4"],
    tool="ffmpeg",
    needs=[
        *(f"work/{f}" for f in ("edl.json", "picture.json", "captions.ass", "mix.wav", "ingest.json", "redact.json")),
        *(f"work/{f}" for f in ("audio.json", "broll.json", "scenes.json", "cards.json")),  # what was generated in it
        *(
            "work/analysis.json",
            "work/words_out.json",
            "work/mezz.json",
            "work/mezz/**",
            "work/overlays/*.json",
            "work/pins/*.json",
        ),
        *(
            "work/camoverlay/**",
            "work/graphics/**",
            "work/layout/**",
            "work/cards/**",
            "work/scenes/**",
        ),  # overlay clips in manifests
        *(
            "work/moves.json",
            "work/broll.json",
            "work/broll/**",
            "work/sfx.json",
            "work/mix_sfx.wav",
            "work/type.json",
            "work/spokentype/**",
        ),
    ],
    writes=[
        "out/master.json",
        "out/master.part.mp4",
        "out/master.part.sound/**",
        "out/qa.json",
        "out/timeline-layered.otio",
        "work/render/**",
        "work/master.filter",
    ],  # qa.json: removed (a new master is ungated) or failed
    mem_gb=2.0,
)
def render(ctx: Ctx) -> None:
    """Render the master: kept pieces frame-exact, picture plan, overlays, captions last, one delivery encode."""
    ctx.o("qa.json").unlink(missing_ok=True)  # a new master has not been gated: no older verdict may stand for it
    ing, edl, plan = (
        read_artifact(ctx.w("ingest.json"), "ingest"),
        read_artifact(ctx.w("edl.json"), "edl"),
        load_plan(ctx.w("picture.json"), ctx.profile),
    )
    burn = (
        bool(ctx.p("captions.burn", True))
        and ctx.p("captions.mode", "running") != "off"
        and ctx.w("captions.ass").exists()
        and not caption_fonts.header(ctx.w("captions.ass"))[1]
        and bool(read_artifact(ctx.w("words_out.json"), "words_out"))
    )
    ass = ctx.w("captions.ass") if burn else None
    writer = mezzanine_writer(ctx)
    colour = output_colour(video_stream(probe(ing["main"])))
    fast = (
        writer is None
        and not load_overlays(ctx)
        and not redact_mod.load(ctx)
        and not _bumpers(ctx)
        and not lead_pad_frames(edl, output_fps(edl, ing))
        and not tail_pad_frames(edl, output_fps(edl, ing))
        and in_source_order(edl["pieces"])
        and not _picture_ends_early(ing, edl, plan)  # the window path holds the last picture and says so, or says why it cannot
    )
    rd = ctx.w(RENDER_DIR)
    try:
        info = fast_path(ctx, ing, edl, plan, ass, colour) if fast else window_path(ctx, ing, edl, plan, ass, writer, colour)
        dst = ctx.o("master.mp4")
        got = count_frames(dst)
        if fast and got < info["frames"]:  # its recording ends a picture earlier than it says
            log("render: the recording ends before the edit does; its last picture is held")
            info = window_path(ctx, ing, edl, plan, ass, writer, colour)
            got = count_frames(dst)
        if got != info["frames"]:
            _gate_fail(
                ctx,
                "render.frame_count",
                f"master has {got} frames; the EDL (and bumpers) need exactly {info['frames']}",
                got,
                info["frames"],
            )
        pr = probe(dst)
        vs = video_stream(pr)
        a = (audio_streams(pr) or [{}])[0]
        fps = output_fps(edl, ing)
        dv, da = info["frames"] / float(fps_rational(fps)), float(a.get("duration") or 0)
        if abs(dv - da) > 1 / fps:
            _gate_fail(
                ctx,
                "render.av_duration",
                f"master audio lasts {da:.3f} s, the picture {dv:.3f} s (more than one frame apart)",
                abs(dv - da),
                1 / fps,
            )
        ctx.events.preview(dst)
    finally:
        if not ctx.p("render.keep_mezzanine", False):
            shutil.rmtree(rd, ignore_errors=True)  # window parts are rebuilt on a re-run; the mezzanine stays until qa
    out = {
        "file": str(dst),
        "runtime": float(pr["format"]["duration"]),
        "width": vs["width"],
        "height": vs["height"],
        "captions_burned": bool(burn),
        "pieces": len(edl["pieces"]),
        "expected_frames": info["frames"],
        "colour": {"space": colour.space, "primaries": colour.primaries, "trc": colour.trc, "range": "tv"},
        **info,
        "shown": owed.of_run(ctx.outdir, ctx.p),  # whose pictures are in this very file (rushes.footage.owed)
    }
    out["generated"] = _generated(ctx, edl).record(dst)
    write_artifact(ctx.o("master.json"), "master", out)
    if layered := nle.write_layered(ctx):  # render.export_timeline = "layered": every decision on its own track
        log(f"render: layered timeline {layered.name}")
    log(
        f"render: {dst.name} {out['width']}x{out['height']} {out['frames']} frames via {info['encoder']['encoder']} ({info['path']} path)"
    )
