"""Which computer makes the next piece of a step: the one that finishes it earliest, for any number and mix of them.

A `Board` holds one `Lane` per computer that can make the pieces of one step, and the pieces that are ready. A free lane
gets a piece only when it would be through with it before the other lanes could have made everything that is left
without its help, so a slow computer takes small pieces while there is enough work and none at the end. The numbers are
seconds per frame of model or processor work and bytes per second of upload, per computer. They start from what earlier
runs on this computer learned (`known`), else from the engine's budget, and follow every finished piece. Nothing here
knows a computer, a graphics card or a system by name.

A lane nobody measured yet gets one small piece and counts as no faster than the slowest measured one. When nothing is
left to begin, a lane without work starts over a piece that is late elsewhere (`Board.second`); the caller keeps the
first copy done. Placement changes when and where a piece is made, never its pixels or its key.

Invariants:
- A slower lane never takes a piece it would finish after the others are through. Test: tests/test_lanes.py::test_no_mix_is_slower_than_its_best_computer_alone
- Every ready piece finds a lane while one is left. Test: tests/test_lanes.py::test_every_piece_is_made_once_whatever_leaves
- What a run learned is where the next one starts. Test: tests/test_lanes.py::test_learned_speeds_start_the_next_run
"""

from __future__ import annotations

import contextvars
import json
import math
import threading
import time
from collections.abc import Callable, Hashable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ..cache import atomic_write
from ..util import user_cache_dir
from .budgets import BUDGETS

HERE = "here"  # this computer, among the lanes and in what was learned
UPLOAD_BYTES_S = 60e6  # assumed until an upload to that computer was timed
BUDGET_FPS = 30.0  # the budgets are seconds of work per second of video at this rate
UNKNOWN_S_PER_FRAME = 0.2  # an engine without a budget
LATE = 1.3  # a piece that takes this many times its estimate is late; a copy must also win by this factor
TIMED_UPLOAD_BYTES = 4_000_000  # a smaller upload says more about latency than about the connection


@dataclass(eq=False)
class Lane:
    """One computer (or its processor). ``serial``: its pieces are computed one after the other (a GPU), and a second
    place only lets the next one's files travel meanwhile; else ``places`` pieces are computed side by side."""

    key: str
    per_frame: float  # seconds of work per frame
    places: int = 1
    serial: bool = True
    measured: bool = False
    upload: float = UPLOAD_BYTES_S
    memory: float = 0.0  # only breaks ties between lanes nobody measured
    gone: bool = False
    doing: list[Piece] = field(default_factory=list)
    last_end: float = -math.inf


@dataclass(eq=False)
class Piece:
    frames: float
    send: Mapping[str, float] = field(default_factory=dict)  # lane key -> bytes that computer does not hold yet
    allowed: frozenset[str] | None = None  # the lanes that can make it; None: all
    lane: Lane | None = None
    started: float = 0.0
    computing: float = 0.0  # its files are there, or its model is loaded: the work itself begins no earlier
    copied: bool = False


