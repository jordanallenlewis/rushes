"""The stage runner.

Stages are listed in layers, most fundamental first (the display order, and the order of ``rushes run --serial``):

  1 source   ingest -> analyze (face track, screen activity)
  2 words    transcribe -> retakes -> plan -> cut (EDL, validated)
  3 safety   scan (secrets / personal data on what is kept) before any pixels are finished
  4 picture  picture -> broll -> cards -> layout -> audio -> moves -> matte -> skin -> bokeh -> camoverlay -> graphics -> chapterstrip -> scenes -> captions -> sfx -> render (the master)
  5 gate     qa (deterministic gates on the master)
  6 derived  package -> thumbnails -> shorts        (publish is a separate, explicit command)

Each stage is cached on a key made of: its code, the files it reads, and exactly the profile keys it reads. Edit one
profile key and re-run: only the stages that read it (and the stages whose inputs they change) run again.

The order they run in is not this list: it is the stage graph derived from what each stage declares it reads
(``needs``) and writes (``outputs`` + ``writes``), executed by ``rushes.sched`` with every stage starting as soon as
its inputs exist, on the lane its placement picks (ADR 0020). Package, thumbnails and shorts are prepared beside the
master; qa still fails the run and ``rushes publish`` still refuses a master that failed it.
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import functools
import hashlib
import importlib
import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import lease, overlays, procs
from .artifacts import chosen_shorts, read_artifact, stale_reason, validation_on, write_artifact
from .cache import RunLock, hashes_memo, read_text_shared, rush_hashes, stage_key
from .contract import RushesError
from .events import Events
from .profiles import Profile
from .skill_guides import one_look
from .util import fhash, jload, jsave, log, now, restore_replaced, stderr_of

if TYPE_CHECKING:
    from .engines import Engines

HEARTBEAT_S = float(os.environ.get("RUSHES_HEARTBEAT_S") or "30.0")

STAGE_NAMES = [
    "ingest",
    "analyze",
    "transcribe",
    "retakes",
    "plan",
    "cut",
    "scan",
    "picture",
    "broll",
    "cards",
    "layout",
    "audio",
    "moves",
    "matte",
    "skin",
    "bokeh",
    "camoverlay",
    "graphics",
    "chapterstrip",
    "scenes",
    "spokentype",
    "captions",
    "sfx",
    "render",
    "qa",
    "package",
    "thumbnails",
    "shorts",
]
LAYERS = {
    "ingest": "source",
    "analyze": "source",
    "transcribe": "words",
    "retakes": "words",
    "plan": "words",
    "cut": "words",
    "scan": "safety",
    "picture": "picture",
    "broll": "picture",
    "cards": "picture",
    "layout": "picture",
    "audio": "picture",
    "matte": "picture",
    "skin": "picture",
    "bokeh": "picture",
    "moves": "picture",
    "camoverlay": "picture",
    "graphics": "picture",
    "chapterstrip": "picture",
    "scenes": "picture",
    "spokentype": "picture",
    "captions": "picture",
    "sfx": "picture",
    "render": "picture",
    "qa": "gate",
    "package": "derived",
    "thumbnails": "derived",
    "shorts": "derived",
}
MODULES = {
    "ingest": "ingest",
    "analyze": "analyze",
    "transcribe": "transcribe",
    "retakes": "retakes",
    "plan": "plan",
    "cut": "cut",
    "scan": "scan",
    "picture": "picture",
    "broll": "broll",
    "cards": "cards",
    "layout": "layout",
    "audio": "audio",
    "matte": "matte",
    "skin": "skin",
    "bokeh": "bokeh",
    "moves": "moves",
    "camoverlay": "camoverlay",
    "graphics": "graphics",
    "chapterstrip": "chapterstrip",
    "scenes": "scenes",
    "spokentype": "spokentype",
    "captions": "captions",
    "sfx": "sfx",
    "render": "render",
    "qa": "qa",
    "package": "package",
    "thumbnails": "thumbnails",
    "shorts": "shorts",
}


# Pixel-changing stages that can write the mezzanine, in layer order (DESIGN 6 question 7, ADR 0006). The last enabled
# one writes work/mezz/<piece>.mkv for every piece it processes and the manifest work/mezz.json (``rushes.mezzanine``) (skin alone -> skin; skin + bokeh -> bokeh composites the
# retouched subject over the blurred plate). Matte writes alpha only; camoverlay and graphics write alpha overlay clips
# registered in work/overlays/<stage>.json, never the mezzanine. A new pixel-changing stage is added here at its layer position.
MEZZANINE_STAGES: list[str] = ["skin", "bokeh"]
MEZZ_DIR = "mezz"


def mezzanine_writer(ctx: "Ctx") -> str | None:
    """The stage that writes the mezzanine for this profile: the last enabled one of MEZZANINE_STAGES, else None.

    Enabled means ``<stage>.enabled = true`` and not listed in ``stages.skip`` (bokeh also needs the matte). None means
    the render fast path."""
    skip = set(ctx.p("stages.skip") or [])
    on = [n for n in MEZZANINE_STAGES if n not in skip and bool(ctx.p(f"{n}.enabled", False))]
    if "bokeh" in on and ("matte" in skip or not ctx.p("matte.enabled", False)):
        on.remove("bokeh")  # bokeh without a matte passes everything through: it never owns the mezzanine
    return on[-1] if on else None


def writes_mezzanine(ctx: "Ctx", stage_name: str) -> bool:
    """True when ``stage_name`` must write work/mezz/<piece>.mkv (it is the last enabled pixel-changing stage)."""
    return mezzanine_writer(ctx) == stage_name


def mezzanine_path(ctx: "Ctx", k: int) -> Path:
    """work/mezz/<piece>.mkv for piece index ``k`` of the EDL: exactly f1 - f0 frames at the output rate (written
    through ``rushes.mezzanine.write_piece``, listed in work/mezz.json)."""
    from .mezzanine import piece_path  # noqa: PLC0415

    return piece_path(ctx, k)


MEZZANINE_KEYS = ["stages.skip", "matte.enabled", *(f"{n}.enabled" for n in MEZZANINE_STAGES)]


# One lock for every read-modify-write of state.json: stages run at once (ADR 0020).
STATE_LOCK = threading.RLock()
_PREPARE = threading.Lock()  # what the steps after the cut need is fetched and chosen once (``_prepared``)
# An internal stage error keeps the innermost frames of its traceback (where it was raised, inside an engine or a
# library), not the outermost ones, which only show how the pipeline reached the stage.
_TRACEBACK_FRAMES = 16
_RUNNING = threading.local()  # .stage: the stage the calling thread runs (the access recorder in the tests reads it)
SCHEDULE_FILE = "schedule.json"  # work/schedule.json: the live lanes of a run (rushes.schedule/1)


def running_stage() -> str | None:
    """The stage the calling thread is running, or None."""
    return getattr(_RUNNING, "stage", None)


@contextmanager
def as_runner() -> Iterator[None]:
    """The runner's own work between two parts of a stage (copying earlier results): no access of that stage."""
    before, _RUNNING.stage = running_stage(), None
    try:
        yield
    finally:
        _RUNNING.stage = before


def _utilization_call(ctx: "Ctx", recorder: Any, method: str, *args: Any) -> tuple[bool, Any]:
    """Call optional run diagnostics fail-open; one warning disables every later recorder call for this run."""
    try:
        return True, getattr(recorder, method)(*args)
    except Exception as e:  # noqa: BLE001 - diagnostics must never fail production work
        with STATE_LOCK:
            warn = not ctx._shared.get("utilization_warning")
            ctx._shared["utilization_warning"] = True
        if warn:
            log(f"WARNING: utilization recording disabled after {method} failed ({type(e).__name__}: {e})")
        if ctx._shared.get("utilization_recorder") is recorder:
            ctx._shared.pop("utilization_recorder", None)
        try:
            disable = getattr(recorder, "disable", None)
            if callable(disable):
                disable()
        except Exception:  # noqa: BLE001 - the recorder is already known-bad
            pass
        return False, None


# A stage input in the take folder: the edits file people and agents write (``inputs=[..., TAKE_EDITS]``). A stage names
# the sections it reads (``edits=("captions",)``), and only those enter its key: a changed caption re-runs no cut
# (#850; ``rushes.edit_effects`` prints the table). "redact?" is only whether there is any.
TAKE_EDITS = "<take>/edits.json"
# Decisions that point at no media: an identical file means the same, whoever wrote it again, so their readers are keyed
# by the content. An index of media files (matte.json, camoverlay.json) is not here: it can come out the same over other
# pictures, and only its maker's key vouches for both (``_input_fps``).
CONTENT_KEYED = frozenset(f"work/{n}.json" for n in ("sentences", "flags", "plan", "salience", "edl"))


class StageFailed(RushesError):
    """A stage could not finish. ``kind`` and ``fix`` reach the JSON envelope."""

    def __init__(
        self,
        message: str,
        kind: str = "stage_failed",
        fix: str = "",
        *,
        title: str = "",
        detail: str = "",
        reportable: bool = False,
        failed_checks: list[dict] | None = None,
    ):
        super().__init__(kind, message, fix=fix)
        self.title = title
        self.detail = detail
        self.reportable = reportable
        self.failed_checks = failed_checks


_FAILURE_TASKS = {
    "ingest": "import the recording",
    "analyze": "check the picture",
    "transcribe": "write the transcript",
    "retakes": "check for retakes",
    "plan": "plan the edit",
    "cut": "finish the cut",
    "scan": "check for private information",
    "picture": "adjust the picture",
    "broll": "add the extra clips",
    "cards": "add the source cards",
    "layout": "arrange the video clips",
    "audio": "mix the sound",
    "moves": "add camera moves",
    "matte": "separate the subject from the background",
    "skin": "retouch the face",
    "bokeh": "blur the background",
    "camoverlay": "add the camera view",
    "graphics": "add the graphics",
    "chapterstrip": "add the chapter bar",
    "scenes": "draw the explainer scenes",
    "spokentype": "set the spoken words as large type",
    "captions": "add the captions",
    "sfx": "add sound effects",
    "render": "create the finished video",
    "qa": "finish checking the video",
    "package": "prepare the video description",
    "thumbnails": "create the thumbnails",
    "shorts": "create the short videos",
}


def failure_fields(stage: str, kind: str, error: RushesError | None = None) -> dict[str, Any]:
    failure = error if isinstance(error, StageFailed) else None
    task = _FAILURE_TASKS.get(stage, "finish the edit")
    title = (failure and failure.title) or f"Rushes could not {task}"
    detail = (failure and failure.detail) or {
        "missing_tool": "A tool needed for this edit is missing.",
        "engine_unavailable": "A tool needed for this edit is unavailable.",
        "usage": "Check the settings for this edit.",
        "gate_failed": "The result did not pass a quality check.",
        "internal": "An unexpected error interrupted the edit.",
    }.get(kind, "Rushes stopped before this part of the edit was ready.")
    fields = {"title": title, "detail": detail, "reportable": kind == "internal" or bool(failure and failure.reportable)}
    if failure and failure.failed_checks:
        fields["failed_checks"] = failure.failed_checks
    return fields


@dataclass
class Stage:
    name: str
    fn: Callable[["Ctx"], Any]
    reads: list[str]
    inputs: Callable[["Ctx"], list[Path]] | list[str]
    outputs: list[str]
    summary: str
    version: int = 1
    module_file: str = ""
    module: str = ""
    tool: str | None = None  # external program whose version is part of the key (e.g. "ffmpeg")
    engine: str | None = None  # engine family whose fingerprint is part of the key
    # the profile values as they enter the key, given the ones the stage reads: "auto" values resolved, so two settings
    # that resolve alike share a key (None: the values as they are)
    key_values: Callable[["Ctx", dict], dict] | None = None
    # ADR 0020: the run-folder artefacts the stage reads (globs allowed; a function of the profile for edges a setting
    # creates). None: the run-folder entries of a list ``inputs``. The stage graph is derived from these.
    needs: Callable[[Profile], list[str]] | list[str] | None = None
    writes: list[str] = field(default_factory=list)  # files and folders it may write besides ``outputs`` (globs)
    share: bool = False  # its result depends only on the take and its key: kept in the take-level store (ADR 0020)
    mem_gb: float = 1.0  # peak memory on this machine when it runs here without an engine (the scheduler's estimate)
    uses_engine: Callable[["Ctx"], bool] | None = None  # whether this run's settings use ``engine`` (None: always)
    idle: Callable[["Ctx"], Any] | None = None  # called when the stage does not run (cache hit, stages.skip)
    cpu_cost: int = 1  # relative weight when concurrently admitted stages divide the run's CPU budget
    edits: tuple[str, ...] = ()  # the sections of the take's edits.json it reads; "redact?": only whether there is any
    pins: list[str] = field(default_factory=list)  # other steps whose part of the approved storyboard it reads too

    def input_paths(self, ctx: "Ctx") -> list[Path]:
        pins = [p for n in (self.name, *self.pins) if (p := ctx.outdir / "work" / "pins" / f"{n}.json").is_file()]
        if callable(self.inputs):
            return [*self.inputs(ctx), *pins]
        own = [ctx.take / p.removeprefix("<take>/") if p.startswith("<take>/") else ctx.outdir / p for p in self.inputs]
        return own + pins

    def need_list(self, profile: Profile) -> list[str]:
        """The declared needs for ``profile`` (run-folder relative globs)."""
        if callable(self.needs):
            return list(self.needs(profile))
        if self.needs is not None:
            return list(self.needs)
        if callable(self.inputs):
            return []
        return [p for p in self.inputs if not p.startswith("<take>/")]

    @property
    def footprint(self) -> list[str]:
        """Everything the stage may write: its outputs and its declared ``writes``."""
        return [*self.outputs, *self.writes]


REGISTRY: dict[str, Stage] = {}
# the run a stage executes for: ``rushes.privacy`` checks every disclosure against it (a module-level variable here, so
# the privacy code is never part of every stage's code fingerprint)
RUN: contextvars.ContextVar["Ctx | None"] = contextvars.ContextVar("rushes_run", default=None)


def stage(
    name: str,
    reads: list[str],
    inputs: Callable | list[str],
    outputs: list[str],
    version: int = 1,
    tool: str | None = None,
    engine: str | None = None,
    key_values: Callable | None = None,
    needs: Callable | list[str] | None = None,
    writes: list[str] | None = None,
    share: bool = False,
    mem_gb: float = 1.0,
    uses_engine: Callable | None = None,
    idle: Callable | None = None,
    cpu_cost: int = 1,
    edits: tuple[str, ...] = (),
    pins: list[str] | None = None,
) -> Callable:
    def deco(fn: Callable) -> Callable:
        doc = (inspect.getdoc(fn) or "").splitlines()
        REGISTRY[name] = Stage(
            name,
            fn,
            reads,
            inputs,
            outputs,
            doc[0] if doc else "",
            version,
            inspect.getsourcefile(fn) or "",
            fn.__module__,
            tool,
            engine,
            key_values,
            needs=needs,
            writes=list(writes or []),
            share=share,
            mem_gb=mem_gb,
            uses_engine=uses_engine,
            idle=idle,
            cpu_cost=max(1, int(cpu_cost)),
            edits=tuple(edits),
            pins=list(pins or []),
        )
        return fn

    return deco


def load_stages() -> dict[str, Stage]:
    for m in MODULES.values():
        importlib.import_module(f"rushes.stages.{m}")
    return {n: REGISTRY[n] for n in STAGE_NAMES}


def stage_graph(profile: Profile, stages: dict[str, Stage] | None = None) -> dict[str, set[str]]:
    """``stage -> the stages it depends on``, derived from the declarations (ADR 0020): B depends on A when one of B's
    needs matches a file in A's footprint."""
    from .sched import derive_deps  # noqa: PLC0415

    stages = stages or load_stages()
    return derive_deps({n: st.need_list(profile) for n, st in stages.items()}, {n: st.footprint for n, st in stages.items()})


