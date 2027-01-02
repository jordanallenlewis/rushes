"""rushes: the open-source AI video editor.

  rushes run <take-dir> --taste talking-head        run the pipeline (cached; re-runs only what changed)
  rushes draft <take-dir> --taste talking-head      fast 480p/720p review proxy in work/draft/ (never out/)
  rushes status <take-dir> --taste talking-head     stage table
  rushes stages                                     the stages, their layer and the profile keys each reads
  rushes taste list|show|explain|diff|validate|new|suggest|schema
  rushes doctor                                     hardware, accelerators and installed tools
  rushes doctor sync <take-or-video> [--rush cam]   measure picture-to-voice lip sync
  rushes deps check|bump|docs                       component registry and update tracker
  rushes models list|fetch|path [id] [--core]       hash-verified model weights (fetch is the only download)
  rushes examples list|fetch <slug>                 list offline; fetch public media by size and sha256
  rushes review <take-dir> --taste ...              review pack for agents: strips at each cut, gate table
  rushes signoff cut|look|package|status <take-dir>  staged sign-off before the final render (review.signoff)
  rushes keep <take-dir> --taste ...                keep choices from a finished video in your taste (asks per choice)
  rushes review-pack <take-dir> --taste ...         every decision of the edit with a stable id (work/draft/review.json)
  rushes style-match <take-dir> --taste ...         score the edit against the taste's style.targets
  rushes feedback apply <take-dir> --taste ...      map <take>/feedback.json (decisions by id) onto edits.json
  rushes feedback save <take-dir> --file F          check a feedback file against the pack and write it (show reads it)
  rushes publish <take-dir> --taste ...             upload (private by default, read back)
  rushes cache info|gc [--max-gb N]                 the per-piece range cache of heavy engines; gc prunes it
  rushes cache info|gc <take> [--dry-run]           a take's working files; gc clears what no project needs any more
  rushes project list|rename|delete|restore|trash|hide|unhide|hidden   a take's projects: name, delete (7 days), restore, hide its card
  rushes telemetry status|show|on|off|reset         anonymous usage reports (not collected yet): see and decide
  rushes updates [list|check|update|undo]          signed local update catalogue
  rushes plugins [list]                             offline plugin catalogue and readiness
  rushes tools install|status hyperframes|lumen|deepfilternet|best  pinned outside tools (install is a network use; run never is)
  rushes showcase <run>                             deterministic layer-by-layer reel from a passed run

  rushes bench matte --clip PATH [--engines ...]    speed, memory, stability and halo per engine and backend
  rushes bench llm --runs DIR ...                   share of structured LLM calls valid on the first try, per tier

  rushes contract                                   the JSON contract: commands, flags, error kinds, exit codes
  rushes qa <take-dir> --taste ...                  the QA verdict of a run (out/qa.json)
  rushes mcp [--list]                               the Rushes tools over MCP on stdio (rushes[agent])
  rushes agent --prompt ... [--adapter claude-code] run your own logged-in agent CLI with the Rushes tools
  rushes serve [--root DIR] [--open]                local API + web UI on 127.0.0.1 (token; extra rushes[serve])

Every command takes --json: one envelope object on stdout, logs on stderr (see docs/agents.md).
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import stat
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any

from . import __version__, firstaid
from .cache import read_text_shared
from .contract import EXIT, RushesError, contract, emit, envelope, storage_error
from .folders import FolderInUse
from .profiles import ProfileError


def _command(args: argparse.Namespace) -> str:
    action = getattr(args, "action", None)
    return f"{args.cmd} {action}" if action else args.cmd


def _events_on_stdout(raw: list[str]) -> bool:
    """``--events -``: stdout carries NDJSON events, so the envelope goes on one line, last."""
    return "--events=-" in raw or any(a == "--events" and b == "-" for a, b in zip(raw, raw[1:]))


def _out(args: argparse.Namespace, data: object, text: str, warnings: list[str] | None = None) -> None:
    if getattr(args, "json", False):
        warnings = [*getattr(args, "skipped", []), *(warnings or [])]
        compact = getattr(args, "events", None) == "-"
        emit(envelope(_command(args), True, data, warnings=warnings), compact=compact)  # type: ignore[arg-type]
    else:
        print(text)


def _outdir(take: Path, profile: str, out: str | None) -> Path:
    return Path(out).resolve() if out else (take / "_rushes" / profile)


def _load(args: argparse.Namespace):  # noqa: ANN202
    from .profiles import load  # noqa: PLC0415

    return load(args.profile, args.profile_path, getattr(args, "hardware", None), getattr(args, "set", None))


def _load_to_read(args: argparse.Namespace, take: Path):  # noqa: ANN202
    """The profile, for a command that only reads a run, and a note when that profile is not installed here (#352).

    A run made with a profile this computer does not have (an example's ``--profile-path``, another machine) stays
    readable from its run folder: the values the run recorded in state.json stand in for the profile (the built-in
    base profile where it recorded none), and the note says that re-running needs the profile. Without a run folder,
    or when the profile exists but does not load (a missing parent included), it fails as ``_load`` does."""
    from .profiles import Profile, ProfileNotFound, asked_name, find, load  # noqa: PLC0415
    from .util import jload  # noqa: PLC0415

    try:
        return _load(args), None
    except ProfileNotFound:
        try:
            find(args.profile, args.profile_path)
        except ProfileNotFound:
            pass
        else:
            raise  # the profile is there; something it extends is not
        name = asked_name(args.profile)
        state = _outdir(take, name, args.out) / "state.json"
        if not state.is_file():
            raise
    try:
        values = jload(state).get("profile_values")
    except (ValueError, OSError, AttributeError):
        values = None
    if isinstance(values, dict):
        prof = Profile(name=name, path=state, values=values, source=dict.fromkeys(values, str(state)))
    else:
        prof = load("builtin:base", args.profile_path, validate_it=False)
        prof.name = name
    note = {
        "profile": name,
        "message": f"taste '{name}' is not installed here: this run can be viewed but not re-run",
        "fix": f"to re-run it, copy {name}.toml into ~/.config/rushes/profiles (or the projects' profiles folder), "
        "or pass --taste-path with the folder that holds it",
    }
    return prof, note


def _ran_where(ctx: Any, prof: Any, summary: dict) -> str:
    """Per device, the steps this run ran there and for how long, and one hint (#778): ``summary["devices"]`` and the
    text after "OK:". Named as the Hardware page names the devices. A summary never fails finished work."""
    from . import devices  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    try:
        accel = str(prof.get("hardware.accel", "auto") or "auto")
        encode = str(prof.get("hardware.encode", "auto") or "auto")
        usable = devices.usable_gpu() if accel != "cpu" else None
        summary["devices"] = ran = devices.ran(ctx.outdir, devices.describe(ctx.caps, accel=accel, encode=encode, usable=usable))
    except Exception as e:  # noqa: BLE001
        log(f"devices: the run summary has no devices ({type(e).__name__}: {e})")
        return ""
    return "".join(f"\n  {x}" for x in devices.ran_lines(ran))


def _whose_project(take: Path, outdir: Path, prof: Any, *, no_signoff: bool = False) -> None:
    """A new project of an agent session is its own; one where a person asks to look first is the person's, and that
    request holds for later runs of an agent."""
    from . import agent_rights, signoff  # noqa: PLC0415

    agent_rights.claim(take, outdir, prof)
    asked = (prof.get("review.storyboard") == "ask", bool(prof.get("review.signoff")))
    said = (prof.source.get(k) == "--set" for k in ("review.storyboard", "review.signoff"))
    if any(a and s for a, s in zip(asked, said)):
        agent_rights.hand_over(outdir)
    signoff.settle_request(take, outdir, prof, no_signoff=no_signoff)


def cmd_run(args: argparse.Namespace) -> int:
    from . import signoff  # noqa: PLC0415
    from .canvas import crop_warning  # noqa: PLC0415
    from .pipeline import STAGE_NAMES, Ctx, load_state, run  # noqa: PLC0415

    mode = getattr(args, "copilot", "off")
    if mode != "off" and (args.tier != "full" or args.only or args.from_ or args.to or args.replay):
        raise RushesError("usage", "the co-pilot needs a complete run", fix="drop partial stage, draft and replay flags")
    if getattr(args, "tier", "full") == "draft":
        if (
            (args.from_ or args.to or args.only or args.events or args.no_signoff)
            or getattr(args, "replay", None)
            or args.retry_model
        ):
            raise RushesError(
                "usage",
                "--tier draft runs its own stage set; --from, --to, --only, --events, --no-signoff, --replay and "
                "--retry-model are for the full tier",
                fix="drop them",
            )
        return cmd_draft(args)
    if args.height is not None:
        raise RushesError("usage", "--height is the draft proxy's height", fix="add --tier draft, or drop --height")
    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the take's video file")
    prof = _load(args)
    for s in (args.from_, args.to, *(args.only or [])):
        if s and s not in STAGE_NAMES:
            raise RushesError("usage", f"unknown stage {s}; stages: {' '.join(STAGE_NAMES)}", fix="use one of `rushes stages`")
    outdir = _outdir(take, prof.name, args.out)
    _whose_project(take, outdir, prof, no_signoff=args.no_signoff)
    ctx = Ctx(take=take, outdir=outdir, profile=prof, no_signoff=args.no_signoff, serial=args.serial)
    ctx.retry_model = args.retry_model
    # Status loads the saved profile without one-run flags (including the studio's sign-off mode).
    # Compare like with like. Changes to per-take overrides are covered by edits.json itself.
    from .profiles import load  # noqa: PLC0415
    from .reply_cache import ReplyStore  # noqa: PLC0415

    own = args.set or args.hardware or prof.source.get("review.signoff") == signoff.MODES_FILE
    ctx._shared["saved_profile"] = load(args.profile, args.profile_path, validate_it=False) if own else prof
    replay = {None: "record", "on": "replay", "strict": "strict"}[getattr(args, "replay", None)]
    ctx._shared["reply_cache"] = store = ReplyStore(ctx.work / "reply-cache", replay)
    from .hub_styles import warnings as style_warnings  # noqa: PLC0415
    from .profiles import warnings as profile_warnings  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    warns = [*profile_warnings(prof), *style_warnings(prof)]
    if crop := crop_warning(ctx):
        warns.append(crop)
        ctx._shared["crop_notice"] = crop
    for w in warns:
        log(f"taste warning: {w}")
    _sigterm_interrupts()  # a cancelled run (rushes serve, a process manager) still gets its error + run_end events
    human = not args.json
    if args.events == "-":
        args.json = True  # stdout carries only JSON lines: the events, then the compact envelope
    if args.events:
        from .events import Events, open_target  # noqa: PLC0415

        ctx.events = Events(sinks=[open_target(args.events)])
    try:
        if mode != "off":
            from .copilot import prepare  # noqa: PLC0415

            prepare(ctx, prof, mode, force=args.force)
        ok = run(ctx, args.from_, args.to, args.force, args.only)
    except KeyboardInterrupt:
        raise RushesError(
            "interrupted", "interrupted (Ctrl-C)", stage=ctx.failed, fix="re-run; finished stages stay cached"
        ) from None
    finally:
        ctx.events.close()
    st = load_state(ctx)
    summary = {
        "ok": ok,
        "outdir": str(ctx.outdir),
        "stages": {k: v.get("status") for k, v in st["stages"].items()},
        "master": str(ctx.outdir / "out" / "master.mp4") if (ctx.outdir / "out" / "master.mp4").exists() else None,
    }
    if ok:
        from .publish.in_step import before_publishing  # noqa: PLC0415

        summary |= before_publishing(ctx, _run_again(args))
        if old := summary.get("publish_outdated"):
            log(f"not ready to publish: {old['why']}. To bring them up to date: {old['fix']}")
        if old := summary.get("shorts_outdated"):
            log(f"not ready to publish: {old['why']}. To make them again: {old['fix']}")
        if more := summary.get("publish_waits"):
            log(_waiting(more))
    if "copilot" in ctx._shared:
        summary["copilot"] = ctx._shared["copilot"]
    if missed := {k: v["without_model"] for k, v in st["stages"].items() if v.get("without_model")}:
        summary["without_model"] = missed
        parts = ", ".join(row["parts"] for row in missed.values())
        log(f"the local model did not answer in time; built-in rules made: {parts}. Repeat these with --retry-model")
    if replay != "record":
        summary["replay"] = store.summary()
        log(f"replay: {summary['replay']['hits']} recorded model replies used, {summary['replay']['misses']} misses")
    util = ctx._shared.get("utilization")
    if util is not None:
        summary["utilization"] = util
    ran_text = _ran_where(ctx, prof, summary)
    from .shorts_choice import to_say  # noqa: PLC0415

    if ctx.events.made("shorts"):  # not of an earlier choice: this run ended before the step
        warns += to_say(ctx.o("shorts.json"))  # a chosen Short that could not be made as asked
    if ok:
        from . import history  # noqa: PLC0415

        try:
            turn = history.record(ctx.outdir, ctx.take)  # what this turn made (#42); never fails the run
        except Exception as e:  # noqa: BLE001
            turn = None
            log(f"history: not recorded ({e})")
        if turn is not None:
            summary["turn"] = history.public(turn)
        text = f"OK: {ctx.outdir}" + ran_text
        if ctx.w("transcribe.json").is_file() and "transcribe" in st["stages"]:
            from . import languages
            from .artifacts import read_artifact

            files = read_artifact(ctx.w("transcribe.json"), "transcribe").get("languages", {})
            if line := languages.describe(files):
                text += "\n" + line
                summary["languages"] = files
        if util is not None:
            from .utilization import summary as utilization_summary  # noqa: PLC0415

            text += "\n" + utilization_summary(util)
        _out(args, summary, text, warnings=warns)
        if human and args.json:
            print(f"OK: {ctx.outdir}", file=sys.stderr)
        _report_usage(args, ctx, human)
        if not args.json:
            _offer_keep(ctx, prof)
        return 0
    name = ctx.failed or "?"  # the stage that failed in this run, never an older failure left in state.json
    f = st["stages"].get(name, {})
    summary["error"] = f.get("error")
    waits = ctx.events.waits_for(name)
    summary.update(waits or {})
    if f.get("storyboard_missing"):
        summary["storyboard_missing"] = True
    if f.get("failed_checks"):
        summary["failed_checks"] = f["failed_checks"]
    err = RushesError(f.get("kind") or "stage_failed", f.get("error") or "", fix=f.get("fix") or "", stage=name)
    if human:
        for field in ("title", "detail"):
            if f.get(field):
                print(f[field], file=sys.stderr)
        if name == "qa" and f.get("failed_checks"):
            if summary["master"]:
                print(f"Watch the video: {summary['master']}", file=sys.stderr)
            if fix := f["failed_checks"][0].get("fix"):
                print(f"Next step: {fix}", file=sys.stderr)
            print(f"Full report: {ctx.outdir / 'out' / 'qa.json'}", file=sys.stderr)
        else:
            print(
                f"{'WAITING' if waits else 'FAILED'}: {ctx.outdir}\n{name}: {err.message}"
                + (f"\nfix: {err.fix}" if err.fix else ""),
                file=sys.stderr,
            )
    rc = EXIT[err.kind]
    if args.json:
        rc = emit(envelope("run", False, summary, err, warnings=warns), compact=args.events == "-")
    _report_usage(args, ctx, human)
    return rc


def _ctx(take: Path, outdir: Path, prof: Any) -> Any:
    from .pipeline import Ctx  # noqa: PLC0415

    return Ctx(take=take, outdir=outdir, profile=prof)


def _waiting(waits: dict) -> str:
    """What `rushes publish` says of a change that no run has made yet."""
    return f"{waits['why'][0].upper()}{waits['why'][1:]}. To make them: {waits['fix']}"


def _report_usage(args: argparse.Namespace, ctx: Any, human: bool) -> None:
    """The anonymous report of a run that ended (`rushes.telemetry`), after everything it had to say was said."""
    from . import telemetry  # noqa: PLC0415

    person = human and sys.stderr is not None and sys.stderr.isatty()
    ran = ctx._shared.get("ran")
    telemetry.after_run(
        ctx.outdir, ctx._shared.get("caps") or {}, failed=ctx.failed, ran=ran, unreported=args.no_report, person=person
    )


def _sigterm_interrupts() -> None:
    import signal  # noqa: PLC0415
    import threading  # noqa: PLC0415

    def interrupt(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    if hasattr(signal, "SIGTERM") and threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, interrupt)


def cmd_eval(args: argparse.Namespace) -> int:
    from . import eval as ev  # noqa: PLC0415

    corpus = ev.load_corpus(Path(args.corpus))
    out = Path(args.out).resolve() if args.out else ev.default_out(corpus)
    replay = {None: "record", "on": "replay", "strict": "strict"}[args.replay]
    doc = ev.evaluate(corpus, out, replay=replay, force=args.force, only=args.only)
    _out(args, doc, ev.table(doc) + f"\nresult: {out / 'eval.json'}")
    return 0


def cmd_draft(args: argparse.Namespace) -> int:
    from .canvas import crop_warning  # noqa: PLC0415
    from .draft import DEFAULT_HEIGHT, run_draft  # noqa: PLC0415
    from .pipeline import Ctx  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the take's video file")
    prof = _load(args)
    from .hub_styles import warnings as style_warnings  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    for w in style_warnings(prof):
        log(f"taste warning: {w}")
    outdir = _outdir(take, prof.name, args.out)
    _whose_project(take, outdir, prof)
    ctx = Ctx(take=take, outdir=outdir, profile=prof)
    if crop := crop_warning(ctx):
        log(f"taste warning: {crop}")
    try:
        rec = run_draft(ctx, int(getattr(args, "height", None) or DEFAULT_HEIGHT), bool(args.force))
    except KeyboardInterrupt:
        raise RushesError(
            "interrupted", "interrupted (Ctrl-C)", stage=ctx.failed, fix="re-run; finished stages stay cached"
        ) from None
    except RushesError as e:
        e.stage = e.stage or ctx.failed
        raise
    data = {"outdir": str(ctx.outdir), "draft": rec["video"]["file"], **rec}
    v = rec["video"]
    text = f"DRAFT: {v['file']} ({v['width']}x{v['height']}, {rec['seconds']['total']} s; review only, never out/)"
    _out(args, data, text, warnings=[crop] if crop else [])
    return 0


def cmd_voiceover(args: argparse.Namespace) -> int:
    from .voiceover import build  # noqa: PLC0415

    recording, script = Path(args.recording).resolve(), Path(args.script).resolve()
    for f, what in ((recording, "recording"), (script, "script")):
        if not f.is_file():
            raise RushesError("usage", f"{what} not found: {f}", fix=f"pass the {what} file")
    out = Path(args.out).resolve()
    if out == recording.parent:
        raise RushesError(
            "usage", "--out must be a new folder, not the recording's", fix="pass an empty folder for the narrated take"
        )
    prof = _load(args)
    try:
        doc = build(recording, read_text_shared(script), out, ctx=prof, voice_description=args.voice or "", gap_s=args.gap)
    except ValueError as e:
        raise RushesError("bad_input", str(e), fix="fix the script: one '<m:ss> text' line per section, cues in order") from None
    except RuntimeError as e:
        raise RushesError(
            "engine_unavailable",
            str(e),
            fix='configure a voice provider: [generate] enabled = true and a [generate.providers."cli:<name>"] '
            'table with capability = "voice" (docs/generate.md), listed in generate.preference',
        ) from None
    holds = sum(h["hold_s"] for h in doc["holds"])
    data = {"take": str(out), "duration_s": doc["duration_s"], "lines": len(doc["lines"]), "holds": doc["holds"]}
    _out(
        args,
        data,
        f"VOICEOVER: {out} ({len(doc['lines'])} lines, {doc['duration_s']:.1f} s, {len(doc['holds'])} picture holds "
        f"{holds:.1f} s); edit it with: rushes run {out}",
    )
    return 0


def cmd_style(args: argparse.Namespace) -> int:
    from .style import import_kit  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    out = Path(args.out).expanduser() if args.out else Path.home() / ".config" / "rushes" / "profiles"
    name = args.name or Path(args.folder).resolve().name
    data = import_kit(Path(args.folder).expanduser(), out, name=name, extends=args.extends, force=args.force)
    for w in data["warnings"]:
        log(f"style import: {w}")
    for b in data["backups"]:
        log(f"style import: kept the replaced file as {b}")
    _out(args, data, f"TASTE: {data['profile']} (brand: {data['brand']}); see it with: rushes taste explain {name}")
    return 0


def cmd_style_sting(args: argparse.Namespace) -> int:
    from .sting import render  # noqa: PLC0415

    if not 0.5 <= args.seconds <= 10:
        raise RushesError("usage", f"--seconds {args.seconds} is out of range", fix="a sting lasts 0.5 to 10 seconds")
    prof = _load(args)
    fps = float(prof.get("render.fps", 0) or 0) or 30.0
    out = Path(args.out or f"{args.kind}-sting.mp4").expanduser().resolve()
    data = render(
        prof.section("brand_values"),
        out,
        width=int(prof.get("render.width")),
        height=int(prof.get("render.height")),
        fps=fps,
        seconds=args.seconds,
    )
    data["key"] = f"render.{args.kind}"
    _out(args, data, f"STING: {out} ({data['frames']} frames); use it with: --set {data['key']}={out}")
    return 0


def cmd_montage(args: argparse.Namespace) -> int:
    from . import montage  # noqa: PLC0415
    from .caption_band import band_for, resolve  # noqa: PLC0415

    prof = _load(args)
    take = Path(args.take).expanduser().resolve() if args.take else None
    if take is not None and not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass an existing take folder")
    W, H = int(prof.get("render.width")), int(prof.get("render.height"))
    fps = float(prof.get("render.fps", 0) or 0) or 30.0
    out = Path(args.out or f"{args.kind}-montage.mp4").expanduser().resolve()
    protect = []
    for v in args.protect:
        try:
            box = tuple(float(x) for x in v.split(","))
        except ValueError:
            box = ()
        if len(box) != 4:
            raise RushesError("usage", f"--protect {v!r} is not X,Y,W,H", fix="four shares of the frame, e.g. 0.6,0.1,0.3,0.5")
        protect.append(box)
    C = prof.section("captions")
    if C.get("position") is not None and C.get("size") is not None and str(C.get("mode", "running")) != "off":
        # the one-line read (a caption or lower third over the montage) keeps its band
        protect.append(band_for(resolve(C | {"lines": 1}, list(prof.platforms.values()), W, H), W, H).box)
    files, roots = montage.collect(str(prof.get("montage.source") or ""), take, skip=[out])
    mask = str(prof.get("montage.resolve_to") or "").strip()
    mask_path = None
    if mask and mask.lower() != "none":
        mask_path = Path(mask).expanduser()
        if not mask_path.is_absolute() and take is not None:
            mask_path = take / mask_path
    plan = montage.plan(
        files,
        roots,
        width=W,
        height=H,
        fps=fps,
        seed=int(prof.get("montage.seed", 0) or 0),
        max_tiles=int(prof.get("montage.max_tiles", 64)),
        tilt=bool(prof.get("montage.tilt", False)),
        mask=mask_path,
        protect=protect,
        bpm=args.bpm,
        beat0=args.beat0,
    )
    data = montage.render(plan, out)
    if args.contact_sheet:
        data["contact_sheet"] = str(montage.contact_sheet(plan, Path(args.contact_sheet).expanduser()))
    data["key"] = f"render.{args.kind}"
    failed = [k for k, ok in data["gates"].items() if not ok]
    if failed:
        raise RushesError(
            "gate_failed",
            f"montage gate failed: {', '.join(failed)} (see {data['manifest']})",
            fix="raise montage.max_tiles for a finer mark (1024), and keep --protect boxes off the middle, where the mark sits"
            if {"montage_mark_coverage", "montage_mark_shape"} & set(failed)
            else "see the manifest's gates.info",
        )
    steps = " -> ".join(str(n) for n in data["steps"])
    more = f"; {CREDITS_GO_ALONG.format(data['credits_file'])}" if data.get("credits_file") else ""
    _out(args, data, f"MONTAGE: {out} ({data['frames']} frames, tiles {steps}); use it with: --set {data['key']}={out}{more}")
    return 0


def cmd_select(args: argparse.Namespace) -> int:
    from .pipeline import Ctx  # noqa: PLC0415
    from .select_compare import compare  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the take's video file")
    prof = _load(args)
    data = compare(Ctx(take=take, outdir=_outdir(take, prof.name, args.out), profile=prof), int(args.height))
    if data["identical"]:
        _out(args, data, "SAME: the earned-value selector keeps the same sentences as today's cut; nothing to compare")
    else:
        _out(args, data, f"A: {data['A']}\nB: {data['B']}\nwatch both, pick one, then open the key: {data['key']}")
    return 0


def _audiotag(folder: Path, scratch: Path, engine: str):  # noqa: ANN202
    """(``path -> {label: score}`` from the audiotag engine, or None; ``{engine, note}``: which engine ran, or why none
    did, so the tags come from DSP alone)."""
    used: dict = {"engine": None, "note": "off (--classes off): DSP tags only"}
    if engine == "off":
        return None, used
    from . import profiles  # noqa: PLC0415
    from .engines.audiotag import AudiotagReq  # noqa: PLC0415
    from .engines.ports import EngineError  # noqa: PLC0415
    from .pipeline import Ctx  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    over = [f'audiotag.engine="{engine}"', 'hardware.remote="off"']  # a library import runs on this machine
    from . import model_decision  # noqa: PLC0415

    prof = model_decision.apply(profiles.load("base", overrides=over))
    ctx = Ctx(take=folder, outdir=scratch, profile=prof, apply_take_profile=False)
    used["note"] = "no audio files"
    state: dict = {}

    def classify(path: Path) -> dict[str, float] | None:
        if "off" in state:
            return None
        try:
            state.setdefault("bound", ctx.engines.select("audiotag"))
            res = state["bound"].run(AudiotagReq(path), ctx).classes
            used.update(engine=state["bound"].engine.manifest.id, note=f"{state['bound'].engine.manifest.id}")
            return res
        except (EngineError, RushesError) as e:
            if getattr(e, "kind", "") == "bad_input":
                log(f"style audio: {path.name}: {e.message}; tagged by DSP alone")
                return None
            state["off"] = True
            used.update(engine=None, note=f"none ({e.message}; fix: {e.fix or 'see rushes doctor'}): DSP tags only")
            return None

    return classify, used


def cmd_style_audio(args: argparse.Namespace) -> int:
    from .audio.library import import_library  # noqa: PLC0415

    folder = Path(args.folder).expanduser()
    if not folder.is_dir():
        raise RushesError("usage", f"audio library folder not found: {folder}", fix="pass the folder that holds the audio")
    with tempfile.TemporaryDirectory(prefix="rushes-style-audio-") as scratch:
        classify, classes = _audiotag(folder, Path(scratch), args.classes)
        data = import_library(folder, classify=classify) | {"classes": classes}
    lines = [f"{k}: {len(data[k])}" for k in ("tagged", "corrected", "untagged", "unlicensed")]
    lines += [f"  {f['file']}: {f['problem']}" for k in ("untagged", "unlicensed") for f in data[k]]
    lines.append(f"CLASSES: {data['classes']['note']}")
    lines.append(f'TABLE: {data["table"]} (edit a row to correct it; set sound.library = "{folder}")')
    _out(args, data, "\n".join(lines))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from .pipeline import STAGE_NAMES, Ctx, load_schedule, load_state, qa_inputs  # noqa: PLC0415
    from .publish.in_step import before_publishing  # noqa: PLC0415
    from .serve.runs import _lock_held  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the take's video file")
    prof, missing = _load_to_read(args, take)
    outdir = _outdir(take, prof.name, args.out)
    ctx = Ctx(take=take, outdir=outdir, profile=prof)
    st = load_state(ctx)
    if missing:
        st["profile_missing"] = missing
    previous = st["stages"].get("qa", {}).get("qa_inputs")
    if previous and not missing:  # the stand-in defaults are not the run's profile: no claim that the inputs changed
        current = qa_inputs(take, prof)
        st["qa_inputs_changed"] = current is not None and current != previous
    if not missing and not _lock_held(outdir):  # not by the steps: one is marked "running" for ever after a killed run
        st.update(before_publishing(ctx, _run_again(args)))
    # the lanes of the last (or the running) run, for the GUI (ADR 0020): lane, what it waits on, its schedule state
    from .work_report import work_report  # noqa: PLC0415

    sched = load_schedule(outdir)
    if "unneeded" in sched:
        st.update(unneeded=sched["unneeded"], cut_mode=sched.get("cut_mode"))
    elif not missing:
        st.update(work_report(ctx, STAGE_NAMES))
    else:
        st["unneeded"] = {}
    for k, rec in (sched.get("stages") or {}).items():
        row = st["stages"].setdefault(k, {})
        row.update(
            lane=rec.get("lane"),
            waits_on=rec.get("waits_on") or [],
            schedule=rec.get("state"),
            planned_engine=rec.get("engine"),
            planned_model=rec.get("model"),
            lane_decision=rec.get("decision"),
            remote_waited_s=float(rec.get("waited_s") or 0.0),
        )
    if sched:
        st["schedule"] = {"mode": sched.get("mode"), "deps": sched.get("deps") or {}, "plan": sched.get("plan")}
    from . import history  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    try:
        st["turns"] = [history.public(t) for t in history.load(outdir)["turns"][-20:]]  # newest turns (#42), newest last
        st["versions"] = history.versions(outdir)  # every kept version, oldest first (#43)
    except RushesError as e:  # a broken history.json hides the cards, never the status
        st["turns"], st["versions"] = [], []
        log(f"history: {e.message}")
    rows = [(k, st["stages"].get(k, {})) for k in STAGE_NAMES]
    _out(
        args,
        st,
        "\n".join(
            f"{k:<11} {s.get('status', '-'):<8} {s.get('at', ''):<21} {s.get('secs', ''):<7} {s.get('lane') or ''}"
            for k, s in rows
            if k not in st["unneeded"]
        )
        + "".join(f"\n{line}" for line in _plan_lines(sched)),
    )
    return 0


def _plan_lines(sched: dict) -> list[str]:
    """The plan of the last (or the running) run, with the real times where there are some (`rushes.runplan`)."""
    from .runplan import lines  # noqa: PLC0415

    found = lines(sched.get("plan") or {})
    return ["", "plan", *(f"  {line}" for line in found)] if found else []


def cmd_stages(args: argparse.Namespace) -> int:
    from .pipeline import LAYERS, load_stages  # noqa: PLC0415

    st = load_stages()
    data = [{"name": n, "layer": LAYERS[n], "summary": s.summary, "reads": s.reads, "outputs": s.outputs} for n, s in st.items()]
    _out(
        args,
        data,
        "\n".join(f"{d['layer']:<8} {d['name']:<11} {d['summary']}\n{'':<20} reads: {', '.join(d['reads'])}" for d in data),
    )
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    from . import hub_cli  # noqa: PLC0415
    from . import profiles as P  # noqa: PLC0415

    a = args.action
    if a in hub_cli.ACTIONS:
        return hub_cli.run(args, _out)
    if a == "list":
        rows = P.list_profiles(args.profile_path)
        if os.environ.get("RUSHES_AGENT_GUARD") == "1":  # as in show: a description is somebody's free text
            rows = [(n, p, d if Path(p).resolve().is_relative_to(P.BUILTIN.resolve()) else "") for n, p, d in rows]
        _out(
            args,
            [{"name": n, "path": str(p), "description": d} for n, p, d in rows],
            "\n".join(f"{n:<16} {d}" for n, p, d in rows if n != "base"),
        )
        return 0
    if a == "schema":
        from .schema import json_schema, reference_markdown  # noqa: PLC0415

        sys.stdout.write(reference_markdown() if args.markdown else json.dumps(json_schema(), indent=1) + "\n")
        return 0
    if a == "suggest":
        from .profile_builder import ProfileBuilderError, suggest_from_reference  # noqa: PLC0415

        if not args.name:
            raise ProfileBuilderError("Reference video is required: rushes taste suggest <video>")
        if args.look:
            return _profile_look(args)
        if args.style:
            from . import style_reference  # noqa: PLC0415

            videos = [v for v in (args.name, args.other, *args.more) if v]
            try:
                d = style_reference.suggest(videos)
            except FileNotFoundError as e:
                raise RushesError(
                    "usage", f"reference video not found: {e}", fix="pass local video files you own (nothing is downloaded)"
                ) from None
            _out(args, d, style_reference.text_report(d))
            return 0
        if args.more or args.other:
            raise RushesError("usage", "taste suggest reads one video", fix="add --style to measure several")
        proposals = suggest_from_reference(args.name)
        _out(args, proposals, json.dumps(proposals, indent=2))
        return 0
    if a == "new":
        if args.ask or args.answers:
            from .profile_builder import save_profile, user_profiles_dir  # noqa: PLC0415

            answers = _profile_builder_answers(args)
            dest = Path(args.dir).expanduser() if args.dir else user_profiles_dir()
            p = save_profile(answers, directory=dest, search=args.profile_path)
            _out(args, {"path": str(p)}, str(p))
            return 0
        if not args.name:
            raise RushesError("usage", "taste name required", fix="rushes taste new <name>, or rushes taste new --ask")
        dest = Path(args.dir or "profiles")
        if os.environ.get("RUSHES_AGENT_GUARD") == "1":  # an agent session finds profiles only in the person's own folder
            from .profile_builder import user_profiles_dir  # noqa: PLC0415

            dest = user_profiles_dir()
        p = P.new(args.name, args.extends or "talking-head", dest, args.description or "", args.profile_path)
        _out(args, {"path": str(p)}, str(p))
        return 0
    if not args.name:
        raise RushesError("usage", "taste name required", fix=f"rushes taste {a} <name>")
    if a == "import":
        return _profile_import(args)
    if a in ("history", "restore"):
        return _profile_history(args, a)
    if a == "diff":
        if not args.other:
            raise RushesError("usage", "taste diff needs two tastes", fix="rushes taste diff <a> <b> (or <name>@<n> <name>)")
        pa, pb = _load_ref(args.name, args.profile_path), _load_ref(args.other, args.profile_path)
        rows = P.diff(pa, pb)
        _out(
            args,
            [{"key": k, args.name: x, args.other: y} for k, x, y in rows],
            "\n".join(f"{k:<32} {json.dumps(x):<30} {json.dumps(y)}" for k, x, y in rows) or "identical",
        )
        return 0
    prof = P.load(args.name, args.profile_path, args.hardware, args.set, validate_it=(a != "validate"))
    if a == "notes":
        return _profile_notes(args, prof)
    if a == "learn":
        return _profile_learn(args, prof)
    if a == "export":
        return _profile_export(args, prof)
    if a == "validate":
        errs = P.validate(prof)
        if why := P.name_problem(prof.name):
            errs.insert(0, f"{prof.name!r} is not a taste name: {why}")
        if errs and args.json:
            return emit(
                envelope(
                    "profile validate",
                    False,
                    {"errors": errs},
                    RushesError("profile_invalid", f"{len(errs)} taste error(s)", fix="; ".join(errs[:3])),
                )
            )
        from .hub_styles import warnings as style_warnings  # noqa: PLC0415

        warns = [*P.warnings(prof), *style_warnings(prof)]
        text = "\n".join(errs) if errs else "valid" + "".join(f"\nwarning: {w}" for w in warns)
        _out(args, {"errors": errs, "warnings": warns}, text, warnings=warns)
        return EXIT["profile_invalid"] if errs else 0
    if a == "show":
        shown = dict(prof.values)
        if os.environ.get("RUSHES_AGENT_GUARD") == "1" and prof.source.get("description") not in (None, str(prof.chain[-1])):
            shown.pop("description", None)  # someone's free text: an agent's model would read it as part of its task
        _out(args, P.unflatten(shown), "\n".join(f"{k} = {json.dumps(v)}" for k, v in sorted(shown.items())))
        return 0
    if a == "explain":
        from .style_notes import about, label  # noqa: PLC0415

        rows = P.explain(prof)
        if os.environ.get("RUSHES_AGENT_GUARD") == "1" and prof.source.get("description") not in (None, str(prof.chain[-1])):
            rows = [r for r in rows if r[0] != "description"]  # as in show
        if args.keys:
            selected = set()
            for key in args.keys:
                matches = {name for name, _, _ in rows if name == key or name.startswith(key + ".")}
                if not matches:
                    candidates = {name for name, _, _ in rows}
                    candidates.update(name[:i] for name, _, _ in rows for i, char in enumerate(name) if char == ".")
                    hint = difflib.get_close_matches(key, sorted(candidates), n=1)
                    fix = f"did you mean '{hint[0]}'?" if hint else "see docs/profile-reference.md"
                    raise RushesError("usage", f"unknown key or section '{key}' for --keys ({fix})", fix=fix)
                selected.update(matches)
            rows = [r for r in rows if r[0] in selected]
        _out(
            args,
            [{"key": k, "label": label(k), "about": about(k), "value": v, "from": s} for k, v, s in rows],
            "\n".join(f"{k:<32} {json.dumps(v)[:60]:<62} {s}" for k, v, s in rows),
        )
        return 0
    raise RushesError("usage", f"unknown taste action {a}")


def _profile_notes(args: argparse.Namespace, prof) -> int:  # noqa: ANN001 - rushes.profiles.Profile
    """``rushes profile notes``: style notes to profile values, shown as a mapping; written only with --write."""
    from . import origin, profile_proposal, style_notes  # noqa: PLC0415
    from . import profiles as P  # noqa: PLC0415
    from .llm import Provider  # noqa: PLC0415

    if args.text is not None and args.file:
        raise RushesError("usage", "give the notes once: --text or --file", fix="drop one of them")
    given = args.text
    if args.file:
        given = _read_bounded(args.file, style_notes.MAX_NOTES_CHARS * 4).decode("utf-8", "replace")
    text = given if given is not None else str(prof.get("style.notes") or "")
    if not text.strip() and args.rows is None:  # rows are the whole choice: they need no words
        raise RushesError(
            "usage",
            f"no taste notes for {prof.name}",
            fix=f'rushes taste notes {prof.name} --text "tight cuts, big captions, no music" (or --file notes.md, or set style.notes)',
        )
    if args.accept and not args.write:
        raise RushesError("usage", "--accept picks the rows --write writes", fix="add --write")
    if args.rows is not None and (args.accept or not args.write):
        raise RushesError("usage", "--rows is the whole choice", fix="use --write --rows, without --accept")
    if args.rows is not None:  # approved already: written as they were shown, nothing is mapped or asked again
        try:
            chosen = json.loads(args.rows)
        except ValueError:
            raise RushesError("usage", "--rows is not JSON", fix="copy it from what rushes taste notes printed") from None
        rows = style_notes.approved(prof, chosen)
        d = {"rows": rows, "warnings": []}
    else:
        try:
            d = style_notes.propose(prof, text, Provider({**prof.section("llm"), "job": "notes"}))
        except ValueError as e:
            raise RushesError("usage", str(e), fix="shorten the notes") from None
        rows = profile_proposal.select(d["rows"], args.accept)
    d["profile"] = prof.name
    if args.write:
        extra = (
            [("style.notes", text.strip(), "style notes")]
            if given is not None and not origin.guarded() and text.strip() != prof.get("style.notes")
            else []
        )
        path = profile_proposal.write(
            prof, rows, provenance='style note "{phrase}"', extra=extra, reason="rushes taste notes --write"
        )
        d["written"], d["file"] = [r["key"] for r in rows] + [k for k, _v, _p in extra], str(path)
        now = P.load(str(path), args.profile_path)  # what is saved, read back: never a repeat of what was asked for
        d["saved"] = {k: now.get(k) for k in d["written"]}
    if args.rows is not None:
        said = [f"{k} = {json.dumps(v)}" for k, v in d["saved"].items()]
        _out(args, d, "\n".join([*said, f"wrote {len(said)} key(s) into {d['file']}"]))
        return 0
    _out(args, d, style_notes.text_report(d), warnings=d["warnings"])
    return 0


def _load_ref(ref: str, extra: list[str]):  # noqa: ANN202 - rushes.profiles.Profile
    """A profile by name, or a saved version of it: ``<name>@<n>`` (``rushes profile history <name>``)."""
    from . import profiles as P  # noqa: PLC0415
    from .profile_history import split_ref, version_file  # noqa: PLC0415

    name, n = split_ref(ref)
    if n is None:
        return P.load(ref, extra)
    prof = P.load(str(version_file(P.find(name, extra), n)), extra, validate_it=False)
    prof.name = ref
    return prof


def _profile_history(args: argparse.Namespace, a: str) -> int:
    """``rushes profile history | restore``."""
    from . import origin  # noqa: PLC0415
    from . import profile_history as H  # noqa: PLC0415
    from . import profiles as P  # noqa: PLC0415
    from .profile_proposal import keep_what_is_asked  # noqa: PLC0415

    if a == "history":
        path = P.find(args.name, args.profile_path)
        vs = H.versions(path)
        lines = [f"@{v['n']}  {v['at']}  {v['reason']}" for v in vs] or [f"no saved versions of {path.stem} yet"]
        _out(args, {"profile": path.stem, "file": str(path), "versions": vs}, "\n".join(lines))
        return 0
    name, n = H.split_ref(args.name)
    if n is None:
        raise RushesError(
            "usage", "restore needs a version", fix=f"rushes taste restore {name}@<n> (see rushes taste history {name})"
        )
    path = P.find(name, args.profile_path)
    if P.BUILTIN.resolve() in path.resolve().parents:
        raise RushesError("usage", f"{name} is a built-in taste", fix="restore a version of your own taste")
    # Check the saved bytes at the destination before replacing the current profile.
    then = {path: H.version_file(path, n).read_bytes()}
    keep_what_is_asked(then, args.profile_path, f"restore it yourself: rushes taste restore {name}@{n}")
    if origin.guarded():
        now = P.load(str(path), args.profile_path, validate_it=False)
        with P.as_if(then):
            back = P.load(name, args.profile_path)
        _agent_keeps_guards(now.values, back.values)
    H.restore(path, n)
    P.load(name, args.profile_path)  # the restored file still loads
    _out(args, {"profile": name, "restored": n, "file": str(path)}, f"restored {name}@{n} into {path}")
    return 0


def _agent_keeps_guards(now: dict[str, Any], then: dict[str, Any]) -> None:
    """An agent session brings back no version that asks for less: the checks and the hidden words are the person's, as
    they are in every other change it makes (what they are asked: ``keep_what_is_asked``). Both are the settings in force,
    with what the style extends."""
    theirs = ("scan.", "qa.", "lint.", "stages.", "locks")
    if bad := sorted(k for k in {*now, *then} if k.startswith(theirs) and now.get(k) != then.get(k)):
        raise RushesError(
            "usage",
            f"an agent cannot bring back this version: it changes {', '.join(bad[:5])}",
            fix="ask the person to restore it",
        )


def _style_name(file: Path) -> str:
    """The profile name of a shared file: its file name without the ending."""
    from .profiles import SHARED_SUFFIX  # noqa: PLC0415

    return file.name.removesuffix(SHARED_SUFFIX).removesuffix(".toml")


def _profile_export(args: argparse.Namespace, prof) -> int:  # noqa: ANN001 - rushes.profiles.Profile
    """``rushes profile export``: the shared file and its lock, and what stays on this computer."""
    from . import profile_history as H  # noqa: PLC0415
    from . import profiles as P  # noqa: PLC0415
    from . import share  # noqa: PLC0415
    from .cache import atomic_write  # noqa: PLC0415
    from .profile_proposal import keep_what_is_asked  # noqa: PLC0415

    made = share.export(prof)
    out = Path(args.output or f"{made.slug}{share.SUFFIX}")
    lock = out.with_name(share.lock_name(_style_name(out), made.shared.share["version"]))
    if there := [f for f in (out, lock) if f.exists()]:
        if not args.yes:
            raise RushesError("usage", f"{there[0]} exists", fix="pick another -o file, or add --yes to replace it")
    keep_what_is_asked({out: made.shared.text()}, args.profile_path)  # the file may be a profile, or take the name of one
    if not P.shared_file(out):
        H.snapshot(out, f"before rushes taste export {prof.name}")
    for f, text in ((lock, made.lock), (out, made.shared.text())):
        with atomic_write(f) as tmp:
            Path(tmp).write_bytes(text.encode())  # the lock is checked by its hash: the same bytes on every system
    d = {
        "path": str(out.resolve()),
        "profile": prof.name,
        "lock": str(lock.resolve()),
        "needs": share.NEEDS,
        "left_out": [{"key": x.key, "class": x.cls, "why": x.why} for x in made.left_out],
    }
    lines = [f"exported {prof.name} to {out}", f"its lock is {lock}: send both", f"needs Rushes {share.NEEDS} or newer"]
    words = _style_name(out).replace("-", " ").replace("_", " ").replace(".", " ")
    if (share.text_problem(words, share.local_names()) or ("",))[0] == "name":
        lines += [f"{out.name} holds the name of this computer or of its user: rename both files if that is private"]
    lines += ["not in the file:"] if made.left_out else []
    _out(args, d, "\n".join([*lines, *(f"  {x.key}: {x.why}" for x in made.left_out)]))
    return 0


def _lock_lines(check, today: bool) -> list[str]:  # noqa: ANN001 - rushes.share.LockCheck
    """What a style's lock says about the installed Rushes, in words."""
    lines = []
    if n := len(check.changed):
        said = "today's values are used" if today else "kept as it was made (--keep today uses today's values)"
        what = "1 setting" if n == 1 else f"{n} settings"
        lines = [f"Rushes changed {what} this taste builds on since it was made; {said}:"]
        lines += [f"  {k}: {json.dumps(made)} -> {json.dumps(now)}" for k, made, now in check.changed]
    if check.gone:
        lines += ["this Rushes no longer has these settings, so that part of the look cannot be kept:"]
        lines += [f"  {k}" for k in check.gone]
    if check.added:
        lines += ["these settings are newer than the taste and have today's values:", *(f"  {k}" for k in check.added)]
    if check.local:
        lines += ["the author also set these, which a taste never carries, so yours can look or sound different:"]
        lines += [f"  {k}" for k in check.local]
    return lines


def _profile_import(args: argparse.Namespace) -> int:
    """``rushes profile import``: check a shared file, compare it with its lock, and write it from its values."""
    from . import profile_history as H  # noqa: PLC0415
    from . import profiles as P  # noqa: PLC0415
    from . import share  # noqa: PLC0415
    from .profile_builder import user_profiles_dir  # noqa: PLC0415
    from .profile_proposal import changes_what_is_asked, keep_what_is_asked  # noqa: PLC0415

    src = Path(args.name).expanduser()
    dest_dir = Path(args.dir).expanduser() if args.dir else user_profiles_dir()
    if not src.is_file():
        raise RushesError("usage", f"profile file not found: {src}", fix="rushes taste import <file.rushes-profile.toml>")

    def raw(f: Path) -> bytes:
        with f.open("rb") as h:
            return h.read(share.MAX_BYTES + 1)  # one byte more than allowed is enough to refuse it

    name = _style_name(src)
    if why := share.name_problem(name, dest_dir):
        raise RushesError("usage", f"the file name {share.clean(name)[:80]!r} {why}", fix="rename the file and its lock file")
    check = None
    try:
        style = share.read(raw(src))
        lock = Path(args.lock).expanduser() if args.lock else src.with_name(share.lock_name(name, style.share["version"]))
        if args.lock and not lock.is_file():
            raise RushesError("usage", f"lock file not found: {lock}", fix="leave --lock out, or pass the .lock.json file")
        text = style.installed()
        if lock.is_file():
            made = share.read_lock(raw(lock))
            share.match_lock(style, made)
            check = share.check_lock(share.load_text(text), made)
            text = text if args.keep == "today" else style.installed(made)
        incoming = share.load_text(text)
    except share.ShareError as e:
        raise RushesError("profile_invalid", f"{src.name} is not a valid profile: {e.message}", fix=e.fix) from None
    except P.ProfileError as e:
        raise RushesError("profile_invalid", f"{src.name} is not a valid profile: {e}", fix="ask for a new export") from None
    checked = {
        "lock": None
        if check is None
        else {
            "keep": args.keep,
            "changed": [list(r) for r in check.changed],
            "local": check.local,
            "added": check.added,
            "gone": check.gone,
        },
        # from the profile that is installed, so after the lock's values are in it
        "checks": {c.check: incoming.get(c.check) for c in share.COUPLED if incoming.source.get(c.check) == str(incoming.path)},
    }
    said = (
        _lock_lines(check, args.keep == "today")
        if check
        else ["no lock file beside it: settings the file does not name follow this Rushes and change with it"]
    )
    usual = P.load(str(style.values["extends"]))
    said += [f"this check follows the taste: {k} = {json.dumps(v)}" for k, v in checked["checks"].items() if v != usual.get(k)]
    dest = dest_dir / f"{name}.toml"
    rows: list = []
    if dest.exists():
        rows = P.diff(P.load(str(dest.resolve()), args.profile_path, validate_it=False), incoming)
        if lost := share.yours(P._read(dest)):  # a style cannot hold them, so an update would switch them off unseen
            said += [f"your own settings in {dest.name} that go (the old file stays in its history):"]
            said += [f"  {x.key}" for x in lost]
        checked["replaces"] = [x.key for x in lost]
        if not args.yes:
            if not (sys.stdin.isatty() and not args.json):
                d = {"profile": name, "file": str(dest), "written": False, "diff": [list(r) for r in rows], **checked}
                lines = [f"{k}: {json.dumps(x)} -> {json.dumps(y)}" for k, x, y in rows] or ["identical"]
                why = changes_what_is_asked({dest: text}, args.profile_path)
                how = f"{why}; do it yourself" if why else "add --yes to replace it"
                lines = [*said, f"{dest} exists; it would change:", *lines, f"nothing written: {how}"]
                _out(args, d, "\n".join(lines))
                return 0
            print("\n".join([*said, *([f"{k}: {json.dumps(x)} -> {json.dumps(y)}" for k, x, y in rows] or ["identical"])]))
            if input(f"replace {dest}? [y/N] ").strip().lower() not in ("y", "yes"):
                _out(args, {"profile": name, "written": False}, "nothing written")
                return 0
    keep_what_is_asked({dest: text}, args.profile_path)
    if dest.exists():
        H.snapshot(dest, f"before rushes taste import {src.name}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    from .cache import atomic_write  # noqa: PLC0415

    with atomic_write(dest) as tmp:
        Path(tmp).write_bytes(text.encode())
    d = {"profile": name, "file": str(dest), "written": True, "diff": [list(r) for r in rows], **checked}
    _out(args, d, "\n".join([f"imported {name} into {dest}", *said]))
    return 0


def _profile_learn(args: argparse.Namespace, prof) -> int:  # noqa: ANN001 - rushes.profiles.Profile
    """``rushes profile learn``: a profile diff from corrections repeated across takes; written only with --write."""
    from . import keep_style, profile_history, profile_proposal, style_learn  # noqa: PLC0415
    from . import profiles as P  # noqa: PLC0415

    if args.as_name and not args.write:
        raise RushesError("usage", "--as names the taste --write writes", fix="add --write")
    asked_again: list[str] = []
    if args.ask_again:
        profile_proposal.not_an_agent()
        asked_again = style_learn.ask_again(prof, [w.strip() for w in args.ask_again.split(",") if w.strip()])
        prof = P.load(args.name, args.profile_path, args.hardware, args.set)

    if args.accept and not args.write:
        raise RushesError("usage", "--accept picks the rows --write writes", fix="add --write")
    takes = (
        [Path(t).resolve() for t in args.takes]
        if args.takes
        else style_learn.find_takes(Path.cwd(), prof.name, getattr(args, "skipped", None))
    )
    if missing := [str(t) for t in takes if not t.is_dir()]:
        raise RushesError("usage", f"take folder not found: {', '.join(missing)}", fix="pass take folders to --takes")
    d = style_learn.propose(prof, takes, min_takes=args.min_takes, min_share=args.min_share)
    d["profile"] = prof.name
    try:  # own: --write can take the rows (the user's own profile, never a built-in)
        d["own"] = bool(profile_proposal.target(prof))
    except RushesError:
        d["own"] = False
    if args.reject:
        drop = profile_proposal.select(d["rows"], args.reject)
        style_learn.remember_rejected(prof.name, drop)
        d["rejected"] += drop
        d["rows"] = [r for r in d["rows"] if r not in drop]
    if args.write:
        rows = profile_proposal.select(d["rows"], args.accept)
        if any(r["rule"] == "answer" for r in rows):
            profile_proposal.not_an_agent()  # it would lower what the person is asked
        told = [
            {**r, "source": style_learn.ANSWERED if r["rule"] == "answer" else f"learned from corrections: {r['why']}"}
            for r in rows
        ]
        to = keep_style.new_profile(prof, args.as_name) if args.as_name and rows else prof
        try:
            path = profile_proposal.write(to, told, provenance="{source}", reason="rushes taste learn --write")
        except BaseException:
            if to is not prof:
                Path(to.path).unlink(missing_ok=True)
            raise
        if to is not prof:  # answered here, also when the next video uses this profile again
            style_learn.remember_rejected(prof.name, [r for r in rows if r["rule"] == "answer"])
        d |= {"written": [r["key"] for r in rows], "file": str(path), "profile": to.name}
        d["undo"] = len(profile_history.versions(path)) if rows else None
    if asked_again:
        d["asked_again"] = asked_again
    _out(args, d, style_learn.text_report(d))
    return 0


def _profile_builder_answers(args: argparse.Namespace) -> dict:
    from .profile_builder import ProfileBuilderError, defaults, questions  # noqa: PLC0415

    initial: dict = {}
    if args.answers:
        try:
            initial = json.loads(read_text_shared(Path(args.answers)))
        except OSError as e:
            raise ProfileBuilderError(f"Could not read answers file: {e}") from e
        except json.JSONDecodeError as e:
            raise ProfileBuilderError(f"Answers file is not valid JSON: line {e.lineno}, column {e.colno}: {e.msg}") from e
        if not isinstance(initial, dict):
            raise ProfileBuilderError("Answers file must contain one JSON object")
    if args.name:
        initial.setdefault("name", args.name)
    if args.extends:
        initial.setdefault("base_profile", args.extends)
    if args.description:
        initial.setdefault("description", args.description)
    if args.answers:
        return initial

    answer = defaults() | initial
    for q in questions():
        default = answer[q["id"]]
        choices = "/".join(str(x).lower() for x in q["choices"])
        shown = "" if default is None else ("yes" if default is True else "no" if default is False else str(default))
        prompt = q["label"] + (f" ({choices})" if choices else "") + f" [{shown}]: "
        raw = input(prompt).strip()
        if not raw:
            continue
        if q["kind"] == "boolean":
            if raw.lower() not in ("y", "yes", "on", "true", "n", "no", "off", "false"):
                raise ProfileBuilderError(f"{q['label']} must be yes or no")
            answer[q["id"]] = raw.lower() in ("y", "yes", "on", "true")
        elif q["kind"] == "integer":
            try:
                answer[q["id"]] = int(raw)
            except ValueError:
                raise ProfileBuilderError(f"{q['label']} must be an integer") from None
        elif q["kind"] == "number":
            try:
                answer[q["id"]] = float(raw)
            except ValueError:
                raise ProfileBuilderError(f"{q['label']} must be a number") from None
        elif q["id"] == "audio_track" and raw.isdigit():
            answer[q["id"]] = int(raw)
        else:
            answer[q["id"]] = raw
    return answer


def _missing_core_models() -> list[str]:
    """Core-set model ids not downloaded yet (offline); [] when the registry cannot be read."""
    from . import models  # noqa: PLC0415

    try:
        return models.missing_core()
    except (OSError, ValueError, KeyError, RushesError):
        return []


def _filler_alignment(prof) -> tuple[dict, list[str]]:  # noqa: ANN001 - rushes.profiles.Profile or None
    """Whether word-level trims (cut.fillers, cut.repeats, cut.false_starts) can be cut here: the CTC aligner needs
    onnxruntime and its core model (`align.readiness`), and a language it has a model for (`align.language_note`). A
    warning only when the profile removes any of them and the install is what blocks it."""
    from . import align  # noqa: PLC0415
    from .stages.transcribe import TRIM_KEYS  # noqa: PLC0415

    lang = str(prof.get("transcribe.language", "en") if prof else "en").split("-")[0].lower()
    note = align.language_note(lang) if lang != "auto" else None
    blocked = note or align.readiness()
    data = {"ready": blocked is None, "model": align.MODEL_ID, "problem": None, "fix": None}
    if blocked is None:
        return data, []
    data["problem"], data["fix"] = blocked
    wanted = prof is not None and any(prof.get(k, "keep") == "remove" for k in TRIM_KEYS)
    if note or not wanted:
        return data, []
    return data, [f"filler cuts stay in: word alignment not ready ({blocked[0]}): {blocked[1]}"]


def _sync_video(target: Path, requested: str | None) -> tuple[Path, str | None]:
    """Resolve a doctor-sync file directly, or a take's newest ingest role (then a conservative filename guess)."""
    from .media import VIDEO_EXT  # noqa: PLC0415

    target = target.resolve()
    if target.is_file():
        if target.suffix.lower() not in VIDEO_EXT:
            raise RushesError("usage", f"not a supported video: {target}", fix="pass a take folder or video file")
        return target, requested
    if not target.is_dir():
        raise RushesError("usage", f"take or video not found: {target}", fix="pass a take folder or video file")
    ingest_files = sorted(target.glob("_rushes/*/work/ingest.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    for ingest in ingest_files:
        try:
            doc = json.loads(read_text_shared(ingest))
        except (OSError, ValueError):
            continue
        role = requested or ("cam" if doc.get("cam") else "main")
        if doc.get(role) and Path(doc[role]).is_file():
            return Path(doc[role]), role
    videos = sorted((p for p in target.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT), key=lambda p: p.name)
    if not videos:
        raise RushesError("usage", f"no video files in {target}", fix="pass the take folder that holds the recordings")
    role = requested or ("cam" if any("cam" in p.stem.lower() for p in videos) else "main")
    if role == "cam":
        matches = [p for p in videos if any(word in p.stem.lower() for word in ("cam", "camera", "webcam", "face"))]
    else:
        matches = [p for p in videos if not any(word in p.stem.lower() for word in ("cam", "camera", "webcam"))]
    if not matches:
        raise RushesError("usage", f"the take has no {role} video", fix=f"run ingest first or pass the {role} video directly")
    return max(matches, key=lambda p: p.stat().st_size), role


def _someone_answers() -> bool:
    """Standard input is a terminal. Windows calls NUL one too, so there the console itself is asked."""
    if not sys.stdin.isatty():
        return False
    if sys.platform != "win32":
        return True
    import ctypes  # noqa: PLC0415
    import msvcrt  # noqa: PLC0415

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    return bool(kernel32.GetConsoleMode(msvcrt.get_osfhandle(sys.stdin.fileno()), ctypes.byref(ctypes.c_ulong())))


def cmd_setup(args: argparse.Namespace) -> int:
    from . import devices, firstrun, settings  # noqa: PLC0415

    if args.release:
        r = firstrun.release()
        _out(args, r, firstrun.release_text(r))
        return 0
    if args.json:
        from .profiles import load  # noqa: PLC0415
        from .serve import ai  # noqa: PLC0415

        services = ai.services(load("talking-head").section("llm"), "talking-head")
        _out(args, {"done": settings.exists(), "hardware": devices.report(), "ai": services}, "")
        return 0
    if not _someone_answers():
        fix = "run it in a terminal, use the studio (rushes serve --open), or see the state with rushes setup --json"
        raise RushesError("usage", "rushes setup asks questions and needs a terminal", fix=fix)
    firstrun.run()
    return 0


def cmd_telemetry(args: argparse.Namespace) -> int:
    from . import telemetry  # noqa: PLC0415

    if args.take and args.action != "show":
        raise RushesError("usage", f"rushes telemetry {args.action} takes no folder", fix="only show does")
    if args.action == "show":
        return _telemetry_show(args)
    if args.action in ("on", "off"):
        telemetry.choose(args.action == "on")
        if args.action == "on" and telemetry.address():
            telemetry.seen()
    elif args.action == "reset":
        telemetry.reset()
    now = telemetry.status()
    text = [f"Usage reports: {'on' if now['enabled'] else 'off'}"]
    if args.action == "off":
        text += ["Reports that were waiting are deleted, and the random id is forgotten."]
    else:
        text += ["The random id was replaced."] if args.action == "reset" and now["id"] else []
        text += [now["why"]] if now["why"] else []
        text += [f"Random id: {now['id'] or 'none yet'}", f"Waiting to be sent: {now['waiting']}"]
        text += ["What is in a report: rushes telemetry show. Change it: rushes telemetry on, off or reset."]
    _out(args, now, "\n".join(text))
    return 0


def _telemetry_show(args: argparse.Namespace) -> int:
    """The exact bytes of the reports on stdout and what they are on stderr, so the output can be saved or compared."""
    from . import telemetry  # noqa: PLC0415

    outdir = None
    if args.take:
        take = Path(args.take).resolve()
        outdir = _outdir(take, Path(args.profile).stem if args.profile.endswith(".toml") else args.profile, args.out)
        if not (outdir / "state.json").is_file():
            raise RushesError("usage", f"no run in {outdir}", fix="pass a take folder that was run, and its --taste")
    kind, bodies = telemetry.example(outdir)
    if args.json:
        _out(args, {"kind": kind, "reports": [b.decode("ascii") for b in bodies]}, "")
        return 0
    says = {
        "waiting": "These reports wait to be sent, exactly as below.",
        "last": "The last report that was made, exactly as below.",
        "example": "An example made now, exactly as it would be sent.",
    }
    note = "" if telemetry.status()["sending"] else f" Nothing is sent now. {telemetry.status()['why']}"
    print(says[kind] + note, file=sys.stderr, flush=True)
    sys.stdout.flush()
    sys.stdout.buffer.write(b"".join(bodies))
    sys.stdout.buffer.flush()
    return 0


def _when(t: object) -> str:
    """A Unix time as local date and minute, or "never"."""
    if not isinstance(t, (int, float)) or isinstance(t, bool):
        return "never"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def _pair_note(doc: dict[str, Any]) -> str:
    """What a new pair can do, and what is in the way of the second direction."""
    if not doc["both"]:
        return (
            "this device may use that one. That one runs an older Rushes: once it is updated, `rushes worker both` adds "
            "the other direction"
        )
    if doc["reached"] is None:
        return (
            "this device may use that one. That one can use this device once it is shared: switch on Others may use this "
            "device in the studio, or run `rushes worker share`"
        )
    if not doc["reached"]:
        return (
            "this device may use that one. That one gets no answer from this device yet, so not the other way round until "
            "this device's firewall allows it: the studio says how, under Hardware, Others may use this device"
        )
    return "you may use each other"


def _ready_after_pairing(worker_id: str) -> tuple[dict, str]:
    """What the new device and this one can help with; that it cannot be said now takes nothing from the pair."""
    from . import readiness  # noqa: PLC0415

    reports, lines = {}, []
    for wid, who in ((worker_id, "That device"), ("local", "This device")):
        try:
            reports[wid] = report = readiness.check(wid, readiness.Preparation())
        except ValueError as e:
            reports[wid] = {"message": str(e)}
            continue
        said = (report.get("summary") or {}).get("text") or f"{report.get('message', '')} {report.get('step', '')}".strip()
        more = f" rushes worker prepare {wid}" if any(p["download"] for p in report.get("parts", [])) else ""
        lines.append(f"{who}: {said}{more}")
    return reports, "\n".join(lines)


def _worker_both(args: argparse.Namespace) -> int:
    """Offer a device this one uses to use this one too, and wait for its owner's answer."""
    from . import lan, mesh, workers  # noqa: PLC0415

    offer = workers.use_both_ways(args.id)
    print(f"{offer['number']}: agree on the other device when it shows this number (Ctrl+C stops waiting)", file=sys.stderr)
    until, state = time.monotonic() + lan.ASK_S, offer["state"]
    while state == "waiting" and time.monotonic() < until:
        time.sleep(2)
        w = workers.find(args.id)
        if w is None or w.get("link"):  # a studio running here asked first
            state = "agreed" if w else "none"
        elif w.get("offer"):
            state = mesh.ask_again(mesh.Files.at(), w)
        else:
            state = "none"
    if state != "agreed":
        raise RushesError("usage", "the other owner did not agree", fix="the pair still works in one direction; ask again later")
    _out(args, {"id": args.id, "both": True}, "you may use each other now")
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    from . import workers  # noqa: PLC0415

    if args.worker_cmd in ("check", "prepare"):
        from . import readiness  # noqa: PLC0415

        try:
            reports = readiness.terminal(args.id, args.worker_cmd == "prepare", args.json, getattr(args, "yes", False))
        except ValueError as e:
            raise RushesError("usage", str(e), fix="rushes worker check") from e
        _out(args, {"computers": reports}, readiness.describe(reports))
        return 0
    if args.worker_cmd == "share":
        from .worker import main as worker_main  # noqa: PLC0415

        return worker_main(["share", "--port", str(args.port), *(["--host", args.host] if args.host else [])])
    if args.worker_cmd == "copies":
        from . import copies  # noqa: PLC0415

        store = copies.Store(Path(args.root) if args.root else copies.share_root())
        try:
            cleared = store.clear() if args.clear else None
            usage = store.usage()
        except OSError as e:
            raise RushesError("bad_input", f"cannot look at the copies in {store.root} ({e.strerror or e})") from e
        lines = [copies.said(cleared)] if cleared is not None else []
        lines += [copies.describe(usage), copies.ABOUT]
        _out(args, {"copies": usage, **({"cleared": cleared} if cleared is not None else {})}, "\n".join(lines))
        return 0
    try:
        if args.worker_cmd == "search":
            from . import discovery  # noqa: PLC0415

            result = discovery.search()
            lines = [discovery.describe(row) for row in result["workers"]]
            _out(args, result, "\n".join(lines) or result["note"])
        elif args.worker_cmd == "list":
            workers.look_again()
            rows = workers.rows()
            if os.environ.get("RUSHES_AGENT_GUARD") == "1":  # what each does is for the agent, where it is on the network not
                rows = [{k: v for k, v in r.items() if k not in ("address", "url")} for r in rows]
            lines = []
            for r in rows:
                way = "" if r["source"] != "paired" else "  both ways" if r["both"] else "  one way"
                asked = f"  asked: its screen shows {r['offer']}" if r["offer"] else f"  {r['said']}" if r["said"] else ""
                why = f"  {r['why']}" if r["why"] else ""
                lines.append(f"{r['id']}  {r.get('address', '-')}  {r['name'] or '-'}  {r['state']}{why}{way}{asked}")
            _out(args, {"workers": rows}, "\n".join(lines) or "no other device: rushes worker pair ADDRESS")
        elif args.worker_cmd == "both":
            return _worker_both(args)
        elif args.worker_cmd == "remove":
            if not workers.remove(args.id):
                raise RushesError("usage", f"no paired worker {args.id!r}", fix="rushes worker list shows them")
            _out(args, {"removed": args.id}, f"removed {args.id}")
        elif args.worker_cmd == "pairs":
            from . import mesh  # noqa: PLC0415
            from .worker import share_pairs  # noqa: PLC0415

            if args.remove:
                if not mesh.end(mesh.Files.at(), pair=args.remove):
                    raise RushesError("usage", f"no pair {args.remove!r} on this computer", fix="rushes worker pairs lists them")
                _out(args, {"removed": args.remove}, f"removed {args.remove}: neither device can use the other now")
                return 0
            rows = share_pairs().pairs()
            lines = [
                f"{p['id']}  {p['name'] or '-'}  added {_when(p['added'])}  last used {_when(p['used'])}"
                f"  {'both ways' if p['both'] else 'one way'}"
                for p in rows
            ]
            _out(args, {"pairs": rows}, "\n".join(lines) or "no computer is paired with this one")
        else:
            entry = workers.pair(args.address, args.code)
            doc = {"id": entry["id"], "address": entry["url"], "both": bool(entry.get("link")), "reached": entry.get("reached")}
            reports = _ready_after_pairing(entry["id"])
            words = f"paired with {entry['url']} ({entry['id']}): {_pair_note(doc)}"
            _out(args, {**doc, "computers": reports[0]}, f"{words}\n{reports[1]}" if reports[1] else words)
    except workers.PairError as e:
        raise RushesError("usage", str(e), fix="check the address, and that sharing is on there") from e
    return 0


def cmd_doctor_sync(args: argparse.Namespace) -> int:
    from .media import fps_of, probe, video_stream  # noqa: PLC0415
    from .sync_probe import FPS, NATURAL_LEAD_MS, measure  # noqa: PLC0415

    video, role = _sync_video(Path(args.target), args.rush)
    landmarker = Path(args.landmarker).resolve() if args.landmarker else None
    if landmarker is not None and not landmarker.is_file():
        raise RushesError(
            "usage", f"face landmarker not found: {landmarker}", fix="fix --landmarker or drop it to use the model registry"
        )
    result = measure(video, start=1.0, windows=6, window=12.0, landmarker=landmarker)
    result["role"] = role
    result["natural_lead_ms"] = NATURAL_LEAD_MS
    stream = video_stream(probe(video)) or {}
    fps = fps_of(stream) if stream else FPS
    if result.get("lag_ms") is not None:
        frames = round((float(result["lag_ms"]) - NATURAL_LEAD_MS) * fps / 1000.0)
        result["suggested_video_delay_ms"] = round(frames * 1000.0 / fps)
    else:
        result["suggested_video_delay_ms"] = None
    if result.get("lag_ms") is None:
        human = f"{video.name}: lip sync not measured ({result.get('reason') or 'no strong face windows'})"
    else:
        confidence = "low-confidence fallback" if result.get("low_confidence") else result.get("confidence", "low")
        human = (
            f"{video.name}: picture lag {float(result['lag_ms']):+g} ms; natural lead {NATURAL_LEAD_MS:+d} ms\n"
            f"  picture correction {float(result['suggested_video_delay_ms']):+g} ms ({confidence}; "
            f"{result['used']}/{len(result['windows'])} strong windows, spread {result.get('spread_frames')} frames)"
        )
        if result.get("low_confidence"):
            human += "\n  The face-landmarker model is missing; mouth motion is diagnostic only and is never auto-applied."
    _out(args, result, human)
    return 0 if result.get("lag_ms") is not None else 2


def cmd_doctor(args: argparse.Namespace) -> int:
    if args.run == "sync":
        if not args.target:
            raise RushesError("usage", "doctor sync needs a take folder or video", fix="rushes doctor sync <take-or-video>")
        args.action = "sync"
        return cmd_doctor_sync(args)
    if args.target:
        raise RushesError("usage", f"unexpected doctor argument: {args.target}", fix="use `rushes doctor sync <take-or-video>`")
    from .hardware import (  # noqa: PLC0415
        STAGE_BACKENDS,
        asr_device,
        delivery_encoder,
        detect,
        max_memory_gb,
        memory_source,
        opencv_conflict,
        opencv_distributions,
        ort_providers,
        stage_plan,
        suggest_profile,
    )
    from .models import CORE_CMD  # noqa: PLC0415
    from .profiles import load  # noqa: PLC0415

    accel, encode = args.accel or "auto", "auto"
    try:  # the encoder the render will use: hardware.encode apart from accel (ADR 0020, finding 23)
        chosen = load(args.profile or "talking-head")
        accel = args.accel or str(chosen.get("hardware.accel", "auto") or "auto")
        encode = str(chosen.get("hardware.encode", "auto") or "auto")
        if chosen.get("hardware.where.render", "auto") == "cpu":  # as the render itself decides
            encode = "cpu"
    except ProfileError:
        pass
    caps = detect(probe_encoders=True, accel=accel)
    enc = delivery_encoder(encode, accel, "h264", caps)
    working = caps["ffmpeg"].get("working_encoders", {})
    encoder_ok = working.get(enc[1]) is True
    plan = {
        "render/shorts encode": f"{enc[1]} ({enc[0]})" if encoder_ok else f"{enc[1]} (unavailable)",
        "transcribe (faster-whisper)": "/".join(asr_device(accel, caps)),
        "models (onnxruntime)": ", ".join(ort_providers(accel, caps)),
    }
    from .engines.remote import doctor_probe  # noqa: PLC0415

    stages: dict = {}
    plan_warnings: list[str] = []
    prof = None
    try:
        prof = load(args.profile or "talking-head", None, None, [f"hardware.accel={accel}"] if args.accel else None)
    except ProfileError as e:
        plan_warnings = [f"per-stage plan unavailable: taste {args.profile or 'talking-head'} is invalid: {e}"]
    remote = doctor_probe(remote=(prof.get("hardware.remote", "auto") if prof else "auto") or "auto", wake=args.wake_remote)
    if remote.state not in ("none", "ok"):
        plan_warnings.append(f"remote worker not used ({remote.state}: {remote.reason}); model stages run on this machine")
    plan_warnings += remote.mismatches
    if prof is not None:
        try:
            from . import model_decision  # noqa: PLC0415

            prof = model_decision.apply(prof, paired=True)
            stages = stage_plan(prof, caps, remote=remote)
            plan_warnings += [w for v in stages.values() for w in v["warnings"]]
        except ProfileError as e:
            plan_warnings += [f"per-stage plan unavailable: taste {args.profile or 'talking-head'} is invalid: {e}"]
    core_missing = _missing_core_models()
    core_warn = [f"core models missing ({', '.join(core_missing)}): {CORE_CMD}"] if core_missing else []
    opencv = opencv_distributions()
    opencv_warn = [w] if (w := opencv_conflict(opencv)) else []
    fillers, fill_warn = _filler_alignment(prof)
    mem_gb, mem_from = memory_source()
    budget = max_memory_gb(prof.get("hardware.max_memory_gb", 0) if prof else 0, total_gb=mem_gb)
    data = {
        "caps": caps,
        "suggested_hardware_profile": suggest_profile(caps),
        "plan": plan,
        "stage_backends": STAGE_BACKENDS,
        "stage_plan": stages,
        "max_memory_gb": round(budget, 1),
        "memory_limit": {"gb": round(mem_gb, 1), "source": mem_from},
        "core_models": {"missing": core_missing, "fix": CORE_CMD},
        "opencv": {"distributions": opencv, "conflict": bool(opencv_warn)},
        "filler_alignment": fillers,
        "hyperframes": _hyperframes_status(),
        "remote": remote.as_dict(),
    }
    from .generate import provider_status  # noqa: PLC0415

    generate_settings = prof.section("generate") if prof is not None else {}
    data["generate"] = provider_status(generate_settings)
    from .agent import detect as agent_detect  # noqa: PLC0415

    data["agents"] = agent_detect.agents()
    data["local_model"] = agent_detect.local_model(prof.section("llm") if prof is not None else None)
    if getattr(args, "run", None):
        from .examples_check import example_hint  # noqa: PLC0415

        data["example_check"] = example_hint(Path(args.run))
    from .plugin_inventory import inventory

    data["plugins"] = inventory()
    data["graphics"] = _graphics_status(data["hyperframes"])
    from .toolreport import machine  # noqa: PLC0415

    best = (
        machine(prof.get, prof.section, prof.model_decisions) if prof is not None else machine(lambda key, default=None: default)
    )
    from .skills_install import check_installed  # noqa: PLC0415

    data["skills"] = check_installed()
    data["best_tools"] = {name: {"ready": ok, "fix": "" if ok else how} for name, (ok, how) in best.items()}
    from .hardware import gpu_programs  # noqa: PLC0415
    from .lease import gpu_program_lines  # noqa: PLC0415

    data["gpu_programs"] = gpu_programs("cuda")  # other programs on the GPU, where the driver says; never closed
    gpu_warn = gpu_program_lines(data["gpu_programs"])
    from . import devices, lease  # noqa: PLC0415

    gone = devices.missing(prof.get, ask_worker=False)[0] if prof is not None else []  # devices chosen by name (rushes setup)
    data["devices"] = devices.describe(caps, accel=accel, encode=encode, usable=devices.usable_gpu())  # as the Hardware page
    data["pytorch"] = devices.torch_lines(caps)
    gpu_warn += [f"{w}; choose again with rushes setup, or bring it back" for w in gone]
    by = lease.holder(lease.LEASE) if lease.busy(lease.LEASE) else None
    data["reservation"] = {"held_by": by, "reserve": prof.get("hardware.reserve", "run") if prof is not None else "run"}
    problem = firstaid.check_ffmpeg(caps, encoder_ok)
    if args.json:
        warnings = list(caps.get("device_hints") or []) + gpu_warn + core_warn + opencv_warn + fill_warn + plan_warnings
        return emit(envelope("doctor", problem is None, data, problem, warnings))
    L = [f"rushes {__version__} on {caps['os']} {caps['machine']}, {caps['cpu_count']} CPUs"]
    L.append("GPUs: " + (", ".join(f"{k}: {'; '.join(v['devices'])}" for k, v in caps["gpus"].items()) or "none (CPU baseline)"))
    L.append("devices (what each does):")
    L.extend(f"  {x}" for x in devices.lines(data["devices"]))
    L.extend(data["pytorch"])
    L.append(f"Vulkan: {'yes' if caps['vulkan'] else 'no'}   VAAPI device: {caps['vaapi_device'] or 'none'}")
    L.extend(f"  warning: {h}" for h in [*(caps.get("device_hints") or []), *gpu_warn])
    if by:
        L.append(f"GPU reserved by {by} (give up every reservation: rushes setup --release)")
    ff = caps["ffmpeg"]
    if ff.get("present"):
        L.append(f"ffmpeg: {ff['version']}")
        L.append(f"  hwaccels: {', '.join(ff['hwaccels']) or 'none'}")
        L.append("  encoders: " + ", ".join(f"{e}{'' if working.get(e) else ' (listed, not working)'}" for e in ff["encoders"]))
        L.append("  filters: " + ", ".join(f"{k}{'' if v else ' (missing)'}" for k, v in ff["filters"].items()))
    else:
        L.append("ffmpeg: NOT FOUND (required)")
    L.extend(f"{row['id']} {row['version']}: {row['state']} {row['reason']}".rstrip() for row in data["plugins"])
    L.append("tools: " + ", ".join(f"{k}{'' if v else ' (missing)'}" for k, v in caps["tools"].items()))
    L.append(
        "generate: "
        + ", ".join(
            f"{p['id']} ({'/'.join(p['capabilities'])}{'' if p['available'] else ', unavailable'})" for p in data["generate"]
        )
    )
    if not caps["tools"].get("deep-filter"):
        L.append("DeepFilterNet: rushes tools install deepfilternet")
    L.extend(agent_detect.lines(data["agents"], data["local_model"]))
    if caps["node"]:
        L.append(f"node: {caps['node']} (HyperFrames motion graphics need >= 22.19)")
    hf = data["hyperframes"]
    L.append(
        f"hyperframes {hf['pin']}: "
        + ("installed, telemetry off" if hf["ok"] else f"not ready ({hf['reason']}); run: rushes tools install hyperframes")
    )
    g = data["graphics"]
    L.append("graphics: on" if g["on"] else f"graphics: off, {g['reason']}; run `{g['fix']}`")
    L.append(
        "first-choice tools: " + ", ".join(f"{n}{'' if t['ready'] else ' (not ready)'}" for n, t in data["best_tools"].items())
    )
    L.extend(f"  {n}: {t['fix']}" for n, t in data["best_tools"].items() if not t["ready"])
    for agent, status in data["skills"].items():
        for state, names in status.items():
            if names:
                L.append(f"{agent} skills {state}: {', '.join(names)}")
    L.extend(core_warn or ["core models: all fetched"])
    L.append("opencv: " + (", ".join(opencv) or "not installed"))
    L.extend(f"  warning: {w}" for w in opencv_warn)
    L.append(
        "filler cuts (word alignment): "
        + (
            "ready"
            if fillers["ready"]
            else f"not ready ({fillers['problem']}); run: {fillers['fix']}"
            if fill_warn or "language" not in fillers["problem"]
            else f"{fillers['problem']}; fillers stay in ({fillers['fix']})"
        )
    )
    L.append("python extras: " + ", ".join(f"{k}{'' if v else ' (-)'}" for k, v in caps["python"].items()))
    if caps["onnxruntime_providers"]:
        L.append(f"onnxruntime providers: {', '.join(caps['onnxruntime_providers'])}")
    L.append(
        f"suggested hardware profile: {data['suggested_hardware_profile']}  (rushes run ... --hardware {data['suggested_hardware_profile']})"
    )
    L.append(f"with accel={accel}: " + "; ".join(f"{k}: {v}" for k, v in plan.items()))
    L.append(
        f"memory budget per stage: {budget:.1f} GB (hardware.max_memory_gb, 0 = 60 % of usable RAM: "
        f"{mem_gb:.1f} GB from {mem_from})"
    )
    L += _remote_lines(remote)
    if data.get("example_check"):
        L.append(f"example check: {data['example_check']['command']}")
    L.append("per-stage plan:")
    L.extend(f"  warning: {w}" for w in plan_warnings if not stages)
    for fam, e in stages.items():
        rem = e.get("remote")
        where = f" (worker {rem['worker']}" + (f", {rem['machine']})" if rem["machine"] else ")") if rem else ""
        workers = f", {e['workers']} workers" if e.get("workers") and not rem else ""
        L.append(
            f"  {fam}: {e['engine']} on {e['backend'] or 'disabled'}{where}{workers}; "
            f"lane {e.get('lane') or 'disabled'}, model {e.get('model') or 'none'}"
        )
        if e.get("estimate"):
            L.append(f"    speed: {e['estimate']['text']}")
        if e.get("why"):
            L.append(f"    {', '.join(f'{k} = {v}' for k, v in e.get('params', {}).items())} ({e['why']})")
        L.extend(f"    warning: {w}" for w in e["warnings"])
    if problem:
        L.extend(["", f"Not ready: {problem.message}", f"fix: {problem.fix}"])
    else:
        L.append("FFmpeg checks passed.")
    print("\n".join(L))
    return EXIT[problem.kind] if problem else 0


def cmd_deps(args: argparse.Namespace) -> int:
    from . import deps  # noqa: PLC0415

    if args.action == "check":
        rows = deps.check(args.ids or None, args.tier or None)
        outdated = args.fail_outdated and any(r["status"] == "outdated" for r in rows)
        if args.json:
            if outdated:
                names = [r["id"] for r in rows if r["status"] == "outdated"]
                emit(envelope("deps check", True, rows, warnings=[f"outdated: {n}" for n in names]))
            else:
                _out(args, rows, "")
        else:
            for r in rows:
                print(
                    f"{r['status']:<9} {r['id']:<34} pinned {r['pinned'][:28]:<30} latest {r['latest']}"
                    + (f"  ({r.get('error')})" if r.get("error") else "")
                )
            out = sum(r["status"] == "outdated" for r in rows)
            print(f"{len(rows)} components, {out} outdated, {sum(r['status'] == 'error' for r in rows)} errors")
        return EXIT["outdated"] if outdated else 0
    if args.action == "bump":
        if not args.ids:
            raise RushesError("usage", "deps bump needs a component id", fix="rushes deps bump <id> [--to VERSION]")
        done = []
        for cid in args.ids:
            to = args.to
            if not to:
                r = deps.check([cid])[0]
                to = r["latest"]
                if not to:
                    raise RushesError(
                        "stage_failed", f"{cid}: no latest version found ({r.get('error', r['status'])})", fix="pass --to VERSION"
                    )
            old, new = deps.bump(cid, to)
            done.append({"id": cid, "from": old, "to": new})
        _out(args, done, "\n".join(f"{d['id']}: {d['from']} -> {d['to']}" for d in done))
        return 0
    if args.action == "docs":
        dest = Path(args.dir or "docs/components")
        dest.mkdir(parents=True, exist_ok=True)
        for name, md in deps.docs_markdown().items():
            (dest / name).write_text(md, encoding="utf-8")
        _out(args, {"dir": str(dest)}, f"wrote {dest}")
        return 0
    raise RushesError("usage", f"unknown deps action {args.action}")


def _remote_lines(remote) -> list[str]:  # noqa: ANN001
    """Doctor's lines about every worker: the one in the environment and the computers paired with this one."""
    from . import workers  # noqa: PLC0415
    from .engines.remote import configs_from_env  # noqa: PLC0415

    paired = [workers.row(c) for c in configs_from_env({}) if c.worker_id]
    lines = [] if paired and remote.state == "none" else [_remote_line(remote)]
    for w in paired:
        gpus = ", ".join(f"{d['backend']}{'' if d['on'] else ' (switched off)'}" for d in w["devices"]) or (
            "GPU not known yet" if w["checking"] else "no GPU reported"
        )
        what = f"ok ({gpus})" if w["state"] == "ok" else f"{w['state']} ({w['why']})"
        lines.append(f"paired worker: {w['name'] or w['address']}: {what}; runs share work with it (not in the plan below)")
    return lines


def _remote_line(remote) -> str:  # noqa: ANN001
    """Doctor's line about the configured remote worker (never the token or URL credentials)."""
    if remote.state == "none":
        return "remote worker: none configured (RUSHES_REMOTE_URL; see docs/remote-workers.md)"
    if remote.state == "ok":
        mem = [f"{v:g} GB" for v in remote.device_memory_gb.values() if isinstance(v, (int, float))]
        gpu = ", ".join([remote.machine or ("GPU not known yet" if remote.checking else "GPU name not reported"), *mem[:1]])
        offers = "; ".join(
            f"{eid} on {'/'.join(b for b in (i.get('backends') or []) if b != 'cpu') or 'cpu only'}"
            for eid, i in sorted(remote.engines.items())
        )
        mismatch = f"; {'; '.join(remote.mismatches)}" if remote.mismatches else ""
        return f"remote worker: {remote.worker}: ok ({gpu}); offers {offers or ('not known yet' if remote.checking else 'no engines')}{mismatch}"
    return f"remote worker: {remote.worker}: {remote.state} ({remote.reason}); model stages run on this machine (plan below)"


def _hyperframes_status() -> dict:
    from . import tools  # noqa: PLC0415

    return tools.hyperframes_status()


def _graphics_status(hf: dict) -> dict:
    from . import tools  # noqa: PLC0415

    return tools.graphics_status(hf)


def _offer_private_node(args: argparse.Namespace, why: str) -> None:
    """No Node >= 22.19 here: fetch Rushes' pinned private Node with ``--yes`` or after a yes on a terminal; otherwise
    stop with ``missing_tool`` and the exact command (no terminal to ask on)."""
    from . import tools  # noqa: PLC0415

    pin = tools.node_pin()
    plat = tools.node_platform()  # a platform without a pinned build: missing_tool naming RUSHES_NODE
    where = tools.private_node_dir(pin["version"])
    offer = f"Rushes can fetch its own pinned Node {pin['version']} ({plat}, sha256-checked) into {where}"
    if not args.yes:
        if args.json or not sys.stdin.isatty():
            raise RushesError(
                "missing_tool",
                f"{tools.node_problem() or why}. {offer}: run `{tools.INSTALL_YES_CMD}` (or set RUSHES_NODE)",
                fix=tools.INSTALL_YES_CMD,
            )
        print(f"{tools.node_problem() or why}.\n{offer}. Fetch it now? [y/N] ", end="", file=sys.stderr, flush=True)
        if sys.stdin.readline().strip().lower() not in ("y", "yes"):
            raise RushesError(
                "missing_tool", f"no Node {tools.NODE_NEED}: not fetched", fix=f"{tools.INSTALL_YES_CMD} (or set RUSHES_NODE)"
            )
    tools.fetch_node(pin=pin, plat=plat)


def cmd_updates(args: argparse.Namespace) -> int:
    from . import update_catalogue, updates

    if args.action in ("update", "undo"):
        if not args.yes or not args.id:
            raise RushesError("usage", "Choose an installed item and confirm with --yes.")
        updates.apply(args.id, undo=args.action == "undo", expected=args.expected, offline=args.offline)
    elif args.id or args.expected or args.revision or args.offline:
        raise RushesError("usage", "List and check take no item id.")
    elif args.action == "check":
        update_catalogue.check()
    result = updates.state()
    lines = [result["why"]] if result["why"] else []
    for item in result["items"]:
        version = item["installed"] or "Cannot verify"
        offered = f" → {item['version']}" if item["update"] else ""
        lines.append(f"{item['id']} {version}{offered} {item['reason']}".rstrip())
    _out(args, result, "\n".join(lines))
    return 0


def cmd_plugins(args: argparse.Namespace) -> int:
    from .plugin_inventory import inventory

    if args.action != "list":
        from . import plugin_install
        from .plugin_inventory import status

        try:
            row = status(args.id)
        except ValueError as exc:
            raise RushesError("usage", "Choose a plugin from rushes plugins list.") from exc
        if not args.yes:
            raise RushesError("usage", f"{row['name']} ({row['licence']}). {row['terms']}", fix="Confirm with --yes.")
        if args.action == "remove":
            plugin_install.remove(args.id)
        elif args.action == "update" and row["ready"]:
            from . import updates

            updates.apply(args.id)
        else:
            if args.action == "update" and row["state"] != "update":
                raise RushesError("usage", "There is no reviewed update for this copy.")
            plugin_install.install(args.id)
    elif args.id:
        raise RushesError("usage", "List takes no plugin id.")
    rows = inventory()
    lines = [f"{p['id']} {p['version']} ({p['licence']}) — {p['state']} {p['reason']}".rstrip() for p in rows]
    _out(args, {"plugins": rows}, "\n".join(lines))
    return 0


def cmd_tools(args: argparse.Namespace) -> int:
    from . import tools  # noqa: PLC0415

    if args.setup_runtime:
        if args.tool != "best" or args.action != "install" or not args.yes:
            raise RushesError("usage", "Confirm the selected tools in Setup.")
        tools.install_runtimes(args.setup_runtime)
        _out(args, {"runtimes": args.setup_runtime}, "Installed the selected tools")
        return 0
    if args.tool == "best":
        plan = tools.best_plan()
        text = tools.plan_text(plan)
        if args.action == "status" or not plan["items"]:
            _out(args, plan, text or "All first choices ready")
            return 0
        print(text, file=sys.stderr, flush=True)
        if not args.yes:
            if args.json or not sys.stdin.isatty():
                raise RushesError("usage", "installation needs confirmation", fix="rushes tools install best --yes")
            print("Install these tools? [y/N] ", end="", file=sys.stderr, flush=True)
            if sys.stdin.readline().strip().lower() not in ("y", "yes"):
                return 0
        failures = tools.install_best(plan)
        if failures:
            message = ", ".join(f"{name}: {why}" for name, why in failures.items())
            raise RushesError("stage_failed", f"Installation failed for {message}", fix="rushes tools install best")
        _out(args, plan, "Installed all listed tools")
        return 0
    if args.tool == "deepfilternet":
        if args.action == "install":
            tools.install_deepfilternet()
        from .util import find_deep_filter  # noqa: PLC0415

        path = find_deep_filter()
        _out(args, {"ok": bool(path), "path": path}, f"DeepFilterNet: {path or 'run rushes tools install deepfilternet'}")
        return 0
    if args.tool == "lumen":
        from .generate import lumen  # noqa: PLC0415

        st = lumen.install(force=args.force) if args.action == "install" else lumen.status()
        text = (
            f"lumen {st['pin'][:12]} ({st['upstream']}, MIT): "
            + ("ready" if st["ok"] else f"not ready: {st['reason']}")
            + f"\n  folder: {st['dir']}"
        )
        _out(args, st, text)
        return 0 if st["ok"] or args.action == "status" else EXIT["missing_tool"]
    if args.action == "install":
        node, why = tools.find_node(tools.install_dir())
        if node is None:
            _offer_private_node(args, why)
        st = tools.install_hyperframes(force=args.force)
    else:
        st = tools.hyperframes_status()
    text = (
        f"hyperframes {st['pin']}: " + ("ready" if st["ok"] else f"not ready: {st['reason']}") + f"\n  folder: {st['dir']}"
        f"\n  node: {st['node'] or 'not found'}\n  browser: {st['chrome'] or 'not installed'}"
    )
    _out(args, st, text)
    return 0 if st["ok"] or args.action == "status" else EXIT["missing_tool"]


def cmd_skills(args: argparse.Namespace) -> int:
    from . import skills_install as si  # noqa: PLC0415

    if args.action == "list":
        skills = si.discover()
        rows = [s.as_dict() for s in skills]
        text = [f"{s.name:<24} {s.description}" for s in skills if not s.vendored_from]
        text += ["", "vendored (installed only when named; LICENSE copied with them):"]
        text += [f"{s.name:<24} [{s.vendored_from}] {s.description}" for s in skills if s.vendored_from]
        _out(args, {"skills": rows, "agents": si.AGENT_DIRS}, "\n".join(text))
        return 0
    d = si.install(args.names, agent=args.agent, dest=args.dest, force=args.force, dry_run=args.dry_run)
    verb = "would install" if d["dry_run"] else "installed"
    lines = [
        f"{verb} {r['name']} -> {r['to']}"
        + (" (replaced)" if r["replaced"] else "")
        + (f" with {', '.join(r['licence'])}" if r["licence"] else "")
        for r in d["installed"]
    ]
    if d["offered"]:
        import shlex  # noqa: PLC0415

        where = ["--dest", args.dest] if args.dest else ["--agent", args.agent]
        lines.append("Optional editing skills: " + shlex.join(["rushes", "skills", "install", *d["offered"], *where]))
    _out(args, d, "\n".join(lines))
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    from . import models  # noqa: PLC0415

    if args.action == "list":
        rows = models.listing()
        _out(
            args,
            rows,
            "\n".join(
                f"{r['status']:<11} {r['id']:<30} {r['tier']:<7} {r['licence']:<14} {r['size'] / 1e6:>8.1f} MB" for r in rows
            ),
        )
        return 0
    if args.action == "fetch" and args.core:
        if args.fp16:
            raise RushesError(
                "usage", "--fp16 goes with one BiRefNet model id, not --core", fix="rushes models fetch <id> --fp16"
            )
        if args.id:
            raise RushesError(
                "usage", f"models fetch takes a model id or --core, not both ({args.id} --core)", fix="drop one of them"
            )
        return _models_fetch_core(args)
    if not args.id:
        fix = "rushes models list" + ("; or rushes models fetch --core for the core set" if args.action == "fetch" else "")
        raise RushesError("usage", f"models {args.action} needs a model id", fix=fix)
    if args.action == "path":
        p = models.model_path(args.id)
        _out(args, {"id": args.id, "path": str(p)}, str(p))
        return 0
    if args.fp16:
        from .engines.matte_birefnet import MODELS as BIREFNET  # noqa: PLC0415

        if args.action != "fetch" or args.id not in BIREFNET.values():
            raise RushesError(
                "usage",
                f"--fp16 builds the fp16 copy of a fetched BiRefNet model; {args.id} has none",
                fix=f"name one of: {', '.join(sorted(BIREFNET.values()))}",
            )
    p = models.fetch(args.id, accept_licence=args.accept_licence)
    if args.fp16:
        from .engines.matte_birefnet import prepare_fp16  # noqa: PLC0415

        fp16 = prepare_fp16(p)
        _out(args, {"id": args.id, "path": str(p), "fp16": str(fp16)}, f"{p}\nfp16: {fp16}")
        return 0
    _out(args, {"id": args.id, "path": str(p)}, str(p))
    return 0


def cmd_showcase(args: argparse.Namespace) -> int:
    from .showcase import build_showcase  # noqa: PLC0415

    requested = [part.strip() for part in (args.layers or "").split(",") if part.strip()] or None
    data = build_showcase(Path(args.run), length=args.length, requested=requested, out=Path(args.out) if args.out else None)
    more = f"; {CREDITS_GO_ALONG.format(data['credits_file'])}" if data.get("credits_file") else ""
    _out(args, data, f"showcase: {data['file']} ({len(data['layers'])} layers){more}")
    return 0


def cmd_examples(args: argparse.Namespace) -> int:
    from . import examples  # noqa: PLC0415

    if args.action == "list":
        rows = examples.listing()
        _out(
            args,
            rows,
            "\n".join(f"{row['slug']:<24} {row['licence']:<16} {'fetched' if row['fetched'] else 'not fetched'}" for row in rows)
            or "No downloadable examples are registered yet.",
        )
        return 0
    if args.action == "check":
        from .examples_check import compare, overall  # noqa: PLC0415

        manifest = examples.load_manifest(args.slug)
        expected = examples.EXAMPLES_DIR / manifest.slug / "expected"
        results = compare(expected, Path(args.run))
        data = {
            "schema": "rushes.examples_check/1",
            "slug": args.slug,
            "run": str(Path(args.run).resolve()),
            "overall": overall(results),
            "results": [result.as_dict() for result in results],
        }
        text = "\n".join(f"{result.stage:<14} {result.status:<8} {result.cause}" for result in results)
        _out(args, data, text)
        return 0
    shown: dict[str, int] = {}

    def progress(name: str, done: int, total: int) -> None:
        pct = int(100 * done / total) if total else 100
        if pct >= shown.get(name, -10) + 10 or done >= total:
            shown[name] = pct
            print(f"{name}: {done / 1e6:.1f}/{total / 1e6:.1f} MB ({pct}%)", file=sys.stderr, flush=True)

    path = examples.fetch(args.slug, progress=progress)
    _out(args, {"slug": args.slug, "path": str(path)}, str(path))
    return 0


def _showcase_length(value: str) -> int:
    try:
        length = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number from 60 to 90") from None
    if not 60 <= length <= 90:
        raise argparse.ArgumentTypeError("must be from 60 to 90 seconds")
    return length


def _models_fetch_core(args: argparse.Namespace) -> int:
    """``rushes models fetch --core``: every missing core-set model, verified, with progress on stderr."""
    import sys  # noqa: PLC0415

    from . import models  # noqa: PLC0415

    shown: dict[str, int] = {}

    def progress(mid: str, name: str, done: int, total: int) -> None:
        if not name:  # another program fetches this one now
            return
        pct = int(100 * done / total) if total else 100
        if pct >= shown.get(name, -10) + 10 or done >= total:
            shown[name] = pct
            print(f"{mid}: {name} {done / 1e6:.1f}/{total / 1e6:.1f} MB ({pct}%)", file=sys.stderr, flush=True)

    reg = models.load()
    fetched = models.fetch_core(registry=reg, progress=progress)
    data = {"core": models.core_ids(reg), "fetched": fetched, "missing": models.missing_core(reg)}
    text = (
        "\n".join(f"fetched {r['id']}: {r['path']}" for r in fetched)
        if fetched
        else f"core models: all fetched ({', '.join(data['core'])})"
    )
    _out(args, data, text)
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    from . import bench as _bench  # noqa: PLC0415
    from .engines import builtin_ports  # noqa: PLC0415

    builtin_ports()
    out = Path(args.out or "bench-out")
    if args.stage == "llm":
        if not args.runs:
            raise RushesError("usage", "bench llm needs --runs", fix="pass --runs OUT_DIR [OUT_DIR ...] of finished runs")
        res = _bench.llm_first_try([Path(r) for r in args.runs])
        _out(args, res, _bench.llm_table(res))
        return 0
    if not args.clip and not args.utilization:
        raise RushesError("usage", "bench needs --clip (or --utilization for the synthetic clip)", fix="pass --clip PATH")
    clip = Path(args.clip) if args.clip else _bench.synthetic_clip(out / "synthetic-1080p.mp4")
    engines = args.engines or ["matte/mediapipe", "matte/birefnet"]
    res = _bench.bench(
        args.stage,
        engines,
        clip,
        out,
        start=args.start,
        seconds=args.seconds,
        backends=args.backend or None,
        remote="off" if args.no_remote else "auto",
        seed_mask=Path(args.seed_mask) if args.seed_mask else None,
        utilization=args.utilization,
    )
    if args.sheet:
        crops = {}
        for c in args.crop or ["head=0.50,0.06,0.18,0.34", "hand=0.50,0.44,0.17,0.27", "chair=0.28,0.78,0.18,0.22"]:
            name, _, box = c.partition("=")
            x, y, w, h = (float(v) for v in box.split(","))
            crops[name] = (x, y, w, h)
        frame = args.frame if args.frame is not None else res["clip"]["f0"] + res["clip"]["frames"] // 2
        _bench.contact_sheet(res, out, clip, frame, crops, Path(args.sheet))
    _out(args, res, _bench.table(res) + f"\nresult: {out / f'bench-{args.stage}.json'}")
    if args.utilization:
        return 0 if all((r.get("utilization_gate") or {}).get("passed", False) for r in res["rows"] if r["status"] == "ok") else 1
    return 0


def _run_again(args: argparse.Namespace) -> str:
    """The `rushes run` of the same take, profile, settings and folder as this command, ready to paste."""
    from .publish.in_step import typed  # noqa: PLC0415

    words = ["rushes", "run", args.take, "--taste", args.profile]
    words += [w for d in args.profile_path for w in ("--taste-path", d)]
    words += ["--hardware", args.hardware] if args.hardware else []
    words += [w for v in args.set for w in ("--set", v)]
    words += ["--out", args.out] if args.out else []
    return typed(words)


CREDITS_GO_ALONG = "it shows pictures whose terms ask for credit: publish it with the text of {}"


def _short_there(number: int, shorts: list) -> None:
    if not 1 <= number <= len(shorts):
        many = f"a number from 1 to {len(shorts)}" if len(shorts) > 1 else "--short 1, the only one"
        raise RushesError("usage", f"there is no short {number} in this run", fix=f"use {many}")


def cmd_publish(args: argparse.Namespace) -> int:
    from . import generated_media, shorts_choice  # noqa: PLC0415
    from .artifacts import read_artifact  # noqa: PLC0415
    from .endscreen_place import checklist  # noqa: PLC0415
    from .footage import owed  # noqa: PLC0415
    from .publish.gate import check_publishable  # noqa: PLC0415
    from .publish.in_step import waits  # noqa: PLC0415
    from .publish.youtube import PublishError, build_body, upload  # noqa: PLC0415
    from .util import jload  # noqa: PLC0415

    take = Path(args.take).resolve()
    prof = _load(args)
    outdir = _outdir(take, prof.name, args.out)
    meta_p = outdir / "out" / "meta.json"
    # gate_failed unless qa passed after the latest render (DESIGN 10.15); a Short brings its own words
    ctx, short = _ctx(take, outdir, prof), args.short is not None
    if short:  # a wrong number is said first: making the Shorts again would not help
        try:
            there = jload(outdir / "out" / "shorts.json")["items"]
        except (OSError, ValueError, LookupError, TypeError):  # reported below
            there = None
        if isinstance(there, list) and there:
            _short_there(args.short, there)
    check_publishable(outdir, ctx, _run_again(args), short=short)
    waiting = None if short else waits(ctx, _run_again(args))  # said, and no reason to refuse
    if not meta_p.exists():
        raise RushesError(
            "usage",
            "publish needs out/meta.json (written by the package stage); run `rushes run` to the end first",
            fix=f"rushes run {args.take} --taste {prof.name}",
        )
    meta = jload(meta_p)
    if args.short is not None:
        try:
            sh = read_artifact(outdir / "out" / "shorts.json", "shorts")
        except (OSError, ValueError, RushesError) as e:
            raise RushesError(
                "usage", "Rushes could not read the list of Shorts for this run.", fix="Run the edit again with Shorts on."
            ) from e
        if not isinstance(sh, list) or not sh:
            raise RushesError("usage", "There are no Shorts in this run.", fix="Run the edit again with Shorts on.")
        _short_there(args.short, sh)
        s = sh[args.short - 1]
        if not shorts_choice.verified(s, outdir / "work"):
            again = _run_again(args)
            why = "Rushes could not check that this Short matches the current cut. To make the Shorts again: "
            raise RushesError("usage", why + again, fix=again)  # a terminal shows the message only
        if Path(s["file"]).stem != f"short_{args.short}":  # its own entry went when a build was stopped, others moved up
            fix = f"{_run_again(args)} --from shorts"
            raise RushesError("gate_failed", f"nobody knows what Short {args.short} shows", fix=fix)
        shown = owed.of_short(outdir, s, prof.get)
        text = s["description"] if s.get("credits") else owed.short_text(s, shown)
        owed.check(text, shown, f"{_run_again(args)} --from shorts")
        meta = dict(
            meta,
            video=s["file"],
            thumbnail=None,
            captions=None,
            chapters=[],
            snippet=dict(meta["snippet"], title=s["title"][:100], description=text),
        )
    else:
        # the text may have been edited by hand since: no video goes out without the credit its footage asks for
        text = str((meta.get("snippet") or {}).get("description") or "")
        fix = f"put them back, or: rushes run {args.take} --taste {prof.name} --from package"
        owed.check(text, owed.of_video(outdir, prof.get), fix)
    for key in ("video", "thumbnail", "captions"):  # nothing but this project's own results goes out
        if meta.get(key):  # by its name in out/, wherever the project lay when the file was written
            meta = {**meta, key: str(outdir / "out" / Path(meta[key]).name)}
    choice = generated_media.chosen(meta, generated_media.told(prof))
    meta = generated_media.answer(meta, outdir, choice, short=s if args.short else None)
    generated = meta["generated"]
    told = [generated["text"]] if generated["text"] else []
    dry = args.dry_run or prof.get("publish.target") == "none"
    if dry and waiting:
        told.append(_waiting(waiting))
    if generated["answer"] == generated_media.NOT_KNOWN:
        if not dry:
            raise RushesError("publish_refused", f"{generated['text']} {generated_media.SAY_IT}", fix=generated_media.SAY_IT)
        told.append(f"Nothing is uploaded until that is known. {generated_media.SAY_IT}")
    privacy = args.privacy or prof.get("publish.privacy", "private")
    screen = None if args.short is not None else meta.get("end_screen")  # YouTube Studio only: the API cannot place its elements
    try:
        body, part = build_body(meta, privacy, args.confirm_public)
        if dry:
            data = {"dry_run": True, "part": part, "body": body, "generated": generated}
            _out(
                args,
                {**data, **({"waits": waiting} if waiting else {}), **({"end_screen": screen} if screen else {})},
                "\n".join([json.dumps({"part": part, "body": body}, indent=1), *told, *checklist(screen)]),
            )
            return 0
        if waiting:
            print(_waiting(waiting), file=sys.stderr if args.json else sys.stdout, flush=True)
        res = upload(meta, privacy, args.confirm_public)
    except PublishError as e:
        raise RushesError(
            "publish_refused", str(e), fix="resolve the refusal (privacy, --confirm-public, credentials) and retry"
        ) from e
    if screen:
        res = {**res, "end_screen": screen}
    res = {**res, "generated": generated, **({"waits": waiting} if waiting else {})}
    lines = [f"uploaded {res['video_id']} privacy {res['read_back']} (requested {res['requested']})", *told, *checklist(screen)]
    _out(args, res, "\n".join(lines))
    return 0


def _gb(n: int) -> str:
    return f"{n / 1e9:.2f} GB"


def cmd_project(args: argparse.Namespace) -> int:
    """A take's projects (run folders): list, rename, delete (to the trash), restore, trash (list or empty); and what it
    takes to start one: overview, new, example, add, show."""
    from . import project_desk, projects  # noqa: PLC0415

    folder = Path(args.take).resolve()
    if args.action in ("new", "example"):
        d = project_desk.new(folder, example=args.action == "example")
        _out(args, d, f"made {d['take']}" + (f" with {len(d['sources'])} recording(s)" if d["sources"] else ""))
        return 0
    if not folder.is_dir():
        raise RushesError("usage", f"folder not found: {folder}", fix="pass a take folder (trash: or a folder of takes)")
    profiles = list(args.profile or [])
    if args.action == "overview":
        d = project_desk.overview(folder)
        lines = [f"{t['take']}: {t['recordings']} recordings, {len(t['projects'])} projects" for t in d["takes"]]
        _out(args, d, "\n".join(lines) or "no projects here")
        return 0
    if args.action == "add":
        d = project_desk.add(folder, args.file)
        _out(args, d, f"added {', '.join(d['added'])}")
        return 0
    if args.action == "show":
        from .profiles import load  # noqa: PLC0415

        prof = load(profiles[0] if profiles else "talking-head")
        d = project_desk.show(folder, prof, _outdir(folder, prof.name, None))
        _out(args, d, project_desk.text_of(d))
        return 0
    if args.action == "trash":
        takes = projects.takes_under(folder)
        if args.empty:
            if args.days < 0:
                raise RushesError(
                    "usage", f"--days must be >= 0, got {args.days}", fix="rushes project trash DIR --empty --days 7"
                )
            done = [projects.purge(t, days=args.days) for t in takes]
            gone = [e for d in done for e in d["removed"]]
            data = {"removed": gone, "bytes": sum(d["bytes"] for d in done)}
            _out(args, data, f"emptied {len(gone)} project(s) from the trash, freed {_gb(data['bytes'])}")
            return 0
        items = [e for t in takes for e in projects.trash_list(t)]
        lines = [
            f"{e['take']}/{e['trash_id']}  {e['name']}  {_gb(e['bytes'])}{'  expired' if e['expired'] else ''}" for e in items
        ]
        _out(args, {"trash": items, "days": projects.TRASH_DAYS}, "\n".join(lines) or "the trash is empty")
        return 0
    if args.action in ("hide", "unhide"):
        from . import hidden  # noqa: PLC0415

        d = hidden.hide(folder) if args.action == "hide" else hidden.unhide(folder)
        state = (
            ("is now hidden from the project list" if d["changed"] else "was already hidden")
            if d["hidden"]
            else ("is back in the project list" if d["changed"] else "was not hidden")
        )
        _out(args, d, f"{d['take']} {state} (the footage and its runs are untouched)")
        return 0
    if args.action == "hidden":
        from . import hidden  # noqa: PLC0415

        paths = hidden.list_hidden(folder)
        _out(args, {"hidden": paths}, "\n".join(paths) or "no hidden takes")
        return 0
    if args.action == "list":
        rows = projects.list_projects(folder)
        lines = [f"{r['profile']:<20} {r['name']}{' (untitled)' if r['untitled'] else ''}  {_gb(r['bytes'])}" for r in rows]
        _out(args, {"take": folder.name, "projects": rows}, "\n".join(lines) or "no projects yet")
        return 0
    if args.action == "rename":
        if len(profiles) != 1:
            raise RushesError(
                "usage", "rename takes one -p <taste>", fix='rushes project rename <take> -p talking-head --name "..."'
            )
        if (args.name is None) == (not args.clear):
            raise RushesError(
                "usage", "pass --name NAME or --clear", fix='rushes project rename <take> -p talking-head --name "..."'
            )
        d = projects.rename(folder, profiles[0], None if args.clear else args.name)
        _out(args, d, f"{d['profile']}: {d['name']} ({d['source']})")
        return 0
    if args.action == "private":
        if len(profiles) > 1:
            raise RushesError("usage", "private takes at most one -p <taste>", fix="rushes project private <take>")
        d = projects.set_private(folder, profiles[0] if profiles else None, not args.clear)
        now = "private: no footage is searched for it, in any taste" if d["private"] else "not private any more"
        _out(args, d, f"{d['take']} is {now}")
        return 0
    if args.action == "restore":
        if not args.id:
            raise RushesError("usage", "restore needs --id", fix="list the trash with `rushes project trash <take>`")
        project_desk.check_restore(folder, args.id)
        d = projects.restore(folder, args.id)
        _out(args, d, f"restored {d['profile']}: {d['name']}")
        return 0
    if args.all:
        profiles = [r["profile"] for r in projects.list_projects(folder, sizes=False)]
        if not profiles:
            raise RushesError("usage", f"{folder.name} has no projects", fix="list them with `rushes project list <take>`")
    if not args.dry_run:
        from . import signoff  # noqa: PLC0415

        for name in profiles:
            signoff.keep_request(folder, name)
    d = projects.delete(folder, profiles, permanent=args.permanent, dry_run=args.dry_run)
    if args.hide and not args.dry_run:
        from . import hidden  # noqa: PLC0415

        d["hidden"] = hidden.hide(folder)["hidden"]
    verb = "would free" if args.dry_run else ("deleted, freed" if args.permanent else "moved to the trash")
    tail = "" if args.dry_run or args.permanent else f" (restorable for {projects.TRASH_DAYS} days: rushes project restore)"
    _out(args, d, f"{verb} {_gb(d['bytes'])}: {', '.join(r['profile'] for r in d['projects'])}{tail}")
    return 0


def cmd_cache(args: argparse.Namespace) -> int:
    from .range_cache import DEFAULT_MAX_GB, RangeCache, default_root  # noqa: PLC0415

    if args.max_gb is not None and args.max_gb < 0:
        raise RushesError("usage", f"--max-gb must be >= 0, got {args.max_gb}", fix="rushes cache gc --max-gb 20")
    cap = args.max_gb if args.max_gb is not None else float(_load(args).get("cache.range_max_gb", DEFAULT_MAX_GB))
    rc = RangeCache(default_root(), cap)
    if args.take:
        return _take_cache(args)
    if args.dry_run or args.out:
        raise RushesError("usage", "--dry-run and --out are for one take's working files", fix="rushes cache gc <take> --dry-run")
    if args.action == "gc":
        freed = rc.gc()
        info = rc.info()
        data = {"freed_bytes": freed, **info}
        _out(args, data, f"freed {_gb(freed)}; {info['entries']} entries, {_gb(info['bytes'])} of {cap:g} GB in {info['root']}")
        return 0
    info = rc.info()
    lines = [f"{info['root']}: {info['entries']} entries, {_gb(info['bytes'])} (cap {cap:g} GB)"]
    lines += [f"  {k:<32} {v['entries']:>6} {_gb(v['bytes'])}" for k, v in sorted(info["engines"].items())]
    _out(args, info, "\n".join(lines))
    return 0


def _take_cache(args: argparse.Namespace) -> int:
    """The working files of one take's projects: how much there is, or clear what no project needs."""
    from . import workfiles  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the recordings")
    folders = workfiles.run_folders(take, Path(args.out).resolve() if args.out else None)
    names = {str(d): d.name if d == top else f"{top.name} (draft)" for d, top in folders}
    lines = [] if folders else [f"{take.name} has no projects with working files"]
    if args.action == "info":
        rows: list[dict[str, Any]] = [{"outdir": str(d), **workfiles.usage(d)} for d, _top in folders]
        for r in rows:
            for part, what in (("scratch", "being made"), ("ranges", "matte and depth ranges")):
                u = r[part]
                lines.append(
                    f"{names[r['outdir']]}: work/{part} ({what}) {_gb(u['bytes'])} in {u['entries']} file(s); "
                    f"{u['unused']} not needed any more, {_gb(u['frees'])} would come free"
                )
        _out(args, {"take": str(take), "projects": rows}, "\n".join(lines))
        return 0
    rows = workfiles.gc(folders, args.max_gb or 0.0, dry_run=args.dry_run)
    for r in rows:
        if r.get("locked"):
            lines.append(f"{names[r['outdir']]}: a run is using it; nothing was removed")
        elif args.dry_run:
            lines.append(f"{names[r['outdir']]}: would remove {len(r['would_remove'])}, freeing {_gb(r['would_free_bytes'])}")
            lines += [f"  {p}" for p in r["would_remove"]]
        else:
            lines.append(f"{names[r['outdir']]}: removed {r['removed']}, freed {_gb(r['freed_bytes'])}")
    _out(args, {"take": str(take), "freed_bytes": sum(r["freed_bytes"] for r in rows), "projects": rows}, "\n".join(lines))
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    from . import review  # noqa: PLC0415

    take = Path(args.take).resolve()
    prof = _load(args)
    if args.frames < 1:
        raise RushesError("usage", f"--frames must be at least 1, got {args.frames}", fix="rushes review <take> --frames 8")
    ix = review.build(_outdir(take, prof.name, args.out), set(prof.get("qa.warn_only") or []), args.frames)
    verdict = {True: "pass", False: "FAIL", None: "not run"}[ix["pass"]]
    _out(args, ix, f"review pack: {ix['dir']} ({len(ix['cuts'])} cut strips, qa {verdict})")
    return 0


def cmd_look(args: argparse.Namespace) -> int:
    from . import looks  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the recordings")
    prof = _load(args)
    d = looks.take_look(
        take, _outdir(take, prof.name, args.out), prof, of=args.of or "", at=args.at, part=args.part, file=args.file or "",
        version=args.version, frames=args.frames,
    )  # fmt: skip
    _out(args, d, "\n".join(str(Path(d["folder"]) / p["path"]) for p in d["pictures"]) or "nothing to look at yet")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    from . import footage_log  # noqa: PLC0415

    folder = Path(args.folder).resolve()
    if not folder.is_dir():
        raise RushesError("usage", f"folder not found: {folder}", fix="pass the folder that holds the rushes")
    if args.find or args.shot:
        phrase = args.find or args.shot
        if args.shot:
            hits = footage_log.find_shot(folder, phrase, limit=args.limit)
        else:
            hits = footage_log.find(footage_log.load(folder), phrase, limit=args.limit)
        text = "\n".join(f"{h['file']} {h['t0']:.2f}-{h['t1']:.2f} s: {h['text']} ({h['score']:g})" for h in hits)
        _out(args, {"phrase": phrase, "hits": hits}, text or f"not found: {phrase}")
        return 0
    doc = footage_log.build(folder, _load(args))
    page = folder / footage_log.LOG_DIR / "log.md"
    clips = [{k: v for k, v in e.items() if k not in ("words", "unheard")} for e in doc["clips"]]
    _out(args, {"page": str(page), "index": str(page.with_suffix(".json")), "clips": clips}, f"log: {len(clips)} clips, {page}")
    return 0


def _given_json(text: str | None, flag: str, what: str) -> Any:
    """The JSON of an argument (``-``: from standard input)."""
    if text is None:
        raise RushesError("usage", f"{flag} is missing", fix=f"{flag} takes JSON. {what}")
    if text == "-":
        text = _read_bounded("-", 1 << 20).decode("utf-8", "replace")
    try:
        return json.loads(text)
    except ValueError as e:
        raise RushesError("usage", f"{flag} is not JSON ({e})", fix=f"{flag} takes JSON. {what}") from None


def cmd_storyboard(args: argparse.Namespace) -> int:
    from . import origin  # noqa: PLC0415
    from .artifacts import read_artifact  # noqa: PLC0415
    from .storyboard import board, propose  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the recordings")
    prof = _load(args)
    outdir = _outdir(take, prof.name, args.out)
    if args.action in ("approve", "withdraw"):
        from .storyboard import approve  # noqa: PLC0415

        if args.action == "withdraw":
            there = approve.withdraw(outdir, take, prof)
            _out(args, {"withdrawn": there}, "The approval was taken back." if there else "Nothing was approved.")
            return 0
        doc = approve.approve(take, outdir, prof.name, by=origin.who(), seen=args.seen, profile=prof)
        n = len(doc["parts"])
        text = f"Approved: {n} part{'' if n == 1 else 's'}, {sum(p['seconds'] for p in doc['parts']):.0f} s. The next run follows it."
        _out(args, doc, text)
        return 0
    if args.action == "page":
        from . import pages  # noqa: PLC0415
        from .storyboard import pages as named  # noqa: PLC0415

        if args.screenshot:
            shown = pages.own(take, Path(args.screenshot), address=args.address or "", look=args.look)
        elif args.address:
            shown = pages.look(take, args.address, look=args.look, size=named.size_of(prof), fresh=args.fresh)
        else:
            raise RushesError("usage", "which page?", fix="--address https://... or --screenshot picture.png")
        _out(args, {**shown, "picture": str(take / pages.KEPT / shown["id"] / "page.jpg")}, named.text_of(shown))
        return 0
    if args.action in ("view", "edit"):
        from .storyboard import steer  # noqa: PLC0415

        if args.action == "view":
            d = steer.view(take, outdir, prof)
            _out(args, d, steer.text_of(d))
            return 0
        d = steer.change(take, outdir, prof, _given_json(args.do, "--do", steer.SCHEMA["description"]))
        _out(args, d, "\n".join([*d["changed"], f"{d['parts']} parts, {d['seconds']:.0f} s; version {d['seen']}"]))
        return 0
    if args.action == "show":
        path = outdir / "work" / "storyboard" / "proposal.json"
        if not path.exists():
            raise RushesError(
                "usage",
                "no storyboard yet for this take and taste",
                fix=f"rushes storyboard make {args.take} -p {args.profile}",
            )
        doc = read_artifact(path, "storyboard")
    else:
        _whose_project(take, outdir, prof)
        if args.ask:
            from . import agent_rights, origin  # noqa: PLC0415
            from .storyboard import approve  # noqa: PLC0415

            approve.remember(take, prof.name, "ask", own=origin.guarded())
            agent_rights.hand_over(outdir)
        with propose.listener(args.events) as tell:
            maker = propose.Maker(take, prof, outdir, tell)
            doc = maker.make(model=not args.sketch, improve=not args.no_improve)
    _out(args, doc, board.show(doc), warnings=doc["problems"])
    return 0


def cmd_footage(args: argparse.Namespace) -> int:
    from .footage import find  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the recordings")
    if args.action == "list":
        rows = find.listing(take)
        lines = [f"{r['file']}  {(r['source'] or {}).get('page') or 'where it is from is not known'}" for r in rows]
        _out(args, {"files": rows}, "\n".join(lines) or "nothing was found for this take yet")
        return 0
    prof = _load(args)
    run = _outdir(take, prof.name, args.out)
    if args.action == "words" or (args.action == "find" and not args.words):
        if args.part is None:
            raise RushesError("usage", "say which part", fix=f"rushes footage {args.action} {args.take} --part 3")
        about = find.words_for(take, run, prof, args.part)
        if args.action == "words":
            _out(args, about, about["words"] or "no words in this part to search with")
            return 0
        args.words = about["words"]
    if args.action == "find":
        d = find.find(take, run, prof, args.words, args.kind)
        lines = [f"asked {', '.join(d['asked'])} for “{d['words']}”"]
        for r in d["results"]:
            size = f"{r['width']}x{r['height']}" if r["width"] else ""
            facts = [f"{r['seconds']:.0f} s" if r["seconds"] else "", size, r["maker"], r["terms"]["label"], r["library"]]
            lines += [f"{r['id']}  {r['title']}", f"    {', '.join(f for f in facts if f)}  {r['page']}"]
        lines += [f"left out {n}: {why}" for why, n in d["left_out"].items()] + d["problems"]
        _out(args, d, "\n".join(lines), warnings=d["problems"])
        return 0
    if args.action == "preview":
        if not args.id:
            raise RushesError("usage", "Choose a search result with --id.")
        row = find.kept(take, args.id)
        picture = find.look(take, run, args.id, "picture")
        _out(args, {"picture": picture, "page": row["page"]}, f"{take / picture}\n{row['page']}")
        return 0
    if args.id is None or args.part is None:
        raise RushesError("usage", "use needs --id and --part", fix=f"rushes footage use {args.take} --part 3 --id <from find>")
    d = find.use(take, run, prof, args.id, args.part, start=args.start, seconds=args.seconds, word=args.word or "")
    at = f" from {d['from']:g} s" if d["kind"] == "clip" else ""
    _out(args, d, "\n".join([f"{d['file']}{at}", *d["change"]["changed"], *filter(None, [d["source"]["credit"]])]))
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from . import nle  # noqa: PLC0415
    from .pipeline import Ctx  # noqa: PLC0415

    take = Path(args.take).resolve()
    prof = _load(args)
    ctx = Ctx(take=take, outdir=_outdir(take, prof.name, args.out), profile=prof)
    if not ctx.w("edl.json").exists():
        raise RushesError(
            "usage", f"no cut yet: {ctx.w('edl.json')} is missing", fix=f"rushes run {args.take} --taste {prof.name}"
        )
    dst = Path(args.zip).resolve() if args.zip else ctx.o(f"timeline-{args.format}.zip")
    info = nle.export_zip(ctx, args.format, dst)
    tracks = ", ".join(f"{k} ({v})" for k, v in info["tracks"].items())
    warn = f"; {len(info['missing'])} media file(s) missing, left offline" if info["missing"] else ""
    if info["withheld"]:
        names = ", ".join(Path(m).name for m in info["withheld"])
        warn += f"; left out because the location and device data in it could not be removed (relink the original): {names}"
    if info["credits"]:
        warn += f"; {CREDITS_GO_ALONG.format('credits.txt in it')}"
    _out(args, info, f"{args.format}: {dst} ({info['frames']} frames at {info['fps']:g} fps; tracks {tracks}){warn}")
    return 0


def _saved_matte_context(run: Path, stages: dict) -> dict:
    """An older report may still have its original matte and clock. Never borrow a later edit's."""
    from .artifacts import read_artifact  # noqa: PLC0415
    from .timeline import master_offset_s, output_fps  # noqa: PLC0415

    checked = stages.get("qa", {})
    if checked.get("status") != "failed":
        return {}
    before = str(checked.get("at") or "")
    for name in ("render", "matte", "cut"):
        stage = stages.get(name, {})
        at = str(stage.get("at") or "")
        if stage.get("status") != "done" or not at or at > before:
            return {}
        before = at
    try:
        edl = read_artifact(run / "work/edl.json", "edl")
        master = read_artifact(run / "out/master.json", "master")
        matte = read_artifact(run / "work/matte.json", "matte")
        return {"matte": matte, "fps": output_fps(edl), "offset": master_offset_s(edl, master)}
    except (OSError, RushesError, ValueError, TypeError, AttributeError):
        return {}


def cmd_qa(args: argparse.Namespace) -> int:
    from .qa_coverage import with_coverage  # noqa: PLC0415
    from .util import jload  # noqa: PLC0415

    take = Path(args.take).resolve()
    prof = _load(args)
    qa_p = _outdir(take, prof.name, args.out) / "out" / "qa.json"
    if not qa_p.exists():
        raise RushesError(
            "usage", f"no QA result yet: {qa_p} is missing", fix=f"rushes run {args.take} --taste {prof.name}", file=str(qa_p)
        )
    try:
        qa = jload(qa_p)
        if not isinstance(qa, dict) or not isinstance(qa.get("pass"), bool):
            raise ValueError("no boolean `pass`")
    except (ValueError, OSError) as e:
        raise RushesError(
            "stage_failed",
            f"out/qa.json is unreadable ({e})",
            stage="qa",
            file=str(qa_p),
            fix=f"re-run the qa stage: rushes run {args.take} --taste {prof.name} --only qa",
        ) from None
    st_p = qa_p.parent.parent / "state.json"
    try:
        stages = jload(st_p).get("stages", {}) if st_p.exists() else {}
    except (ValueError, OSError, AttributeError):
        stages = {}
    q, r = stages.get("qa", {}), stages.get("render", {})
    # current: the verdict is about the master on disk (qa done after the latest render; same rule as publishing)
    current = q.get("status") == "done" and r.get("status") == "done" and str(q.get("at", "")) >= str(r.get("at", ""))
    data = {k: qa.get(k) for k in ("pass", "failed", "warned", "gates", "info")} | {
        "file": str(qa_p),
        "qa_status": q.get("status", "not run"),
        "qa_at": q.get("at"),
        "render_at": r.get("at"),
        "current": current,
    }
    from .failed_checks import check_summary, failed_checks  # noqa: PLC0415

    if isinstance(data["info"], dict):
        data["info"] = with_coverage(data["info"])
    info = qa.get("info") or {}
    saved = qa.get("failed_checks")
    checks = saved or failed_checks(qa.get("failed") or [], info, profile=prof.name)
    for i, check in enumerate(checks):
        if check.get("id") != "matte_interior_dips":
            continue
        if saved and ("engine" in check or check.get("time") is not None or check.get("value") is not None):
            continue
        context = _saved_matte_context(qa_p.parent.parent, stages)
        (filled,) = failed_checks([check["id"]], info, **context)
        checks[i] = check | {k: v for k, v in filled.items() if v is not None or k not in check}
    if checks:
        data["failed_checks"] = checks
    verdict = "pass" if qa.get("pass") else "FAIL"
    latest_failure = checks and q.get("status") == "failed" and str(q.get("at", "")) >= str(r.get("at", ""))
    stale = "" if current or latest_failure else " (STALE: not checked against the latest render; re-run qa)"
    _out(
        args,
        data,
        f"qa {verdict} ({qa_p}){stale}"
        + (f"; warned {qa['warned']}" if qa.get("warned") else "")
        + ("\n" + check_summary(checks) if checks else ""),
    )
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from .agent.tools import tool_table  # noqa: PLC0415

    if args.list:
        tools = tool_table()
        _out(args, {"tools": tools}, "\n".join(f"{t['name']:<24} {t['description']}" for t in tools))
        return 0
    if args.json:
        raise RushesError(
            "usage", "rushes mcp serves MCP on stdout; --json only goes with --list", fix="rushes mcp --list --json"
        )
    from . import agent_rights  # noqa: PLC0415
    from .agent.gate import PICTURES_ENV  # noqa: PLC0415
    from .agent.mcp_server import serve  # noqa: PLC0415
    from .hub import GET_LEAVE  # noqa: PLC0415

    root = Path(args.root or ".").resolve()
    if not root.is_dir():
        raise RushesError("usage", f"--root is not a folder: {root}", fix="rushes mcp --root <session folder>")
    os.environ[agent_rights.ENV] = args.sign_off  # the children of the server read these; no tool can set them
    os.environ[PICTURES_ENV] = "1" if args.pictures else "0"
    os.environ[GET_LEAVE] = "1" if args.shared_styles else "0"
    serve(root)
    return 0


def cmd_agent(args: argparse.Namespace) -> int:
    from . import llm, profiles  # noqa: PLC0415
    from .agent import AgentSession, get_adapter  # noqa: PLC0415

    if args.max_turns < 1:
        raise RushesError("usage", f"--max-turns must be at least 1, got {args.max_turns}", fix="rushes agent --max-turns 8 ...")
    if args.script:
        if (args.adapter or os.environ.get("RUSHES_AGENT") or "") != "fake":
            raise RushesError("usage", "--script is for the fake adapter", fix="rushes agent --adapter fake --script calls.json")
        from .agent.fake import FakeAgent  # noqa: PLC0415

        ad = FakeAgent.from_file(Path(args.script))
    else:
        ad = get_adapter(args.adapter)
    if ad.name != "fake" and llm.service(profiles.load("builtin:base").section("llm")) == "none":
        raise RushesError(
            "usage",
            "No AI is chosen in Settings, so no agent is started",
            fix="choose a service in Settings, or run `rushes setup`",
        )
    why = ad.unavailable()
    if why:
        raise RushesError("missing_tool", f"agent adapter {ad.name}: {why}", fix="install it, or pick another with --adapter")
    if args.timeout <= 0:
        raise RushesError("usage", f"--timeout must be positive, got {args.timeout}", fix="rushes agent --timeout 3600 ...")
    session = AgentSession(
        prompt=args.prompt,
        cwd=Path(args.cwd or ".").resolve(),
        max_turns=args.max_turns,
        model=args.model,
        timeout_s=args.timeout,
    )

    def show(ev) -> None:  # noqa: ANN001
        if args.json:
            return
        if ev.kind == "text":
            print(ev.data["text"])
        elif ev.kind == "tool_use":
            print(f"> {ev.data.get('tool') or ev.data.get('name')} {json.dumps(ev.data.get('input'))}", file=sys.stderr)

    res = ad.run(session, on_event=show)
    data = res.summary(ad.name)
    if res.ok:
        _out(args, data, f"agent {ad.name}: done, {len(res.tool_calls)} tool call(s)")
        return 0
    err = RushesError(
        "stage_failed", f"agent {ad.name}: {res.error}", fix="read the events; re-run with a clearer prompt or more --max-turns"
    )
    if args.json:
        return emit(envelope("agent", False, data, err))
    print(err.message, file=sys.stderr)
    return EXIT["stage_failed"]


def cmd_signoff(args: argparse.Namespace) -> int:
    from . import agent_rights, origin, signoff  # noqa: PLC0415
    from .cache import RunLock  # noqa: PLC0415
    from .pipeline import Ctx, state_path  # noqa: PLC0415
    from .util import now  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the take's video file")
    group = None if args.action == "status" else args.action
    prof, missing = (_load(args), None) if group else _load_to_read(args, take)
    ctx = Ctx(take=take, outdir=_outdir(take, prof.name, args.out), profile=prof)
    at = signoff.where(ctx)
    if group and not state_path(ctx).exists():
        raise RushesError(
            "usage",
            f"no run in {ctx.outdir} to sign off",
            fix=f"rushes run {at} --to {signoff.GROUPS[group][-1]}, review it, then sign",
        )
    if group:
        with RunLock(ctx.outdir):
            agent_rights.check(ctx.outdir, f"sign off the {group}", take, prof)
            record = signoff.load(ctx.outdir)
            doc = signoff.counted(ctx, record)
            fps, rows = signoff.standing(ctx, doc)
            mine = next(r for r in rows if r["group"] == group)
            if origin.guarded() and mine["state"] == "signed" and mine["by"] != origin.AGENT:
                raise RushesError(
                    "usage", f"the person signed the {group} already, and that counts", fix="go on with the next step"
                )
            waits = signoff.waits_now(ctx)
            doc = signoff.sign(
                doc,
                group,
                fps,
                at=now(),
                note=args.note or "",
                sample=args.sample or "",
                review_pack=signoff.review_pack_hash(ctx.outdir),
                run_args=at,
                by=origin.AGENT if origin.guarded() else origin.PERSON,
                leave=origin.guarded() and agent_rights.mode() == "all",
                record=record,
                waits=waits,
            )
            signoff.save(ctx.outdir, doc)
    rows = signoff.standing(ctx, known=not missing)[1]
    data = {"path": str(signoff.path(ctx.outdir)), "enforced": signoff.enforced(ctx), "signed": group, "groups": rows}
    if missing:
        data["profile_missing"] = missing
    lines = [f"signed {group}" if group else f"sign-offs in {data['path']}"]
    for r in rows:
        why = (
            f"changed: {', '.join(r['changed'])}"
            if r["changed"]
            else (f"not run: {', '.join(r['missing'])}" if r["missing"] else "")
        )
        if r["waiting"]:
            why = (why + "; " if why else "") + f"your changes come first: {', '.join(r['waiting'])}"
        if r["drafts_changed"]:
            why = (why + "; " if why else "") + f"drafts changed: {', '.join(r['drafts_changed'])}"
        lines.append(f"  {r['group']:<8} {r['state']:<9} {r['at'] or '':<21} {why}")
    lines.append(f"render gate: {'on' if data['enforced'] else 'off'} (review.signoff)")
    _out(args, data, "\n".join(lines))
    if group and not args.json:
        _offer_keep(ctx, prof)


def _offer_keep(ctx: Any, prof: Any) -> None:
    """After the step that completes an accepted video: ask once what to keep from it (a program gets the command to
    run instead). Never fails the command it follows."""
    from . import keep_style, origin, signoff  # noqa: PLC0415

    if origin.guarded():
        return
    if not keep_style.finished(ctx):
        return
    try:
        q = keep_style.question(ctx, prof)
        if not q["ask"]:
            return
        if sys.stdin is not None and sys.stdin.isatty():
            _ask_keep(ctx, prof, q)
        else:
            print(f"keep any of this for your next video: rushes keep {signoff.where(ctx)}")
    except Exception as e:  # noqa: BLE001 - the video is made and signed; what to keep is a question beside it
        print(f"nothing kept: {e}\nlook again: rushes keep {signoff.where(ctx)}", file=sys.stderr)


def _ask_keep(ctx: Any, prof: Any, q: dict) -> None:
    """The question in a terminal, one line per choice. Ctrl-C or the end of the input closes it: nothing is saved."""
    from . import keep_style, signoff  # noqa: PLC0415

    if q["picture"]:
        q["scene"] = _keep_scene(ctx, prof)
    print("\n" + keep_style.text_report(q))
    words = {"a": "always", "always": "always", "v": "video", "video": "video", "": "again"}
    try:
        choices, name = {}, None
        for n, r in enumerate(q["rows"], 1):
            while (
                got := input(f"{n}. {r['label']}: a = always, v = only this video, Enter = ask me again: ").strip().lower()
            ) not in words:
                pass
            choices[r["key"]] = words[got]
        if "always" in choices.values():
            if q["own"]:
                name = input(f"Save into {prof.name} (Enter), or type a name for a new taste: ").strip() or None
            else:
                name = input(f"{prof.name} is built in and stays as it is. Name of your copy [{q['copy_name']}]: ").strip()
                name = name or q["copy_name"]
    except (EOFError, KeyboardInterrupt):
        keep_style.answer(ctx, prof, {}, close=True)
        print(f"\nNothing saved. To look again: rushes keep {signoff.where(ctx)}")
        return
    print(_kept_text(keep_style.answer(ctx, prof, choices, name=name, rev=q["rev"])))


def _keep_scene(ctx: Any, prof: Any) -> dict | None:
    from . import keep_style  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    try:
        return keep_style.picture(ctx, prof)
    except Exception as e:  # noqa: BLE001 - the picture helps the answer, it never stops the question
        log(f"no picture of the change ({e})")
        return None


def _kept_text(d: dict) -> str:
    if not d["written"]:
        return "Nothing saved to a taste."
    text = f"Saved to {d['profile']}: {', '.join(d['written'])}"
    return text + (f"\nTo go back: rushes taste restore {d['profile']}@{d['undo']}" if d["undo"] else "")


def cmd_keep(args: argparse.Namespace) -> int:
    from . import keep_style  # noqa: PLC0415
    from .pipeline import Ctx  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the take's video file")
    choices: dict[str, str] = {}
    for kind in keep_style.ANSWERS:
        for key in (k.strip() for part in getattr(args, kind) or [] for k in part.split(",")):
            if key and choices.setdefault(key, kind) != kind:
                raise RushesError("usage", f"{key} has two answers", fix="give each key one of --always, --video or --again")
    prof = _load(args)
    ctx = Ctx(take=take, outdir=_outdir(take, prof.name, args.out), profile=prof)
    if choices or args.close or args.as_name:
        d = keep_style.answer(ctx, prof, choices, name=args.as_name, rev=args.rev, close=args.close)
        _out(args, d, _kept_text(d))
        return 0
    q = keep_style.question(ctx, prof)
    if q["rows"] and not args.json and sys.stdin is not None and sys.stdin.isatty():
        _ask_keep(ctx, prof, q)
        return 0
    if args.picture and q["picture"]:
        q["scene"] = _keep_scene(ctx, prof)
    _out(args, q, keep_style.text_report(q))
    return 0


def cmd_review_pack(args: argparse.Namespace) -> int:
    from . import review_pack  # noqa: PLC0415
    from .overlays import live  # noqa: PLC0415
    from .pipeline import Ctx  # noqa: PLC0415

    take = Path(args.take).resolve()
    prof, missing = _load_to_read(args, take)
    ctx = Ctx(take=take, outdir=_outdir(take, prof.name, args.out), profile=prof)
    p = review_pack.build(
        ctx.outdir,
        Path(args.dest).resolve() if args.dest else None,
        take=take,
        max_chars=int(prof.get("captions.max_chars", 32)),
        lines=int(prof.get("captions.lines", 1)),
        live=lambda owner: live(ctx, owner),
    )
    if missing:
        p["profile_missing"] = missing
    counts = ", ".join(f"{v} {k}" for k, v in p["counts"].items())
    _out(args, p, f"review pack: {p['path']} ({counts})", warnings=p["warnings"])
    return 0


def _profile_look(args: argparse.Namespace) -> int:
    """``profile suggest <video> --look``: the look of a finished video, and with ``--as`` a new profile that follows it."""
    import shlex  # noqa: PLC0415

    from .look import propose, read, save  # noqa: PLC0415

    if args.other or args.more or args.style:
        raise RushesError("usage", "a look is read from one video", fix="rushes taste suggest <video> --look")
    answers: dict[str, str] = {}
    for a in args.answer:
        key, eq, value = a.partition("=")
        if not eq or not value.strip():
            raise RushesError("usage", f"--answer {a!r} has no value", fix="--answer letters=serif")
        answers[key.strip()] = value.strip()
    if answers and not args.as_name:
        raise RushesError("usage", "--answer needs a taste to write", fix="add --as my-look")
    if "/" in args.name and "://" in args.name:
        raise RushesError("usage", "a look is read from a file on this computer", fix="nothing is downloaded: give a video file")
    reading = read.read(args.name)
    doc = propose.propose(reading)
    d = {**doc, "reading": reading}
    lines = [doc["summary"], ""]
    for row in doc["rows"]:
        at = f", seen at {row['at'][0]:g} s" if row["at"] else ""
        lines.append(f"{'? ' if row['ask'] else '  '}{row['id']}: {row['says']} ({round(100 * row['sure'])} % sure{at})")
        if row["ask"]:
            lines.append(
                f"    it looks like {row['guess']}; answer with --answer {row['id']}=" + "|".join(c["id"] for c in row["choices"])
            )
    lines += [f"  not possible yet: {c['what']}. {c['instead']}" for c in doc["cannot"]]
    lines += [f"  not looked at: {x}" for x in doc["not_read"]]
    if args.as_name:
        folder = Path(args.dir).expanduser() if args.dir else None
        d["saved"] = save.save(reading, args.as_name, args.extends or "talking-head", answers, folder, args.profile_path)
        # a folder of their own is not where profiles are looked for: the command has to name it
        where = f" --taste-path {shlex.quote(str(Path(d['saved']['path']).parent))}" if folder else ""
        lines += ["", f"saved: {d['saved']['path']}", f"use it: rushes run <take> --taste {d['saved']['name']}{where}"]
        if d["saved"]["open"]:
            lines.append("left as they were, because nobody answered: " + ", ".join(d["saved"]["open"]))
        if d["saved"]["brand"]:
            said = ", ".join(d["saved"]["brand"])
            lines.append(f"not as in the video, because the brand file of {args.extends} decides: {said}")
    else:
        lines += ["", "nothing was written: add --as NAME to make a taste of it"]
    _out(args, d, "\n".join(lines))
    return 0


def _look_match(take: Path, prof: Any, out: str | None) -> dict:
    """The finished video of a run held against the look its profile was made from."""
    from .look import match, read, save  # noqa: PLC0415

    look = save.load(prof.path, prof.get)
    held = save.look_file(Path(prof.path))
    if look is None and held.is_file():
        raise RushesError(
            "usage",
            f"what was read from the video for {prof.name} is damaged, or belongs to another taste ({held.name})",
            fix="read the video again: rushes taste suggest <video> --look --as my-look",
        )
    if look is None:
        raise RushesError(
            "usage",
            f"{prof.name} was not made from the look of a video",
            fix="rushes taste suggest <video> --look --as my-look",
        )
    master = _outdir(take, prof.name, out) / "out" / "master.mp4"
    if not master.is_file():
        raise RushesError("usage", "there is no finished video to compare yet", fix=f"rushes run {take.name} --taste {prof.name}")
    return match.compare(look["reading"], read.read(master, _check=True), look["kept"])


def cmd_style_match(args: argparse.Namespace) -> int:
    from . import review_pack, style_match  # noqa: PLC0415
    from .overlays import live  # noqa: PLC0415
    from .pipeline import Ctx  # noqa: PLC0415

    take = Path(args.take).resolve()
    prof = _load(args)

    def scored(outdir: Path) -> tuple[dict, dict]:
        ctx = Ctx(take=take, outdir=outdir, profile=prof)
        p = review_pack.build(
            ctx.outdir,
            take=take,
            max_chars=int(prof.get("captions.max_chars", 32)),
            lines=int(prof.get("captions.lines", 1)),
            live=lambda owner: live(ctx, owner),
        )
        try:
            return style_match.score(p, prof.get("style.targets") or {}), p
        except ValueError as e:
            raise RushesError("usage", str(e), fix="see style.targets in docs/profile-reference.md") from None

    r, p = scored(_outdir(take, prof.name, args.out))
    r["profile"], r["pack"] = prof.name, p["path"]
    warns = list(p["warnings"])
    if args.compare:
        other = Path(args.compare).resolve()
        if not other.is_dir():
            raise RushesError("usage", f"run folder not found: {other}", fix="pass the --out folder of a second run of this take")
        r2, p2 = scored(other)
        r["stability"] = style_match.stability(r, r2) | {"compare": p2["path"]}
        warns += p2["warnings"]
    from .look import save  # noqa: PLC0415

    r["has_look"] = save.load(prof.path) is not None
    text = style_match.text_report(r)
    if args.look:
        from .look import match  # noqa: PLC0415

        r["look"] = _look_match(take, prof, args.out)
        text += "\n" + match.text_report(r["look"])
    _out(args, r, text, warnings=warns)
    return 0


def _direction_preview(ctx: Any, prof: Any, args: argparse.Namespace) -> dict:
    """Estimate the proposed change without applying it."""
    from . import directions, feedback, thread  # noqa: PLC0415

    parsed, _, unknown = thread.read_change(ctx, prof, args.text, args.at, args.id, thread.load(ctx.take)["messages"], peek=True)
    if "effect" in parsed:
        return parsed
    if args.propose and unknown:
        parsed = directions.parse_to_run(ctx, prof, args.text, at=args.at, selected=args.id, llm=True)
    parsed["effect"] = None
    if parsed["understood"] and parsed["changes"]:
        try:
            parsed["effect"] = feedback.apply_to_run(
                ctx, prof, dry_run=True, peek=True, direction=thread._merge({}, parsed, None)
            )["effect"]
        except (RushesError, OSError, KeyError, ValueError):
            pass
    return parsed


def cmd_feedback(args: argparse.Namespace) -> int:
    from . import feedback  # noqa: PLC0415
    from .pipeline import Ctx  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the take's video file")
    if args.action == "show":
        _, missing = _load_to_read(args, take)
        d = feedback.read_doc(take)
        if missing:
            d = {**d, "profile_missing": missing}
        _out(args, d, json.dumps(d, indent=2))
        return 0
    prof = _load(args)
    if args.action == "save":
        if not args.file:
            raise RushesError(
                "usage", "feedback save needs --file", fix="rushes feedback save <take> --file feedback.json (- reads stdin)"
            )
        raw = _read_bounded(args.file, feedback.MAX_BYTES)
        try:
            doc = json.loads(raw)
        except ValueError as e:
            raise RushesError("usage", f"{args.file}: not valid JSON ({e})", fix="fix the JSON") from None
        d = feedback.save(take, _outdir(take, prof.name, args.out), doc, prof)
        _out(args, d, f"feedback saved: {d['path']} ({len(d.get('decisions') or [])} decision(s))")
        return 0
    ctx = Ctx(take=take, outdir=_outdir(take, prof.name, args.out), profile=prof)
    if args.action == "parse":
        if not (args.text or "").strip():
            raise RushesError(
                "usage",
                "feedback parse needs --text",
                fix='rushes feedback parse <take> --text "2 seconds longer" --id <decision id>',
            )
        d = _direction_preview(ctx, prof, args)
        lines = [f"proposed: {c['say']} (re-run from {c['stage']})" for c in d["changes"]] or [d["message"]]
        _out(args, d, "\n".join(lines), warnings=d.get("warnings") or [])
        return 0
    if args.draft and (args.dry_run or args.propose):
        raise RushesError(
            "usage", "--draft renders the v2 proxy of what was applied", fix="drop --dry-run / --propose, or drop --draft"
        )
    if args.draft:
        try:
            d = feedback.apply_and_draft(ctx, prof, lambda: _load(args), height=args.height or 480, force=args.force)
        except RushesError as e:
            e.stage = e.stage or ctx.failed
            raise
    else:
        d = feedback.apply_to_run(ctx, prof, force=args.force, dry_run=args.dry_run, llm=args.propose)
    lines = [f"{'would apply' if d['dry_run'] else 'applied'} {len(d['applied'])}, approved {len(d['approved'])}, "]
    lines[0] += f"already applied {len(d['already'])}, conflicts {len(d['conflicts'])}"
    lines += [f"  {c['source']}: {c['op']} {c['path']} {json.dumps(c['value'])}" for c in d["changes"]]
    fa = d["for_agent"]
    lines += [f"  conflict {c['id']}: {c['message']}" for c in d["conflicts"]]
    lines += [f"  not mapped {u['id']}: {u['reason']}" for u in fa["unmapped"]]
    for n in d["notes"]:
        what = n.get("why") or ", ".join(f"{c['op']} {c['path']} {json.dumps(c['value'])}" for c in n.get("changes") or [])
        what = what or (f"{n['key']} = {json.dumps(n['value'])}" if "key" in n else "")
        lines.append(
            f"  note at {n['t']:g} s [{n.get('scope', 'video')}] {n['status']}: {n['text']}" + (f" ({what})" if what else "")
        )
    for a in d["always"]:
        action = f"locked in {a['file']}" if "file" in a else "would lock in the taste"
        lines.append(f"  always: {a['key']} = {json.dumps(a['value'])} {action}")
    if d["repeats"]["repeated"]:
        lines.append(f"  repeat-note rate: {d['repeats']['rate']:.0%} (video {d['repeats']['video']} of this taste)")
    lines += [f'  proposal: {p["why"]} ("{p["note"]["text"]}")' for p in d["repeats"]["proposals"]]
    lines += [f"  text: {fa['text']}"] if fa["text"] else []
    lines += [f"  proposed {p['id']}: {p['action']}" for p in d["proposals"]]
    lines += [f"  proposed taste setting {k} = {json.dumps(v)}" for k, v in d["profile_proposal"].items()]
    if "v2" in d:
        v = d["v2"]
        lines.append(f"V2: {v['file']} ({v['width']}x{v['height']}, {d['seconds']['total']} s; review proxy, never out/)")
        lines.append(f"look first ({len(d['review'])} moments, most likely wrong first; the edit is unchanged):")
        lines += [f"  {r['t0']:.1f}-{r['t1']:.1f} s: {'; '.join(r['why'])} ({r['clip']})" for r in d["review"]]
    if d["next"]:
        lines.append(f"next: {d['next']}")
    _out(args, d, "\n".join(lines), warnings=d["warnings"])
    return 0


def cmd_thread(args: argparse.Namespace) -> int:
    from . import thread  # noqa: PLC0415
    from .pipeline import Ctx  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the take's video file")
    if args.action == "show":
        d = thread.load(take)
        lines = [f"{m['id']} {m['from']}: {m['text']}" for m in d["messages"]] or ["no messages yet"]
        _out(args, d, "\n".join(lines))
        return 0
    if not (args.text or "").strip():
        raise RushesError("usage", "thread say needs --text", fix='rushes thread say <take> --text "cut the long pause"')
    prof = _load(args)
    ctx = Ctx(take=take, outdir=_outdir(take, prof.name, args.out), profile=prof)
    d = thread.say(ctx, prof, args.text, at=args.at, selected=args.id, llm=args.propose)
    lines = [f"rushes: {d['reply']['text']}"] + ([f"next: {d['next']}"] if d["next"] else [])
    _out(args, d, "\n".join(lines), warnings=d["warnings"])
    return 0


def cmd_version(args: argparse.Namespace) -> int:
    from . import agent_rights, history  # noqa: PLC0415

    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the take's video file")
    prof = _load(args)
    run = _outdir(take, prof.name, args.out)

    def about(n: int) -> dict:
        """Whether this version has every sign-off, and whether who asks may put it back."""
        steps = agent_rights.version_steps(next((t for t in history.load(run)["turns"] if t["n"] == n), {}))
        return {
            "signed": agent_rights.signed(run, take, prof, steps),
            "may_go_back": agent_rights.may_put(run, take, prof, steps),
        }

    if args.action == "list":
        rows = [v | about(v["n"]) for v in history.versions(run)]
        lines = []
        for v in rows:
            size = f"{v['size_bytes']:,} bytes" if v["size_bytes"] is not None else "size unknown"
            pin = (" pinned" if v["pinned"] else "") + (" signed off" if v["signed"] else "")
            lines.append(f"{v['n']:>3} {v['at']} {size}{pin} {v['summary']}")
        if not lines:
            lines.append("no versions yet: a run that renders keeps one")
        _out(args, {"versions": rows}, "\n".join(lines))
        return 0
    nums = args.n or []
    if args.action == "compare":
        if len(nums) != 2:
            raise RushesError("usage", "compare needs two version numbers", fix="rushes version compare <take> 2 3")
        d = history.compare(run, nums[0], nums[1])
        d |= {k: d[k] | about(d[k]["n"]) for k in ("a", "b")}
        lines = [f"{d[k]['n']}: {d[k]['summary']}" for k in ("a", "b")]
        lines.append("edits that differ: " + (", ".join(d["edits_changed"]) or "none"))
        _out(args, d, "\n".join(lines))
        return 0
    if len(nums) != 1:
        raise RushesError("usage", "revert needs one version number", fix="rushes version revert <take> 2")
    d = history.revert(run, take, nums[0], prof)
    d["next"] = f"rushes project show {take} --taste {prof.name}"
    _out(args, d, f"{d['turn']['summary']}\nnext: {d['next']}")
    return 0


def cmd_edits(args: argparse.Namespace) -> int:
    from . import edit_effects, edit_history, edit_log, origin  # noqa: PLC0415
    from .pipeline import Ctx  # noqa: PLC0415
    from .serve.storyboard import Boards, Showing, playable  # noqa: PLC0415

    # an option that would do nothing here is said: `back --only` would undo everything all the same
    steps = ("undo", "redo", "back", "name", "forget")
    goes = {"together": ("undo",), "only": ("undo",), "dry_run": steps, "markdown": ("table",)}
    if wrong := next((k for k, actions in goes.items() if getattr(args, k) and args.action not in actions), None):
        flag = "--" + wrong.replace("_", "-")
        raise RushesError("usage", f"{flag} does nothing with {args.action}", fix=f"it goes with {', '.join(goes[wrong])}")
    if args.what and args.action == "list":
        raise RushesError("usage", f"list takes the take folder only, not {' '.join(args.what)}", fix="rushes edits list <take>")
    if args.action == "table":
        text = edit_effects.markdown()
        _out(args, {"rows": edit_effects.table(_load(args))}, text.rstrip("\n"))
        return 0
    if not args.take:
        raise RushesError("usage", "name the take folder", fix=f"rushes edits {args.action} <take>")
    take = Path(args.take).resolve()
    if not take.is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="pass the folder that holds the take's video file")
    if args.action == "list":
        shown = edit_history.view(edit_log.load(take))
        lines = [f"{c['op'][:8]} {c['at']} {c['by']:<6} {c['state']:<7} {c['say']}" for c in shown["changes"]]
        lines += [f"{v['op'][:8]} {v['at']} {v['by']:<6} named   {v['name']}" for v in shown["versions"]]
        _out(args, shown, "\n".join(lines) or "no edits yet")
        return 0
    if args.action == "shorts":
        return _edits_shorts(args, take)
    known = [r["op"] for r in edit_log.load(take)["operations"]]

    def full(op: str) -> str:
        found = [k for k in known if k.startswith(op)]
        return op if op == edit_history.START else found[0] if len(found) == 1 else op

    if args.action == "compare":
        if not 1 <= len(args.what) <= 2:
            raise RushesError("usage", "compare needs one or two versions", fix="rushes edits compare <take> <id> [<id>]")
        ids = [full(x) for x in args.what]
        log = edit_log.load(take)
        rows = edit_history.compare(log, ids[0], ids[1] if len(ids) == 2 else None, Showing(take, log, args.profile_path))
        _out(args, {"differences": rows}, "\n".join(r["say"] for r in rows) or "the same edits")
        return 0
    what = " ".join(args.what)
    if args.action in ("back", "name", "forget") and not what:
        raise RushesError("usage", f"{args.action} needs {'a name' if args.action == 'name' else 'an id'}",
                          fix="list them with rushes edits list <take>")  # fmt: skip
    prof = _load(args)
    said = {"name": what} if args.action == "name" else {"op": full(what) if what else None}
    out = _outdir(take, prof.name, args.out)
    check = playable(Boards(), take, out, prof.name)
    step = {"by": origin.who(), **said, "dry": args.dry_run, "alone": args.only, "check": check}
    got = edit_history.act(take, args.action, **step)
    if got["ask"] and args.together:
        got = edit_history.act(take, args.action, **step, agreed=[a["op"] for a in got["ask"]])
    ctx = Ctx(take=take, outdir=out, profile=prof)
    got["effect"] = edit_effects.step(ctx, got.pop("before"), got.pop("after"))
    lines = [got["say"], *(f"  {a['op'][:8]} {a['say']}: {a['why']}" for a in got["ask"])]
    if got["ask"]:
        lines.append("Nothing was changed. Add --together to undo them all as one step, or --only to undo just this one.")
    elif got["changed"] or args.dry_run:
        lines.append(got["effect"]["say"])
    _out(args, got, "\n".join(lines))
    return 0


def _edits_shorts(args: argparse.Namespace, take: Path) -> int:
    """`rushes edits shorts <take> [FROM-TO ... | auto]`: choose the Shorts, or show the sentences to choose from."""
    from . import edit_history, origin, shorts_view  # noqa: PLC0415
    from .pipeline import Ctx  # noqa: PLC0415

    prof = _load(args)
    ctx = Ctx(take=take, outdir=_outdir(take, prof.name, args.out), profile=prof)
    words = [] if args.what == ["auto"] else args.what
    wanted = [{"from": int(m[1]), "to": int(m[2])} for x in words if (m := re.fullmatch(r"(\d{1,6})-(\d{1,6})", x))]
    if len(wanted) < len(words):
        raise RushesError("usage", "a Short is its first and its last sentence", fix="rushes edits shorts <take> 3-10 14-20")
    written = True
    if args.what and not args.dry_run:
        written = edit_history.choose_shorts(take, wanted, origin.who())
    got: dict[str, Any] = shorts_view.overview(ctx) | {"written": written}
    lines = [f"{p['id']:>5}  {_clock(p['t0'])}  {p['text']}{'  (the opening)' if p['opening'] else ''}" for p in got["sentences"]]
    lines += ["", *(f"Short {c['from']}-{c['to']}: " + (f"{c['message']} Fix: {c['fix']}" if "message" in c
              else f"{c['dur']:.1f} s" if "dur" in c else "chosen") for c in got["chosen"])]  # fmt: skip
    lines += [f"  {c['note']}" for c in got["chosen"] if "note" in c]
    lines.append(_shorts_stand(got) if ctx.shorts_enabled else "Shorts are off in this taste, so none will be made.")
    _out(args, got, got.get("message") or "\n".join(lines).strip("\n"))
    return 0


def _shorts_stand(got: dict) -> str:
    """The last line of `rushes edits shorts`: what is made, and what a run would make."""
    chosen, lost = got["chosen"], [c for c in got["chosen"] if "message" in c]
    if got["off"]:
        return "This taste leaves Shorts out (stages.skip), so none is made."
    if not chosen:
        return ("The next run lets Rushes pick them. " if got["changed"] else "") + "Choose with FROM-TO."
    if len(lost) == len(chosen):
        return "None can be made."
    who = "the others" if lost else "them"
    return f"The next run makes {who}." if got["changed"] else "The others are made." if lost else "They are made."


def _clock(t: float) -> str:
    return f"{int(t // 60)}:{int(t % 60):02d}"


def cmd_contract(args: argparse.Namespace) -> int:
    if getattr(args, "markdown", False):
        from .contract import contract_markdown  # noqa: PLC0415

        sys.stdout.write(contract_markdown(build_parser()))
        return 0
    c = contract(build_parser())
    _out(
        args,
        c,
        "\n".join(f"{n:<10} [{i['tier']}] {' '.join(i['flags'])}" for n, i in c["commands"].items())
        + f"\nerror kinds: {', '.join(c['error_kinds'])}",
    )
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .serve.main import serve  # noqa: PLC0415

    return serve(args)


class _Parser(argparse.ArgumentParser):
    """Usage errors become a RushesError so --json callers get an envelope; human mode keeps argparse's output."""

    json_mode = False

    def error(self, message: str) -> None:  # type: ignore[override]
        if _Parser.json_mode:
            cmd = self.prog.removeprefix("rushes").strip() or "rushes"
            raise RushesError("usage", message, fix=f"rushes {cmd} --help".replace("  ", " "))
        super().error(message)


def build_parser() -> argparse.ArgumentParser:
    ap = _Parser(prog="rushes", description="The open-source AI video editor. Runs on your own machine.")
    ap.add_argument("--version", action="version", version=f"rushes {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p: argparse.ArgumentParser, profile: bool = True) -> None:
        p.add_argument("--json", action="store_true", help="machine-readable output")
        if profile:
            p.add_argument(
                "--taste",
                "--profile",
                "-p",
                dest="profile",
                metavar="TASTE",
                default="talking-head",
                help="taste name or path (default talking-head)",
            )
            p.add_argument(
                "--taste-path",
                "--profile-path",
                dest="profile_path",
                metavar="DIR",
                action="append",
                default=[],
                help="another folder of tastes (repeatable)",
            )
            p.add_argument("--hardware", help="hardware preset to overlay (cpu, nvidia, amd, intel, apple)")
            p.add_argument(
                "--set", action="append", default=[], metavar="KEY=VALUE", help="override one profile key, e.g. cut.max_pause=0.6"
            )

    p = sub.add_parser("run", help="run the pipeline on a take folder")
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="output folder (default <take>/_rushes/<profile>)")
    p.add_argument("--from", dest="from_", help="first stage")
    p.add_argument("--to", help="last stage")
    p.add_argument("--only", nargs="+", help="run only these stages")
    p.add_argument("--force", action="store_true", help="ignore the cache")
    p.add_argument(
        "--events",
        metavar="TARGET",
        help="stream progress events (rushes.event/1) as JSON lines: - (stdout, envelope last), fd:N or a file path",
    )
    p.add_argument(
        "--copilot",
        choices=["off", "advise", "run-it"],
        default="off",
        help="review a draft before the full run, optionally applying feedback (default off)",
    )
    p.add_argument(
        "--retry-model",
        action="store_true",
        help="make again what the built-in rules made because the local model did not answer; the rest is reused",
    )
    p.add_argument("--no-signoff", action="store_true", help="render without the sign-offs review.signoff asks for")
    p.add_argument(
        "--no-report",
        action="store_true",
        help="send no usage report about this run (an AI service or paired computer you set up is still used)",
    )
    p.add_argument(
        "--serial", action="store_true", help="one stage at a time in the layer order (default: stages run as a graph)"
    )
    p.add_argument(
        "--tier", choices=["full", "draft"], default="full", help="full (default) or draft: the same as `rushes draft`"
    )
    p.add_argument("--height", type=int, choices=[480, 720], help="--tier draft: proxy height (default 480)")
    p.add_argument(
        "--replay",
        nargs="?",
        const="on",
        choices=["on", "strict"],
        help="answer model calls from work/reply-cache (a miss asks the model and is recorded; =strict fails instead)",
    )
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser(
        "draft", help="fast review proxy (480p/720p, no matte/skin/bokeh, placeholder graphics) in work/draft/, never out/"
    )
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--height", type=int, choices=[480, 720], default=480, help="proxy height (default 480)")
    p.add_argument("--force", action="store_true", help="ignore the cache")
    p.set_defaults(fn=cmd_draft)

    p = sub.add_parser(
        "voiceover", help="speak a written script, place it at its cue times over a recording and write a narrated take"
    )
    p.add_argument("recording", help="the screen recording")
    p.add_argument("--script", required=True, help="one '<m:ss> text' line per section (docs/how-to/voiceover.md)")
    p.add_argument("--out", required=True, help="the narrated take folder to write")
    p.add_argument("--voice", help="a description of the synthetic voice (no voice sample is ever used)")
    p.add_argument("--gap", type=float, default=0.3, help="seconds between lines and before the next section (default 0.3)")
    common(p)
    p.set_defaults(fn=cmd_voiceover)

    p = sub.add_parser("eval", help="run a corpus of takes and report each clip's quality criteria (today: the QA gates)")
    p.add_argument("corpus", help="a rushes.corpus/1 TOML file (examples/corpus/public.toml)")
    common(p, profile=False)
    p.add_argument("--out", help="results folder (default <corpus folder>/_eval/<corpus name>)")
    p.add_argument("--only", nargs="+", metavar="CLIP", help="run only these clip ids")
    p.add_argument("--force", action="store_true", help="ignore the stage cache")
    p.add_argument(
        "--replay", nargs="?", const="on", choices=["on", "strict"], help="answer model calls from each clip's reply cache"
    )
    p.set_defaults(fn=cmd_eval)

    p = sub.add_parser("style", help="import a brand kit (fonts, colours, logo, .cube LUT) or tag an audio library")
    style_commands = p.add_subparsers(dest="action", required=True)
    q = style_commands.add_parser("import", help="write brand-<name>.toml, <name>.toml and <name>.tokens.json")
    q.add_argument("folder")
    q.add_argument("--name", help="taste name (default: the folder's name)")
    q.add_argument("--extends", default="talking-head", help="taste the new one builds on (default talking-head)")
    q.add_argument("--out", help="where to write (default ~/.config/rushes/profiles)")
    q.add_argument("--force", action="store_true", help="replace a taste of that name (its files are kept as .bak-<time>)")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_style)
    q = style_commands.add_parser("audio", help="tag an audio library folder (kind, BPM, downbeat, mood) into rushes-tags.csv")
    q.add_argument("folder")
    q.add_argument("--classes", default="auto", help="audiotag engine for sound classes: auto (default), an engine id, or off")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_style_audio)
    q = style_commands.add_parser(
        "sting", help="render a short branded intro or outro from the taste's brand file, to use as render.intro/outro"
    )
    common(q)
    q.add_argument("--kind", choices=["intro", "outro"], default="intro", help="which bumper it is for (default intro)")
    q.add_argument("--seconds", type=float, default=2.5, help="length in seconds (default 2.5)")
    q.add_argument("--out", help="the .mp4 to write (default ./<kind>-sting.mp4)")
    q.set_defaults(fn=cmd_style_sting)

    p = sub.add_parser(
        "montage", help="build a wall of outputs (montage.source) that can resolve into a mark, to use as render.intro/outro"
    )
    p.add_argument("take", nargs="?", help="take folder: montage.source runs and relative paths are read from it")
    common(p)
    p.add_argument("--kind", choices=["intro", "outro"], default="intro", help="opener (intro, default) or closer (outro)")
    p.add_argument("--bpm", type=float, help="beat grid tempo: the wall multiplies on whole beats")
    p.add_argument("--beat0", type=float, default=0.0, help="first beat in seconds (with --bpm)")
    p.add_argument(
        "--protect",
        action="append",
        default=[],
        metavar="X,Y,W,H",
        help="another box no tile may cover, e.g. a face (shares of the frame)",
    )
    p.add_argument("--contact-sheet", help="also write a picture of each grid step and the resolved mark")
    p.add_argument("--out", help="the .mp4 to write (default ./<kind>-montage.mp4); its manifest is the .json beside it")
    p.set_defaults(fn=cmd_montage)

    p = sub.add_parser("select", help="the earned-value selector: compare writes a blinded A/B pair of cut proxies")
    select_commands = p.add_subparsers(dest="action", required=True)
    q = select_commands.add_parser(
        "compare", help="today's cut and the earned-value cut as proxies A and B in random order; key.json says which"
    )
    q.add_argument("take")
    common(q)
    q.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    q.add_argument("--height", type=int, choices=[360, 480, 720], default=360, help="proxy height (default 360)")
    q.set_defaults(fn=cmd_select)

    p = sub.add_parser("status", help="stage table for a take")
    p.add_argument("take")
    common(p)
    p.add_argument("--out")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("stages", help="list stages")
    common(p, profile=False)
    p.set_defaults(fn=cmd_stages)

    from . import hub, hub_cli  # noqa: PLC0415

    there = hub.offered()
    p = sub.add_parser(
        "taste",
        aliases=["profile"],
        help="your tastes and shared tastes: list, show, explain, create, find, get, publish"
        if there
        else "your tastes: list, show, explain, create, export, import",
        description="Taste Library. All actions also work with rushes profile.",
    )
    actions = ["list", "show", "explain", "diff", "validate", "new", "suggest", "schema", "notes", "learn"]
    p.add_argument("action", choices=hub_cli.Actions([*actions, "history", "restore", "export", "import"]))
    p.add_argument("name", nargs="?")
    p.add_argument(
        "other",
        nargs="?",
        help="second taste for diff" + ("; your name for the taste (get, fork); the take (try)" if there else ""),
    )
    p.add_argument("more", nargs="*", help="suggest --style: more reference videos" + ("; search: more words" if there else ""))
    p.add_argument(
        "--style",
        action="store_true",
        help="suggest: measure your own finished videos (shot rhythm, zooms) and propose style.targets; local files only",
    )
    p.add_argument(
        "--look",
        action="store_true",
        help="suggest: read the look of one finished video (letters, colours, place, entrance, pace, sound) on this computer; "
        "with --as NAME make a taste of it",
    )
    p.add_argument(
        "--answer",
        action="append",
        default=[],
        metavar="ROW=CHOICE",
        help="suggest --look: answer a question or change what was read, e.g. letters=serif, ink=#ffcc00, music=leave",
    )
    p.add_argument("--taste-path", "--profile-path", dest="profile_path", metavar="DIR", action="append", default=[])
    p.add_argument("--hardware")
    p.add_argument("--set", action="append", default=[])
    p.add_argument("--keys", nargs="+", help="explain: only these keys/sections")
    p.add_argument("--extends", help="new, suggest --look: base taste (default talking-head)")
    p.add_argument(
        "--dir", help="new, import: destination folder (hand-written default: ./profiles; --ask and import: user profiles)"
    )
    p.add_argument("-o", "--output", help="export: the file to write (default <name>.rushes-profile.toml)")
    p.add_argument(
        "--yes",
        action="store_true",
        help="export, import: replace an existing file (import keeps it in history)"
        + (". get, update, fork, remove, withdraw, rate, report, sign-out: do not ask" if there else ""),
    )
    p.add_argument("--lock", help="import: the taste's lock file (default: <name>@<version>.lock.json beside the file)")
    p.add_argument(
        "--keep",
        choices=["made", "today"],
        default="made",
        help="import: made = write out every setting as it was made, so later versions of Rushes do not change the look "
        "(default); today = settings the file does not name follow the installed Rushes",
    )
    p.add_argument("--description")
    p.add_argument("--ask", action="store_true", help="new: ask first-run questions (default destination: user profiles folder)")
    p.add_argument("--answers", help="new: read the first-run answers from a JSON object instead of prompting")
    p.add_argument("--markdown", action="store_true", help="schema: print the reference as markdown")
    p.add_argument("--text", help="notes: your taste in plain words (default: the taste's style.notes)")
    p.add_argument("--file", help="notes: read the taste notes from this file (- reads stdin)")
    p.add_argument("--write", action="store_true", help="notes, learn: write the proposed values into your profile file")
    p.add_argument("--accept", help="notes, learn --write: only these keys (comma-separated)")
    p.add_argument(
        "--rows", help="notes --write: exactly these rows, as shown (JSON list of {key, value, phrase}); asks no model"
    )
    p.add_argument("--reject", help="learn: drop these rows and do not offer them again for the same evidence")
    p.add_argument(
        "--as",
        dest="as_name",
        metavar="NAME",
        help="name the taste created by learn --write or suggest --look" + hub_cli.as_help(),
    )
    p.add_argument("--ask-again", metavar="WHAT", help="learn: ask about this again in the storyboard (look, sound)")
    p.add_argument("--takes", nargs="+", help="learn: take folders to read (default: ./ and its folders with a run)")
    p.add_argument("--min-takes", type=int, default=3, help="learn: a rule fires on at least this many takes")
    p.add_argument("--min-share", type=float, default=0.6, help="learn: ... and at least this share of the takes read")
    hub_cli.add_arguments(p)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_profile, cmd="profile")  # keep the command name in JSON

    p = sub.add_parser("setup", help="first run: choose the hardware and the AI service, then a short check (change it any time)")
    p.add_argument("--release", action="store_true", help="give up every GPU reservation on this computer; stops no run")
    p.add_argument("--json", action="store_true", help="show the devices, services and choices; ask and change nothing")
    p.set_defaults(fn=cmd_setup)

    p = sub.add_parser("telemetry", help="anonymous usage reports (not collected yet): status, show, on, off, reset")
    p.add_argument(
        "action",
        nargs="?",
        choices=["status", "show", "on", "off", "reset"],
        default="status",
        help="status (default); show prints exactly what would be sent; reset makes a new random id",
    )
    p.add_argument("take", nargs="?", help="show: make the report of this take's last run")
    p.add_argument(
        "--taste",
        "--profile",
        "-p",
        dest="profile",
        metavar="TASTE",
        default="talking-head",
        help="show: the taste of that run (default talking-head)",
    )
    p.add_argument("--out", help="show: the output folder of that run (default <take>/_rushes/<profile>)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(fn=cmd_telemetry)

    p = sub.add_parser(
        "worker",
        help="your device mesh: share this device, pair it with others on your network, list, check, prepare, remove",
    )
    wsub = p.add_subparsers(dest="worker_cmd", required=True)
    w = wsub.add_parser("share", help="let paired devices use this device's GPU and processor (off: Ctrl+C)")
    w.add_argument("--host", help="the address to listen on (default: this computer's LAN address)")
    w.add_argument("--port", type=int, default=8792)
    w = wsub.add_parser("search", help="find devices sharing Rushes on this network")
    w.add_argument("--json", action="store_true")
    w = wsub.add_parser("pair", help="pair with a device using the code on its screen: each may then use the other")
    w.add_argument("address", help="the address it shows, or its name such as gpu-box.local")
    w.add_argument("--code", required=True, help="the code it shows (Show a code there, or rushes worker share)")
    w.add_argument("--json", action="store_true")
    w = wsub.add_parser("pairs", help="the devices paired with this one, which may use it while it is shared")
    w.add_argument("--remove", metavar="ID", help="remove this pair on both devices")
    w.add_argument("--json", action="store_true")
    w = wsub.add_parser("copies", help="how much disk space the copies of footage from paired devices take; remove them")
    w.add_argument("--clear", action="store_true", help="remove every copy that is not in use (never an original)")
    w.add_argument("--root", metavar="DIR", help="the work folder of a worker started with --root (default: this device's)")
    w.add_argument("--json", action="store_true")
    w = wsub.add_parser("both", help="let a device you paired in one direction use this one too; its owner agrees there")
    w.add_argument("id", help="its id (rushes worker list)")
    w.add_argument("--json", action="store_true")
    w = wsub.add_parser("list", help="the devices this one may use, asked now")
    w.add_argument("--json", action="store_true")
    w = wsub.add_parser("check", help="check this device and the paired ones for missing parts")
    w.add_argument("id", nargs="?", help="local or a paired computer id")
    w.add_argument("--json", action="store_true")
    w = wsub.add_parser("prepare", help="download what a device misses: all of it with one answer, or some")
    w.add_argument("id", help="local or a paired computer id")
    w.add_argument("--yes", action="store_true", help="everything that is missing, without a question here")
    w.add_argument("--json", action="store_true")
    w = wsub.add_parser("remove", help="end the pair with a device, here and there")
    w.add_argument("id", help="its id (rushes worker list)")
    w.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_worker)

    p = sub.add_parser("doctor", help="detect hardware, accelerators and tools")
    p.add_argument("run", nargs="?", help="run folder: show an examples check hint when it belongs to a known example")
    p.add_argument("target", nargs="?", help="doctor sync: take folder or video file")
    p.add_argument("--rush", choices=["cam", "main"], help="doctor sync: rush role from a take (default cam when present)")
    p.add_argument("--landmarker", help="doctor sync: face_landmarker.task override (default: models registry)")
    p.add_argument(
        "--accel",
        choices=[
            "auto",
            "cpu",
            "cuda",
            "rocm",
            "vulkan",
            "vaapi",
            "qsv",
            "amf",
            "metal",
            "videotoolbox",
            "directml",
            "webgpu",
            "openvino",
        ],
    )
    p.add_argument(
        "--taste", "--profile", dest="profile", metavar="TASTE", help="taste whose stage plan to show (default talking-head)"
    )
    p.add_argument(
        "--wake-remote",
        action="store_true",
        help="wake the remote worker's machine (RUSHES_REMOTE_WAKE) and use the configured probe timeout; this can take "
        "up to 600 s for the wake command plus RUSHES_REMOTE_WAKE_TIMEOUT (default 180 s) of retries. By default doctor "
        "asks the worker once with a 5 s timeout per network step and wakes nothing",
    )
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("deps", help="component registry: check for updates, bump pins, generate docs")
    p.add_argument("action", choices=["check", "bump", "docs"])
    p.add_argument("ids", nargs="*")
    p.add_argument("--to", help="bump: version to pin (default: latest)")
    p.add_argument("--tier", action="append", help="check: only these licence tiers (core, plugin, reference)")
    p.add_argument("--fail-outdated", action="store_true", help="check: exit 3 when anything is outdated")
    p.add_argument("--dir", help="docs: destination (default docs/components)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_deps)

    p = sub.add_parser("models", help="model weights: list, fetch (the only network use, hash-verified), path")
    p.add_argument("action", choices=["list", "fetch", "path"])
    p.add_argument("id", nargs="?")
    p.add_argument("--accept-licence", action="store_true", help="fetch: accept a non-permissive (plugin-tier) model licence")
    p.add_argument("--core", action="store_true", help="fetch: every missing model of the core set (small, permissive)")
    p.add_argument(
        "--fp16",
        action="store_true",
        help="fetch: also build the fp16 copy a CUDA run loads (BiRefNet models; for GPU worker images, so no job converts it)",
    )
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_models)

    p = sub.add_parser("showcase", help="build a deterministic layer-by-layer reel from a passed run")
    p.add_argument("run", help="finished run folder (contains state.json, work/ and a passing out/qa.json)")
    p.add_argument("--length", type=_showcase_length, default=75, metavar="SECONDS", help="target length, 60-90 (default 75)")
    p.add_argument("--layers", help="comma-separated layer ids (default: every enabled layer)")
    p.add_argument("--out", help="the .mp4 to write (default <run>/out/showcase.mp4)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_showcase)

    p = sub.add_parser("examples", help="reproducible examples: list, fetch public media by hash, or check a run")
    example_commands = p.add_subparsers(dest="action", required=True)
    q = example_commands.add_parser("list", help="list registered examples and licences without network access")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_examples)
    q = example_commands.add_parser("fetch", help="fetch one example into the user cache by size and sha256")
    q.add_argument("slug")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_examples)
    q = example_commands.add_parser("check", help="compare one run with an example's recorded decisions and QA")
    q.add_argument("slug")
    q.add_argument("run", help="run folder to compare")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_examples)

    p = sub.add_parser("updates", help="list, check, install or undo signed updates")
    p.add_argument("action", nargs="?", choices=["list", "check", "update", "undo"], default="list")
    p.add_argument("id", nargs="?", help="installed item id, or all for Update all")
    p.add_argument("--yes", action="store_true", help="confirm installation or undo")
    p.add_argument("--expected", help=argparse.SUPPRESS)
    p.add_argument("--revision", help=argparse.SUPPRESS)
    p.add_argument("--offline", action="store_true", help="install only from complete, verified downloads")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_updates)

    p = sub.add_parser("plugins", help="list, install, update or remove a reviewed plugin")
    p.add_argument("action", nargs="?", choices=["list", "install", "update", "remove"], default="list")
    p.add_argument("id", nargs="?", help="full plugin id from the offline list")
    p.add_argument("--yes", action="store_true", help="confirm a change to this computer")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_plugins)

    p = sub.add_parser("tools", help="install or inspect tools (best lists all missing first choices)")
    p.add_argument("action", choices=["install", "status"])
    p.add_argument(
        "tool",
        nargs="?",
        default="hyperframes",
        choices=["hyperframes", "lumen", "deepfilternet", "best"],
        help="default: hyperframes",
    )
    p.add_argument("--force", action="store_true", help="install: reinstall even when the pinned install is complete")
    p.add_argument("--setup-runtime", action="append", help=argparse.SUPPRESS)
    p.add_argument(
        "--yes",
        action="store_true",
        help="install without asking, including a private Node if needed",
    )
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_tools)

    p = sub.add_parser(
        "skills",
        help="the bundled agent skills: list them, or install (copy) them into an agent's skills folder; vendored skills "
        "only when named, with their LICENSE; never overwrites without --force",
    )
    skill_commands = p.add_subparsers(dest="action", required=True)
    q = skill_commands.add_parser("list", help="first-party skills (name and description), then the vendored ones")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_skills)
    q = skill_commands.add_parser("install", help="copy skill folders (default: every first-party skill)")
    q.add_argument("names", nargs="*", metavar="NAME", help="a skill, or a vendored set (all its skills)")
    q.add_argument(
        "--agent",
        choices=["claude", "codex", "cursor", "gemini"],
        default="claude",
        help="default folder: ~/.claude/skills, ~/.codex/skills, ~/.cursor/skills or ~/.gemini/skills",
    )
    q.add_argument("--dest", help="install into this folder instead of the agent's")
    q.add_argument("--force", action="store_true", help="replace a skill folder that is already there")
    q.add_argument("--dry-run", action="store_true", help="print what would be copied; copy nothing")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_skills)

    p = sub.add_parser("publish", help="upload the passed master (private by default; privacy read back)")
    p.add_argument("take")
    common(p)
    p.add_argument("--out")
    p.add_argument("--privacy", choices=["private", "unlisted", "public"])
    p.add_argument("--confirm-public", action="store_true", help="required for a public upload")
    p.add_argument("--short", type=int, help="upload short N instead of the master")
    p.add_argument("--dry-run", action="store_true", help="print the request body, upload nothing")
    p.set_defaults(fn=cmd_publish)

    p = sub.add_parser(
        "review", help="write out/review/: contact sheet, a filmstrip + waveform at each cut, gate table, transcript"
    )
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--frames", type=int, default=8, help="frames per cut strip (default 8)")
    p.set_defaults(fn=cmd_review)

    p = sub.add_parser(
        "signoff", help="sign off cut, look, then package for the current stage keys (the render gate), or show status"
    )
    p.add_argument("action", choices=["cut", "look", "package", "status"])
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--note", help="free text kept with the sign-off")
    p.add_argument("--sample", help="what was reviewed (look: the sample of pieces judged at full quality)")
    p.set_defaults(fn=cmd_signoff)

    p = sub.add_parser(
        "keep",
        help="keep choices from a finished video for the next one: asks per choice you made while editing; --json lists them",
    )
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--always", action="append", metavar="KEYS", help="write these keys into the taste (comma-separated)")
    p.add_argument("--video", action="append", metavar="KEYS", help="these keys were for this video only")
    p.add_argument("--again", action="append", metavar="KEYS", help="ask about these keys again after the next video")
    p.add_argument("--as", dest="as_name", metavar="NAME", help="write into a new taste of this name, built on this one")
    p.add_argument("--rev", help="the rev the choices were listed with; other choices by now are refused")
    p.add_argument("--close", action="store_true", help="close the question for this video; nothing is saved")
    p.add_argument("--picture", action="store_true", help="when listing: also write one scene before and after as pictures")
    p.set_defaults(fn=cmd_keep)

    p = sub.add_parser(
        "review-pack",
        help="write work/draft/review.json + review.md: cuts, chapters, captions, graphics, overlays with stable decision ids",
    )
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--dest", help="folder for review.json and review.md (default <run>/work/draft)")
    p.set_defaults(fn=cmd_review_pack)

    p = sub.add_parser(
        "style-match",
        help="score a run against the taste's style.targets (cuts per minute, zooms, B-roll, captions ...): each "
        "target measured on the review pack, the keys that move it, 0-100 overall",
    )
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--compare", help="a second run folder of the same take: report run-to-run stability (scores within 5)")
    p.add_argument(
        "--look",
        action="store_true",
        help="also hold the finished video against the look its taste was made from, part by part",
    )
    p.set_defaults(fn=cmd_style_match)

    p = sub.add_parser(
        "feedback",
        help="apply <take>/feedback.json (approve / reject / change by decision id) to edits.json, each change with its "
        "id; a decision changed since review is a conflict: exit 0, listed in data.conflicts (check it). save --file "
        "checks a feedback document and writes it; show prints the current one; parse --text turns a typed direction "
        "about a decision (--id) or the playhead (--at) into a proposed change; it writes no feedback or edits, "
        "only the review pack it reads (--propose hands what it does not understand to the taste's language model; "
        "without one it says it was not applied)",
    )
    p.add_argument("action", choices=["apply", "save", "show", "parse"])
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--file", help="save: the feedback JSON to check and write as <take>/feedback.json (- reads stdin)")
    p.add_argument("--force", action="store_true", help="apply decisions whose rev changed since they were reviewed")
    p.add_argument("--dry-run", action="store_true", help="report what would change, write nothing")
    p.add_argument("--propose", action="store_true", help="ask the LLM port for proposals from notes and text (never applied)")
    p.add_argument("--text", help="parse: the direction in plain words, e.g. 'hold the map two seconds longer'")
    p.add_argument("--at", type=float, help="parse: the playhead, output seconds (what 'this' is when nothing is selected)")
    p.add_argument("--id", help="parse: the selected decision id (what 'this' is)")
    p.add_argument(
        "--draft", action="store_true", help="apply: then render the v2 review proxy (work/draft/draft.mp4) in the same call"
    )
    p.add_argument("--height", type=int, choices=[480, 720], help="--draft: proxy height (default 480)")
    p.set_defaults(fn=cmd_feedback)

    p = sub.add_parser(
        "thread",
        help="steer the edit in plain words: say --text applies a message as feedback (a direction, else a note at --at) "
        "and records it and the answer in <take>/thread.json; show prints the thread. It never runs or signs off: "
        "data.next is the run that re-renders, its cache keeps every stage before data.rerun_from",
    )
    p.add_argument("action", choices=["say", "show"])
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--text", help="say: the message in plain words, e.g. 'remove this' or 'the music is too loud'")
    p.add_argument("--at", type=float, help="say: the playhead, output seconds (what 'this' is when nothing is selected)")
    p.add_argument("--id", help="say: the selected decision id (what 'this' is)")
    p.add_argument("--propose", action="store_true", help="say: hand what the rules do not read to the taste's language model")
    p.set_defaults(fn=cmd_thread)

    p = sub.add_parser(
        "version",
        help="kept copies of out/ and edits.json in <run>/versions/<n>: list, compare two, or revert to one. "
        "RUSHES_VERSION_LIMIT defaults to 10 copies (0 keeps all). Add .pinned inside a copy to keep it.",
    )
    p.add_argument("action", choices=["list", "compare", "revert"])
    p.add_argument("take")
    p.add_argument("n", nargs="*", type=int, help="compare: two version numbers; revert: one")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.set_defaults(fn=cmd_version)

    p = sub.add_parser(
        "edits",
        help="the history of every edit of a take: list, undo (the last change, or one by its id), redo, back (to a change, "
        "a named version or `start`), name a version, compare two, forget a name, shorts (the sentences in the order of the "
        "finished video; choose the Shorts by first and last sentence), or table (what each edit makes again)",
    )
    p.add_argument("action", choices=["list", "undo", "redo", "back", "name", "compare", "forget", "shorts", "table"])
    p.add_argument("take", nargs="?", help="the take folder (not for table)")
    p.add_argument(
        "what",
        nargs="*",
        help="an id from list (its first characters are enough), `start`, or the new name; "
        "shorts: FROM-TO for each Short, or `auto`",
    )
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    which = p.add_mutually_exclusive_group()
    which.add_argument("--together", action="store_true", help="undo: also undo the later changes that need it")
    which.add_argument("--only", action="store_true", help="undo: just this change; every later one stays as it is")
    p.add_argument("--dry-run", action="store_true", help="only say what would change and what would be made again")
    p.add_argument("--markdown", action="store_true", help="table: as docs/reference/edits.md")
    p.set_defaults(fn=cmd_edits)

    p = sub.add_parser(
        "project",
        help="a take's projects (run folders): list, rename, delete to the trash, restore, empty the trash, hide the take's "
        "card; new and example make a take folder, add copies recordings into it, overview lists a folder of takes, show "
        "says where a project stands and why it stopped; private: Rushes asks nobody on the internet for footage for it",
    )
    p.add_argument(
        "action",
        choices=[
            "list",
            "overview",
            "new",
            "example",
            "add",
            "show",
            "rename",
            "delete",
            "restore",
            "trash",
            "hide",
            "unhide",
            "hidden",
            "private",
        ],
    )
    p.add_argument("take", help="the take folder (trash, overview: a folder of takes)")
    p.add_argument(
        "--file",
        action="append",
        default=[],
        help="add: a recording, or a table of numbers (.csv, .tsv), to copy into the take (repeatable)",
    )
    p.add_argument(
        "--taste",
        "--profile",
        "-p",
        dest="profile",
        metavar="TASTE",
        action="append",
        default=[],
        help="the project's taste (repeatable for delete)",
    )
    p.add_argument("--name", help="rename: the new name (wins over the video's title)")
    p.add_argument("--clear", action="store_true", help="rename: drop the manual name; private: take the mark off")
    p.add_argument("--all", action="store_true", help="delete: every project of the take")
    p.add_argument("--dry-run", action="store_true", help="delete: only report what would go and the space it frees")
    p.add_argument("--permanent", action="store_true", help="delete: remove now, no trash and no undo")
    p.add_argument("--hide", action="store_true", help="delete: also remove the take's card from the project list")
    p.add_argument("--id", help="restore: the trash id (from `rushes project trash`)")
    p.add_argument("--empty", action="store_true", help="trash: delete entries older than --days")
    p.add_argument("--days", type=float, default=7.0, help="trash --empty: age in days (default 7; 0 = everything)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(fn=cmd_project)

    p = sub.add_parser("cache", help="the range cache of heavy engines, or one take's working files: info, or gc")
    p.add_argument("action", choices=["info", "gc"])
    p.add_argument("take", nargs="?", help="a take folder: its projects' work/scratch and work/ranges instead of the range cache")
    common(p)
    p.add_argument("--out", help="with a take: this output folder only (default: every project of the take)")
    p.add_argument("--dry-run", action="store_true", help="gc of a take: only list what would go and the space it frees")
    p.add_argument(
        "--max-gb",
        type=float,
        help="size cap in GB (default: the taste's cache.range_max_gb; with a take 0, and what is in use always stays)",
    )
    p.set_defaults(fn=cmd_cache)

    p = sub.add_parser(
        "bench",
        help="benchmark every engine and backend of a stage on a clip (matte: speed, memory, stability, halo), "
        "or structured LLM calls over finished runs (llm: share valid on the first try per tier)",
    )
    p.add_argument("stage", choices=["matte", "llm"])
    p.add_argument("--runs", nargs="+", help="llm: run folders whose plan/package records are read")
    p.add_argument("--clip", help="the benchmark clip (default with --utilization: a synthetic 1080p clip)")
    p.add_argument("--engines", nargs="+", help="engine ids, optionally with params: matte/birefnet:model=portrait")
    p.add_argument("--backend", action="append", help="only this backend (repeatable; remote:cuda = the remote worker's)")
    p.add_argument("--no-remote", action="store_true", help="ignore RUSHES_REMOTE_URL: local backends only")
    p.add_argument("--start", type=float, default=0.0, help="first second of the sub-range (default 0)")
    p.add_argument("--seconds", type=float, help="length of the sub-range (default: to the end)")
    p.add_argument("--out", help="output folder for bench-<stage>.json and the alphas (default ./bench-out)")
    p.add_argument("--seed-mask", help="first-frame subject mask (greyscale image) for engines that take one")
    p.add_argument("--sheet", help="also write a labelled side-by-side JPEG of crops from one frame")
    p.add_argument("--frame", type=int, help="sheet: source frame index (default: the middle of the range)")
    p.add_argument("--crop", action="append", help="sheet: name=x,y,w,h as fractions of the frame (repeatable)")
    p.add_argument("--utilization", action="store_true", help="record utilization and fail rows below the CPU/GPU target")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(fn=cmd_bench)

    p = sub.add_parser("export", help="a layered timeline for an NLE (every decision on its own track) as a zip with the media")
    p.add_argument("take")
    common(p)
    p.add_argument("--format", required=True, choices=["premiere", "resolve", "fcp", "kdenlive"], help="the NLE to open it in")
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--zip", help="where to write the zip (default <run>/out/timeline-<format>.zip)")
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("qa", help="the QA verdict of a take's run (out/qa.json): pass, failed and warned gates")
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.set_defaults(fn=cmd_qa)

    p = sub.add_parser(
        "look",
        help="frames as small pictures in work/looks/: of the finished video, a draft, a vertical cut, an older version, a "
        "recording or the storyboard, and the thumbnails; without --at one sheet of the whole video",
    )
    p.add_argument("take")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument(
        "--of",
        choices=["video", "draft", "storyboard", "recording", "thumbnails", "vertical"],
        help="what to look at (default: the finished video, or the draft while there is none)",
    )
    p.add_argument("--at", type=float, action="append", metavar="SECONDS", help="a time in it (repeatable, at most 12)")
    p.add_argument("--part", help="storyboard: the part's number or id; shows each of its pictures")
    p.add_argument("--file", help="recording: its file name in the take folder")
    p.add_argument("--version", type=int, metavar="N", help="video: a kept version (rushes version list)")
    p.add_argument("--frames", type=int, help="how many frames the sheet has (default 12, at most 24)")
    p.set_defaults(fn=cmd_look)

    p = sub.add_parser(
        "log",
        help="footage log of a folder of rushes (_rushes/log/log.md: per clip length, speech, pauses, repeated attempts, "
        "shake, tilt, probable mishearings, first and last line); --find searches its words",
    )
    p.add_argument("folder")
    common(p)
    search = p.add_mutually_exclusive_group()
    search.add_argument("--shot", metavar="DESCRIPTION", help="rank footage by a visual description using local SigLIP 2")
    search.add_argument("--find", metavar="PHRASE", help="where a spoken phrase is: clip and time range, from the last log")
    p.add_argument("--limit", type=int, default=10, help="--find or --shot: at most this many hits (default 10)")
    p.set_defaults(fn=cmd_log)

    p = sub.add_parser(
        "storyboard",
        help="the video as a storyboard before anything is rendered: what is heard, seen and why, beat by beat "
        "(make: read the recordings and propose one; show: print the last one; view: the storyboard with every change, where "
        "each picture lands, and what waits for an answer; edit: change it, --do takes the changes; approve: the edit "
        "follows it from now on; withdraw: take the approval back; page: open a web page and print its lines, to show it with "
        "edit)",
    )
    p.add_argument("action", choices=["make", "show", "view", "edit", "approve", "withdraw", "page"])
    p.add_argument("take", help="folder with the recordings: videos, sounds and pictures")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--sketch", action="store_true", help="make: rules only, no model (order and cuts, no reasons)")
    p.add_argument(
        "--ask", action="store_true", help="make: hands-on from here; nothing heavy starts in this project before the approval"
    )
    p.add_argument(
        "--do",
        metavar="JSON",
        help='edit: the changes as a JSON list, all or none, such as \'[{"do": "end_at", "part": 3, "word": "the wall"}]\' (- reads '
        "stdin; every change: docs/reference/storyboard-changes.md)",
    )
    p.add_argument(
        "--seen", metavar="VERSION", help="approve: only this version (from view); a storyboard changed since is refused"
    )
    p.add_argument("--address", metavar="URL", help="page: the address of a public web page")
    p.add_argument("--look", choices=["dark", "light"], default="dark", help="page: the page's dark or light look (default dark)")
    p.add_argument("--screenshot", metavar="FILE", help="page: a screenshot of your own, for a page Rushes cannot open")
    p.add_argument("--fresh", action="store_true", help="page: open it again, not the one kept today")
    p.add_argument("--no-improve", action="store_true", help="make: stop after the first proposal, without the self-check")
    p.add_argument(
        "--events",
        metavar="TARGET",
        help="make: stream each step and each better storyboard as JSON lines: - (stdout, envelope last), fd:N or a file path",
    )
    p.set_defaults(fn=cmd_storyboard)

    p = sub.add_parser(
        "footage",
        help="free footage for a part of the storyboard, from public libraries (words: what to search with, asks nobody; find: "
        "ask the libraries, only the words are sent; preview: save a small picture and show its link; use: bring one in "
        "with its source and show it on the part; list: what was found for this take and where it is from)",
    )
    p.add_argument("action", choices=["words", "find", "preview", "use", "list"])
    p.add_argument("take", help="folder with the recordings")
    common(p)
    p.add_argument("--out", help="run folder (default <take>/_rushes/<profile>)")
    p.add_argument("--part", help="the part of the storyboard: its number or id")
    p.add_argument("--words", help="find: search with these words (default: from what is said in the part)")
    p.add_argument("--kind", choices=["video", "photo"], default="video", help="find: videos (default) or photos")
    p.add_argument("--id", help="preview or use: the id of a result of find")
    p.add_argument("--start", type=float, help="use: the second of the clip to start at (default: the best stretch)")
    p.add_argument("--seconds", type=float, help="use: how long it shows (default: to the end of the part)")
    p.add_argument("--word", help="use: the word of the part it starts on (default: the start of the part)")
    p.set_defaults(fn=cmd_footage)

    p = sub.add_parser("mcp", help="serve the Rushes tools to an agent program over MCP on stdio (needs rushes[agent])")
    p.add_argument("--list", action="store_true", help="print the tool table instead of serving")
    p.add_argument("--root", help="session folder: every path argument must be inside it (default: the current folder)")
    p.add_argument(
        "--sign-off",
        choices=["own", "all", "none"],
        default="own",
        help="which storyboards and sign-offs the agent may approve: of the projects it started itself (own, the default), "
        "also of yours (all), or none: you look, and the final video waits for you",
    )
    p.add_argument(
        "--pictures",
        action="store_true",
        help="let the agent program see frames (rushes_look); its model is usually hosted. Each frame is read for private "
        "text first, which needs rushes[ocr]",
    )
    p.add_argument(
        "--shared-tastes",
        "--shared-styles",
        dest="shared_styles",
        action="store_true",
        help="let the agent program install shared tastes (rushes_style_get)",
    )
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_mcp)

    p = sub.add_parser("agent", help="run your own logged-in agent CLI with the Rushes tools")
    p.add_argument("--prompt", required=True, help="what to ask the agent")
    p.add_argument("--adapter", help="claude-code (default; or RUSHES_AGENT), codex or fake")
    p.add_argument(
        "--max-turns",
        type=int,
        default=8,
        help="turn limit passed to the agent (default 8); codex has no turn limit, so only --timeout bounds it",
    )
    p.add_argument("--timeout", type=float, default=3600.0, help="stop the session after this many seconds (default 3600)")
    p.add_argument("--model", help="model name passed to the agent program")
    p.add_argument("--cwd", help="working folder of the session (default: the current folder)")
    p.add_argument("--script", help="fake adapter: a JSON list of [tool, arguments] calls to play")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_agent)

    p = sub.add_parser(
        "serve", help="local API and web UI for a folder of takes: 127.0.0.1 (or a private LAN address), session token"
    )
    p.add_argument("--root", default=".", help="folder whose subfolders are takes (default: the current folder)")
    p.add_argument("--host", default="127.0.0.1", help="bind address: loopback (default) or a private LAN address")
    p.add_argument("--port", type=int, default=0, help="port (default 0: a free one)")
    p.add_argument("--new-token", action="store_true", help="replace this root's saved server token")
    p.add_argument("--open", action="store_true", help="open the default browser on the tokenised URL")
    p.add_argument("--ui", help="folder of the built web UI (default: the packaged one, else a placeholder page)")
    p.add_argument(
        "--taste-path",
        "--profile-path",
        dest="profile_path",
        metavar="DIR",
        action="append",
        default=[],
        help="another folder of tastes (repeatable)",
    )
    p.add_argument(
        "--runner",
        metavar="COMMAND",
        help="start this command instead of rushes for every edit, with the same arguments, for example to queue it on another "
        "computer; it reports as rushes run --json --events does",
    )
    p.add_argument(
        "--no-account",
        action="store_true",
        help="a server others reach through a proxy: nobody signs in, rates or publishes in the studio",
    )
    p.add_argument(
        "--supervised",
        type=int,
        metavar="API",
        help="for a program that runs the server, such as the desktop app, and speaks this serve API version: a token for "
        "this launch only, and the server stops when its standard input closes",
    )
    p.add_argument("--json", action="store_true", help="errors as a JSON envelope (the ready line is always JSON)")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("contract", help="the JSON contract: commands, flags, error kinds, exit codes")
    p.add_argument("--json", action="store_true")
    p.add_argument("--markdown", action="store_true", help="the contract as the docs/reference/cli.md page")
    p.set_defaults(fn=cmd_contract)
    return ap