class Board:
    """``ahead``: frames of the step that no lane was offered yet. Every method is thread-safe and none blocks; a caller
    asks `placed` again after ``changed``."""

    def __init__(self, lanes: Iterable[Lane], *, clock: Callable[[], float] = time.monotonic):
        self.lanes = {lane.key: lane for lane in lanes}
        self.clock = clock
        self.ahead: Callable[[], float] = lambda: 0.0
        self.waiting: list[Piece] = []
        self.changed = threading.Condition(threading.RLock())

    # ---- estimates (lock held)
    def _speed(self, lane: Lane) -> float:
        """Seconds per frame; an unmeasured lane is not taken for faster than a measured one."""
        if lane.measured:
            return lane.per_frame
        return max([lane.per_frame, *(o.per_frame for o in self.lanes.values() if o.measured and not o.gone)])

    def _cost(self, lane: Lane, piece: Piece) -> float:
        """The work and the upload overlap, piece after piece: the longer one counts."""
        return max(piece.frames * self._speed(lane), piece.send.get(lane.key, 0.0) / lane.upload)

    def _rest(self, lane: Lane, piece: Piece, now: float) -> float:
        """Seconds until ``piece`` is done, had it the lane for itself. A late piece may take half as long again."""
        took, cost = now - max(piece.started, lane.last_end if lane.serial else -math.inf), self._cost(lane, piece)
        return cost - took if took < cost else (took / 2 if took > LATE * cost else 0.0)

    def _backlog(self, lane: Lane, now: float) -> float:
        """Seconds until the lane can compute another piece."""
        if not lane.doing:
            return 0.0
        if not lane.serial:
            return 0.0 if len(lane.doing) < lane.places else min(self._rest(lane, p, now) for p in lane.doing)
        return self._rest(lane, lane.doing[0], now) + sum(self._cost(lane, p) for p in lane.doing[1:])

    def _finish(self, lane: Lane, piece: Piece, now: float) -> float:
        work, upload = piece.frames * self._speed(lane), piece.send.get(lane.key, 0.0) / lane.upload
        return max(self._backlog(lane, now) + work, upload)

    def _can(self, lane: Lane, piece: Piece) -> bool:
        return not lane.gone and (piece.allowed is None or lane.key in piece.allowed)

    def _without(self, lane: Lane, piece: Piece, now: float) -> float:
        """Seconds in which the other lanes could make all that is left, ``piece`` included."""
        others = [o for o in self.lanes.values() if o is not lane and self._can(o, piece)]
        if not others:
            return math.inf
        rates = [(1 if o.serial else o.places) / self._speed(o) for o in others]
        begun = sum(self._backlog(o, now) * r for o, r in zip(others, rates, strict=True))
        left = sum(p.frames for p in self.waiting) + max(0.0, float(self.ahead()))
        return max((begun + left) / sum(rates), min(self._finish(o, piece, now) for o in others))

    @staticmethod
    def _load(lane: Lane) -> float:
        """Pieces side by side share one processor: an idle computer goes before the second place of a busy one."""
        return 1.0 if lane.serial else 1.0 + len(lane.doing) / lane.places

    def _free(self, lane: Lane) -> bool:
        # one piece at a time until the first came back: a slow computer must not sit on two
        alone = sum(not o.gone for o in self.lanes.values()) < 2
        return not lane.gone and len(lane.doing) < (lane.places if lane.measured or alone or not lane.serial else 1)

    def _assign(self) -> None:
        now, again = self.clock(), True
        while again and self.waiting:
            again = False
            live = [o for o in self.lanes.values() if not o.gone]
            order = sorted(live, key=lambda o: (self._speed(o) * self._load(o), not o.measured, -o.memory))
            for i, lane in enumerate(order):
                if not self._free(lane):
                    continue
                ok = [p for p in self.waiting if self._can(lane, p) and self._finish(lane, p, now) <= self._without(lane, p, now)]
                if not ok:
                    continue
                # the longest piece for the fastest computer, the shortest for any other; the first ready one on a tie
                piece = (max if i == 0 and lane.measured else min)(ok, key=lambda p: p.frames)
                self.waiting.remove(piece)
                self._start(lane, piece, now)
                again = True
                break

    def _start(self, lane: Lane, piece: Piece, now: float) -> None:
        piece.lane, piece.started, piece.computing = lane, now, now
        lane.doing.append(piece)
        self.changed.notify_all()

    # ---- what callers do
    def arrive(self, frames: float, send: Mapping[str, float] | None = None, allowed: Iterable[str] | None = None) -> Piece:
        """A piece that is ready to be made."""
        piece = Piece(max(1.0, float(frames)), dict(send or {}), None if allowed is None else frozenset(allowed))
        with self.changed:
            self.waiting.append(piece)
            self.changed.notify_all()
        return piece

    def placed(self, piece: Piece) -> Lane | None:
        """The lane that makes the piece, or None while waiting for the right one is quicker."""
        with self.changed:
            if piece.lane is None and piece in self.waiting:
                if not any(self._can(o, piece) for o in self.lanes.values()):  # all left, or none has its model: ask any
                    piece.allowed = None
                    if all(o.gone for o in self.lanes.values()):
                        for o in self.lanes.values():
                            o.gone = False
                self._assign()
            return piece.lane

    def elsewhere(self, piece: Piece) -> bool:
        """Another lane could make it."""
        with self.changed:
            return any(o is not piece.lane and self._can(o, piece) for o in self.lanes.values())

    def begin(self, key: str, frames: float) -> Piece:
        """A piece the caller itself put on lane ``key``."""
        piece = Piece(max(1.0, float(frames)))
        with self.changed:
            self._start(self.lanes[key], piece, self.clock())
        return piece

    def ready(self, piece: Piece) -> None:
        """The piece's files are there, or its model is loaded: what came before is not the computer's speed."""
        piece.computing = max(piece.computing, self.clock())

    def leave(self, piece: Piece, *, done: bool = False) -> float | None:
        """The piece is off its lane (or no longer waits); ``done``: made there, so its time counts. The lane's new
        seconds per frame."""
        with self.changed:
            if piece in self.waiting:
                self.waiting.remove(piece)
            lane, piece.lane = piece.lane, None
            if lane is None or piece not in lane.doing:
                return None
            lane.doing.remove(piece)
            now, learned = self.clock(), None
            if done:
                since = max(piece.computing, lane.last_end) if lane.serial else piece.computing
                took = max(1e-4, (now - since) / piece.frames)
                lane.per_frame = 0.5 * lane.per_frame + 0.5 * took if lane.measured else took
                lane.measured, lane.last_end = True, now
                learned = lane.per_frame
            self.changed.notify_all()
            return learned

    def lose(self, key: str) -> None:
        with self.changed:
            self.lanes[key].gone = True
            self.changed.notify_all()

    def second(self, piece: Piece) -> Piece | None:
        """A copy of a piece in work, put on an idle lane that starts over and still finishes well before it; None while
        there is anything else to begin, or no lane is that much faster."""
        with self.changed:
            lane = piece.lane
            if lane is None or piece.copied or self.waiting or self.ahead() > 0 or piece not in lane.doing:
                return None
            now = self.clock()
            if lane.serial:
                rest = sum(self._rest(lane, p, now) if i == 0 else self._cost(lane, p) for i, p in enumerate(lane.doing)
                           if i <= lane.doing.index(piece))  # fmt: skip
            else:
                rest = self._rest(lane, piece, now)
            idle = [o for o in self.lanes.values() if o is not lane and not o.doing and self._can(o, piece)]
            best = min(idle, key=lambda o: self._cost(o, piece), default=None)
            if best is None or self._cost(best, piece) * LATE >= rest:
                return None
            piece.copied = True
            copy = Piece(piece.frames, piece.send, piece.allowed, copied=True)
            self._start(best, copy, now)
            return copy


