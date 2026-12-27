"""Pieces go to the computer that finishes them first, for any mix of computers (#903). Everything here is SIMULATED:
the real `Board` decides, a small event loop plays the computers. No number is a measurement of a real one."""

from __future__ import annotations

import heapq
import itertools
import random
import threading
import time
from types import SimpleNamespace

import pytest

from rushes import idle
from rushes.engines import lanes
from rushes.engines import remote as rm
from rushes.engines.ports import EngineCtx, FnEngine, Manifest


class Computer:
    """``fps`` frames per second, ``mb_s`` upload. ``leaves``: the second it is gone. ``prior``: what an earlier run
    learned (None: nothing). ``places`` > 1 without ``serial``: a processor working on that many pieces side by side."""

    def __init__(self, fps, mb_s=100.0, *, leaves=None, prior=None, serial=True, places=2):  # noqa: ANN001
        self.fps, self.mb_s, self.leaves, self.prior, self.serial, self.places = fps, mb_s, leaves, prior, serial, places


def simulate(computers: list[Computer], pieces: list[int], *, mb_frame=0.5, window=9, policy="board"):  # noqa: ANN001, ANN201
    """Seconds until every piece is made, and who made each. ``policy = "greedy"`` is the rule before #903: the free
    computer that was fastest so far takes the next piece, one that was not measured yet goes first."""
    now = [0.0]
    rows = [
        lanes.Lane(str(i), 1 / c.prior if c.prior else 0.05, c.places, c.serial, c.prior is not None, c.mb_s * 1e6)
        for i, c in enumerate(computers)
    ]
    board = lanes.Board(rows, clock=lambda: now[0])
    left = dict(enumerate(pieces))
    board.ahead = lambda: sum(left.values())
    link, gpu, events, count = [0.0] * len(rows), [0.0] * len(rows), [], itertools.count()
    waiting: dict[int, lanes.Piece] = {}
    working: dict[lanes.Piece, int] = {}
    made: dict[int, int] = {}
    took: dict[int, float] = {}
    for i, c in enumerate(computers):
        if c.leaves is not None:
            heapq.heappush(events, (c.leaves, next(count), "leave", i, None))

    def start(n: int, piece: lanes.Piece) -> None:
        i = int(piece.lane.key)
        working[piece] = n
        link[i] = max(link[i], now[0]) + piece.frames * mb_frame / computers[i].mb_s
        begin = max(link[i], gpu[i]) if computers[i].serial else link[i]
        end = begin + piece.frames / computers[i].fps
        gpu[i] = end if computers[i].serial else gpu[i]
        heapq.heappush(events, (link[i], next(count), "sent", i, piece))
        heapq.heappush(events, (end, next(count), "done", i, piece))

    while len(made) < len(pieces):
        while left and len(waiting) + len(set(working.values()) - set(made)) < window:
            n = min(left)
            size = left.pop(n)
            waiting[n] = board.arrive(size, {o.key: size * mb_frame * 1e6 for o in rows})
        for _n, piece in list(waiting.items()):
            if policy == "board":
                board.placed(piece)
            elif piece.lane is None:
                free = [o for o in rows if not o.gone and len(o.doing) < o.places]
                if free:
                    with board.changed:
                        board.waiting.remove(piece)
                        board._start(min(free, key=lambda o: took.get(int(o.key), 0.0)), piece, now[0])
        for n, piece in list(waiting.items()):
            if piece.lane is not None:
                start(n, waiting.pop(n))
        if policy == "board":
            for piece, n in list(working.items()):
                if n not in made and (copy := board.second(piece)) is not None:
                    start(n, copy)
        soon = now[0] + 1.0
        if events and events[0][0] <= soon:
            t, _, what, i, piece = heapq.heappop(events)
            now[0] = max(now[0], t)
            if what == "leave":
                board.lose(str(i))
                for p in [p for p in working if p.lane is rows[i]]:
                    n = working.pop(p)
                    board.leave(p)
                    if n not in made and n not in working.values():
                        waiting[n] = board.arrive(pieces[n], p.send)
            elif piece in working and what == "sent":
                board.ready(piece)
            elif piece in working:
                n = working.pop(piece)
                board.leave(piece, done=True)
                took[i] = 1 / computers[i].fps
                if n not in made:
                    made[n] = i
                    for other in [p for p, m in working.items() if m == n]:  # the losing copy ends
                        del working[other]
                        j = int(other.lane.key)
                        board.leave(other)
                        gpu[j] = now[0] if not rows[j].doing else gpu[j]
        else:
            now[0] = soon
        assert now[0] < 1e6, "stuck"
    return now[0], made