@dataclass
class Ctx:
    take: Path
    outdir: Path
    profile: Profile
    _caps: dict | None = None
    notes: list[str] = field(default_factory=list)
    state: dict = field(default_factory=lambda: {"stages": {}})  # this run's in-memory records, merged into state.json
    stage: str | None = None  # the stage running now
    failed: str | None = None  # the stage that failed in this run, or waits for its person (``run`` stops there)
    waits_for: str | None = None  # what a run that stopped for its person asks: cut, look, package or storyboard
    events: Events = field(default_factory=Events)  # progress event stream (``rushes.events``): ctx.events.progress(...)
    model_notices: set[str] = field(default_factory=set)  # this run's model notices and markers (cleared by _run)
    no_signoff: bool = False  # ``rushes run --no-signoff``: the render does not wait for sign-offs (``rushes.signoff``)
    apply_take_profile: bool = True  # historical consumers can use their recorded resolved profile without current edits
    retry_model: bool = False  # ``rushes run --retry-model``: steps that went without the local model are made again
    serial: bool = False  # ``rushes run --serial``: one stage at a time in STAGE_NAMES order (ADR 0020)
    _shared: dict = field(default_factory=dict, repr=False)  # what every stage's view of the run shares (caps)
    # called by the engine layer before an engine runs on a backend (``BoundEngine.attempt``): the runner re-admits the
    # stage on that backend's lane when it is not the one it was placed on (a remote worker's fallback, ADR 0020)
    on_backend: Callable[[Any, str], None] | None = field(default=None, repr=False)
    # ``park(why)``: a context manager the runner sets for a running stage that waits for something outside the run (a
    # GPU another run holds, ``rushes.lease``); the stage gives up its lane slot and memory claim meanwhile
    park: Callable[[str], contextlib.AbstractContextManager] | None = field(default=None, repr=False)
    # ``room_gb()``: the memory the run's other stages leave this one, set by the runner for a running stage
    room_gb: Callable[[], float] | None = field(default=None, repr=False)
    # ``claim_gb(gb)``: a running stage says what it takes now, when that is more than its placement claimed
    claim_gb: Callable[[float], None] | None = field(default=None, repr=False)
    # set while ``finished_key`` checks a finished stage's record: the engine that record names, for ``key_values``
    chosen_engine: str | None = field(default=None, repr=False)
    own: dict = field(default_factory=dict, repr=False)  # this video's own settings in force, as edits.json has them

    def __post_init__(self) -> None:
        """Per-take profile values (edits.json ``profile``, written by ``rushes feedback apply`` or by hand) are
        layered over the profile here, so every command on this take (run, status, signoff, review-pack) sees the same
        values and the stage keys follow them through the normal cache. The render size is then capped at the source's
        (``rushes.canvas``) the same way."""
        if not self.apply_take_profile:
            return
        f = Path(self.take) / "edits.json"
        try:  # an edit recorded while a run read the file, or cut short by a crash, reaches it here
            importlib.import_module(".edit_log", __package__).settle(self.take)
        except (OSError, RushesError) as e:
            log(f"edits: the history could not be read ({e}); edits.json is used as it is")
        self.profile = _open_edit().frozen(self.profile, self.outdir)  # an update changes no default inside an edit
        if f.exists():
            values = read_artifact(f, "edits").get("profile") or {}
            if values:
                from .profiles import with_take_values  # noqa: PLC0415

                self.profile = with_take_values(self.profile, values, "edits.json")
                self.own = own_values(self, {"profile": values})
        # no upscaling past the source (render.upscale). It only changes profile values, which the stage keys hold
        # already, so its code stays out of every stage's code fingerprint (imported by name, not statement).
        self.profile = importlib.import_module(".canvas", __package__).with_source_cap(self)

    @property
    def engines(self) -> "Engines":
        """``ctx.engines.select(family)``: profile picks the engine, licence gate applies, hardware picks the backend."""
        from .engines import Engines  # noqa: PLC0415

        return Engines(self)

    @property
    def work(self) -> Path:
        p = self.outdir / "work"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def out(self) -> Path:
        p = self.outdir / "out"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def w(self, name: str) -> Path:
        return self.work / name

    def o(self, name: str) -> Path:
        return self.out / name

    def p(self, key: str, default: Any = None) -> Any:
        value = self.profile.get(key, default)
        if key in ("hardware.accel", "hardware.remote") and self.stage:
            where = str(self.profile.get(f"hardware.where.{self.stage}", "auto") or "auto")
            if where != "auto":  # the device chosen for this stage (#93): every reader of the two keys follows it
                from .hardware import where_value  # noqa: PLC0415

                return where_value(key, where, value)
        return value

    def compute_threads(self) -> int:
        """This stage's scheduler share of the run's affinity/cgroup-capped CPU budget."""
        # Pool sizing changes throughput, not results, so keep its implementation outside stage code fingerprints.
        compute = importlib.import_module(".compute", __package__)
        host = compute.thread_count(self.p("hardware.threads", 0), reserve=self.p("hardware.reserve_cores", 1))
        return min(host, int(compute.share(default=host)))

    def memory_room_gb(self) -> float:
        """The memory this stage may take now, in GB: ``hardware.max_memory_gb`` less what the run gave to the stages
        beside it (they come and go, so a stage that starts work bit by bit asks again)."""
        if self.room_gb is not None:
            return self.room_gb()
        hardware = importlib.import_module(".hardware", __package__)  # like the threads: no part of a stage's result
        return hardware.max_memory_gb(self.p("hardware.max_memory_gb", 0))

    @contextmanager
    def stage_worker(self, children: Any = None) -> Iterator[None]:
        """Inside a thread this stage started: what it does counts as the stage's (events, file access), and the programs
        it starts belong to ``children`` (`rushes.procs.Group`)."""
        before, was = running_stage(), procs.current()
        _RUNNING.stage = self.stage
        if children is not None:
            children.bind()
        try:
            with self.events.stage_thread(self.stage):
                yield
        finally:
            _RUNNING.stage, procs._local.children = before, was

    def remote_utilization(self, worker: str, sample: dict) -> None:
        recorder = self._shared.get("utilization_recorder")
        if recorder is not None:
            _utilization_call(self, recorder, "remote_sample", worker, sample, self.stage)

    @property
    def caps(self) -> dict:
        if self._caps is None:
            with STATE_LOCK:  # detected once per run, shared by every stage's view
                if "caps" not in self._shared:
                    from .hardware import detect  # noqa: PLC0415

                    # hardware.encode picks the encoder apart from hardware.accel (ADR 0020): probe unless it says cpu
                    self._shared["caps"] = detect(
                        probe_encoders=self.p("hardware.encode", "auto") != "cpu",
                        accel=str(self.profile.get("hardware.accel", "auto")),  # the run's, not one stage's
                    )
            self._caps = self._shared["caps"]
        return self._caps

    def for_stage(self, name: str) -> "Ctx":
        """This run as stage ``name`` sees it: its own ``stage`` (overlay owner, engine records), everything else
        shared (profile, in-memory state, events, caps)."""
        c = copy.copy(self)
        c.stage = name
        return c

    def edits(self) -> dict:
        """Human/agent overrides in the take folder (edits.json, ``rushes.edits/2``: cut, keep, chapters, redact, overlays,
        thumbnail, shorts). v1 files are migrated; unknown fields and bad values are usage errors."""
        f = self.take / "edits.json"
        doc = read_artifact(f, "edits") if f.exists() else {}
        st = REGISTRY.get(self.stage or "")
        return _Declared(doc, st) if st and validation_on() else doc


class _Declared(dict):
    """The edits as one stage may read them where artifacts are validated (tests, CI): a section the stage does not
    declare is an error, because a change to it would not run the stage again."""

    def __init__(self, doc: dict, st: Stage):
        super().__init__(doc)
        self._stage = st

    def _known(self, key: object) -> None:
        if key != "schema" and not {key, f"{key}?"} & {*self._stage.edits}:
            raise RushesError(
                "internal",
                f"{self._stage.name} reads the edits section {key!r} without declaring it",
                fix="name it in the stage's edits=(...)",
            )

    def get(self, key: Any, default: Any = None) -> Any:
        self._known(key)
        return super().get(key, default)

    def __getitem__(self, key: Any) -> Any:
        self._known(key)
        return super().__getitem__(key)

    def __contains__(self, key: object) -> bool:
        self._known(key)
        return super().__contains__(key)


def _open_edit() -> Any:
    """``rushes.open_edit``, by name: what it knows of older versions is in no stage's code."""
    return importlib.import_module(".open_edit", __package__)


STATE_SCHEMA = "rushes.state/2"


@functools.lru_cache(maxsize=None)
def tool_fingerprint(tool: str | None) -> str | None:
    """First line of ``<tool> -version`` (``--version`` for others), once per process; None when a stage uses none."""
    if not tool:
        return None
    try:
        for flag in ("-version", "--version"):
            first = (stderr_of([tool, flag]) or "").strip().splitlines()
            out = first[0] if first else ""
            if out and "unrecognized" not in out.lower():
                return out
    except OSError:
        pass
    return f"{tool}: not found"


def stage_enabled(ctx: Ctx, st: Stage) -> bool:
    """False when the profile switches the stage off (``<stage>.enabled = false``); stages without the key are on, and so
    are Shorts that somebody chose."""
    return ctx.p(f"{st.name}.enabled", True) is not False or (st.name == "shorts" and bool(chosen_shorts(ctx.take)))


def _will_run(ctx: Ctx, st: Stage) -> bool:
    """``skin`` or ``bokeh`` is on; blur needs the cut-out, so not without `matte`."""
    on = stage_enabled(ctx, st) and st.name not in (ctx.p("stages.skip") or [])
    return on and (st.name != "bokeh" or bool(ctx.p("matte.enabled", False)))


def engine_in_use(ctx: Ctx, st: Stage) -> bool:
    """The stage has an engine family, is on, and this run's settings use the engine (transcribe: faster-whisper)."""
    return bool(st.engine) and stage_enabled(ctx, st) and (st.uses_engine is None or bool(st.uses_engine(ctx)))


def _engine_fp(ctx: Ctx, st: Stage) -> str | None:
    """The engine part of a stage key: None for a stage without an engine family, and for a disabled stage (it writes
    an empty record and runs no engine), so its key never selects an engine or asks a remote worker anything."""
    if not engine_in_use(ctx, st):
        return None
    try:
        bound = ctx.engines.select(st.engine, probe=True)  # never waits for (or fails on) a busy remote worker
        fp = bound.fingerprint()
        changed = bound.resolved_changes(ctx)  # "auto" values as resolved for the backend in front (remote included)
        return f"{fp}:{json.dumps(changed, sort_keys=True)}" if changed else fp
    except RushesError as e:
        return f"unavailable:{e.kind}"


def _engine_choice(ctx: Ctx, st: Stage) -> dict[str, Any] | None:
    """What ``_engine_fp`` decided from the devices in front, recorded as ``chosen`` when the stage is done: the engine,
    its backend (the kind of device), its backend material (precision) and the resolved ``"auto"`` params (model)."""
    from .engines.ports import PERFORMANCE_MATERIAL, engine_cache_material  # noqa: PLC0415

    if not engine_in_use(ctx, st):
        return None
    try:
        bound = ctx.engines.select(st.engine, probe=True)
        material = engine_cache_material(bound.engine, bound.backend)
        return {
            "engine": bound.manifest.id,
            "backend": bound.backend,
            "material": {k: v for k, v in material.items() if k not in PERFORMANCE_MATERIAL},
            "params": bound.resolved_changes(ctx),
        }
    except RushesError:
        return None


def finished_key(ctx: Ctx, st: Stage, record: dict, *, asked: bool = False) -> str | None:
    """The recorded key of a finished stage while its result still stands, else None. The devices in front decide
    ``"auto"`` values, so a key computed now changes when a worker comes or goes. Here the recorded choice
    (``_engine_choice``) stands in for them, and everything else is as it is now: engine version and weights, stage
    code, inputs, settings. Asks no worker anything. In an open edit the code may also be that of the Rushes that made
    the result, with the stage version of now (``rushes.open_edit``). ``asked``: by ``asked_key``, as in ``cache_key``."""
    chosen = record.get("chosen")
    if record.get("status") != "done" or not record.get("key"):
        return None
    view, fp = ctx, None
    if chosen:
        if not engine_in_use(ctx, st):
            return None
        from .engines import builtin_ports  # noqa: PLC0415
        from .engines.ports import material_fingerprint, port  # noqa: PLC0415

        builtin_ports()
        eng = port(st.engine or "").engines().get(chosen["engine"])
        if eng is None:
            return None
        material = {**chosen["material"], **getattr(eng, "code_material", {})}
        fp = material_fingerprint(eng.manifest, chosen["backend"], material)
        if chosen["params"]:
            fp = f"{fp}:{json.dumps(chosen['params'], sort_keys=True)}"
        view = ctx.for_stage(st.name)
        view.chosen_engine = chosen["engine"]
        if cache_key(view, st, fp) == record["key"]:
            return record["key"]
    # the key it was planned with stands for a fallback's own, as it did there (``_run_stage``)
    known = [record.get("asked_key") or record["key"]] if asked else [record["key"], record.get("planned_key")]
    for made in _open_edit().carried(ctx, st, record, tool_fingerprint(st.tool)):
        if (key := cache_key(view, st, fp, made=made, asked=asked)) in known:
            return record["key"] if asked else key
    return None


def _retried(ctx: Ctx, record: dict) -> bool:
    """A finished step that this run makes again, because it had to do without the local model."""
    return ctx.retry_model and bool(record.get("without_model"))


@one_look()
def _standing(
    ctx: Ctx, stages: dict[str, Stage], names: list[str], deps: dict[str, set[str]], of: Callable[[str], bool] | None = None
) -> set[str]:
    """The engine stages of this run (or the ones ``of`` picks) that will not run: finished (``finished_key``), their
    outputs in place, and every stage they depend on in this run finished or skipped too (one that runs again may
    change their input)."""
    records = load_state(ctx)["stages"]
    skip = ctx.p("stages.skip") or []
    memo: dict[str, bool] = {}

    def finished(n: str) -> bool:
        st, rec = stages[n], records.get(n) or {}
        outputs = [ctx.outdir / o for o in [*st.outputs, *(rec.get("made") or [])]]
        try:
            return (
                rec.get("status") == "done"
                and not _retried(ctx, rec)
                and all(p.exists() for p in outputs)
                and not any(stale_reason(ctx.outdir / o) for o in st.outputs)
                and all(stands(d) for d in deps.get(n, ()))
                and (finished_key(ctx, st, rec) or cache_key(ctx, st)) == rec.get("key")
            )
        except (OSError, RushesError):  # an input that cannot be read: the stage itself reports it
            return False

    def stands(n: str) -> bool:
        if n not in memo:
            memo[n] = n in skip or finished(n)
        return memo[n]

    of = of or (lambda n: bool((records.get(n) or {}).get("chosen")))
    return {n for n in names if of(n) and stands(n)}


def _file_id(p: Path) -> list[int] | None:
    try:
        st = p.stat()
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns] if p.is_file() else None