def _start(args: argparse.Namespace) -> int:
    """Run the command. Every folder it was given is cleared of links that lead out of its ``_rushes`` first, here for all
    commands: a new one cannot forget it. ``--root`` is left to the server, which does it for each take it opens."""
    from .cache import leads_out, remove_links_out, skipped_take  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    skipped: list[str] = []  # `_out` hands them on
    for key, value in vars(args).items():
        for given in value if isinstance(value, list) else [value]:
            if key == "root" or not isinstance(given, str | Path) or not str(given):
                continue
            folder = Path(os.path.abspath(given))
            if os.path.isdir(folder):  # False for a text that is no path at all
                remove_links_out(folder / "_rushes")
                try:
                    names = sorted(os.listdir(folder))
                except OSError:  # not to be read: the command says it
                    names = []
                for name in names:  # a folder of takes: one that is refused, or not ours to read, does not stop the others
                    if not os.path.lexists(os.path.join(folder, name, "_rushes")):
                        continue
                    take = folder / name
                    try:
                        if leads_out(take / "_rushes"):
                            skipped.append(skipped_take(take))
                            log(skipped[-1])
                        else:
                            remove_links_out(take / "_rushes")
                    except OSError as e:
                        log(f"{take.name}: its _rushes folder cannot be checked ({type(e).__name__})")
            for d in (folder, folder.parent):  # a run folder, or a file to write in one
                remove_links_out(d)
    args.skipped = skipped
    return int(args.fn(args) or 0)