WORK = [90, 240, 60, 150, 300, 45, 120, 200, 80, 170, 260, 100, 50, 210]
MIXES = {
    "one strong computer": [Computer(40)],
    "one processor": [Computer(0.6, serial=False, places=1)],
    "two alike": [Computer(20), Computer(20)],
    "strong wired, small wireless": [Computer(30, 110), Computer(7, 12)],
    "strong wired, small on a crawling link": [Computer(30, 110), Computer(12, 0.5)],
    "strong wireless, small wired": [Computer(45, 20), Computer(15, 110)],
    "three unlike": [Computer(35, 110), Computer(18, 30), Computer(4, 60)],
    "five of a kind": [Computer(10, 60) for _ in range(5)],
    "one far slower than all": [Computer(25), Computer(22), Computer(0.3)],
    "processors only": [Computer(1.5, serial=False, places=2), Computer(1.0, serial=False, places=4)],
    "the weakest comes first": [Computer(3, 20), Computer(12, 60), Computer(50, 110)],
}


@pytest.mark.parametrize("learned", [True, False], ids=["learned", "first-run"])
@pytest.mark.parametrize("mix", MIXES)
def test_no_mix_is_slower_than_its_best_computer_alone(mix, learned):
    computers = [Computer(c.fps, c.mb_s, serial=c.serial, places=c.places, prior=c.fps if learned else None) for c in MIXES[mix]]
    alone = min(simulate([Computer(c.fps, c.mb_s, serial=c.serial, places=c.places, prior=c.fps)], WORK)[0] for c in computers)
    together, made = simulate(computers, WORK)
    assert sorted(made) == list(range(len(WORK)))
    # a first run has to try each computer once: that may cost one short piece, never a long one
    slack = 1.02 if learned else 1.0 + (max(WORK) * 2 / sum(WORK))
    assert together <= alone * slack, f"{together:.0f} s together, {alone:.0f} s alone"


@pytest.mark.parametrize(
    "mix,least", [("two alike", 1.7), ("strong wired, small wireless", 1.1), ("three unlike", 1.35), ("five of a kind", 3.5)]
)
def test_more_computers_shorten_the_step(mix, least):
    computers = [Computer(c.fps, c.mb_s, prior=c.fps) for c in MIXES[mix]]
    alone = min(simulate([c], WORK)[0] for c in computers)
    together, made = simulate(computers, WORK)
    assert alone / together >= least, f"{alone:.0f} s alone, {together:.0f} s together"
    assert len(set(made.values())) == len(computers)


def test_the_slow_computer_makes_the_short_pieces_and_never_the_last_one():
    computers = [Computer(30, prior=30), Computer(5, prior=5)]
    _, made = simulate(computers, WORK)
    slow = [WORK[n] for n, who in made.items() if who == 1]
    fast = [WORK[n] for n, who in made.items() if who == 0]
    assert slow and sum(slow) / len(slow) < sum(fast) / len(fast) and max(fast) == max(WORK)


def test_it_beats_handing_out_the_next_piece_to_whoever_is_free():
    computers = [Computer(30, 110, prior=30), Computer(3, 12, prior=3)]
    assert simulate(computers, WORK)[0] < 0.9 * simulate(computers, WORK, policy="greedy")[0]


def test_every_piece_is_made_once_whatever_leaves():
    rng = random.Random(903)  # noqa: S311
    for _ in range(60):
        count = rng.randint(2, 6)
        computers = [
            Computer(rng.choice([1, 5, 20, 60]), rng.choice([2, 15, 110]), prior=rng.choice([None, 2.0, 30.0]))
            for _ in range(count)
        ]
        for c in computers[1:]:
            c.leaves = rng.choice([None, rng.uniform(1, 60)])
        pieces = [rng.randint(5, 300) for _ in range(rng.randint(1, 25))]
        _, made = simulate(computers, pieces)
        assert sorted(made) == list(range(len(pieces)))


def test_a_computer_far_slower_than_it_was_loses_its_piece_to_an_idle_one():
    sure = [Computer(30, prior=30), Computer(0.5, prior=25)]  # it was fast; now something else runs there
    assert simulate(sure, [100, 100, 100])[0] < 100 / 0.5 / 4