def _input_fps(
    ctx: Ctx, paths: list[Path], consumer: str | None = None, *, asked: bool = False, sections: tuple[str, ...] | None = None
) -> list[str]:
    """Input fingerprints (ADR 0005). Rushes (files outside the run folder) are hashed in full. A file a stage wrote is
    keyed by the producer's recorded stage key (``state.json`` ``files``), as long as the file is still the one that
    stage wrote (same size and mtime); otherwise, and for a stage's own earlier output (scan rewrites edl.json), the
    cheap size + head/tail content key.

    Small JSON artifacts are deliberately not keyed by their content: several are indexes of binary files they do not
    hash (matte.json lists work/matte/<range>.mkv; camoverlay and bokeh read the alphas through it), so an index that
    came out byte-identical over changed alphas must still re-run its consumers. The producer's key vouches for both.
    The decisions in ``CONTENT_KEYED`` list no media and are the exception. Of the take's edits.json only
    the sections ``consumer`` declares count (``sections``: these instead).

    ``asked``: a file the consumer rewrites is keyed as it was handed over, by the stage that makes it (``asked_key``)."""
    paths = [Path(p) for p in paths]
    edits = Path(ctx.take) / "edits.json"
    if sections is None:
        sections = REGISTRY[consumer].edits if consumer in REGISTRY else None
    is_rush = [p.is_file() and not p.is_relative_to(ctx.outdir) and p != edits for p in paths]
    hashes = iter(rush_hashes([p for p, r in zip(paths, is_rush) if r], hashes_memo(ctx.outdir)))
    produced = load_state(ctx).get("files") or {}
    out = []
    for p, r in zip(paths, is_rush):
        if r:
            out.append(f"{p.name}:{next(hashes)}")
            continue
        if p == edits:
            out.append(edits_fp(p, sections))
            continue
        maker = _maker(ctx, produced, p, consumer) if asked else None
        out.append(maker or run_file_fp(ctx.outdir, produced, p, consumer))
    return out


def _maker(ctx: Ctx, produced: dict, p: Path, consumer: str | None) -> str | None:
    """The fingerprint of ``p`` as ``consumer``, which writes it again, is handed it: by the stage that has it as an
    output. None for a file the consumer leaves alone, and for one somebody else changed."""
    from .sched import matches  # noqa: PLC0415

    rel = p.relative_to(ctx.outdir).as_posix() if p.is_relative_to(ctx.outdir) else ""
    rec = produced.get(rel) or {}
    if consumer not in REGISTRY or not any(matches(g, rel) for g in REGISTRY[consumer].writes):
        return None
    records = load_state(ctx)["stages"]
    for st in REGISTRY.values():
        if st.name != consumer and rel in st.outputs and (key := (records.get(st.name) or {}).get("key")):
            known = rec.get("stage") == consumer or (rec.get("stage"), rec.get("key")) == (st.name, key)
            return f"{p.name}:{st.name}:{key}" if known and rec.get("id") == _file_id(p) else None
    return None


def edits_fp(p: Path, sections: tuple[str, ...] | None = None, data: Any = None) -> str:
    """The key of the take's edits.json for a stage that reads ``sections`` of it (None: all). With nothing in force
    there it is the key of no file at all, so undoing the last edit finds the results from before it; two orders of a
    list whose order means nothing are the same. A file that does not parse is keyed whole, so the stage that reads it
    reports the error. ``data``: what the file will hold, in place of what it holds."""
    try:
        data = json.loads(read_text_shared(p)) if data is None else data
    except (OSError, ValueError):
        return fhash([p])
    if not isinstance(data, dict):
        return fhash([p])
    view = {}
    for name in data if sections is None else sections:
        value = data.get(name.rstrip("?"))
        if name == "schema" or value is None or value in ([], {}, ""):
            continue
        if name.endswith("?"):
            value = True
        elif name in ("cut", "keep", "keep_trims", "cut_words", "cut_spans", "keep_spans") and isinstance(value, list):
            value = sorted({json.dumps(v): v for v in value}.values(), key=lambda v: (str(type(v)), v))
        view[name] = value
    if not view:
        return fhash([p.with_name(".none") / p.name])
    return "edits.json:" + hashlib.sha256(json.dumps(view, sort_keys=True).encode()).hexdigest()[:16]


def own_values(ctx: Ctx, edits: dict) -> dict:
    """This video's own settings that ``edits`` puts in force: a lock of the style refuses one."""
    return {k: v for k, v in (edits.get("profile") or {}).items() if k not in (ctx.p("locks") or [])}


def edits_asked(ctx: Ctx, st: Stage, coming: dict | None = None) -> str:
    """What the take's edits.json asks of ``st``, as two digests of 16 digits, one after the other. *Said*: the sections it reads, and
    this video's own values of the settings it reads (``ctx.own``: as they are written, and as they were when the run
    began). *Meant*: the same sections with every setting it reads, wherever it comes from. Recorded with a finished
    stage as ``edits``, also when its result is reused, so a reader can tell that a change still waits (``still_asks``)
    without computing a key, which reads all the code. ``coming``: the edits that the file will have, when it is behind."""
    sections = edits_fp(Path(ctx.take) / "edits.json", tuple(st.edits or ()), coming)
    had, own, values = ctx.own, ctx.own if coming is None else own_values(ctx, coming), ctx.profile.subset(st.reads)
    had, own = ({k: v for k, v in x.items() if any(k == r or k.startswith(r + ".") for r in st.reads)} for x in (had, own))
    values |= {k: own.get(k, "as the style has it") for k in {*had, *own} if had.get(k) != own.get(k)}
    # who is asked before the render changes no result, and a sign-off is not given with the flags of the build
    values = {k: v for k, v in values.items() if not k.startswith("review.")}
    said = (json.dumps([sections, v], sort_keys=True, default=str) for v in (own, values))
    return "".join(hashlib.sha256(x.encode()).hexdigest()[:16] for x in said)


def still_asks(ctx: Ctx, st: Stage, record: dict, coming: dict | None = None) -> bool:
    """Whether the edits ask something of a finished stage that its result does not have. Not when they say the same as
    then, and not when what they say now comes to the same (a default repeated, a value the style has too)."""
    if not (then := str(record.get("edits") or "")):
        return False
    now = edits_asked(ctx, st, coming)
    return then[:16] != now[:16] and then[16:] != now[16:]


_SOURCE = re.compile(rb'"source": "(?:[^"\\]|\\.)*"')


def run_file_fp(outdir: Path, produced: dict, p: Path, consumer: str | None = None) -> str:
    """The input fingerprint of a non-rush file ``p`` as ``consumer`` sees it (``_input_fps``): its producer's recorded
    stage key while the file is still the one that stage wrote, else its content key. ``CONTENT_KEYED``: always the
    content."""
    rel = p.relative_to(outdir).as_posix() if p.is_relative_to(outdir) else None
    if rel in CONTENT_KEYED and p.is_file():
        data = p.read_bytes()
        if p.name == "edl.json":  # it names its recording by path; which recording that is comes in with ingest.json
            data = _SOURCE.sub(b"", data, count=1)
        return f"{p.name}:{hashlib.sha256(data).hexdigest()[:16]}"
    if rel == "storyboard.json" and p.is_file():  # who approved it and when changes nothing about it
        approve = importlib.import_module("rushes.storyboard.approve")
        return f"{p.name}:{approve.said_rev(read_artifact(p, 'storyboard_approved'))}"
    rec = produced.get(rel) if rel else None
    if rec and rec.get("stage") != consumer and rec.get("key") and rec.get("id") == _file_id(p):
        return f"{p.name}:{rec['stage']}:{rec['key']}"
    return fhash([p])


def _run_inputs(ctx: Ctx, st: Stage) -> dict[str, str]:
    """``relative path -> fingerprint`` of the run-folder inputs a stage ran on (recorded as ``inputs`` when it is
    done), so a reader can tell whether an input changed since without computing a key."""
    produced = load_state(ctx).get("files") or {}
    paths = [Path(p) for p in st.input_paths(ctx)]
    return {
        p.relative_to(ctx.outdir).as_posix(): run_file_fp(ctx.outdir, produced, p, st.name)
        for p in paths
        if p.is_relative_to(ctx.outdir) and p.is_file()
    }


def reads_others(ctx: Ctx, st: Stage, record: dict) -> bool:
    """Whether the files of the run that a finished stage read are others now, so that the next run makes it again. Not
    known of a result whose record does not say what it read."""
    was = record.get("inputs")
    return isinstance(was, dict) and was != _run_inputs(ctx, st)


def _ran_engine_fp(ctx: Ctx, st: Stage, record: dict) -> str | None:
    """The engine part of the key for what actually ran, when it is not what the key planned: the planned engine was
    a remote worker's (``remote:<backend>`` in front), or a local GPU another Rushes run held (a ``device_busy``
    notice, ``rushes.lease``), and the stage record says the work ended on another engine or backend (a busy or
    failing worker: a local fallback, possibly a different local engine; a busy GPU: the CPU). None otherwise. A mixed
    result (some ranges on the worker, the rest here after a fallback) is keyed by the last engine and backend that
    ran, so it is redone on the worker or GPU once it is free. (Other local fallbacks, such as running out of GPU
    memory, keep the planned key: they would happen again.)"""
    if not st.engine:
        return None
    used = [e for e in record.get("engines") or [] if e.get("family") == st.engine]
    if not used:
        return None
    last = used[-1]
    try:
        planned = ctx.engines.select(st.engine, probe=True)
    except RushesError:
        return None
    gpu_busy = any(n.get("kind") == "device_busy" for n in record.get("notices") or [])  # another run held the GPU
    if not planned.backend.startswith("remote:") and not gpu_busy:
        return None
    if last.get("engine") == planned.manifest.id and last.get("backend") == planned.backend:
        return None
    from .engines.ports import BoundEngine, port  # noqa: PLC0415

    eng = port(st.engine).engines().get(last.get("engine") or "")
    if eng is None:
        return f"ran:{last.get('engine')}:{last.get('backend')}"
    bound = BoundEngine(eng, (str(last.get("backend")),))
    fp = bound.fingerprint()
    changed = bound.resolved_changes(ctx)
    return f"{fp}:{json.dumps(changed, sort_keys=True)}" if changed else fp


def _planned_worker_busy(ctx: Ctx, st: Stage) -> bool:
    """The remote worker the stage key plans for is busy right now: its health answers busy (a gate's 503) or says
    ``busy`` (the worker's ``--busy-cmd``); or the local GPU it plans for is reserved by another Rushes run
    (``rushes.lease``). Never waits."""
    if not st.engine:
        return False
    RemoteEngine = importlib.import_module("rushes.engines.remote").RemoteEngine

    try:
        bound = ctx.engines.select(st.engine, probe=True)
    except RushesError:
        return False
    if isinstance(bound.engine, RemoteEngine) and bound.engine.client.busy_reason():
        return True
    device = lease.device_id(bound.backend)
    run = ctx._shared.get("leases")
    return device is not None and lease.busy(device, owner=run.owner if run else None)


def _key_settings(ctx: Ctx, st: Stage, reads: list[str]) -> dict:
    """The settings in the key of a stage that reads ``reads``, with what follows from them."""
    values = ctx.profile.subset(reads)
    if st.key_values:
        values = st.key_values(ctx, values)
    if "llm.provider" in values:
        from .skill_guides import stage_keys  # noqa: PLC0415

        guides = stage_keys(st.name, values)
        if guides:
            values["llm.guidance"] = guides
    if values.get("llm.routing"):
        from .job_report import recommendations  # noqa: PLC0415

        values["llm.job_order"] = recommendations()
    return values


def cache_key(
    ctx: Ctx,
    st: Stage,
    engine_fp: str | None = None,
    *,
    frames_on: str | None = None,
    asked: bool = False,
    made: dict | None = None,
) -> str:
    """The stage key. Overrides record the engine and direct frame processing device that actually ran. ``asked``: with
    every input as the stage was handed it, also the ones it rewrote since (``rushes.kept`` finds results by it).
    ``made``: as an earlier Rushes computed it, whose code and reads these are (``open_edit.carried``)."""
    values = _key_settings(ctx, st, st.reads if made is None else sorted({*st.reads, *made["reads"]}))
    if made is not None:
        values = {k: v for k, v in values.items() if k not in made["new"]} | made["own"]
    if frames_on is not None:  # direct torch stages can fall back independently of their engine
        values["frames_on"] = frames_on
    return stage_key(
        st.name,
        st.version,
        st.module or "rushes.pipeline",
        engine_fp if engine_fp is not None else _engine_fp(ctx, st),
        tool_fingerprint(st.tool),
        values,
        _input_fps(ctx, st.input_paths(ctx), st.name, asked=asked, sections=None if made is None else tuple(made["edits"])),
        code=None if made is None else made["code"],
    )


def _snapshot(ctx: Ctx) -> dict[str, list[int]]:
    """``relative path -> [size, mtime_ns]`` of every file under work/ and out/ (what a stage may have written).
    A stage running beside this one may remove a folder of its own meanwhile: what is gone is not listed."""
    snap: dict[str, list[int]] = {}
    for top in ("work", "out"):
        d = ctx.outdir / top
        if not d.is_dir():
            continue
        for at, _, names in os.walk(d):  # not rglob: it fails when a folder it has listed is gone
            for name in names:
                f = Path(at, name)
                fid = _file_id(f)
                if fid is not None:
                    snap[f.relative_to(ctx.outdir).as_posix()] = fid
    return snap


def footprint_globs(ctx: Ctx, st: Stage) -> list[str]:
    """The stage's footprint as run-folder relative globs, with ``out/`` mapped to where this ctx writes it (a draft's
    shared stages hold out/ files back in work/draft/held/)."""
    try:
        out_rel = ctx.out.relative_to(ctx.outdir).as_posix()
    except ValueError:
        out_rel = "out"
    out_rel = "" if out_rel == "." else out_rel
    res = []
    for pat in st.footprint:
        if pat.startswith("out/"):
            res.append(f"{out_rel}/{pat[4:]}" if out_rel else pat[4:])
        else:
            res.append(pat)
    return res


def _record_produced(ctx: Ctx, name: str, key: str, before: dict[str, list[int]], st_: Stage | None = None) -> None:
    """Every file the stage wrote (new or changed since ``before``) inside its declared footprint is recorded as
    produced by it under ``key``. Sibling stages run at the same time (ADR 0020): a file outside the footprint is never
    this stage's (a missing declaration costs a content key for its consumers, never a wrong one)."""
    from .sched import matches  # noqa: PLC0415

    globs = footprint_globs(ctx, st_) if st_ is not None else None
    with STATE_LOCK:  # the snapshot too: one taken before a sibling recorded a new file would drop its record
        after = _snapshot(ctx)
        st = load_state(ctx)
        files = st.setdefault("files", {})
        for rel, fid in after.items():
            if before.get(rel) != fid and (globs is None or any(matches(g, rel) for g in globs)):
                files[rel] = {"stage": name, "key": key, "id": fid}
        for rel in [r for r in files if r not in after]:
            del files[rel]
        write_artifact(state_path(ctx), "state", st)


@contextmanager
def _still_made_by(ctx: Ctx, rel: str) -> Iterator[None]:
    """The runner completes a file a stage made: it stays that stage's result (kept and found again as such)."""
    before = _file_id(ctx.outdir / rel)
    yield
    with STATE_LOCK:
        state = load_state(ctx)
        rec = (state.get("files") or {}).get(rel)
        if rec and before and rec["id"] == before and rec["id"] != (now_ := _file_id(ctx.outdir / rel)):
            rec["id"] = now_
            write_artifact(state_path(ctx), "state", state)


def qa_inputs(take: Path, profile: Profile) -> str | None:
    """A cheap comparison for status, using the rush hash memo's file identity without rereading videos."""
    from . import __version__  # noqa: PLC0415

    files = {}
    try:
        for path in take.iterdir():
            if path.name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
            files[path.name] = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
    except OSError:
        return None
    inputs = (__version__, profile.values, profile.platforms, files)
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest()


def state_path(ctx: Ctx) -> Path:
    return ctx.outdir / "state.json"


def _is_list(v: Any) -> bool:
    return isinstance(v, list)