def main(argv: list[str] | None = None) -> int:
    from . import engine_use  # noqa: PLC0415
    from .util import utf8_output  # noqa: PLC0415

    utf8_output()
    engine_use.hold()
    raw = list(sys.argv[1:] if argv is None else argv)
    _Parser.json_mode = "--json" in raw or _events_on_stdout(raw)  # --events -: stdout is JSON lines only
    args = None
    try:
        args = build_parser().parse_args(raw)
        return _start(args)
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001
        err = _as_error(e, args)
    if _Parser.json_mode:
        return emit(envelope(_command(args) if args else _argv_command(raw), False, {}, err), compact=_events_on_stdout(raw))
    prefix = {"profile_invalid": "taste error: ", "publish_refused": "publish refused: "}.get(err.kind, "")
    print(prefix + err.message, file=sys.stderr)
    ffmpeg_missing = err.kind == "missing_tool" and err.fix == firstaid.ffmpeg_step()
    disk = err.envelope_kind == "stage_failed" or "read-only disk" in err.message  # what to do now
    if err.fix and (ffmpeg_missing or disk):
        print(f"fix: {err.fix}", file=sys.stderr)
    return EXIT[err.envelope_kind]


def _read_bounded(name: str, limit: int) -> bytes:
    """``name`` (``-``: stdin) read whole, refused once it is known to pass ``limit`` bytes: a regular file by its
    size before reading, any stream by reading at most ``limit + 1`` bytes."""
    too_big = RushesError("usage", f"{name} is too large (over {limit} bytes)", fix="keep feedback to ids, votes and short notes")
    try:
        if name == "-":
            raw = sys.stdin.buffer.read(limit + 1)
        else:
            with open(name, "rb") as f:
                st = os.fstat(f.fileno())
                if stat.S_ISREG(st.st_mode) and st.st_size > limit:
                    raise too_big
                raw = f.read(limit + 1)
    except OSError as e:
        raise RushesError("usage", f"cannot read {name} ({e.strerror})", fix="pass a readable JSON file") from None
    if len(raw) > limit:
        raise too_big
    return raw