# ------------------------------------------------------------------------------------------- what a step still has
class Outlook:
    """The pieces of a step that did not reach a board yet. A step counts output frames and an engine may be given fewer
    (every third one of a matte), so what is left is scaled by the frames the first pieces really had."""

    def __init__(self, frames: Mapping[Hashable, float]):
        self.rest = dict(frames)
        self.counted = self.given = 0.0
        self.lock = threading.Lock()

    def arrived(self, key: Hashable, frames: float | None = None) -> None:
        """The piece reached the board with ``frames``, or was found finished (None)."""
        with self.lock:
            n = self.rest.pop(key, 0.0)
            if frames is not None:
                self.counted, self.given = self.counted + n, self.given + frames

    def left(self) -> float:
        with self.lock:
            return sum(self.rest.values()) * (self.given / self.counted if self.counted and self.given else 1.0)


# The stage's note of the piece this thread sends (`Outlook.arrived` without its key).
ARRIVED: contextvars.ContextVar[Callable[[float], None] | None] = contextvars.ContextVar("rushes_piece_arrived", default=None)


# ------------------------------------------------------------------------------------------- learned speeds
_STORE = threading.Lock()


def store() -> Path:
    return user_cache_dir() / "computer-speed.json"


def _all() -> dict[str, dict[str, float]]:
    try:
        doc = json.loads(store().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): v for k, v in doc.items() if isinstance(v, dict)} if isinstance(doc, dict) else {}


def known(computer: str, what: str) -> float | None:
    """What earlier runs measured on ``computer``: seconds per frame of ``what`` (an engine and its model), or bytes per
    second for ``"upload"``."""
    v = _all().get(computer, {}).get(what)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < math.inf else None


def learn(computer: str, what: str, value: float) -> None:
    """Keep ``value`` for the next run, unless the kept one is about the same. Never fails a run."""
    if not 0 < value < math.inf:
        return
    with _STORE:
        before = known(computer, what)
        if before is not None and abs(value - before) < 0.05 * before:
            return
        doc = _all()
        doc.setdefault(computer, {})[what] = float(f"{value:.4g}")
        try:
            store().parent.mkdir(parents=True, exist_ok=True)
            with atomic_write(store()) as tmp:
                tmp.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        except OSError:
            pass


def budget(engine_id: str, device: str = "dgpu") -> float:
    """Seconds per frame to start with for a computer nobody measured."""
    factor = BUDGETS.get(engine_id, {}).get(device)
    return factor / BUDGET_FPS if factor else UNKNOWN_S_PER_FRAME