def load_state(ctx: Ctx) -> dict:
    p = state_path(ctx)
    fresh = {
        "schema": STATE_SCHEMA,
        "take": str(ctx.take),
        "profile": ctx.profile.name,
        "profile_values": ctx.profile.values,
        "created": now(),
        "stages": {},
        "history": [],
        "notes": [],
        "files": {},
        **({"shared_styles": ctx.profile.shared_styles} if ctx.profile.shared_styles else {}),
    }
    # Under the state lock: a stage thread reading while another one replaces the file would race it (and on Windows
    # the open fails outright mid-replace); jload also rides out other processes (the UI server, a second CLI).
    with STATE_LOCK:
        if not p.exists():
            return fresh
        try:
            st = jload(p)
        except (ValueError, RecursionError):
            st = None
        table = lambda v: isinstance(v, dict) and all(isinstance(r, dict) for r in v.values())  # noqa: E731
        if not isinstance(st, dict) or not table(st.get("stages", {})):
            with contextlib.suppress(OSError):  # the first write goes over it
                shutil.copyfile(p, p.with_name("state.damaged.json"))
            return {**fresh, "notes": ["state.json was damaged (now state.damaged.json): every stage re-runs"]}
        if table(st.get("files")):
            st["files"] = {k: r for k, r in st["files"].items() if {"stage", "key", "id"} <= r.keys()}
        for k, fits in (("files", table), ("history", _is_list), ("notes", _is_list)):
            if k in st and not fits(st[k]):
                st[k] = fresh[k]
    # integer 2 was written by the first v0.2 builds (same layout); anything else: cache keys changed, every stage
    # re-runs (DESIGN 19, old run folders)
    if st.get("schema") not in (STATE_SCHEMA, 2):
        note = f"state schema {st.get('schema', 1)} -> {STATE_SCHEMA}: every stage re-runs"
        return {**fresh, "created": st.get("created", fresh["created"]), "history": st.get("history", []), "notes": [note]}
    # A later showcase must use the effective values of this run, including --set and per-take edits. The profile name
    # alone cannot reproduce a custom path or command-line override.
    st["profile_values"] = ctx.profile.values
    if ctx.profile.shared_styles:  # the run folder has the style's name, not its version
        st["shared_styles"] = ctx.profile.shared_styles
    else:
        st.pop("shared_styles", None)
    return st


def mark(ctx: Ctx, name: str, status: str, **info: Any) -> None:
    with STATE_LOCK:
        st = load_state(ctx)
        s = st["stages"].setdefault(name, {})
        s.pop("planned_key", None)  # set again only by a run whose result is keyed by a fallback (run_stage)
        for attr in (
            "title",
            "detail",
            "reportable",
            "failed_checks",
            "qa_inputs",
            "frames_on",
            "notices",
            "chosen",
            "mesh",
            "before",
            "asked_key",
            "without_model",
            "made_of",
            "waits_for",
            "made_with",
            "stands",
        ):
            s.pop(attr, None)
        if status == "done":
            for attr in ("error", "kind", "fix"):
                s.pop(attr, None)
            if name in REGISTRY:
                s["edits"] = edits_asked(ctx, REGISTRY[name])
        before = s.get("key")
        s.update(status=status, at=now(), **info)
        importlib.import_module(".agent_rights", __package__).note_settings(
            st, name, status, s.get("key"), before, ctx.profile.values
        )
        st["history"].append(
            {"at": now(), "stage": name, "status": status, **{k: v for k, v in info.items() if k in ("note", "error")}}
        )
        st["history"] = st["history"][-500:]
        st["schema"] = STATE_SCHEMA
        write_artifact(state_path(ctx), "state", st)


def _edits_seen(ctx: Ctx, st: Stage) -> None:
    """A reused result is the answer to the edits and the files as they are now: a change that changes nothing waits no longer."""
    with STATE_LOCK:
        state, asked = load_state(ctx), edits_asked(ctx, st)
        record = state["stages"].get(st.name) or {}
        if record.get("status") != "done":
            return
        if record.get("edits") != asked or reads_others(ctx, st, record):
            record["edits"] = asked
            if isinstance(record.get("inputs"), dict):
                record["inputs"] = _run_inputs(ctx, st)
            write_artifact(state_path(ctx), "state", state)


def add_note(ctx: Ctx, note: str) -> None:
    """Append a line to state.json ``notes`` (under the state lock)."""
    with STATE_LOCK:
        cur = load_state(ctx)
        cur["notes"].append(note)
        write_artifact(state_path(ctx), "state", cur)


@one_look()
def run_stage(ctx: Ctx, st: Stage, force: bool = False, lane: str | None = None) -> bool:
    prev_running = running_stage()
    _RUNNING.stage = st.name
    try:
        with importlib.import_module(".reply_cache", __package__).using(
            ctx._shared.get("reply_cache")
        ):  # model replies recorded / replayed (rushes run --replay)
            return _run_stage(ctx, st, force, lane)
    finally:
        _RUNNING.stage = prev_running


def _heartbeat(ctx: Ctx, stage: str, stop: threading.Event, interval: float) -> None:
    """Keep an otherwise silent running stage visible on its event stream."""
    while not stop.is_set():
        due = ctx.events.heartbeat(stage, interval)
        if due is None:
            return
        stop.wait(due)


def _stage_done(ctx: Ctx, st: Stage, cache: str, note: str | None = None) -> None:
    """The ``done`` event of a stage that finished, ran (``miss``) or was reused (``hit``). A stage the profile switches
    off (``<stage>.enabled = false``) still runs and is cached as before, but reports ``skip`` with the profile key as
    the note, as a ``stages.skip`` stage does: consumers tell "off" from "ran" without reading the profile (#77)."""
    if not stage_enabled(ctx, st):
        cache, note = "skip", f"profile: {st.name}.enabled = false"
    report = importlib.import_module(".work_report", __package__)
    ctx._shared.setdefault("judged", set()).add(st.name)
    ctx.events.done(cache, note=note, nothing_to_do=report.nothing_to_do(ctx, st.name))


def _run_stage(ctx: Ctx, st: Stage, force: bool, lane: str | None) -> bool:
    # every return below emits the terminal event (or run aborts it)
    ctx.events.stage_start(st.name, LAYERS.get(st.name), lane=lane)
    if short := ctx._shared.pop("space_notice", None):
        ctx.events.notice("warning", short, fix="rushes cache gc <take>", stage=st.name)
    if ready := ctx._shared.get("tool_ready"):
        from . import toolreport  # noqa: PLC0415

        for message in toolreport.preflight(ctx.p, ready, [st.name]):
            ctx.events.notice("warning", message)
    skip = ctx.p("stages.skip") or []
    if st.name in skip:
        overlays.clear(ctx, st.name)  # a skipped stage shows no overlay
        mark(ctx, st.name, "skipped", note="stages.skip")
        if st.idle:
            st.idle(ctx)
        ctx.events.done("skip", note="stages.skip")
        return True
    if not _storyboard_gate(ctx, st.name):
        return False
    prev = load_state(ctx)["stages"].get(st.name, {})
    key = finished_key(ctx, st, prev) or cache_key(ctx, st)  # finished work stays finished, whatever devices are here now
    # a result made by a local fallback while the planned remote worker was busy is keyed by what ran; it stands for
    # the planned key as long as that worker is still busy (no CPU re-run per run), and is redone once it is free
    if prev.get("planned_key") == key and prev.get("key") != key and _planned_worker_busy(ctx, st):
        key = prev["key"]
    have_outputs = all((ctx.outdir / o).exists() for o in st.outputs)
    have_outputs &= all((ctx.outdir / o).exists() for o in prev.get("made") or [])  # outputs a run chose to write
    if have_outputs and prev.get("status") == "done" and prev.get("key") == key and not force:
        bad = [r for o in st.outputs if (r := stale_reason(ctx.outdir / o))]
        if bad:  # a corrupt or invalid artifact is a cache miss, not a failure
            have_outputs = False
            add_note(ctx, f"{st.name}: re-running, output unusable ({bad[0]})")
            if st.name not in ctx.events.unneeded():
                log(f"{st.name}: output unusable ({bad[0]}); re-running")
    if not force and prev.get("status") == "done" and prev.get("key") == key and have_outputs:
        if st.name not in ctx.events.unneeded():
            log(f"{st.name}: cached")
        _edits_seen(ctx, st)
        if st.idle:
            st.idle(ctx)
        _stage_done(ctx, st, "hit")
        return True
    if st.share and not force and _from_store(ctx, st, key):
        return True
    # an earlier video that is brought back is a video to sign, too; any other earlier result costs nobody any time
    signoff = importlib.import_module(".signoff", __package__)
    video = signoff.before(ctx, st.name) == signoff.ORDER
    if video and not _signoff_gate(ctx, st):
        return False
    kept = importlib.import_module(".kept", __package__)
    if not force and kept.bring_one(ctx, st, key):
        _stage_done(ctx, st, "hit", note="brought back")
        return True
    if not video and not _signoff_gate(ctx, st):
        return False
    if prev.get("status") == "done" and not force and (why := _open_edit().why_again(ctx, st, prev, tool_fingerprint(st.tool))):
        ctx.events.notice("notice", why)
    asked = cache_key(ctx, st, asked=True) if kept.wanted(ctx) else None
    kept.before_writing(ctx, st)  # the results this stage is about to write over, its own among them
    mark(ctx, st.name, "running")
    ctx._shared.setdefault("ran", set()).add(st.name)
    if st.name in ("render", "thumbnails"):  # what is said about the files it replaces holds no longer
        from . import generated_media  # noqa: PLC0415

        with as_runner(), _still_made_by(ctx, "out/meta.json"):  # the runner's own file work, not the step's
            generated_media.reopen(ctx)
    overlays.clear(ctx, st.name)  # the stage registers its overlays afresh: one it no longer places vanishes
    before = _snapshot(ctx)
    t = time.time()
    recorder = ctx._shared.get("utilization_recorder")
    if recorder is not None:
        recording, _ = _utilization_call(ctx, recorder, "stage_start", st.name)
        if not recording:
            recorder = None
    if st.name not in ctx.events.unneeded():
        log(f"{st.name}: start")
    ctx.stage = st.name
    ctx.state.setdefault("stages", {}).pop(st.name, None)
    heartbeat_stop = threading.Event()
    heartbeat = threading.Thread(
        target=_heartbeat,
        args=(ctx, st.name, heartbeat_stop, HEARTBEAT_S),
        name=f"rushes-heartbeat-{st.name}",
        daemon=True,
    )
    heartbeat.start()
    run_token = RUN.set(ctx)  # disclosure checks (rushes.privacy) are made against this run
    workfiles = importlib.import_module(".workfiles", __package__)
    workfiles.step_begins(ctx.outdir, st.name)
    try:
        st.fn(ctx)
        ok, err, info = True, None, {}
    except RushesError as e:  # StageFailed, EngineError, licence_blocked, ...
        ok, err, info = False, str(e), {"kind": e.envelope_kind, "fix": e.fix, **failure_fields(st.name, e.envelope_kind, e)}
    except KeyboardInterrupt:  # Ctrl-C: record it (never leave "running" behind), then let the CLI report it
        ctx.stage = None
        mark(ctx, st.name, "failed", key=None, secs=round(time.time() - t, 1), error="interrupted", kind="interrupted")
        raise
    except Exception as e:  # noqa: BLE001
        ok, err, info = (
            False,
            f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=-_TRACEBACK_FRAMES)}",
            {
                "kind": "internal",
                "fix": "read the traceback in state.json, then report a bug",
                **failure_fields(st.name, "internal"),
            },
        )
    finally:
        RUN.reset(run_token)
        heartbeat_stop.set()
        heartbeat.join()
        ctx.stage = None
        if recorder is not None:
            _utilization_call(ctx, recorder, "stage_end", st.name)
    secs = round(time.time() - t, 1)
    if cancelled(ctx):  # the run was interrupted while this stage worked: nothing of it is kept or announced
        mark(ctx, st.name, "failed", key=None, secs=secs, error="interrupted", kind="interrupted")
        return False
    info = {**ctx.state["stages"].get(st.name, {}), **info}  # engine, backend, fallbacks recorded by ctx.engines
    if ok:
        # post-run key: a stage may rewrite an input (scan -> edl)
        key = cache_key(ctx, st)
        ran = _ran_engine_fp(ctx, st, info)
        frames_on = info.get("frames_on")
        if ran is not None or frames_on is not None:  # key a fallback by what ran
            info = {**info, "planned_key": key}
            key = cache_key(ctx, st, ran, frames_on=frames_on)
        elif chosen := _engine_choice(ctx, st):  # a fallback has none: it is redone once its device is free
            info = {**info, "chosen": chosen}
        if asked is not None and asked != key:
            info = {**info, "asked_key": asked}
        if st.name == "render":
            info["made_with"] = _before_render(ctx) | dict.fromkeys(_unfit(ctx))
        info["made_of"] = _open_edit().made_of(st, tool_fingerprint(st.tool), _key_settings(ctx, st, st.reads))
        mark(ctx, st.name, "done", key=key, secs=secs, inputs=_run_inputs(ctx, st), **info)
        if st.name == "render":
            _a_new_video(ctx)
        workfiles.step_done(ctx.outdir, st.name)
        _record_produced(ctx, st.name, key, before, st)
        if st.share:
            from . import stage_store  # noqa: PLC0415

            stage_store.save(ctx, st.name, key, _produced_by(ctx, st.name, key), info)
        if st.name not in ctx.events.unneeded():
            log(f"{st.name}: done in {secs}s")
        _stage_done(ctx, st, "miss")
    else:
        _stage_failure(ctx, st.name, secs, err or "", info)
    return ok


def _a_new_video(ctx: Ctx) -> None:
    """What the video before it was held for says nothing about this one."""
    with STATE_LOCK:
        st = load_state(ctx)
        if st.pop("unsure", None):
            write_artifact(state_path(ctx), "state", st)


def _stage_failure(ctx: Ctx, name: str, secs: float, err: str, info: dict) -> None:
    if name == "qa" and info.get("failed_checks"):
        info["qa_inputs"] = qa_inputs(ctx.take, ctx._shared.get("saved_profile", ctx.profile))
    mark(ctx, name, "failed", key=None, secs=secs, error=err, **info)
    log(f"{name}: FAILED in {secs}s")
    ctx.events.error(
        info.get("kind") or "stage_failed",
        err,
        info.get("fix") or "",
        title=info["title"],
        detail=info["detail"],
        reportable=info["reportable"],
        failed_checks=info.get("failed_checks"),
    )


def _produced_by(ctx: Ctx, name: str, key: str) -> list[str]:
    files = load_state(ctx).get("files") or {}
    return sorted(r for r, rec in files.items() if rec.get("stage") == name and rec.get("key") == key)


def _from_store(ctx: Ctx, st: Stage, key: str) -> bool:
    """A cache miss in this run folder that another profile of the take already made (the take-level store, ADR
    0020): copy it in, record it as this stage's under ``key``, report a cache hit."""
    from . import stage_store  # noqa: PLC0415

    before = _snapshot(ctx)
    rec = stage_store.restore(ctx, st.name, key)
    if rec is None:
        return False
    if any(stale_reason(ctx.outdir / o) for o in st.outputs) or not all((ctx.outdir / o).exists() for o in st.outputs):
        return False
    mark(ctx, st.name, "done", key=key, secs=0.0, inputs=_run_inputs(ctx, st), note="take store", **rec)
    _record_produced(ctx, st.name, key, before, st)
    if st.name not in ctx.events.unneeded():
        log(f"{st.name}: from the take store (another profile of this take made it with the same key)")
    _stage_done(ctx, st, "hit", note="take store")
    return True


