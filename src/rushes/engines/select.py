"""Engine selection: the profile picks the engine, the licence gate filters, hardware picks the backend (ADR 0011).

``<family>.engine`` names an engine id (or its short name without the family, ``birefnet`` for ``matte/birefnet``),
or ``auto`` for the first registered engine (registration order is the fixed,
documented order) that passes the licence gate and has a backend whose probe passes. ``hardware.accel`` set to a
model-runtime backend (``ENGINE_BACKENDS``: cpu, cuda, rocm, ...) restricts engines to that one plus CPU; encoder-only
values (vaapi, qsv, ...) do not. Subprocess (plugin) engines run only when listed in ``plugins.allow``. The selected
engine's own params schema checks ``<family>.params`` (``profile_invalid`` on a bad or unknown key).

Invariants:
- Only an exact grant selects a managed plugin. Test: tests/test_plugin_selection.py::test_grant_is_local_to_one_selection
- CPU-only acceleration restricts engine selection to CPU. Test: tests/test_engines.py::test_accel_cpu_restricts_backends
- Automatic selection skips engines that require an explicit choice. Test: tests/test_graphics_cinetic.py::test_auto_never_picks_an_explicit_only_engine
"""

from __future__ import annotations

import difflib
import importlib
import shutil
from collections.abc import Callable
from typing import TYPE_CHECKING

import jsonschema

from ..contract import RushesError
from ..hardware import MODEL_BACKENDS, available_backends, model_backend
from ..util import log
from .ports import ENGINE_BACKENDS, PORTS, BoundEngine, Engine, EngineError, Port

if TYPE_CHECKING:
    from ..pipeline import Ctx


def allowed(engine: Engine, allow: set[str]) -> bool:
    """In-process engines are permissive by construction; plugins need an explicit opt-in (ADR 0003)."""
    return engine.manifest.isolation == "inproc" or engine.manifest.id in allow


def probed_backends(engine: Engine, accel: str = "auto") -> tuple[str, ...]:
    prefs = list(engine.manifest.backends)
    accel = model_backend(accel)
    if accel in ENGINE_BACKENDS:
        kept = [b for b in prefs if b in (accel, "cpu")]
        if kept != prefs:
            log(f"{engine.manifest.id}: hardware.accel = {accel} restricts backends to {', '.join(kept) or 'none'}")
        prefs = kept
    ok = [b for b in prefs if engine.probe(b)]
    return tuple([b for b in ok if b != "cpu"] + [b for b in ok if b == "cpu"])


def _refuse_installed_plugin(family: str, choice: str, allow: set[str], engines: dict, stage: str | None) -> None:
    """``<family>.engine`` names an installed plugin (``rushes-engine-<name>`` on PATH) the profile did not opt in to:
    ``licence_blocked``. The plugin is never started, so its manifest is not read."""
    if choice == "auto" or choice in engines or f"{family}/{choice}" in engines:
        return
    eid = choice if "/" in choice else f"{family}/{choice}"
    exe = f"rushes-engine-{eid.split('/')[-1]}"
    if eid not in allow and shutil.which(exe):
        raise RushesError(
            "licence_blocked",
            f"{family}.engine = {choice!r} is an installed plugin engine that is not opted in",
            fix=f'read its licence ({exe} --licence), then add plugins.allow = ["{eid}"] to the profile',
            stage=stage,
        )


