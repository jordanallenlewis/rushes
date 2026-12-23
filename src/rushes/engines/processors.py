"""The processors of paired computers as devices of their own, beside their GPUs.

Engine selection offers a worker's GPU only: on its own a second processor is rarely the best device for a model. But a
stage that has independent pieces of plain processor work can have some of them done there while this computer does the
others. `Processors` is that: the paired computers whose worker offers one engine on its ``cpu`` backend, with as many
places as each one says (``cpu_jobs`` of its health answer), through the same client, leases and file store as its GPU.

It is a device with its own switch: ``cpu`` in a paired computer's ``off`` list (`rushes.workers`), like any of its GPUs.
``hardware.remote = "off"`` and ``hardware.remote_families`` apply as for every engine.

Invariants:
- A processor that is switched off, or a worker without the engine at this version, gets nothing. Test: tests/test_matte_finish.py::test_only_a_worker_that_offers_the_engine_and_is_switched_on_takes_pieces
- A failing processor is said once, not asked again in this run, and its piece is made here. Test: tests/test_matte_finish.py::test_a_failing_processor_hands_its_piece_back_and_is_said_once
"""

from __future__ import annotations

import dataclasses
import importlib
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..util import log
from .ports import PORTS, EngineCtx, EngineError

if TYPE_CHECKING:
    from ..pipeline import Ctx

BACKEND = "remote:cpu"
UPLOAD_BYTES_S = 60e6  # assumed for a worker whose upload was never measured (`frames.transfer_rate`): slow gigabit
UPLOAD_S_PER_FRAME = 0.05  # sending the source may take this long per frame of the edit; the work is about 0.4 s each


class Processors:
    def __init__(self, engine: Any, clients: list[tuple[Any, int]], warn: Any = None):
        remote_api = importlib.import_module("rushes.engines.remote")
        self.engines = {id(c): remote_api.RemoteEngine(engine, c, warn=warn) for c, _ in clients}
        self.free = {id(c): n for c, n in clients}
        self.clients = [c for c, _ in clients]
        self.warn = warn or (lambda _s: None)
        self.lock = threading.Lock()
        self.places = sum(self.free.values())
        self.stopped = False

    @classmethod
    def of(cls, ctx: Ctx, engine_id: str, source: Path, frames: int) -> Processors | None:
        """The processors that may take pieces of ``engine_id`` in this run, or None. ``source`` is the file every piece
        needs: a worker that would have to be sent it for longer than the work saves is left out."""
        remote_api = importlib.import_module("rushes.engines.remote")
        importlib.import_module("rushes.engines").builtin_ports()
        family = engine_id.split("/", 1)[0]
        engine = PORTS[family].engines()[engine_id]
        families = ctx.p("hardware.remote_families") or None
        if str(ctx.p("hardware.remote", "auto") or "auto") == "off" or (families and family not in families):
            return None
        try:
            configs = [c for c in remote_api.configs_from_env() if c.families is None or family in c.families]
        except (OSError, ValueError):
            return None
        clients = []
        for cfg in configs:
            client = remote_api.shared_client(cfg)
            if not offers_processor(engine, client):
                continue
            if too_large(client, source, frames):
                log(
                    f"{ctx.stage}: the processor of {remote_api.machine_label(client)} is not used: sending the source takes too long"
                )
                continue
            clients.append((client, jobs(client)))
        if not clients:
            return None
        return cls(engine, clients, warn=lambda s: ctx.events.notice("warning", s, stage=ctx.stage))

    def take(self) -> Any | None:
        """A client with a free place, held until `give`; None when all are taken."""
        with self.lock:
            client = max(self.clients, key=lambda c: self.free[id(c)], default=None)
            if client is None or self.free[id(client)] <= 0:
                return None
            self.free[id(client)] -= 1
            return client

    def give(self, client: Any) -> None:
        with self.lock:
            self.free[id(client)] += 1

    def stop(self) -> None:
        """The stage stopped (cancelled, or a piece failed): end the jobs there too."""
        self.stopped = True
        for engine in self.engines.values():
            engine.cancel_all()

    def run(self, client: Any, req: Any, ctx: EngineCtx) -> Any | None:
        """``req`` on that computer's processor, or None when it could not do it (said, and it gets no more pieces)."""
        try:
            return self.engines[id(client)].run(req, dataclasses.replace(ctx, backend=BACKEND, params={}))
        except EngineError as e:
            if self.stopped or (ctx.cancelled is not None and ctx.cancelled()):
                raise
            with self.lock:
                first = client in self.clients
                self.clients = [c for c in self.clients if c is not client]
            if first:
                msg = f"the paired computer's processor stopped helping ({e.message}); this computer does its pieces"
                log(f"WARNING: {msg}")
                self.warn(msg)
            return None

    def finish(self, client: Any, req: Any, low: Path, work_width: int, temporal: float, ctx: EngineCtx) -> Any | None:
        """The second half of a matte piece (`rushes.engines.matte.FINISH_PLACE`)."""
        types = importlib.import_module("rushes.engines.matte_finish")
        sent = types.MatteFinishReq(
            req.rush, low, req.f0, req.f1, req.fps, work_width, temporal, req.tail_clone, req.temporal_reset
        )
        ctx.log(f"finishing frames {req.f0}..{req.f1} on the paired computer's processor")
        return self.run(client, sent, ctx)


def offers_processor(engine: Any, client: Any) -> bool:
    """The worker has ``engine`` at this version on its ``cpu`` backend and the user left its processor on."""
    remote_api = importlib.import_module("rushes.engines.remote")
    if "cpu" in client.cfg.off or engine.manifest.id in client.blocked_engines:
        return False
    try:
        health = client.health_or_known()
    except EngineError:
        return False
    if remote_api._rushes_mismatch(client, health) is not None:
        return False
    info = (health.get("engines") or {}).get(engine.manifest.id) or {}
    return info.get("version") == engine.manifest.version and "cpu" in (info.get("backends") or ())


def jobs(client: Any) -> int:
    """Pieces its processor takes at once, as the worker says; 1 when it does not."""
    try:
        n = client.health_or_known().get("cpu_jobs")
    except EngineError:
        return 1
    return min(8, n) if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 1


def too_large(client: Any, source: Path, frames: int) -> bool:
    """Whether sending ``source`` costs more than the pieces are worth. A worker that holds it already never is."""
    frames_api = importlib.import_module("rushes.engines.frames")
    remote_api = importlib.import_module("rushes.engines.remote")
    try:
        rate = frames_api.transfer_rate(remote_api.machine_label(client)) or UPLOAD_BYTES_S
        if source.stat().st_size / rate <= UPLOAD_S_PER_FRAME * frames:
            return False
        return not client.has_blob(remote_api.sha256_file(source))
    except (OSError, EngineError):
        return True