def finished_record(record: dict | None) -> dict:
    """What ``state.json`` says of a stage that finished, also while it waits for its person; {} of any other."""
    record = record or {}
    if record.get("status") == "held":
        record = record.get("before") or {}
    return record if record.get("status") == "done" else {}


def _ended(record: dict) -> dict | None:
    """What a step that is about to wait came to the last time it worked: finished or failed."""
    return record if record.get("status") in ("done", "failed") else record.get("before")


def _unhold(ctx: Ctx, name: str) -> None:
    """A step that was finished before it was held is finished again when it may start. The video is not free by that: the
    steps before it may still wait to be looked at (``unsure`` in ``state.json``: a result that is brought back goes over the
    record of the step)."""
    with STATE_LOCK:
        st = load_state(ctx)
        if (old := st["stages"].get(name, {})).get("status") == "held" and old.get("before"):
            if name == "render" and old.get("stands") is not True:
                st["unsure"] = True
            st["stages"][name] = old["before"]
            write_artifact(state_path(ctx), "state", st)


def _bring_back(ctx: Ctx, stages: dict[str, Stage], names: list[str], deps: dict[str, set[str]]) -> None:
    """Earlier results in place of steps that would make them again (``rushes.kept``). What the storyboard asks of a step
    is part of its key, so it is settled first, as soon as the light steps stand."""
    kept, gate = importlib.import_module(".kept", __package__), ctx._shared.get("storyboard")
    signoff = importlib.import_module(".signoff", __package__)
    wait = frozenset(n for n in signoff.VIDEOS if signoff.enforced(ctx, n))  # an earlier video is a video to sign, too
    if gate is not None:
        light = [n for n in names if n in importlib.import_module("rushes.storyboard.approve").LIGHT]
        kept.bring_back(ctx, stages, light, deps)
        heavy = [n for n in names if n not in light]
        if not heavy or not gate.plain() or not all(kept.finished(ctx, stages[n]) for n in light) or gate.hold(ctx, heavy[0]):
            return  # each step looks for its own once it may start (``_run_stage``)
        for n in heavy:
            if n != "render":  # the video on disk is right again only once every step before it is (its own turn)
                _unhold(ctx, n)
    kept.bring_back(ctx, stages, names, deps, wait=wait)


def _storyboard_gate(ctx: Ctx, name: str) -> bool:
    """Whether ``name`` may start: a light step always, every other one once the storyboard is settled
    (``rushes.storyboard.approve``)."""
    gate = ctx._shared.get("storyboard")
    if gate is not None and (err := gate.hold(ctx, name)) is not None:
        old = load_state(ctx)["stages"].get(name, {})
        _hold(ctx, name, err, "storyboard", before=_ended(old))
        return False
    _unhold(ctx, name)
    return True


def _signoff_gate(ctx: Ctx, st: Stage) -> bool:
    """``st`` is about to work, or to bring back an earlier video: with ``review.signoff`` on the render needs cut, look and
    package signed for the current stage keys (in an agent session also the vertical cuts), every other step after the cut
    the cut alone (``signoff.before``), unless ``--no-signoff`` (noted at the render, with what the gate would have said). A
    refusal marks the step ``held`` and keeps its recorded key: a master on disk is still the one that key made. A draft is
    what somebody looks at first, so nothing in it waits."""
    from . import signoff  # noqa: PLC0415

    name = st.name
    if type(ctx) is not Ctx or not signoff.before(ctx, name):
        return True
    if signoff.overridden(ctx):
        if name != signoff.GATED_STAGE:
            return True
        bad = signoff.holding(ctx)
        said = (
            f"the gate would have held it: {signoff.describe(bad)}"
            if bad
            else "all three signed, the gate would not have held it"
        )
        add_note(ctx, f"{now()} render: started with --no-signoff; {said}")
        log(f"render: --no-signoff; {said}")
        return True
    err = signoff.gate(ctx, name)
    if err is None and (err := _prepared(ctx)) is not None:  # a missing model or device: that is a failure
        fields = failure_fields(name, err.envelope_kind, err)
        _stage_failure(ctx, name, 0.0, err.message, {"kind": err.envelope_kind, "fix": err.fix, **fields})
        return False
    if err is None:
        return True
    old = load_state(ctx)["stages"].get(name, {})
    waits_for = next((r["group"] for r in signoff.holding(ctx, name, signoff.before(ctx, name))), None)
    _hold(ctx, name, err, waits_for, before=_ended(old))
    return False


def _prepared(ctx: Ctx) -> RushesError | None:
    """The cut was not signed when the run began, so nothing was prepared for the steps after it; it is by now (an undo
    brought a signed cut back, or somebody signed it meanwhile). Done once, by the first of them."""
    with _PREPARE:
        prepare = ctx._shared.pop("after_the_cut", None)
        try:
            if prepare:
                prepare()
        except RushesError as e:
            return e
    return None


def _hold(ctx: Ctx, name: str, err: RushesError, waits_for: str | None, **info: Any) -> None:
    """``name`` may not start: its person has to answer first (``waits_for``: cut, look, package or storyboard)."""
    mark(ctx, name, "held", error=err.message, kind=err.kind, fix=err.fix, waits_for=waits_for, **info)
    log(f"{name}: waits: {err.message}")
    board = waits_for == "storyboard"
    ctx.events.held("storyboard" if board else "signoff", err.message, err.fix, group=None if board else waits_for)


def _with_what_they_use(ctx: Ctx, names: set[str]) -> set[str]:
    """``names`` and every step they are made from."""
    graph, todo, found = stage_graph(ctx.profile), list(names), set(names)
    while todo:
        new = graph.get(todo.pop(), set()) - found
        found |= new
        todo += new
    return found


def _before_render(ctx: Ctx) -> dict[str, str | None]:
    """Every step the video is made from, with its key now ("skipped" for one that is left out, None for one that has no
    result): what ``render`` keeps as ``made_with``, for publishing to see that nothing changed since."""
    found = _with_what_they_use(ctx, {"render"}) - {"render"}
    records = load_state(ctx)["stages"]
    return {n: result_key(standing_record(records.get(n))) for n in sorted(found)}


def _unfit(ctx: Ctx) -> set[str]:
    """The steps the video is made from that do not fit the edit as it is now, and those made from them: a run of a part
    (``--from render`` after a new cut) left them as they were, so the video has what they made of another edit. What this
    run made or found in place fits. A result of another Rushes or another version of its program is judged by the files
    it read and the edits alone: that the new one would make it anew says nothing about this edit."""
    stages, skip = load_stages(), ctx.p("stages.skip") or []
    records, judged = load_state(ctx)["stages"], ctx._shared.get("judged", set())
    graph, names = stage_graph(ctx.profile, stages), _with_what_they_use(ctx, {"render"}) - {"render"}

    def fits(n: str) -> bool:
        st, record = stages[n], finished_record(records.get(n))
        if n in judged or not record:  # one without a result has no key to name (``_before_render``)
            return (records.get(n) or {}).get("status") != "skipped" or n in skip
        if n in skip or still_asks(ctx, st, record) or reads_others(ctx, st, record):
            return False
        made = _open_edit().made_from(record)
        here = _open_edit().made_of(st, tool_fingerprint(st.tool), {})
        same = made is not None and all(made.get(k) == here[k] for k in ("version", "code", "tool"))
        return not same or _stands(ctx, st, record)

    def known(n: str) -> bool:
        try:
            return fits(n)
        except (OSError, RushesError):  # a file nobody can read: the video is made, and that it fits is not known
            return False

    bad = {n for n in names & stages.keys() if not known(n)}
    for n in STAGE_NAMES:  # in this order every step comes after what it uses
        if n in names and n not in judged and graph.get(n, set()) & bad:
            bad.add(n)
    return bad


def result_key(record: dict | None) -> str | None:
    """The key of a finished step, "skipped" for one that is left out, None for any other."""
    record = record or {}
    return record.get("key") if record.get("status") == "done" else "skipped" if record.get("status") == "skipped" else None


def _note_made_with(ctx: Ctx, *, ran: bool) -> None:
    """The video on disk is that of these steps. Before a run (``ran`` False) it is noted for a video of a version that did
    not: nothing it is made from is newer. After one: a step was made again without changing the video, so
    it stands with the new result; that is looked at, not assumed. A step that failed leaves it as it was."""
    records = {n: standing_record(r) for n, r in load_state(ctx)["stages"].items()}
    render = records.get("render") or {}
    if render.get("status") != "done" or (not ran and "made_with" in render):
        return
    now_ = _before_render(ctx)
    if not ran:  # a step without a record was not there when that version made the video; one that waits had made its part
        records = {n: finished_record(r) or r for n, r in records.items()}
        now_ = {n: result_key(records[n]) for n in now_ if n in records}
    if None in now_.values() or now_ == render.get("made_with"):
        return
    made = [n for n, k in now_.items() if k != "skipped"]
    if ran:
        stages, skip = load_stages(), ctx.p("stages.skip") or []
        if not all(n in made or n in skip for n in now_):
            return
        if not all(_stands(ctx, stages[n], records[n]) for n in ["render", *made]):
            return
    elif any(str(records[n].get("at", "")) > str(render.get("at", "")) for n in made):
        return
    with STATE_LOCK:
        st = load_state(ctx)
        finished_record(st["stages"]["render"])["made_with"] = now_
        write_artifact(state_path(ctx), "state", st)


def _stands(ctx: Ctx, st: Stage, record: dict) -> bool:
    """Whether a run would take the finished result ``record`` in place as it is, also one made here while its worker is
    busy (``_run_stage``)."""
    if importlib.import_module(".kept", __package__).finished(ctx, st, record):
        return True
    planned = record.get("planned_key")
    try:
        return bool(planned) and planned == cache_key(ctx, st) and _planned_worker_busy(ctx, st)
    except (OSError, RushesError):
        return False


def standing_record(record: dict | None) -> dict:
    """The record of a step as it counts for the video on disk: one that waits, though what it made still stands
    (``stands``, set by ``_rest_waits``), is what it was before the question."""
    record = record or {}
    return finished_record(record) or record if record.get("stands") is True else record


def changed_since(stages: dict[str, dict], render: dict) -> list[str]:
    """The steps the video of the record ``render`` was made from (``made_with``) that have another result now, wait to be
    made again, or failed."""
    now_ = {n: standing_record(stages.get(n)) for n in render.get("made_with") or {}}
    gone = ("held", "failed")
    return [n for n, r in now_.items() if r.get("status") in gone or result_key(r) != render["made_with"][n]]


def _same_video(ctx: Ctx, names: list[str], asks: str | None = None) -> bool:
    """Whether the video on disk is still that of the edit, whatever waits, failed or was signed: the results it was made
    from are there unchanged, and what the run ``names`` was still to look at, or waited before, is as it would be made now.
    A video that was held is looked at as a whole: the run that held it may have stopped before it came to every change.
    What this run made or found in place needs no second look.
    A change that no run has seen yet is not known here."""
    state = load_state(ctx)
    records = state["stages"]
    render = finished_record(records.get("render"))
    if not isinstance(render.get("made_with"), dict):
        return False
    if asks == "storyboard" and _follows_a_storyboard(ctx):
        return False  # approved and changed since, so this video is another one. A first storyboard is not in it yet
    before = _before_render(ctx).keys() | render["made_with"].keys()
    held = {n for n in {*before, "render"} if (records.get(n) or {}).get("status") == "held"}
    if held & set(names) and before & ctx._shared.get("ran", set()):
        return False  # one of them was made again (``--force``), and those after it were not
    was = {n: {**r, "stands": True} for n, r in records.items()}
    if changed_since(was, render):
        return False
    stages, skip = load_stages(), ctx.p("stages.skip") or []
    waited = {n for n in held if not records[n].get("stands")}
    whole = "render" in waited or state.get("unsure")
    look = {*before, "render"} if whole else waited | ({*before, "render"} & set(names))
    look -= ctx._shared.get("judged", set()) - held
    for n in look & stages.keys():
        record = finished_record(records.get(n))
        if (n in skip) == bool(record) or (record and not _stands(ctx, stages[n], record)):
            return False
    return True


def _follows_a_storyboard(ctx: Ctx) -> bool:
    """Whether a storyboard was approved for the video on disk, also when the approval was taken back since."""
    approve = importlib.import_module("rushes.storyboard.approve")
    return approve.load(approve.run_folder(ctx)) is not None or bool(approve.asked(ctx))


def _answered(ctx: Ctx) -> None:
    """The run waits for nobody. The video is that of the edit, so what still says that it waits and has no open question
    is what it was before: a step after the video that was not part of the run, and the video itself."""
    from . import signoff  # noqa: PLC0415

    with STATE_LOCK:
        st = load_state(ctx)
        stages, board = st["stages"], ctx._shared.get("storyboard")
        old = {n: r for n, r in stages.items() if r.get("status") == "held"}
        if not (old or st.get("unsure")) or not _same_video(ctx, []):
            return
        st.pop("unsure", None)
        settled = board is None or board.settled()
        for n, r in old.items():
            if r.get("waits_for") == "storyboard":
                asked = not settled
            else:  # nobody has to sign a video that is already there
                asked = n != "render" and signoff.gate(ctx, n) is not None
            if asked:
                if r.get("waits_for") != "storyboard" and finished_record(r):
                    r["stands"] = True  # it still waits, and the video has it as it is
                continue
            if was := r.get("before"):
                stages[n] = was
            else:
                del stages[n]
        write_artifact(state_path(ctx), "state", st)


def _rest_waits(ctx: Ctx, asks: str, names: list[str]) -> None:
    """The run stopped for its person, so what it did not come to waits as well. A video that is no longer that of the edit
    may not be published, whatever happens until it is made again or the change is taken back; one that is stays as it is,
    and so do the steps it was made from (``stands``). And a failure of an earlier run is no news. A step that has to stand
    before the question can be answered keeps its failure: no answer mends that."""
    if asks == "storyboard":
        mended: set[str] = set(importlib.import_module("rushes.storyboard.approve").LIGHT)
    else:
        signoff = importlib.import_module(".signoff", __package__)
        mended = {n for g in signoff.ORDER[: signoff.ORDER.index(asks) + 1] for n in signoff.GROUPS[g]}
        mended = _with_what_they_use(ctx, mended)
    _note_made_with(ctx, ran=True)
    with STATE_LOCK:
        same = _same_video(ctx, names, asks)
        st = load_state(ctx)
        said = {k: st["stages"].get(ctx.failed or "", {}).get(k) for k in ("error", "kind", "fix")}
        for n, r in st["stages"].items():
            if n in mended and r.get("status") == "held" and (r.get("before") or {}).get("status") == "failed":
                st["stages"][n] = r["before"]
            elif r.get("status") == "held" and finished_record(r):
                r["stands"] = same
        if finished_record(st["stages"].get("render")):
            st["unsure"] = True
            if same:
                del st["unsure"]
        write_artifact(state_path(ctx), "state", st)
        for n, old in st["stages"].items():
            if old.get("status") == "failed" and n not in mended:
                mark(ctx, n, "held", waits_for=asks, before=old, **said)
            elif n == "render" and finished_record(old) and not same and n != ctx.failed:
                mark(ctx, n, "held", waits_for=asks, before=finished_record(old), **said)


def waiting_for(ctx: Ctx, failed: str | None, states: dict[str, str]) -> str | None:
    """What the person is asked when a run ended at the held step ``failed``; None when a step really failed."""
    records = load_state(ctx)["stages"]
    if any(records.get(n, {}).get("status") == "failed" for n, s in states.items() if s == "failed"):
        return None
    record = records.get(failed or "", {})
    return record.get("waits_for") if record.get("status") == "held" else None