def _resolve(  # noqa: ANN202
    port: Port,
    choice: str,
    allow: set[str],
    accel: str,
    stage: str | None,
    caps: dict | None = None,
    offered: Callable[[Engine], bool] | None = None,
):
    """The one resolver: (engine, probed backends) for a family, or a RushesError saying why not. ``offered(engine)``
    (a configured remote worker advertises it, `remote.offers`) makes an engine with no local backend a candidate too;
    its local backends are then ``()``."""
    family = port.family
    engines = port.engines()
    if family == "graphics" and allow:
        # Graphics fingerprints the adapters. Changing a renderer should leave other engine families cached.
        managed = importlib.import_module("rushes.plugin_render")
        engines.update(managed.permitted(allow))
    _refuse_installed_plugin(family, choice, allow, engines, stage)
    if not engines:
        raise EngineError(
            "unavailable",
            f"no engines registered for {family}",
            fix="install the extra or plugin that provides one, or skip the stage",
            stage=stage,
        )
    if choice == "auto":
        cands = [e for e in engines.values() if not e.manifest.explicit_only]
        cands.sort(key=lambda e: not e.manifest.preferred)  # stable: the rest keep their registration order
    elif choice in engines:
        cands = [engines[choice]]
    elif "/" not in choice and f"{family}/{choice}" in engines:  # short name: matte.engine = "birefnet"
        cands = [engines[f"{family}/{choice}"]]
    else:
        raise RushesError(
            "profile_invalid",
            f"{family}.engine = {choice!r} is not a known engine",
            fix=f"use auto or one of: {', '.join(engines)}",
            stage=stage,
        )
    blocked, unavailable = [], []
    for eng in cands:
        if not allowed(eng, allow):
            blocked.append(eng.manifest)
            continue
        backends = probed_backends(eng, accel)
        if caps is not None:  # doctor: also honour what detection found on this machine
            have = set(available_backends(caps))
            backends = tuple(b for b in backends if b in have or b not in ENGINE_BACKENDS)
        if backends or (offered is not None and offered(eng)):
            return eng, backends
        unavailable.append(eng.manifest.id)
    if blocked and not unavailable:
        ids = ", ".join(f"{m.id} ({m.licence})" for m in blocked)
        raise RushesError(
            "licence_blocked",
            f"{family}: plugin engine(s) not opted in: {ids}",
            fix=f'add the engine id to plugins.allow in the profile, e.g. plugins.allow = ["{blocked[0].id}"], after reading its licence',
            stage=stage,
        )
    raise EngineError(
        "unavailable",
        f"{family}: no backend passed its probe for {', '.join(unavailable)} (hardware.accel = {accel})"
        + (f"; not opted in: {', '.join(m.id for m in blocked)}" if blocked else ""),
        fix="set hardware.accel = auto or cpu, or install the engine's runtime",
        stage=stage,
    )


def _local_accel(accel: str, selected: dict) -> str:
    """Run automatic choices on the tested backend while respecting explicit hardware settings."""
    backend = selected.get("backend")
    if selected.get("computer") == "local" and backend in MODEL_BACKENDS:
        if backend == "cpu" or model_backend(accel) not in ENGINE_BACKENDS:
            return backend
    return accel


def plan_family(port: Port, profile, caps: dict | None = None, offered: Callable[[Engine], bool] | None = None):  # noqa: ANN001, ANN201
    """(engine id, probed backends, manifest) a run would use for this port: what `rushes doctor` reports.

    Same licence gate, ``plugins.allow``, ``<family>.engine`` and ``hardware.accel`` rules as `select`; with ``caps``
    (from `hardware.detect`) backends the machine does not offer are dropped too. ``offered``: as in `_resolve` (an
    engine a healthy remote worker advertises counts even with no local backend).
    """
    selected = importlib.import_module(".model_pin", __package__).decision(profile, port.family, None)
    allow = set(profile.get("plugins.allow") or [])
    choice = selected.get("engine") or profile.get(f"{port.family}.engine", "auto") or "auto"
    accel = _local_accel(profile.get("hardware.accel", "auto") or "auto", selected)
    eng, backends = _resolve(port, choice, allow, accel, None, caps, offered)
    return eng.manifest.id, backends, eng.manifest


def ledger(ctx: Ctx):  # noqa: ANN201 - remote.Ledger | None
    """What each paired computer does in this stage, kept in its record; one left out is said once per stage and reason."""
    if not ctx.stage:
        return None
    remote_api = importlib.import_module("rushes.engines.remote")
    stage, said = ctx.stage, ctx._shared.setdefault("said_left_out", set())

    def notice(message: str, fix: str, models: list[str] | None) -> None:
        if stage in ctx.events.open_stages and (stage, message) not in said:
            said.add((stage, message))
            ctx.events.notice("notice", message, fix=fix, models=models, stage=stage)

    return remote_api.Ledger(lambda: ctx.state.setdefault("stages", {}).setdefault(stage, {}), notice)