def test_learned_speeds_start_the_next_run():
    assert lanes.known("w1", "matte/x:big") is None
    lanes.learn("w1", "matte/x:big", 0.25)
    lanes.learn("w1", "matte/x:big", 0.251)  # about the same: the file is not written again
    lanes.learn("w1", "upload", float("nan"))
    assert lanes.known("w1", "matte/x:big") == 0.25 and lanes.known("w1", "upload") is None
    lanes.store().write_text("not json")
    assert lanes.known("w1", "matte/x:big") is None


def test_what_is_left_is_counted_in_the_frames_an_engine_gets():
    left = lanes.Outlook({0: 90, 1: 300, 2: 60})
    assert left.left() == 450
    left.arrived(0, 30)  # every third frame goes to the model
    assert left.left() == pytest.approx(120)
    left.arrived(2)  # found in the cache
    assert left.left() == pytest.approx(100)


# ------------------------------------------------------------------------------------------- the client's side
class FakeWorker:
    """A client without a network: ``delay`` seconds per frame, ``dies`` on that call."""

    def __init__(self, wid: str, name: str, *, models=("m-big", "m-small"), dies: int | None = None):  # noqa: ANN001
        self.cfg = rm.RemoteConfig("https://192.0.2.1:1", worker_id=wid)
        self.name, self.models, self.dies, self.calls = name, list(models), dies, 0
        self.blocked_engines, self.missing_models, self._have = {}, {}, set()
        self._health = None

    def health_or_known(self) -> dict:
        info = {"version": "1", "backends": ["cuda"], "models": self.models}
        return {"computer": self.name, "engines": {"toy/pieces": info}, "device_memory_gb": {"cuda": 8.0}}

    def cancel_all(self, event=None, reason="") -> None:  # noqa: ANN001
        if event is not None:
            event.set()

    def _cancelled_here(self, _event, why):  # noqa: ANN001, ANN202
        return rm.EngineError("failed", why)

    def ping(self) -> None:
        pass


def _pool(monkeypatch, workers: list[FakeWorker], seconds: dict[str, float], records: dict):  # noqa: ANN001, ANN202
    manifest = Manifest("toy/pieces", "toy", "1", "MIT", "inproc", ("cuda",), params_schema={})
    engine = FnEngine(manifest, None)
    engine.required_models = lambda params, backend: (params["model"],)
    ledger = rm.Ledger(lambda: records, lambda *a: records.setdefault("said", []).append(a))
    pool = rm.RemoteEngine(engine, workers[0], members=workers[1:], ledger=ledger)
    made: list[str] = []

    def transfer(client, req, ctx, wait_s, timings, *, recheck, stop, sent, loaded):  # noqa: ANN001, ANN202
        client.calls += 1
        sent()
        end = time.monotonic() + seconds[client.name] * req
        if client.dies == client.calls:
            raise rm.WorkerDisconnected("unavailable", "gone")
        while time.monotonic() < end:
            pool._check_cancelled(ctx, stop)
            time.sleep(0.005)
        made.append(client.name)
        return client.name

    monkeypatch.setattr(pool, "_transfer", transfer)
    monkeypatch.setattr(rm, "encode_value", lambda *a: None)
    return pool, made