def run(ctx: Ctx, start: str | None = None, stop: str | None = None, force: bool = False, only: list[str] | None = None) -> bool:
    lock = RunLock(ctx.outdir)
    try:
        lock.__enter__()
    except RushesError as e:  # another run holds the folder: say so on the event stream, never touch its events file
        names = only or STAGE_NAMES[STAGE_NAMES.index(start or STAGE_NAMES[0]) : STAGE_NAMES.index(stop or STAGE_NAMES[-1]) + 1]
        ctx.events.refused(ctx.outdir, names, e, take=str(ctx.take), profile=ctx.profile.name)
        raise
    first, last = STAGE_NAMES.index(start or STAGE_NAMES[0]), STAGE_NAMES.index(stop or STAGE_NAMES[-1])
    names = only or STAGE_NAMES[first : last + 1]
    try:
        # the take's edits.json, shared with every profile: no feedback apply rewrites it while this run reads it
        with _edits_lock(ctx):
            from .draft_held import promote_held  # noqa: PLC0415 - out/ files a draft held back (v0.3 R1)

            restore_replaced(ctx.outdir)
            promote_held(ctx)
            ctx._shared.pop("ai_jobs", None)
            ctx._shared.pop("qa_heal", None)
            ctx._shared.pop("said_older", None)
            ctx._shared["ran"], ctx._shared["judged"] = set(), set()  # what worked, and what was made or found in place
            _open_edit().begin(ctx, load_stages())
            _note_made_with(ctx, ran=False)
            ok = False
            try:
                ok = _run_and_repair(ctx, start, stop, force, only, names)
            finally:  # also after Ctrl-C: what it made until then is made
                _settle_the_video(ctx)  # while the edit is open: what an earlier Rushes made counts as finished
                if _edit_is_over(ctx, names, ok):
                    _open_edit().end(ctx)
            return ok
    finally:
        _release_when_done(lock, [ctx])
        with contextlib.suppress(OSError, RushesError):  # an edit made meanwhile reaches edits.json now, or with the next
            importlib.import_module(".edit_log", __package__).settle(ctx.take)  # reader when another run still holds it


def _settle_the_video(ctx: Ctx) -> None:
    """After a run, also one in which a step after the video failed or that was stopped: which results the video on disk is
    made with, and whether anything still waits."""
    try:
        _note_made_with(ctx, ran=True)
        if not ctx.waits_for:
            _answered(ctx)
            _note_made_with(ctx, ran=True)
    except (OSError, RushesError) as e:  # the run has its own result; what is not settled stays held
        log(f"publish: whether the video is that of the edit was not noted ({e})")


def _edit_is_over(ctx: Ctx, names: list[str], ok: bool) -> bool:
    """The video is finished: this run did every step, or those it left out stand as well. One that was finished before is
    so again once nothing is behind the part that was made again, whatever version made the rest."""
    stages, skip = load_stages(), ctx.p("stages.skip") or []
    again = _open_edit().after(ctx, names, ok, stage_graph(ctx.profile, stages))
    if again is not None or not ok:
        return bool(again)
    kept = importlib.import_module(".kept", __package__)
    return all(n in names or n in skip or kept.finished(ctx, st) for n, st in stages.items())


def _run_and_repair(ctx: Ctx, start: str | None, stop: str | None, force: bool, only: list[str] | None, names: list[str]) -> bool:
    """The run, and once more from the step that QA's own repair changes."""
    ran = ctx._shared["ran"]
    ok = _run(ctx, start, stop, force, only)
    if ok:
        importlib.import_module(".kept", __package__).remember(ctx, names)
    heal = ctx._shared.pop("qa_heal", None)
    if ok or not heal or ctx.p("review.signoff", False):
        return ok
    if not (heal := _useful_heal(ctx, heal, ran)):
        log("qa: no automatic repair would change this result; not rendering again")
        return ok
    restart = "cut" if heal.get("edges") else "audio" if heal.get("audio") else "graphics"
    retry_stop = max(only, key=STAGE_NAMES.index) if only else stop
    if not heal.get("overlays") and not _repair_changes_the_edit(ctx, heal, restart):
        log(f"qa: the repair of {', '.join(sorted(heal))} leaves the edit as it was; nothing is run again")
        ctx.failed = "qa"
        return False
    if heal.get("edges") or heal.get("overlays"):
        jsave(ctx.w("qa-heal.json"), heal)
    log(f"qa: repairing {', '.join(sorted(heal))} once; re-running {restart} onward through {retry_stop or 'the run'}")
    ctx.events.notice(
        "notice",
        f"QA repaired {', '.join(sorted(heal))} automatically and is re-checking once",
    )
    return _run(ctx, restart, retry_stop, False, None, force_audio=bool(heal.get("audio")))


def _repair_changes_the_edit(ctx: Ctx, heal: dict, restart: str) -> bool:
    """Try a QA repair on the step it changes, alone: does the cut plan (``work/edl.json``), or the finished voice
    (``work/voice_bus.wav``), come out different? When neither does, the same master would be rendered and fail the same
    checks, so the run ends with the first verdict and its files as they were. The trial is not on the event stream."""
    edl, bus, heal_file = ctx.w("edl.json"), ctx.w("voice_bus.wav"), ctx.w("qa-heal.json")
    if not (edl.is_file() if restart == "cut" else bus.is_file()):
        return True  # nothing to compare with
    live, ctx.events = ctx.events, Events(work_file=False)
    try:
        if restart == "cut" and _recut_differs(ctx, edl, heal_file, heal):
            return True
        if not heal.get("audio") or not bus.is_file():
            return False
        was = _sound(bus)
        return not _run(ctx, "audio", "audio", False, None, force_audio=True) or _sound(bus) != was
    finally:
        ctx.events = live


def _sound(path: Path) -> bytes:
    """A digest of the samples alone: the file around them carries the time it was made."""
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-c", "copy", "-f", "hash", "-"], capture_output=True
    )
    return r.stdout if r.returncode == 0 else hashlib.sha256(path.read_bytes()).digest()


def _recut_differs(ctx: Ctx, edl: Path, heal_file: Path, heal: dict) -> bool:
    """Plan the cut again with the repair's margins. Another plan (or a failure, which the full re-run reports) stays;
    the same plan is undone, times included, so the finished stages after it stay finished."""
    steps = STAGE_NAMES[STAGE_NAMES.index("cut") : STAGE_NAMES.index("scan") + 1]  # scan writes redactions into the plan
    made = [ctx.outdir / rel for rel, f in (load_state(ctx).get("files") or {}).items() if f.get("stage") in steps]
    runs = [state_path(ctx), heal_file, ctx.w("utilization.json"), ctx.w(SCHEDULE_FILE)]
    was = jload(edl)
    with tempfile.TemporaryDirectory(dir=ctx.outdir, prefix=".repair-") as d:
        kept = [(f, Path(d) / str(i)) for i, f in enumerate(dict.fromkeys([edl, *made, *runs])) if f.is_file()]
        for f, backup in kept:
            shutil.copy2(f, backup)
        jsave(heal_file, heal)
        if not _run(ctx, steps[0], steps[-1], False, None) or jload(edl) != was:
            return True
        heal_file.unlink(missing_ok=True)
        for f, backup in kept:
            shutil.copy2(backup, f)
    return False


def _useful_heal(ctx: Ctx, heal: dict, ran: set[str]) -> dict:
    """The part of QA's repair a second run could change. The audio stage gives the same sound for the same input, so
    one that already ran in this run (``ran``: its output was not reused) is not run again; bounds the finished edit was
    already made with (``work/qa-heal.json``) move nothing either."""
    out = {k: v for k, v in heal.items() if v and not (k == "audio" and "audio" in ran)}
    had = jload(ctx.w("qa-heal.json")) if ctx.w("qa-heal.json").exists() else {}
    bounds = {k: out[k] for k in ("edges", "overlays") if k in out}
    if bounds and all(had.get(k) == v for k, v in bounds.items()):
        out = {k: v for k, v in out.items() if k not in bounds}
    return out


@contextmanager
def run_lock(outdir: Path, *ctxs: Ctx) -> Iterator[RunLock]:
    """Hold ``outdir``'s run lock around ``_run`` calls on ``ctxs`` (``rushes draft``): released at the end, or, when
    an interrupted ``_run`` left stage threads behind, only once they have ended (``_release_when_done``). The runs'
    GPU leases go with it."""
    lock = RunLock(outdir)
    lock.__enter__()
    try:
        if len(ctxs) > 1:  # draft contexts release independently but reserve the GPU together
            owner = lease.open_run(ctxs[0]).owner
            for ctx in ctxs[1:]:
                lease.open_run(ctx, owner=owner)
        yield lock
    finally:
        _release_when_done(lock, list(ctxs))


def stragglers(ctx: Ctx) -> list:
    """Stage threads an interrupted ``_run`` on ``ctx`` could not join in time."""
    return list(ctx._shared.get("stragglers") or [])


def _release_when_done(lock: RunLock, ctxs: list[Ctx]) -> None:
    """Release the run lock and the runs' GPU leases (``rushes.lease``) now, or, when an interrupted run left stage
    threads that did not end in time (a long C call: ONNX, OpenCV), from a reaper once they have: no second run may
    start in the folder, or on the GPU, while they can still write there or use it. The reaper is not a daemon thread,
    so the process waits for it on exit; a second Ctrl-C ends the process, and its threads, lock and leases with it."""

    def release() -> None:
        try:
            for c in ctxs:
                lease.close_run(c)
        finally:
            lock.__exit__(None, None, None)

    alive = [t for c in ctxs for t in stragglers(c) if t.is_alive()]
    if not alive:
        release()
        return
    log(f"run: waiting for {', '.join(t.name for t in alive)} to end before the run folder is free (Ctrl-C again to quit now)")

    def reap() -> None:
        for t in alive:
            t.join()
        release()

    threading.Thread(target=reap, name="rushes-run-reaper", daemon=False).start()


def schedule_mode(ctx: Ctx) -> str:
    """``serial`` (``--serial``, ``hardware.schedule = "serial"``, ``RUSHES_SERIAL=1``) or ``dag`` (ADR 0020)."""
    if ctx.serial or os.environ.get("RUSHES_SERIAL") == "1" or ctx.p("hardware.schedule", "dag") == "serial":
        return "serial"
    return "dag"


def run_graph(ctx: Ctx, stages: dict[str, Stage], names: list[str]) -> dict[str, set[str]]:
    """The derived graph restricted to this run's stages (a dependency outside the run counts as finished)."""
    from .sched import restrict  # noqa: PLC0415

    return restrict(stage_graph(ctx.profile, stages), names)