def select(family: str, ctx: Ctx, *, remote: str | None = None, probe: bool = False, choice: str | None = None) -> BoundEngine:
    """The engine for ``family`` with its probed backends. ``remote`` overrides ``hardware.remote`` (``"off"`` never
    asks a remote worker). ``probe`` is for cache keys: a busy worker is neither waited for nor failed on, and stays
    in front. ``choice`` overrides ``<family>.engine`` (a stage's fallback from an optional engine to the built-in one)."""
    allow = set(ctx.p("plugins.allow") or [])
    if allow:
        from .subprocess_adapter import discover  # noqa: PLC0415

        discover(allow)
    port = PORTS.get(family)
    if port is None:
        near = difflib.get_close_matches(family, list(PORTS), n=1)
        raise EngineError(
            "unavailable",
            f"no engines registered for {family}",
            fix=(f"did you mean '{near[0]}'? (a profile section named {family!r} holds only engine and params keys)")
            if near
            else "install the extra or plugin that provides one, or skip the stage",
            stage=ctx.stage,
        )
    selected = importlib.import_module(".model_pin", __package__).decision(ctx.profile, family, ctx.stage)
    if selected.get("reason"):
        error = EngineError("unavailable", selected["reason"], fix="Choose another model in Settings under Local models.")
        error.fallback = False
        raise error
    choice = choice or selected.get("engine") or ctx.p(f"{family}.engine", "auto") or "auto"
    accel = _local_accel(ctx.p("hardware.accel", "auto") or "auto", selected)
    # Transport code is loaded only when selection runs.  Keeping the import out of the static stage-code graph means
    # an HTTP/lease change does not invalidate cached stage pixels.
    remote_api = importlib.import_module("rushes.engines.remote")

    remote = remote or ctx.p("hardware.remote", "auto") or "auto"
    if selected.get("computer") == "local":
        remote = "off"
    families = ctx.p("hardware.remote_families") or None
    eng, backends = _resolve(
        port,
        choice,
        allow,
        accel,
        ctx.stage,
        offered=lambda e: remote_api.offers(e, accel, remote=remote, families=families, decision=selected),
    )
    worker_only = not backends
    notices: list[dict] = []

    eng, backends = remote_api.wrap(
        eng,
        backends,
        accel,
        remote=remote,
        families=families,
        policy=remote_api.policy_from(ctx.p),  # busy policy changes where/when work runs, not its result
        notify=lambda s: ctx.events.progress(message=s),
        resume=lambda: ctx.events.end_message(),
        notices=notices,
        probe=probe,
        warn=lambda s: ctx.events.notice("warning", s, stage=ctx.stage) and None,
        ledger=None if probe else ledger(ctx),
        decision=selected if selected.get("engine") == eng.manifest.id else None,
        stop_missing=ctx.p("hardware.missing", "fallback") == "stop",
    )
    if not backends:  # chosen for the worker only, and the worker is not usable now: the local choice after all
        eng, backends = _resolve(port, choice, allow, accel, ctx.stage)
        for n in notices:  # the busy notice could not name where the work goes: another engine, on this machine
            if n.get("to") == "a local engine":
                n["to"] = f"{eng.manifest.id} on {backends[0]}"
    if not probe and (n := _chosen_gpu_gone(eng, backends, accel)) is not None:
        notices.append(n)
        ctx.events.notice("warning", n["message"], fix="rushes doctor shows why", stage=ctx.stage)
    where = str(ctx.p(f"hardware.where.{ctx.stage}", "auto") or "auto") if ctx.stage else "auto"
    if not probe and where != "auto":
        from ..hardware import where_problem  # noqa: PLC0415

        why = where_problem(where, ctx.profile.get("hardware.remote", "auto"), tuple(backends))
        if why is not None:  # the device chosen for this stage cannot run it: said, never a quiet move (#84)
            n = {"kind": "device_unsupported", "engine": eng.manifest.id, "to": backends[0] if backends else None}
            n["message"] = f"{ctx.stage}: {why}; it runs on {backends[0] if backends else 'nothing'} instead"
            notices.append(n)
            ctx.events.notice("warning", n["message"], fix="choose another device for it in Where steps run", stage=ctx.stage)
    if (
        not probe
        and ctx.stage == family
        and not backends[0].startswith("remote:")
        and (n := _better_model(eng, backends[0], ctx))
    ):
        notices.append(n)
        if n["message"] not in ctx.model_notices and ctx.events.notice(
            "notice", n["message"], fix=n["fix"], models=n["models"], stage=ctx.stage
        ):
            ctx.model_notices.add(n["message"])  # once per run; not said while the run is only being planned
    bound = BoundEngine(eng, backends)
    bound.notices = notices
    check_params(port, bound, ctx)
    if worker_only and backends and not probe:  # the worker may still refuse at run time: keep the local choice
        try:
            leng, lbackends = _resolve(port, choice, allow, accel, ctx.stage)
            local = BoundEngine(leng, lbackends)
            check_params(port, local, ctx)
            bound.local = local
        except RushesError:
            pass  # nothing runs here: a refusal fails the stage, as before
    return bound