def _run(pool, tmp_path, sizes: list[int], model: str = "m-big") -> list[str]:  # noqa: ANN001
    ctx = EngineCtx("remote:cuda", tmp_path, {"model": model}, lambda _s: None)
    got: list = [None] * len(sizes)
    together = threading.Barrier(len(sizes))  # on a busy computer the first piece was done before the last thread began

    def one(i: int) -> None:
        together.wait(60)
        got[i] = pool._send_one(sizes[i], ctx, 0, SimpleNamespace(frames=sizes[i]))

    threads = [threading.Thread(target=one, args=(i,)) for i in range(len(sizes))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert all(got), got
    return got


def test_a_worker_without_the_model_gets_no_piece_of_it(tmp_path, monkeypatch):
    records: dict = {}
    workers = [FakeWorker("w1", "Attic"), FakeWorker("w2", "Kitchen", models=["m-small"])]
    pool, made = _pool(monkeypatch, workers, {"Attic": 0.002, "Kitchen": 0.002}, records)
    assert set(_run(pool, tmp_path, [10, 20, 30, 40])) == {"Attic"}
    (why,) = records["mesh"]["w2"]["left_out"].values()
    assert why["code"] == "model_missing" and why["models"] == ["m-big"]
    assert why["why"] == "Kitchen does not have the model m-big" and "rushes models fetch m-big" in why["fix"]
    assert [m.split(".")[0] for m, *_ in records["said"]] == ["Kitchen does not have the model m-big"]  # said once
    assert set(_run(pool, tmp_path, [40] * 6, "m-small")) == {"Attic", "Kitchen"}  # it takes what it has the model for


MESH = {  # name: (GPU memory, models it has)
    "Attic": (6.0, ["big", "small"]),
    "Kitchen": (16.0, ["big", "small"]),
    "Barn": (24.0, ["small"]),
}


@pytest.mark.parametrize("order", [("Attic", "Kitchen"), ("Kitchen", "Attic")])
def test_the_strongest_device_decides_the_model_whatever_was_paired_first(monkeypatch, order):
    found, _, _ = _joined(monkeypatch, order)
    assert found.client.name == "Kitchen" and {c.name for c in found.members} == {"Attic", "Kitchen"}
    assert found.resolve_params({"model": "auto"}, "remote:cuda")[0] == {"model": "big"}
    assert found.resolve_params({"model": "small"}, "remote:cuda")[0] == {"model": "small"}  # the user's own choice


def test_a_strong_device_without_its_model_does_not_decide_and_is_named(monkeypatch):
    for order in (("Barn", "Kitchen", "Attic"), ("Attic", "Barn", "Kitchen")):
        found, said, _ = _joined(monkeypatch, order)
        assert found.client.name == "Kitchen"
        assert said == [("Barn does not have the model big, which its graphics card can run. A smaller one is used.", ["big"])]
    found, said, record = _joined(monkeypatch, ("Barn",))
    assert found.client.name == "Barn" and not said


def _joined(monkeypatch, names):  # noqa: ANN001, ANN202
    """`wrap` on a mesh of `MESH` devices: the engine, what was said, and the record."""
    monkeypatch.setattr(rm, "_rushes_mismatch", lambda *_a: None)
    engine = FnEngine(Manifest("toy/pieces", "toy", "1", "MIT", "inproc", ("cuda",), params_schema=AUTO), None)
    engine._resolve = lambda p, b: ({**p, "model": _auto(b)} if p.get("model") == "auto" else p, "")
    engine._required_models = lambda p, _b: (p["model"],)
    clients = {}
    for name in names:
        memory, models = MESH[name]
        c = clients[f"https://192.0.2.1/{name}"] = FakeWorker(name, name, models=models)
        c.cfg = rm.RemoteConfig(f"https://192.0.2.1/{name}", worker_id=name)
        base = c.health_or_known()
        c.health = c.health_or_known = c.known = lambda b=base, m=memory: {**b, "device_memory_gb": {"cuda": m}}
        c.health_for = lambda *_a: None
    monkeypatch.setattr(rm, "_gate", lambda *_a: ([c.cfg for c in clients.values()], "auto"))
    monkeypatch.setattr(rm, "shared_client", lambda cfg: clients[cfg.url])
    said, record = [], {}
    book = rm.Ledger(lambda: record, lambda text, _fix, models: said.append((text, models)))
    return rm.wrap(engine, (), "auto", ledger=book)[0], said, record


AUTO = {"type": "object", "properties": {"model": {"type": "string", "default": "auto"}}}


def _auto(backend: str) -> str:
    from rushes.hardware import gpu_vram_gb

    return "big" if (gpu_vram_gb(backend) or 0) >= 10 else "small"


def test_a_device_without_the_memory_for_one_model_keeps_its_other_work(tmp_path, monkeypatch):
    records: dict = {}
    workers = [FakeWorker("w1", "Attic"), FakeWorker("w2", "Kitchen")]
    pool, _ = _pool(monkeypatch, workers, {"Attic": 0.002, "Kitchen": 0.002}, records)
    run, asked, full = pool._transfer, [], {"Kitchen"}

    def transfer(client, req, ctx, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        asked.append((client.name, ctx.params["model"], ctx.must_fit))
        if ctx.params["model"] == "m-big" and client.name in full:
            raise rm.EngineError("oom", "no room")
        return run(client, req, ctx, *a, **kw)

    monkeypatch.setattr(pool, "_transfer", transfer)
    assert set(_run(pool, tmp_path, [20] * 6)) == {"Attic"}
    assert sum(name == "Kitchen" for name, *_ in asked) <= 1 and records["mesh"]["w1"]["engines"]["toy/pieces"]["pieces"] == 6
    asked.clear()
    assert set(_run(pool, tmp_path, [40] * 6, "m-small")) == {"Attic", "Kitchen"}
    assert all(must for _, _, must in asked)  # another device can make each of them
    full.add("Attic")
    asked.clear()
    ctx = EngineCtx("remote:cuda", tmp_path, {"model": "m-big"}, lambda _s: None)
    with pytest.raises(rm.EngineError) as e:  # the caller goes on with a smaller model
        pool._send_one(20, ctx, 0, SimpleNamespace(frames=20))
    assert e.value.kind == "oom" and asked[-1][0] == "Attic" and not asked[-1][2]


def test_a_worker_that_leaves_gives_its_piece_to_the_others(tmp_path, monkeypatch):
    records: dict = {}
    workers = [FakeWorker("w1", "Attic"), FakeWorker("w2", "Kitchen", dies=1), FakeWorker("w3", "Barn")]
    # 0.2 s a piece: with less, one of them does all nine before a busy machine lets the other one begin.
    pool, _ = _pool(monkeypatch, workers, dict.fromkeys(("Attic", "Kitchen", "Barn"), 0.01), records)
    assert set(_run(pool, tmp_path, [20] * 9)) == {"Attic", "Barn"} and workers[1].calls == 1
    done = records["mesh"]
    assert sum(done[w]["engines"]["toy/pieces"]["pieces"] for w in ("w1", "w3")) == 9


def test_a_late_piece_is_started_over_and_the_first_copy_kept(tmp_path, monkeypatch):
    for wid in ("w1", "w2"):
        lanes.learn(wid, "toy/pieces:m-big", 0.002)
    workers = [FakeWorker("w1", "Attic"), FakeWorker("w2", "Kitchen")]
    pool, made = _pool(monkeypatch, workers, {"Attic": 0.002, "Kitchen": 2.0}, {})
    t0 = time.monotonic()
    assert _run(pool, tmp_path, [20, 20]) == ["Attic", "Attic"]
    assert time.monotonic() - t0 < 20 and "Kitchen" not in made  # 40 s on the slow one


def test_the_stop_of_a_run_ends_every_copy(tmp_path, monkeypatch):
    workers = [FakeWorker("w1", "Attic"), FakeWorker("w2", "Kitchen")]
    pool, made = _pool(monkeypatch, workers, {"Attic": 5.0, "Kitchen": 5.0}, {})
    ctx = EngineCtx("remote:cuda", tmp_path, {"model": "m-big"}, lambda _s: None)
    errors: list = []

    def one() -> None:
        try:
            pool._send_one(100, ctx, 0, SimpleNamespace(frames=100))
        except rm.EngineError as e:
            errors.append(e.kind)

    threads = [threading.Thread(target=one) for _ in range(4)]
    for t in threads:
        t.start()
    time.sleep(0.3)
    pool.cancel_all()
    for t in threads:
        t.join(10)
    assert errors == ["failed"] * 4 and not made


def test_the_report_names_a_computer_that_joined_and_got_nothing():
    row = {"name": "Kitchen", "engines": {"skin/torch": {"pieces": 0, "frames": 0, "seconds": 0.0}}}
    (found,) = idle.computers({"skin": {"mesh": {"w2": row}}}, [{"id": "w2", "name": "192.0.2.2"}])
    assert found["name"] == "Kitchen" and found["idle"][0]["code"] == idle.TOO_SLOW


def test_finishing_goes_to_every_idle_processor_before_a_second_piece_on_one():
    # before: the computer with the most places took the pieces, on a tie the one paired first, and the other none
    from rushes.engines.processors import Processors

    class Client:
        cfg = None

        def __init__(self, name: str):
            self.name, self.blocked_engines = name, {}

    big, small = Client("big"), Client("small")
    there = Processors(
        SimpleNamespace(manifest=Manifest("toy/cpu", "toy", "1", "MIT", "inproc", ("cpu",), params_schema={})),
        [(big, 2), (small, 1)],
    )
    there.board.ahead = lambda: 5000.0
    mine = there.here(100)
    assert [there.take(100).name for _ in range(3)] == ["big", "small", "big"]
    assert there.take(100) is None  # every place is taken
    there.here_done(mine, done=False)


def test_finishing_stays_here_when_a_slow_processor_would_be_last():
    board = lanes.Board([lanes.Lane("here", 0.1, 1, False, True), lanes.Lane("far", 5.0, 1, False, True)])
    board.begin("here", 100)
    last = board.arrive(100)
    assert board.placed(last) is None  # 10 s to wait and 10 s of work here, 500 s there