def cpu_slots(ctx: Ctx) -> int:
    """``hardware.parallel``: stages at once on this machine's CPU lane; 0 = a quarter of the cores, 1 to 4."""
    n = int(ctx.p("hardware.parallel", 0) or 0)
    return n if n > 0 else max(1, min(4, ctx.compute_threads() // 4))


def placement(ctx: Ctx, st: Stage):  # noqa: ANN201 - rushes.sched.Placement
    """The lane a stage runs on and the memory it claims here (ADR 0020). An engine stage goes where its engine
    selection (the one its cache key uses) puts it; render and shorts where their encoder is; the rest on the CPU."""
    from .sched import Placement  # noqa: PLC0415

    if st.name in (ctx.p("stages.skip") or []) or not stage_enabled(ctx, st):
        return Placement("cpu", 0.0, free=True, cost=st.cpu_cost)
    if st.name in FRAME_STAGES:  # their frames may run on a worker, whatever bokeh's depth engine does
        try:
            lane = importlib.import_module(f"rushes.stages.{st.name}")._worker_lane(ctx, probe=True)
        except RushesError:
            lane = None
        # pieces shared with the worker (engines.frames.split) keep this machine's lane: its share runs here
        if lane is not None and importlib.import_module("rushes.engines.frames").shared(ctx, st.name) is None:
            return backend_placement(ctx, lane, lane.backend, cost=st.cpu_cost)
    if engine_in_use(ctx, st):
        try:
            bound = ctx.engines.select(st.engine, probe=True)
        except RushesError:
            return Placement("cpu", st.mem_gb, cost=st.cpu_cost)
        # a busy or unreachable worker hands the stage to a local backend (or another local engine) at run time: the
        # engine layer reports the backend it is about to use (ctx.on_backend) and the runner re-admits the stage there
        return backend_placement(ctx, bound, bound.backend, cost=st.cpu_cost)
    if st.name == "render":  # the delivery encode on a worker's encoder, when chosen or measured faster (#702)
        try:
            lane, _ = importlib.import_module("rushes.engines.encode").lane(ctx.for_stage("render"))
        except RushesError:
            lane = None
        if lane is not None:
            return backend_placement(ctx, lane, lane.backend, cost=st.cpu_cost)
    if st.name in ("render", "shorts"):
        from .hardware import delivery_encoder  # noqa: PLC0415

        try:
            codec = str(ctx.p("hardware.codec", "h264"))
            accel, _ = delivery_encoder(encode_choice(ctx), str(ctx.p("hardware.accel", "auto")), codec, ctx.caps)
        except Exception:  # noqa: BLE001 - placement never fails a run
            accel = "cpu"
        return Placement("cpu" if accel == "cpu" else f"gpu:{accel}", st.mem_gb, cost=st.cpu_cost)
    return Placement("cpu", st.mem_gb, cost=st.cpu_cost)


def backend_placement(ctx: Ctx, bound: Any, backend: str, *, cost: int = 1):  # noqa: ANN201 - rushes.sched.Placement
    """The lane and the local memory claim of ``bound`` (a BoundEngine) running on ``backend``: a remote worker's lane
    claims almost nothing here; a local backend the engine's own peak (``mem_gb``). Most engines share one model
    across their threads; engines that own one model per inference worker additionally declare a per-thread claim."""
    from .engines.ports import device_label  # noqa: PLC0415
    from .sched import Placement  # noqa: PLC0415

    if backend.startswith("remote:"):
        return Placement(device_label(bound.engine, backend), 0.25, cost=cost)
    mem = float(bound.manifest.mem_gb)
    # MediaPipe owns one model per inference worker. Its manifest is the one-instance claim; conservatively scale the
    # scheduler claim with the stage share (the engine splits roughly half of that share to instances).
    per_thread = mem / 2 if backend == "cpu" and getattr(bound.manifest, "id", "") == "matte/mediapipe" else 0.0
    return Placement("cpu" if backend == "cpu" else f"gpu:{backend}", mem, cost=cost, mem_per_thread_gb=per_thread)


HEAVY_ENGINE_FAMILIES = frozenset({"matte", "depth", "asr"})
FRAME_STAGES = ("skin", "bokeh")  # full-resolution frame work on a worker's GPU, a local GPU or the CPU (engines.frames)


PAIRED_WINDOW_S = 5.0


def _cold_start_remote(ctx: Ctx, stages: dict[str, Stage], names: list[str]):  # noqa: ANN201 - remote.Client | None
    """Give every configured worker (``RUSHES_REMOTE_URL`` and each paired one) its bounded cold-start window, all at
    once, before any heavy stage chooses a lane; the first one's client (its answer names the plan's decision)."""
    heavy = [st.engine for n in names if (st := stages[n]).engine in HEAVY_ENGINE_FAMILIES and engine_in_use(ctx, st)]
    heavy += [n for n in names if n in FRAME_STAGES and stage_enabled(ctx, stages[n])]
    remote = ctx.p("hardware.remote", "auto")
    if not heavy or remote == "off" or (ctx.p("hardware.accel", "auto") == "cpu" and remote != "on"):
        return None
    remote_api = importlib.import_module("rushes.engines.remote")
    try:
        cfgs = remote_api.configs_from_env()
    except (OSError, ValueError) as e:
        log(f"remote: invalid configuration during preflight ({e})")
        return None
    if not cfgs:
        return None
    allowed = set(ctx.p("hardware.remote_families") or ())
    if allowed and not allowed.intersection(heavy):
        return None
    cfgs = [c for c in cfgs if c.families is None or c.families.intersection(heavy)]
    if not cfgs:
        return None
    clients = [remote_api.shared_client(c) for c in cfgs]
    for client in clients:
        getattr(client, "missing_models", {}).clear()
        client.blocked_engines.clear()  # a later run rechecks a worker on which models may have been fetched meanwhile

    def waiting(e: RushesError, pause: float, elapsed: float) -> None:
        log(
            f"remote: worker cold-starting ({e.message}); retry in {pause:g}s "
            f"({elapsed:g}s elapsed, hardware.remote_cold_start_s)"
        )

    window = float(ctx.p("hardware.remote_cold_start_s", 90) or 0)

    def wait(client) -> None:  # noqa: ANN001
        try:
            # a paired computer is on or off, nothing starts it on demand: only time for a service that is just coming up
            client.wait_for_cold_start(min(window, PAIRED_WINDOW_S) if client.cfg.pin else window, waiting)
        except RushesError:
            pass  # the shared client's final unavailable answer makes all following selections local

    if len(clients) == 1:
        wait(clients[0])
    else:  # several workers: one window for all of them, not one after the other
        threads = [threading.Thread(target=wait, args=(c,), daemon=True, name="rushes-cold-start") for c in clients]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    return clients[0]


def _plan_model(ctx: Ctx, bound: Any, backend: str) -> tuple[str, tuple[str, ...], dict]:
    """Display model, registry model ids and resolved params for one concrete engine/backend candidate."""
    from .engines.ports import required_models  # noqa: PLC0415

    params = bound.params(ctx, backend, record=False)
    ids = required_models(bound.engine, params, backend)
    if bound.manifest.id == "asr/faster-whisper":
        from .engines.asr_model import profile_model  # noqa: PLC0415

        return profile_model(ctx.p), (), params
    return (ids[0] if len(ids) == 1 else ", ".join(ids) if ids else "none"), ids, params


def _plan_candidate(ctx: Ctx, bound: Any, backend: str) -> tuple[dict, tuple[str, ...]]:
    from .engines.ports import device_label  # noqa: PLC0415

    model, ids, params = _plan_model(ctx, bound, backend)
    return (
        {
            "engine": bound.manifest.id,
            "backend": backend,
            "lane": device_label(bound.engine, backend),
            "model": model,
            "params": params,
            "available": True,
        },
        ids,
    )


def _ensure_preflight_models(ctx: Ctx, stage_name: str, candidates: list[tuple[dict, tuple[str, ...]]]) -> None:
    """Verify/fetch every registry model a possible local fallback needs, before stage threads start. Where this
    computer has the model for its best device, one that only the next device would need (the smaller model of the CPU
    behind a graphics card) does not stop the run: it is named, and the step stops there should the first one fail."""
    from . import models  # noqa: PLC0415

    checked: set[str] = set()
    first = next((c["backend"] for c, _ in candidates if not c["backend"].startswith("remote:")), None)
    for candidate, ids in candidates:
        if candidate["backend"].startswith("remote:"):
            continue
        for model in ids:
            if model in checked:
                continue
            checked.add(model)
            try:
                models.model_path(model)
                continue
            except RushesError:
                pass
            fix, kind, cause = f"rushes models fetch {model}", "missing_tool", None
            why = f"model {model} is not downloaded"
            if ctx.p("models.auto_fetch_core", False):
                try:
                    models.fetch(model)
                    candidate["fetched"] = True
                    log(f"{stage_name} preflight: fetched {model} (models.auto_fetch_core)")
                    continue
                except RushesError as e:
                    why, kind, fix, cause = f"could not fetch model {model}: {e.message}", e.envelope_kind, e.fix or fix, e
            if candidate["backend"] != first:
                candidate.update(available=False, reason=why, fix=fix)
                log(f"{stage_name} preflight: no fallback to {candidate['backend']}, {why} ({fix})")
                continue
            err = StageFailed(f"{stage_name} preflight: {why}", kind=kind, fix=fix)
            err.stage = stage_name
            raise err from cause


def _with_better_model(sctx: Ctx, name: str, bound: Any) -> Any:
    """With ``models.auto_fetch_core`` the best model that fits is fetched, also when a smaller one is there to go on
    with. A fetch that fails (no network) costs the run nothing: it goes on with that one, and its notice."""
    better = next((n for n in getattr(bound, "notices", None) or () if n.get("kind") == "better_model"), None)
    if better is None or not sctx.p("models.auto_fetch_core", False):
        return bound
    from . import models  # noqa: PLC0415

    try:
        for model in better["models"]:
            models.fetch(model)
            log(f"{name} preflight: fetched {model} (models.auto_fetch_core)")
    except RushesError as e:
        log(f"{name} preflight: {e.message}; going on with the {better['to']} model")
        return bound
    return sctx.engines.select(bound.manifest.family)


def _check_chosen_devices(ctx: Ctx, stages: dict[str, Stage], names: list[str]) -> None:
    """A device the user chose by name is gone (``rushes.devices.missing``). With ``hardware.missing = "stop"`` and only
    the CPU left, the run ends here, before any work, instead of going on many times slower; otherwise it warns."""
    heavy = [n for n in names if stages[n].engine in HEAVY_ENGINE_FAMILIES and engine_in_use(ctx, stages[n])]
    if not heavy:
        return
    gone, left = importlib.import_module("rushes.devices").missing(ctx.p)
    if not gone:
        return
    why = "; ".join(gone)
    if left or ctx.p("hardware.missing", "fallback") != "stop":
        log(f"WARNING: {why}; this run uses {left or 'the CPU, which can be far slower'} instead")
        return
    err = StageFailed(
        f"{why}. Only the CPU is left, which can be far slower, so nothing was started",
        kind="engine_unavailable",
        fix="bring the device back and run again, or choose again with `rushes setup` (Settings in the studio); "
        "--set hardware.missing=fallback runs without it once",
    )
    err.stage = heavy[0]
    raise err


def _without_the_model(sctx: Ctx, name: str, family: str, bound: Any) -> tuple[Any, list[dict]]:
    """``bound`` without the workers that lack a model it needs, and those as rejected candidates of the plan.

    The worker advertises fetched registry models per engine. An absent field is an older/test manifest whose
    availability is unknown; an explicit list is authoritative. Every worker of a pool is asked: one that lacks the
    model leaves the pool (the others keep its pieces); when none is left the plan is local."""
    rejected: list[dict] = []
    remote_engine = getattr(bound.engine, "client", None)
    if remote_engine is None:
        return bound, rejected
    remote_api = importlib.import_module("rushes.engines.remote")
    members = list(getattr(bound.engine, "members", None) or [remote_engine])
    for backend in [b for b in bound.backends if b.startswith("remote:")]:
        candidate, ids = _plan_candidate(sctx, bound, backend)
        lacking = []
        for member in members:
            try:
                info = (member.health_or_known().get("engines") or {}).get(bound.manifest.id) or {}
            except RushesError:
                info = {}
            advertised = info.get("models")
            if missing := [model for model in ids if isinstance(advertised, list) and model not in advertised]:
                lacking.append((member, missing))
        for member, missing in lacking:
            fix = "; ".join(f"rushes models fetch {model}" for model in missing)
            reason = f"remote worker lacks model {', '.join(missing)}"
            shown = dict(candidate, available=False, reason=reason, fix=f"run on the worker: {fix}")
            shown |= {"lane": f"remote:{remote_api.machine_label(member)}", "computer": remote_api.computer_id(member)}
            rejected.append(shown)
            member.blocked_engines[bound.manifest.id] = reason
            member.missing_models[bound.manifest.id] = missing
            where = "planning a local lane" if len(lacking) == len(members) else "the other workers take its pieces"
            log(f"{name} preflight: {reason}; {where} ({shown['fix']})")
        if lacking:
            return sctx.engines.select(family), rejected
    return bound, rejected


def preflight_plan(ctx: Ctx, stages: dict[str, Stage], names: list[str]) -> dict[str, dict]:
    """Resolve heavy stages' engines, concrete models and every possible lane before ingest or any stage starts."""
    client = _cold_start_remote(ctx, stages, names)
    _check_chosen_devices(ctx, stages, names)
    cold = dict(getattr(client, "cold_start", {})) if client is not None else {}
    out: dict[str, dict] = {}
    ctx._shared["stage_plan"] = out
    for name in names:
        st = stages[name]
        if st.engine not in HEAVY_ENGINE_FAMILIES or not engine_in_use(ctx, st):
            continue
        sctx = ctx.for_stage(name)
        bound = _with_better_model(sctx, name, sctx.engines.select(st.engine))
        bound, rejected = _without_the_model(sctx, name, st.engine, bound)
        candidates = [_plan_candidate(sctx, bound, backend) for backend in bound.backends]
        if bound.local is not None:
            candidates += [_plan_candidate(sctx, bound.local, backend) for backend in bound.local.backends]
        primary = candidates[0][0]
        decision = "remote" if primary["backend"].startswith("remote:") else "local"
        unused = next((n for n in getattr(bound, "notices", None) or () if n.get("kind") == "remote_unused"), None)
        if rejected and decision == "local":
            decision = "local_remote_model_missing"
        elif cold.get("decision") == "local":
            decision = "local_after_cold_start"
        elif unused is not None and decision == "local":  # a configured worker passed over (an old wheel): say why
            decision = f"local_remote_{unused.get('reason_kind') or 'unused'}"
        plan = {
            **primary,
            "family": st.engine,
            "decision": decision,
            "waited_s": float(cold.get("waited_s") or 0.0),
            "attempts": int(cold.get("attempts") or 0),
            "candidates": [*rejected, *(candidate for candidate, _ids in candidates)],
        }
        if cold.get("reason"):
            plan["remote_reason"] = cold["reason"]
        elif unused is not None:
            plan["remote_reason"] = unused.get("reason")
        out[name] = plan
        _ensure_preflight_models(ctx, name, candidates)
    skip = ctx.p("stages.skip") or []
    for name in (n for n in names if n in FRAME_STAGES and n not in skip and stage_enabled(ctx, stages[n])):
        depth = (out.get(name) or {}).get("engine")
        if depth not in (None, "depth/flat"):  # bokeh with a depth model: that model's lane is the heavy part
            continue
        try:
            out[name] = importlib.import_module("rushes.engines.frames").plan(ctx.for_stage(name), name)
        except RushesError as e:  # the stage reports it when it runs
            log(f"{name} preflight: {e.message}")
            continue
        unused = out[name].get("remote_reason")  # a worker is set up and not used: say why, not only that this machine is
        log(f"{name}: frames on {out[name]['lane']} ({out[name]['why']}{f'; worker not used: {unused}' if unused else ''})")
    if "render" in names and "render" not in skip:  # where the delivery encode runs, once a worker could take it
        encode_api = importlib.import_module("rushes.engines.encode")
        try:
            if encode_api.worker_configured():
                out["render"] = row = encode_api.plan(ctx.for_stage("render"))
                log(f"render: delivery encode on {row['lane']} ({row['why']})")
        except RushesError as e:
            log(f"render preflight: {e.message}")
    return out


def cancel_run(ctx: Ctx) -> None:
    """Mark the run (every stage's view of it) cancelled: a stage that returns afterwards records "interrupted"."""
    ctx._shared["cancelled"] = True
    for cancel in list(ctx._shared.get("cancel_hooks") or ()):
        try:
            cancel()
        except Exception:  # noqa: BLE001 - one failing cancel hook must not leave the others running
            pass


def cancelled(ctx: Ctx) -> bool:
    return bool(ctx._shared.get("cancelled"))


def stop_threads(ex: Any, children: Any, timeout: float = 30.0) -> list[str]:
    """After an interruption reached the main thread: refuse new processes from the run's threads, kill the ones they
    started (ffmpeg, plugins and their groups), and join every stage and placement thread, so nothing of this run is
    still going when the run lock is released. The threads still alive after ``timeout`` (the run lock waits for them).

    Only this run's processes go (its ``Children``, plugins included: they start from its stage threads); the
    process-wide plugin registry (``subprocess_adapter.kill_live``) is for the signal handler about to end the process,
    never for one run among several in one interpreter (``rushes serve``)."""
    children.cancel()
    return ex.stop(timeout)


def encode_choice(ctx: Ctx) -> str:
    """``hardware.encode`` (the delivery encoder, ADR 0020 / finding 23): ``auto`` is the best working local one."""
    return str(ctx.p("hardware.encode", "auto") or "auto")


class Schedule:
    """work/schedule.json (``rushes.schedule/1``): per stage its lane, state, what it waits on, start and end."""

    def __init__(self, ctx: Ctx, names: list[str], deps: dict[str, set[str]], mode: str, plans: dict[str, dict] | None = None):
        self.ctx = ctx
        plans = plans or {}
        # Reporting is independent of stage output. Keep it out of transitive stage fingerprints.
        self.report = importlib.import_module(".work_report", __package__).work_report(ctx, names)
        self.doc = {
            "schema": "rushes.schedule/1",
            **self.report,
            "mode": mode,
            "deps": {n: sorted(deps.get(n, ())) for n in names},
            "stages": {
                n: {
                    "state": "pending",
                    "lane": (plans.get(n) or {}).get("lane"),
                    "waits_on": [],
                    "start": None,
                    "end": None,
                    "engine": (plans.get(n) or {}).get("engine"),
                    "model": (plans.get(n) or {}).get("model"),
                    "decision": (plans.get(n) or {}).get("decision"),
                    "waited_s": float((plans.get(n) or {}).get("waited_s") or 0.0),
                }
                for n in names
            },
        }
        self.lock = threading.Lock()
        self.write()

    def update(self, name: str, state: str, pl: Any, waits: list[str]) -> None:
        with self.lock:
            if state == "done":
                self.doc["unneeded"] = self.ctx.events.unneeded()
            rec = self.doc["stages"][name]
            rec["state"] = state
            rec["waits_on"] = list(waits) if state == "waiting" else []
            if pl is not None:
                rec["lane"] = pl.lane
            if state == "running":
                rec["start"] = round(time.time(), 3)
            elif state in ("done", "failed", "cancelled"):
                rec["end"] = round(time.time(), 3)
            self.write()
        if state == "waiting":
            self.ctx.events.waiting(name, list(waits), lane=pl.lane if pl is not None else None)

    def held(self, name: str, waits_for: str) -> None:
        """``name`` did not start: it waits for the person's answer about the cut, look, package or storyboard."""
        with self.lock:
            self.doc["stages"][name].update(state="waiting", waits_on=[f"person:{waits_for}"])
            self.write()

    def set_plan(self, doc: dict) -> None:
        """The plan of the whole run (`rushes.runplan`): expected times, who works on what, and the real times later."""
        with self.lock:
            self.doc["plan"] = doc
            self.write()

    def write(self) -> None:
        from .cache import atomic_write  # noqa: PLC0415

        try:
            with atomic_write(self.ctx.w(SCHEDULE_FILE)) as tmp:
                tmp.write_text(json.dumps(self.doc, indent=1), encoding="utf-8")
        except OSError as e:  # the schedule is for people and the GUI: never fail a run over it
            log(f"schedule: cannot write work/{SCHEDULE_FILE} ({e})")


def load_schedule(outdir: Path) -> dict:
    """The last run's work/schedule.json, or {}."""
    try:
        return json.loads(read_text_shared(Path(outdir) / "work" / SCHEDULE_FILE))
    except (OSError, ValueError):
        return {}


def _missing_inputs(ctx: Ctx, stages: dict[str, Stage], name: str, waiting_for: set[str]) -> list[str]:
    """What ``name`` waits for: the files its needs share with the unfinished stages it depends on."""
    from .sched import overlap  # noqa: PLC0415

    needs = stages[name].need_list(ctx.profile)
    out = [n for n in needs if any(overlap(n, m) for d in waiting_for for m in stages[d].footprint)]
    return out or sorted(waiting_for)


def _edits_lock(ctx: Ctx) -> contextlib.AbstractContextManager:
    """``EditsLock`` shared on the take folder (none when the take is not a folder)."""
    from .cache import EditsLock  # noqa: PLC0415

    return EditsLock(ctx.take, shared=True) if Path(ctx.take).is_dir() else contextlib.nullcontext()


def write_features(ctx: Ctx) -> None:
    """out/features.json (``rushes.features``) at the end of a completed run through qa, cached runs included:
    what the video used, with ``qa.expect_features`` checked over every section (the ones made after qa too). A
    summary, never a reason to fail the run."""
    if (load_state(ctx).get("stages", {}).get("qa") or {}).get("status") != "done":
        return
    from . import features, toolreport  # noqa: PLC0415

    try:
        rows = toolreport.collect(ctx.outdir, ctx.p, ctx._shared.get("tool_ready"), ctx.profile.section)
        doc = features.write(ctx.outdir, features.expected(ctx.p("qa.expect_features")), rows)
    except Exception as e:  # noqa: BLE001 - a summary must never fail finished work
        log(f"WARNING: out/features.json not written ({type(e).__name__}: {e})")
        return
    for name in (doc.get("expect") or {}).get("missing", []):
        log(f"features: WARNING: {features.message(name)}")
    issues = toolreport.unexpected(rows, ctx.p)
    for row in rows:
        if row["status"] == "best" or row in issues:
            log(f"tools: {toolreport.line(row)}")


def _run(
    ctx: Ctx, start: str | None, stop: str | None, force: bool, only: list[str] | None, *, force_audio: bool = False
) -> bool:
    from .hardware import max_memory_gb  # noqa: PLC0415
    from .sched import Executor, lane_kind  # noqa: PLC0415

    stages = load_stages()
    names = only or STAGE_NAMES[STAGE_NAMES.index(start or STAGE_NAMES[0]) : STAGE_NAMES.index(stop or STAGE_NAMES[-1]) + 1]
    mode = schedule_mode(ctx)
    deps = run_graph(ctx, stages, names)
    storyboard = importlib.import_module("rushes.storyboard.approve")
    ctx._shared["storyboard"] = gate = storyboard.open_run(ctx)
    now_names = names
    if gate is not None:  # the storyboard is judged once, when everything it is checked against is there
        light = {n for n in names if n in storyboard.LIGHT}
        deps = {n: d if n in light else d | light for n, d in deps.items()}
        if gate.closed:  # nothing is fetched or woken up for steps that may not start
            now_names = sorted(light, key=names.index)
    signoff = importlib.import_module(".signoff", __package__)
    cut_first = type(ctx) is Ctx and not signoff.overridden(ctx) and signoff.before(ctx, "matte") == ("cut",)
    ctx._shared.pop("after_the_cut", None)
    if cut_first:  # the question comes right after the cut: the same for the steps after it
        upto = {n for n in names if n in signoff.GROUPS["cut"]}
        deps = {n: d if n in upto else d | upto for n, d in deps.items()}
        cut_first = bool(signoff.holding(ctx, groups=("cut",)))
        if cut_first:
            now_names = [n for n in now_names if n in upto]
    workfiles = importlib.import_module(".workfiles", __package__)
    workfiles.before_run(ctx)  # what stopped and older runs left; the caller holds the folder's lock
    ctx.failed = ctx.waits_for = None
    ctx.model_notices.clear()  # run-scoped: notices told, failed auto-fetches, what transcribe's aligner found
    ctx._shared.pop("cancelled", None)  # a Ctx reused for another run (serve) starts uncancelled
    ctx._shared.pop("cancel_hooks", None)
    ctx._shared.pop("stragglers", None)
    ctx._shared.pop("utilization", None)
    ctx._shared.pop("utilization_recorder", None)
    ctx._shared.pop("utilization_warning", None)
    ctx._shared.pop("tool_ready", None)
    ctx._shared.pop("said_left_out", None)
    ctx._shared.pop("space_notice", None)
    if "qa" in names and "qa" not in (ctx.p("stages.skip") or []):
        from . import toolreport  # noqa: PLC0415

        ready = toolreport.machine(ctx.p, ctx.profile.section)
        ctx._shared["tool_ready"] = ready
        for message in toolreport.preflight(ctx.p, ready, names):
            log(f"tools: {message}")
    runplan = importlib.import_module(".runplan", __package__)
    inventory = runplan.Inventory(ctx)  # asks every computer at once while the engines are chosen
    lease.open_run(ctx)  # held until the run lock goes (``_release_when_done``), across a QA repair re-run too
    try:
        # a finished stage needs no device: a missing worker or model never stops the run over it; neither does one whose
        # earlier result is still kept (an undone edit, #850)
        with one_look():
            if not force:
                _bring_back(ctx, stages, names, deps)
            done = set() if force else _standing(ctx, stages, names, deps)
        plans = preflight_plan(ctx, stages, [n for n in now_names if n not in done])
        if gate is not None:
            gate.preflight = lambda: preflight_plan(ctx, stages, [n for n in names if n not in done and n not in now_names])
        if cut_first:
            later = [n for n in names if n not in done and n not in signoff.GROUPS["cut"]]
            ctx._shared["after_the_cut"] = lambda: preflight_plan(ctx, stages, later)
    except RushesError as e:
        plans = ctx._shared.get("stage_plan") or {}
        ctx.failed = e.stage or next(iter(plans), names[0] if names else None)
        sched = Schedule(ctx, names, deps, mode, plans)
        ctx.events.start_run(
            ctx.outdir,
            names,
            take=str(ctx.take),
            profile=ctx.profile.name,
            mode=mode,
            deps={n: sorted(deps[n]) for n in names},
            stage_plan=plans,
            **sched.report,
        )
        if ctx.failed in sched.doc["stages"]:
            sched.update(ctx.failed, "failed", None, [])
        fields = failure_fields(ctx.failed or "", e.envelope_kind, e)
        if ctx.failed:
            mark(
                ctx,
                ctx.failed,
                "failed",
                key=None,
                secs=0.0,
                error=e.message,
                kind=e.envelope_kind,
                fix=e.fix,
                phase="preflight",
                **fields,
            )
        ctx.events.end_run(False, ctx.failed, kind=e.envelope_kind, message=e.message, fix=e.fix, **fields)
        return False
    if short := workfiles.lack_of_space(ctx, [n for n in names if n not in done]):
        log(f"WARNING: {short}")
        ctx._shared["space_notice"] = short  # told on the event stream too, by the first step (a notice needs one)
    sched = Schedule(ctx, names, deps, mode, plans)
    ctx.events.start_run(
        ctx.outdir,
        names,
        take=str(ctx.take),
        profile=ctx.profile.name,
        mode=mode,
        deps={n: sorted(deps[n]) for n in names},
        stage_plan=plans,
        **sched.report,
    )
    if slow := [n for n in ("skin", "bokeh") if n in now_names and n not in done and _will_run(ctx, stages[n])]:
        importlib.import_module(".engines.frames", __package__).say_before_start(ctx, slow)
    wake = importlib.import_module(".wake", __package__)
    asking = {n for n in now_names if wake.asks(ctx, n)}
    wake.for_run(ctx, asking if force or not asking else asking - _standing(ctx, stages, names, deps, asking.__contains__))
    recorder = None
    if bool(ctx.p("hardware.utilization", True)):
        # Sampling is run diagnostics, not stage output or stage-key material.
        try:
            Recorder = importlib.import_module(".utilization", __package__).Recorder
            recorder = Recorder(allotted=ctx.compute_threads())
            ctx._shared["utilization_recorder"] = recorder
            started, _ = _utilization_call(ctx, recorder, "start")
            if not started:
                recorder = None
        except Exception as e:  # noqa: BLE001 - diagnostics must never fail production work
            if not ctx._shared.get("utilization_warning"):
                log(f"WARNING: utilization recording disabled during setup ({type(e).__name__}: {e})")
                ctx._shared["utilization_warning"] = True
            recorder = None
    else:
        ctx.w("utilization.json").unlink(missing_ok=True)
    slots = cpu_slots(ctx)
    budget_gb = max_memory_gb(ctx.p("hardware.max_memory_gb", 0))
    rules = {
        "slots": lambda lane: slots if lane_kind(lane) == "cpu" else 1,
        "budget_gb": budget_gb,
    }
    # only of steps that may start: a run that waits for the storyboard promises no time or device for the others
    plan = runplan.begin(ctx, stages, now_names, deps, done, plans, inventory, sched.set_plan, serial=mode == "serial", **rules)
    back: list[str] = []  # computers that came back: used from the next stage that starts alone, never inside one
    ok = False

    def on_state(n: str, state: str, pl: Any, waits: list[str]) -> None:
        sched.update(n, state, pl, waits)
        if state == "failed" and (asks := waiting_for(ctx, n, {n: state})):
            sched.held(n, asks)
        if plan is not None:
            try:
                plan.on_state(n, state)
            except Exception as e:  # noqa: BLE001 - the plan is a help, never a reason to stop
                log(f"schedule: {type(e).__name__}: {e}")

    def one(n: str, pl: Any) -> bool:
        sctx = ctx if mode == "serial" else ctx.for_stage(n)
        if mode == "serial":
            ctx.failed = n

        def on_backend(bound: Any, b: str) -> None:
            lease.for_stage(sctx, b)  # a local GPU is reserved for the rest of the run (rushes.lease)
            ex.relane(n, backend_placement(ctx, bound, b, cost=stages[n].cpu_cost))

        if back and set(ex.running()) <= {n}:
            runplan.welcome(back)
            back.clear()
            if stages[n].engine in HEAVY_ENGINE_FAMILIES and engine_in_use(ctx, stages[n]):
                _without_the_model(sctx, n, stages[n].engine, sctx.engines.select(stages[n].engine))
        sctx.on_backend = on_backend
        sctx.park = lambda why: ex.parked(n, why)  # a GPU wait frees the stage's slot and memory claim
        sctx.claim_gb = lambda gb: ex.claim(n, max(gb, pl.mem_gb))
        sctx.room_gb = lambda: budget_gb - sum(p.mem_gb for m, p in ex.running().items() if m != n and not p.free)
        try:
            compute = importlib.import_module(".compute", __package__)
            with compute.share(pl.threads or ctx.compute_threads()):
                rerun = (force and (not only or n in only)) or (force_audio and n == "audio")
                rerun = rerun or (ctx.retry_model and _retried(ctx, load_state(ctx)["stages"].get(n) or {}))
                return run_stage(sctx, stages[n], force=rerun, lane=pl.lane)
        finally:
            sctx.on_backend = None
            sctx.park = None
            sctx.room_gb = None
            sctx.claim_gb = None

    children = procs.Children()  # what the stage and placement threads start (an interruption stops them)
    ex = Executor(
        names,
        deps,
        lambda n: placement(ctx, stages[n]),
        one,
        **rules,
        budget_threads=ctx.compute_threads(),
        serial=mode == "serial",
        on_state=on_state,
        rank=plan.rank if plan is not None else None,
        background=[n for n in names if LAYERS.get(n) == "derived"],
        missing=lambda n, w: _missing_inputs(ctx, stages, n, w),
        thread_init=children.bind,
    )
    if plan is not None:
        plan.watch(back.extend)
    try:
        out = ex.run()
        ctx.failed = ctx.events.really_failed(out.failed)
        ok = out.ok
        if not ok and (asks := waiting_for(ctx, ctx.failed, out.states)):
            ctx.waits_for = asks
            _rest_waits(ctx, asks, names)
        from . import generated_media, job_report  # noqa: PLC0415

        with _still_made_by(ctx, "out/meta.json"):  # the video and the thumbnails came after it: now all is known
            generated_media.finish(ctx)

        jobs = not job_report.STAGE_JOBS.keys().isdisjoint(names)
        check = "qa" in names or (jobs and ctx.o("qa.json").exists())
        if check and (ok or ctx.failed == "qa") and "qa" not in (ctx.p("stages.skip") or []):
            with _still_made_by(ctx, "out/qa.json"):
                lost = job_report.finish_report(ctx)
            if lost and ok:
                message = f"QA failed first_choice: missing editing skills for {', '.join(lost)}"
                checks = read_artifact(ctx.o("qa.json"), "qa")["failed_checks"]
                error = StageFailed(
                    message,
                    "gate_failed",
                    job_report.SKILLS_FIX,
                    title="The final check failed",
                    detail=message,
                    failed_checks=checks,
                )
                ctx.events.stage_start("qa", LAYERS.get("qa"))
                ctx.events.gate("first_choice", False)
                _stage_failure(
                    ctx, "qa", 0.0, message, {"kind": error.kind, "fix": error.fix, **failure_fields("qa", error.kind, error)}
                )
                if "qa" in names:
                    sched.update("qa", "failed", None, [])
                ctx.failed, ok = "qa", False
            elif ok and "qa" not in names:
                previous = load_state(ctx)["stages"].get("qa", {})
                failed = [c["id"] for c in previous.get("failed_checks", [])]
                if failed == ["first_choice"] and read_artifact(ctx.o("qa.json"), "qa")["pass"]:
                    # The only failed proof was repaired. Leave the QA key invalid until the master is checked again.
                    mark(ctx, "qa", "done", key=None)
        elif jobs:
            job_report.attempts(ctx)
        if ok and "qa" in names:
            write_features(ctx)
        # the mezzanine goes once nothing in this run reads it any more (render, qa, a reframed Short): the runner owns
        # its lifetime, so no derived output waits for the master (docs/explanation/pipeline-order.md)
        importlib.import_module(".mezzanine", __package__).release_after_run(ctx, out.states, ok)
        return ok
    except BaseException as e:  # the open stages get their error events; the exception goes on to the CLI
        if mode == "dag":
            # the stage and placement threads never see the interruption (it reaches the main thread only): cancel,
            # kill what they started and join them before the run lock is released (a second run cannot race them)
            running = list(ex.running())
            cancel_run(ctx)
            alive = stop_threads(ex, children)
            ctx._shared["stragglers"] = alive  # run() holds the lock until they end
            ctx.failed = ctx.failed or ex.failed or (running[0] if running else None)
            done_now = {k for k, r in load_state(ctx)["stages"].items() if r.get("status") == "done"}
            for n in [r for r in running if r not in done_now]:  # never leave "running" behind
                mark(ctx, n, "failed", key=None, error="interrupted" if isinstance(e, KeyboardInterrupt) else str(e)[:2000],
                     kind="interrupted" if isinstance(e, KeyboardInterrupt) else "internal")  # fmt: skip
        ctx.events.abort(e)
        ctx.failed = ctx.events.really_failed(ctx.failed)  # not the step that only waited for a person
        raise
    finally:
        if plan is not None:
            runplan.close(ctx, plan, ok)
        if recorder is not None and ctx._shared.get("utilization_recorder") is recorder:
            from .artifacts import write_artifact  # noqa: PLC0415

            finished, report = _utilization_call(ctx, recorder, "finish")
            if finished and isinstance(report, dict):
                try:
                    write_artifact(ctx.w("utilization.json"), "utilization", report)
                    ctx._shared["utilization"] = report
                except Exception as e:  # noqa: BLE001 - diagnostics must never fail production work
                    if not ctx._shared.get("utilization_warning"):
                        log(f"WARNING: utilization report disabled while writing ({type(e).__name__}: {e})")
                        ctx._shared["utilization_warning"] = True
            ctx._shared.pop("utilization_recorder", None)
        ctx.events.end_run(ok, ctx.failed)