def _as_error(e: BaseException, args: argparse.Namespace | None = None) -> RushesError:
    if isinstance(e, ProfileError):
        return RushesError("profile_invalid", str(e), fix=e.fix, file=e.file)
    if isinstance(e, RushesError):
        return e
    if isinstance(e, KeyboardInterrupt):
        return RushesError("interrupted", "interrupted (Ctrl-C)", fix="re-run the command")
    if isinstance(e, FolderInUse):
        return RushesError("locked", e.said, fix=e.fix)
    if missing := firstaid.missing_program(e):
        return missing
    place = getattr(args, "out", None) or getattr(args, "take", None)  # where a command writes
    if (storage := storage_error(e, place if isinstance(place, (str, Path)) else None)) is not None:
        return storage
    traceback.print_exception(e, file=sys.stderr)
    return RushesError("internal", str(e), fix="re-run without --json to see the traceback, or report a bug")


def call(argv: list[str]) -> tuple[dict, int]:
    """Run ``rushes <argv> --json`` in this process and return the envelope it would print and its exit code. The
    local API (``rushes serve``) answers through this, so its JSON is the CLI's JSON by construction."""
    from .contract import CAPTURE  # noqa: PLC0415

    raw = [*argv, "--json"] if "--json" not in argv else list(argv)
    _Parser.json_mode = True
    sink: list[dict] = []
    token = CAPTURE.set(sink)
    args = None
    try:
        try:
            args = build_parser().parse_args(raw)
            rc = _start(args)
        except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001
            rc = emit(envelope(_command(args) if args else _argv_command(raw), False, {}, _as_error(e, args)))
        if not sink:
            rc = emit(envelope(_argv_command(raw), False, {}, RushesError("internal", "the command printed no envelope")))
        return sink[-1], rc
    finally:
        CAPTURE.reset(token)


def _argv_command(raw: list[str]) -> str:
    words = [a for a in raw if not a.startswith("-")]
    command = words[0] if words else "rushes"
    return "profile" if command == "taste" else command