def _better_model(eng: Engine, backend: str, ctx: Ctx) -> dict | None:
    """The engine's own notice that its ``"auto"`` choice had to do with less than what fits this machine, if any."""
    ask = getattr(getattr(eng, "inner", eng), "better_model", None)
    return ask(BoundEngine(eng, (backend,))._given(ctx), backend) if callable(ask) else None


def _chosen_gpu_gone(eng: Engine, backends: tuple[str, ...], accel: str) -> dict | None:
    """``hardware.accel`` names a GPU this engine can use, but nothing except the CPU is left: said in the run and kept
    in the stage record, never a quiet move to a much slower device."""
    accel = model_backend(accel)
    if accel not in MODEL_BACKENDS or accel in ("cpu", "openvino") or accel not in eng.manifest.backends:
        return None
    if tuple(backends) != ("cpu",):
        return None
    eid = eng.manifest.id
    msg = f"the chosen GPU (hardware.accel = {accel}) cannot run {eid} here; running it on the CPU, which can be far slower"
    return {"kind": "device_missing", "engine": eid, "from": accel, "to": "cpu", "message": msg}


def check_params(port: Port, bound: BoundEngine, ctx: Ctx) -> None:
    """Unknown ``<family>.params`` keys (declared by no engine) and values the engine's schema rejects are profile errors."""
    fam = port.family
    section = ctx.profile.section(f"{fam}.params")
    known = set(port.params_schema()["properties"])
    for k in section:
        if k not in known:
            hint = difflib.get_close_matches(k, sorted(known), n=1)
            raise RushesError(
                "profile_invalid",
                f"{fam}.params.{k}: no {fam} engine declares this parameter",
                fix=(f"did you mean {fam}.params.{hint[0]}?" if hint else f"known: {', '.join(sorted(known)) or 'none'}"),
                stage=ctx.stage,
            )
    m = bound.manifest
    errs = sorted(jsonschema.Draft202012Validator(m.params_schema).iter_errors(bound.params(ctx, record=False)), key=str)
    if errs:
        e = errs[0]
        where = ".".join(str(x) for x in e.absolute_path)
        raise RushesError(
            "profile_invalid",
            f"{fam}.params{'.' + where if where else ''}: {e.message} (engine {m.id})",
            fix=f"fix the value in the profile; {m.id} accepts: {', '.join(sorted((m.params_schema.get('properties') or {}))) or 'no params'}",
            stage=ctx.stage,
        )


class Engines:
    """``ctx.engines``: what stages call."""

    def __init__(self, ctx: Ctx):
        self._ctx = ctx

    def select(self, family: str, *, remote: str | None = None, probe: bool = False, choice: str | None = None) -> BoundEngine:
        return select(family, self._ctx, remote=remote, probe=probe, choice=choice)
