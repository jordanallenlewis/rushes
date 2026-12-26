"""The processors of paired computers as devices of their own, beside their GPUs.

Engine selection offers a worker's GPU only: on its own a second processor is rarely the best device for a model. But a
stage that has independent pieces of plain processor work can have some of them done there while this computer does the
others. `Processors` is that: the paired computers whose worker offers one engine on its ``cpu`` backend, with as many
places as each one says (``cpu_jobs`` of its health answer), through the same client, leases and file store as its GPU.

A piece goes to the processor that would be through with it first, and to none when this computer is sooner through with
all that is left (`rushes.engines.lanes`; "here" is one more lane). Speeds are learned per computer, like a GPU's.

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
from . import lanes
from .ports import PORTS, EngineCtx, EngineError

if TYPE_CHECKING:
    from ..pipeline import Ctx

BACKEND = "remote:cpu"
HERE = lanes.HERE
S_PER_FRAME = 0.4  # of a piece on a processor nobody measured
UPLOAD_S_PER_FRAME = 0.05  # sending the source may take this long per frame of the edit; the work is about 0.4 s each


class Processors:
    def __init__(
        self, engine: Any, clients: list[tuple[Any, int]], warn: Any = None, *, source: Path | None = None, ledger: Any = None
    ):
        remote_api = importlib.import_module("rushes.engines.remote")
        self.engines = {id(c): remote_api.RemoteEngine(engine, c, warn=warn, ledger=ledger) for c, _ in clients}
        self.free = {id(c): n for c, n in clients}
        self.what, self.source, self.held = engine.manifest.id, source, set()
        self.ids = {id(c): remote_api.computer_id(c) if c.cfg is not None else str(id(c)) for c, _ in clients}
        rows = [(HERE, HERE, 1)] + [(str(id(c)), self.ids[id(c)], n) for c, n in clients]
        self.board = lanes.Board(
            lanes.Lane(
                key,
                lanes.known(cid, self.what) or S_PER_FRAME,
                places=n,
                serial=False,
                measured=lanes.known(cid, self.what) is not None,
                upload=lanes.known(cid, "upload") or lanes.UPLOAD_BYTES_S,
            )
            for key, cid, n in rows
        )
        self.pieces: dict[tuple[int, int], lanes.Piece] = {}  # (client, thread) -> the piece it holds a place for
        self.clients = [c for c, _ in clients]
        self.warn = warn or (lambda _s: None)
        self.lock = threading.Lock()
        self.places = sum(self.free.values())
        self.stopped = False

    @classmethod
    def of(cls, ctx: Ctx, engine_id: str, source: Path | None, frames: int) -> Processors | None:
        """The processors that may take pieces of ``engine_id`` in this run, or None. ``source`` is the file every piece
        needs: a worker that would have to be sent it for longer than the work saves is left out. None: each piece has
        a small file of its own."""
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
        select_api = importlib.import_module("rushes.engines.select")
        book = select_api.ledger(ctx) if hasattr(ctx, "_shared") else None
        for cfg in configs:
            client = remote_api.shared_client(cfg)
            if not offers_processor(engine, client):
                continue
            if source is not None and too_large(client, source, frames):
                name = remote_api.computer_name(client)
                log(f"{ctx.stage}: the processor of {name} is not used: sending the source takes too long")
                if book is not None:
                    why = f"Sending the recording to {name} takes longer than its processor would save"
                    book.idle(
                        client,
                        engine_id,
                        {"code": "slow_connection", "why": why, "fix": f"Connect {name} with a cable"},
                        say=False,
                    )
                continue
            clients.append((client, jobs(client)))
            if book is not None:
                book.joined(client, engine_id)
        if not clients:
            return None
        warn = lambda s: ctx.events.notice("warning", s, stage=ctx.stage)  # noqa: E731
        return cls(engine, clients, warn=warn, source=source, ledger=book)

    def take(self, frames: float | None = None) -> Any | None:
        """A client with a free place for a piece of ``frames``, held until `give`; None when all are taken, or when this
        computer is sooner through with everything left."""
        with self.lock:
            if not self.clients:
                return None
            if frames is None:
                client = max(self.clients, key=lambda c: self.free[id(c)])
                if self.free[id(client)] <= 0:
                    return None
                self.free[id(client)] -= 1
                return client
            able = [c for c in self.clients if self.free[id(c)] > 0]
            piece = self.board.arrive(frames, {str(id(c)): self._unsent(c) for c in able}, [HERE, *(str(id(c)) for c in able)])
            lane = self.board.placed(piece)
            if lane is None or lane.key == HERE:  # the caller waits for its own memory
                self.board.leave(piece)
                return None
            client = next(c for c in able if str(id(c)) == lane.key)
            self.free[id(client)] -= 1
            self.pieces[(id(client), threading.get_ident())] = piece
            self.engines[id(client)].uploaded = lambda: self._sent(client)
            return client

    def _unsent(self, client: Any) -> float:
        """Bytes of the source this computer does not hold; it is sent once."""
        if self.source is None or id(client) in self.held:
            return 0.0
        remote_api = importlib.import_module("rushes.engines.remote")
        try:
            if client.has_blob(remote_api.sha256_file(self.source)):
                self.held.add(id(client))
                return 0.0
            return float(self.source.stat().st_size)
        except (OSError, EngineError):
            return 0.0

    def _sent(self, client: Any) -> None:
        """The inputs of this thread's piece are there: sending the source is no measure of the processor."""
        self.held.add(id(client))
        if (piece := self.pieces.get((id(client), threading.get_ident()))) is not None:
            self.board.ready(piece)

    def here(self, frames: float) -> lanes.Piece:
        """This computer begins to finish a piece itself; the result goes to `here_done`."""
        with self.board.changed:
            self.board.lanes[HERE].places = len(self.board.lanes[HERE].doing) + 1
            return self.board.begin(HERE, frames)

    def here_done(self, piece: lanes.Piece, *, done: bool) -> None:
        if (learned := self.board.leave(piece, done=done)) is not None:
            lanes.learn(HERE, self.what, learned)

    def give(self, client: Any, *, done: bool = False) -> None:
        with self.lock:
            self.free[id(client)] += 1
            piece = self.pieces.pop((id(client), threading.get_ident()), None)
            learned = self.board.leave(piece, done=done) if piece is not None else None
        if learned is not None:
            lanes.learn(self.ids[id(client)], self.what, learned)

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
                self.board.lose(str(id(client)))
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
    return remote_api.engine_matches(engine.manifest, info) and "cpu" in (info.get("backends") or ())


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
        learned = lanes.known(remote_api.computer_id(client), "upload") if getattr(client, "cfg", None) else None
        rate = learned or frames_api.transfer_rate(remote_api.machine_label(client)) or lanes.UPLOAD_BYTES_S
        if source.stat().st_size / rate <= UPLOAD_S_PER_FRAME * frames:
            return False
        return not client.has_blob(remote_api.sha256_file(source))
    except (OSError, EngineError):
        return True
