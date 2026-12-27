"""The plan of a whole run (`rushes.runplan`, #903). The computers are SIMULATED: speeds and answers are made up, and no
number is a measurement of a real one."""

from __future__ import annotations

import json
import random
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import runplan as rp
from rushes.engines import lanes
from rushes.engines import remote as rm
from rushes.sched import Executor, Placement

FILM = rp.Footage(source_s=600, edit_s=400, size=2_000_000_000)
DEPS = {"cut": [], "matte": ["cut"], "skin": ["matte"], "render": ["skin"], "shorts": ["cut"], "qa": ["render"]}


def _steps(**seconds: float) -> dict[str, rp.Step]:
    return {n: rp.Step(n, float(s), "budget", lane="gpu:x" if n in ("matte", "shorts") else "cpu") for n, s in seconds.items()}


MIXES = {
    "nothing paired, processor only": {rp.HERE: "cpu"},
    "nothing paired, AMD": {rp.HERE: "rocm"},
    "nothing paired, Apple": {rp.HERE: "mps"},
    "one paired NVIDIA": {"w1": "remote:cuda"},
    "this computer and one paired": {rp.HERE: "mps", "w1": "remote:cuda"},
    "three paired": {"w1": "remote:cuda", "w2": "remote:cuda", "w3": "remote:cuda"},
    "nine paired": {f"w{i}": "remote:rocm" for i in range(9)},
}


@pytest.mark.parametrize("mix", MIXES)
def test_every_mix_gets_an_estimate_that_says_where_it_comes_from(mix):
    devices = MIXES[mix]
    first = rp.estimate("skin", FILM, devices, "skin/torch")
    assert first.basis == "budget" and first.seconds > 0 and first.computers == tuple(devices)
    alone = min(rp.estimate("skin", FILM, {c: b}, "skin/torch").seconds for c, b in devices.items())
    assert first.seconds <= alone
    lanes.learn("+".join(sorted(devices)), first.what, 0.5)
    assert rp.estimate("skin", FILM, devices, "skin/torch").seconds == pytest.approx(200)
    assert rp.estimate("skin", FILM, devices, "skin/torch").basis == "measured"


def test_a_computer_joining_a_measured_one_is_estimated_from_the_pieces_both_made():
    lanes.learn("w1", "step:matte:matte/birefnet:m", 1.0)
    lanes.learn("w1", "matte/birefnet:m", 0.02)
    lanes.learn("w2", "matte/birefnet:m", 0.06)
    both = rp.estimate("matte", FILM, {"w1": "remote:cuda", "w2": "remote:cuda"}, "matte/birefnet", "m")
    assert both.seconds == pytest.approx(300)  # 400 s alone, a third more hands


def test_the_longest_chain_goes_first_only_when_it_saves_enough():
    deps = {"a": [], "short": [], "long": [], "after": ["long"]}
    steps = {n: rp.Step(n, s, "budget", lane="gpu:x" if n != "after" else "cpu") for n, s in
             {"a": 0.0, "short": 60.0, "long": 60.0, "after": 200.0}.items()}  # fmt: skip
    table = rp.best_order(steps, deps, list(steps))
    assert table.total == 260 and table.start["long"] == 0 and table.start["short"] == 60
    small = {n: rp.Step(n, s.seconds / 10, "budget", lane=s.lane) for n, s in steps.items()}
    assert rp.best_order(small, deps, list(steps)).order == tuple(steps)  # 6 s: the order stays
    assert rp.longest(steps, deps, table) == ["long", "after"]


def test_a_plan_never_takes_longer_than_the_order_without_one():
    rng = random.Random(903)  # noqa: S311
    for _ in range(200):
        names = [f"s{i}" for i in range(rng.randint(1, 14))]
        deps = {n: rng.sample(names[:i], min(i, rng.randint(0, 3))) for i, n in enumerate(names)}
        steps = {
            n: rp.Step(
                n, rng.choice([0, 5, 60, 900]), "budget", rng.choice(["cpu", "gpu:x", "remote:y"]), mem_gb=rng.choice([0, 6])
            )
            for n in names
        }
        rules = {"slots": lambda lane: 2 if lane == "cpu" else 1, "budget_gb": rng.choice([8, 32])}
        table = rp.best_order(steps, deps, names, **rules)
        assert table.total <= rp.play(steps, deps, names, **rules).total + 1e-6
        assert all(table.end[d] <= table.start[n] + 1e-6 for n in names for d in deps[n])
        assert rp.play(steps, deps, names, serial=True).total == pytest.approx(sum(s.seconds for s in steps.values()))


def test_the_runner_starts_ready_steps_in_the_order_of_the_plan():
    began: list[str] = []
    ex = Executor(
        ["short", "long"], {}, lambda n: Placement("gpu:x"), lambda n, _p: began.append(n) or True, rank=lambda: ["long", "short"]
    )
    assert ex.run().ok and began == ["long", "short"]


def _plan(clock, written, **kw):  # noqa: ANN001, ANN003, ANN202
    computers = [{"id": rp.HERE, "name": "This device", "state": "ok"}, {"id": "w1", "name": "Attic", "state": "ok"}]
    steps = _steps(cut=2, matte=100, skin=50, render=40, shorts=30, qa=20)
    return rp.RunPlan(
        steps, DEPS, FILM, computers, clock=lambda: clock[0], write=lambda d: written.append(json.loads(json.dumps(d))), **kw
    )


def test_a_step_far_off_its_estimate_plans_the_rest_again():
    clock, written = [1000.0], []
    plan = _plan(clock, written)
    assert plan.doc["expected_s"] == 212 and plan.doc["longest_chain"] == ["cut", "matte", "skin", "render", "qa"]
    assert ["render", "shorts"] in plan.doc["together"] or ["skin", "shorts"] in plan.doc["together"]
    plan.on_state("cut", "running")
    clock[0] += 2
    plan.on_state("cut", "done")
    plan.on_state("matte", "running")
    clock[0] += 140
    plan.look()
    assert len(plan.doc["replans"]) == 1  # the cut; 40 % over is no reason yet
    clock[0] += 60
    plan.look()
    plan.look()  # said once
    assert [r["why"].split(" ")[0] for r in plan.doc["replans"]] == ["the", "matte"]
    assert plan.doc["steps"]["skin"]["start_s"] == pytest.approx(2 + 300)  # late: half as long again
    clock[0] += 5
    plan.on_state("matte", "done")
    assert plan.doc["steps"]["matte"]["actual_s"] == 205 and plan.doc["steps"]["matte"]["expected_s"] == 100
    assert plan.doc["steps"]["skin"]["start_s"] == pytest.approx(207)
    assert written[-1] == json.loads(json.dumps(plan.doc))


@pytest.mark.parametrize(
    "took,chain",
    [
        ({"matte": 200}, ["cut", "matte", "skin", "render", "qa"]),  # planned again twice, and the plan was right
        ({"shorts": 600}, ["cut", "shorts"]),  # planned as the shortest branch, and it ended last
        ({"matte": 200, "shorts": 600}, ["cut", "shorts"]),
    ],
)
def test_the_chain_of_a_finished_run_is_what_happened(took, chain):
    clock = [0.0]
    plan = _plan(clock, [])
    took = {"cut": 2, "matte": 100, "skin": 50, "render": 40, "shorts": 30, "qa": 20} | took
    began: dict[str, float] = {}
    ended: set[str] = set()
    while len(ended) < len(took):
        for n in took:
            if n not in began and set(DEPS.get(n, ())) <= ended:
                began[n] = clock[0]
                plan.on_state(n, "running")
        n = min(set(began) - ended, key=lambda m: began[m] + took[m])
        clock[0] = began[n] + took[n]
        ended.add(n)
        plan.on_state(n, "done")
    assert plan.doc["replans"]
    plan.finish(list(took), ok=True)
    assert plan.doc["longest_chain"] == chain


def test_a_step_that_waited_for_a_place_has_the_step_that_held_it_before_it():
    clock = [0.0]
    steps = {n: rp.Step(n, 10, "budget", lane="gpu:x") for n in ("first", "second", "other")}
    plan = rp.RunPlan(steps, {"second": ["first"]}, FILM, [], clock=lambda: clock[0])
    for n in ("first", "other", "second"):
        plan.on_state(n, "running")
        clock[0] += 10
        plan.on_state(n, "done")
    plan.finish(list(steps), ok=True)
    assert plan.doc["longest_chain"] == ["first", "other", "second"]


def test_a_step_that_waits_for_one_that_is_switched_off_is_planned():
    """`matte` is off and never ends. Asking when it did was a KeyError, and the plan stood still for that step."""
    clock = [0.0]
    steps = {n: rp.Step(n, s, "budget", lane="cpu") for n, s in (("moves", 10.0), ("matte", 0.0), ("skin", 20.0))}
    plan = rp.RunPlan(steps, {"matte": ["moves"], "skin": ["moves", "matte"]}, FILM, [], clock=lambda: clock[0])
    plan.on_state("moves", "running")
    clock[0] = 10
    plan.on_state("moves", "done")
    assert plan.doc["longest_chain"] == ["moves", "skin"] and plan.doc["steps"]["moves"]["actual_s"] == 10


def test_a_step_that_still_waits_for_a_switched_off_one_has_a_chain():
    clock, written = [0.0], []
    deps = {"cut": [], "matte": ["cut"], "skin": ["cut", "matte"], "qa": ["cut", "matte", "skin"]}
    steps = _steps(cut=2, skin=50, qa=20) | {"matte": rp.Step("matte", 0.0, "off")}
    plan = rp.RunPlan(
        {n: steps[n] for n in deps}, deps, FILM, [], clock=lambda: clock[0], write=lambda d: written.append(d["longest_chain"])
    )
    plan.on_state("cut", "running")
    clock[0] = 2.0
    plan.on_state("cut", "done")  # matte is not marked as finished yet, and skin needs it
    assert written == [["cut", "skin", "qa"]] and plan.rank() == ["matte", "skin", "qa"]


def test_cut_updates_the_remaining_time_with_graphics_off(ctx_factory, monkeypatch):
    from rushes.pipeline import load_stages, run_graph

    ctx = ctx_factory(**{"hardware.accel": "cpu", "graphics.enabled": False})
    ctx._caps = {}
    monkeypatch.setattr(rp, "footage", lambda ctx: FILM)
    stages, names = load_stages(), ["cut", "graphics", "render"]
    deps = run_graph(ctx, stages, names)
    assert "graphics" in deps["render"]
    written = []
    plan = rp.begin(ctx, stages, names, deps, set(), {}, SimpleNamespace(get=list), written.append)
    assert plan is not None
    plan.on_state("cut", "running")
    ctx.w("edl.json").write_text(json.dumps({"runtime": FILM.edit_s / 2}), encoding="utf-8")
    plan.on_state("cut", "done")

    before, after = written
    assert after["steps"]["graphics"]["basis"] == "off"
    assert after["longest_chain"] == ["cut", "render"]
    assert after["replans"][-1]["left_s"] == before["steps"]["render"]["expected_s"] / 2


def test_a_step_that_waits_for_a_late_one_has_the_late_one_before_it():
    clock = [0.0]
    steps = {n: rp.Step(n, s, "budget", lane=n) for n, s in {"late": 10.0, "other": 20.0, "last": 30.0}.items()}
    plan = rp.RunPlan(steps, {"last": ["late", "other"]}, FILM, [], clock=lambda: clock[0])
    plan.on_state("late", "running")
    plan.on_state("other", "running")
    clock[0] = 20.0
    plan.on_state("other", "done")  # planned to end last, but the late one still runs
    assert plan.doc["longest_chain"] == ["late", "last"]
    clock[0] = 25.0
    plan.on_state("late", "done")
    assert plan.doc["longest_chain"] == ["late", "last"]


def test_the_plan_follows_every_run_whatever_is_off_late_or_failed():
    rng = random.Random(1022)  # noqa: S311
    for _ in range(300):
        names = [f"s{i}" for i in range(rng.randint(2, 12))]
        deps = {n: rng.sample(names[:i], min(i, rng.randint(0, 3))) for i, n in enumerate(names)}
        steps = {n: rp.Step(n, rng.choice([0, 0, 5, 60]), "budget", rng.choice(["cpu", "gpu:x"])) for n in names}
        clock, written = [0.0], []
        plan = rp.RunPlan(steps, deps, FILM, [], clock=lambda c=clock: c[0], write=written.append)
        waiting, running, done = list(names), [], set()
        while waiting or running:
            ready = [n for n in waiting if set(deps[n]) <= done]
            if ready and (not running or rng.random() < 0.5):
                n = rng.choice(ready)
                waiting.remove(n)
                running.append(n)
                plan.on_state(n, "running")
                continue
            clock[0] += rng.choice([0, 1, 30, 200])
            plan.look()
            n = running.pop(rng.randrange(len(running)))
            before, ok = len(written), rng.random() < 0.9
            plan.on_state(n, "done" if ok else "failed")
            assert len(written) == before + 1  # the file follows every step that ends
            chain = plan.doc["longest_chain"]
            assert chain and len(chain) == len(set(chain)) and set(chain) <= set(names)
            if ok:
                done.add(n)
                continue
            lost = {n}
            for m in [m for m in names if m in waiting]:  # as the runner does: what needs it never starts
                if lost & set(deps[m]):
                    lost.add(m)
                    waiting.remove(m)
                    plan.on_state(m, "cancelled")


def test_a_computer_that_leaves_or_comes_back_plans_the_rest_again():
    clock, answers = [0.0], [{"id": "w1", "name": "Attic", "state": "unavailable"}]
    plan = _plan(clock, [], ask=lambda: [dict(a) for a in answers])
    assert plan.look_around() == [] and plan.doc["replans"][-1]["why"] == "Attic left"
    assert plan.look_around() == [] and len(plan.doc["replans"]) == 1  # nothing changed
    answers[0]["state"] = "ok"
    answers.append({"id": "w2", "name": "Barn", "state": "ok"})
    assert plan.look_around() == ["w1", "w2"] and plan.doc["replans"][-1]["why"] == "Attic joined, Barn joined"


def test_the_next_run_plans_with_what_this_one_measured():
    clock = [0.0]
    step = rp.estimate("skin", FILM, {rp.HERE: "cuda"}, "skin/torch")
    plan = rp.RunPlan({"skin": step}, {}, FILM, [], clock=lambda: clock[0])
    plan.on_state("skin", "running")
    clock[0] = 800.0
    plan.on_state("skin", "done")
    plan.finish(["skin"], ok=True)
    assert plan.doc["actual_s"] == 800 and plan.doc["finished"]
    again = rp.estimate("skin", FILM, {rp.HERE: "cuda"}, "skin/torch")
    assert again.seconds == pytest.approx(800) and again.basis == "measured"
    half = rp.Footage(source_s=600, edit_s=200)
    assert rp.estimate("skin", half, {rp.HERE: "cuda"}, "skin/torch").seconds == pytest.approx(400)


def test_silent_computers_cost_one_short_timeout(monkeypatch):
    class Client:
        _health = None

        def __init__(self, n: int):
            self.cfg = rm.RemoteConfig(f"https://192.0.2.{n}:1", worker_id=f"w{n}")
            self.n = n

        def live_health(self) -> dict:
            if self.n > 2:
                time.sleep(30)
            if self.n == 2:
                raise rm.EngineError("unavailable", "asleep")
            info = {"backends": ["cuda"], "models": ["m"]}
            return {"computer": "Attic", "busy": False, "engines": {"matte/birefnet": info}, "device_memory_gb": {"cuda": 8.0}}

    monkeypatch.setattr(rm, "configs_from_env", lambda: [1, 2, 3, 4, 5, 6])
    monkeypatch.setattr(rm, "shared_client", Client)
    lanes.learn("w1", "upload", 25e6)
    t0 = time.monotonic()
    rows = rp.paired(answer_s=0.5)
    assert time.monotonic() - t0 < 2
    assert [r["state"] for r in rows] == ["ok", *["unavailable"] * 5]
    assert rows[0]["name"] == "Attic" and rows[0]["upload_mb_s"] == 25 and rows[0]["upload_measured"]


def test_a_connection_nobody_timed_is_timed_once(tmp_path):
    sent = []

    def put(_sha, path, *, silence_s):  # noqa: ANN001, ANN202
        sent.append((path.stat().st_size, silence_s))
        time.sleep(0.05)

    rp.time_upload(SimpleNamespace(put_blob=put), "w1")
    assert sent == [(rp.PROBE_BYTES, rp.PROBE_S)] and 0 < lanes.known("w1", "upload") <= rp.PROBE_BYTES / 0.05


def test_the_plan_in_words():
    plan = _plan(
        [0.0],
        [],
        left_out={"matte": [{"id": "w1", "code": "model_missing", "why": "Attic does not have the model m", "fix": ""}]},
    )
    text = "\n".join(rp.lines(plan.doc))
    assert "without Attic: Attic does not have the model m" in text and "expected 3 min 32 s" in text
    assert "longest chain: cut > matte > skin > render > qa" in text
    assert rp.lines({}) == []


def test_a_broken_plan_does_not_stop_the_run(monkeypatch, tmp_path):
    monkeypatch.setattr(rp, "footage", lambda ctx: 1 / 0)
    ctx = SimpleNamespace(p=lambda k, d=None: d)
    assert rp.begin(ctx, {}, [], {}, set(), {}, None, lambda d: None) is None


def test_the_schedule_file_with_a_plan_keeps_its_schema():
    import jsonschema

    from rushes import artifacts

    schema = json.loads((Path(artifacts.__file__).parent / "data/schema/artifacts/schedule.json").read_text())
    clock, written = [0.0], []
    plan = _plan(clock, written)
    plan.on_state("cut", "running")
    plan.on_state("cut", "done")
    plan.finish([], ok=True)
    jsonschema.validate({"schema": "rushes.schedule/1", "mode": "dag", "deps": {}, "stages": {}, "plan": written[-1]}, schema)


def test_a_real_run_leaves_its_plan_with_planned_and_real_times(sample_run):
    doc = json.loads((sample_run.out / "work" / "schedule.json").read_text())
    plan = doc["plan"]
    assert plan["finished"] and plan["actual_s"] > 0 and plan["devices"][0]["id"] == rp.HERE
    assert set(plan["steps"]) == set(doc["stages"])
    assert plan["steps"]["matte"]["basis"] == "off" and plan["steps"]["render"]["actual_s"] > 0
    assert plan["steps"]["render"]["waits_for"]
    assert plan["mesh"] == []
    # Which steps decided the end depends on how fast this computer was; that they did does not. (Times are rounded to 0.1 s.)
    chain, steps = plan["longest_chain"], plan["steps"]
    ends = {n: s["end_s"] for n, s in steps.items() if "actual_s" in s}
    assert ends[chain[-1]] == max(ends.values()) and len(chain) == len(set(chain)) > 5
    for before, n in zip([None, *chain], chain):
        done = [e for e in ends.values() if e < steps[n]["start_s"] - 0.1]  # what had ended when it began
        if before is None:
            assert not done
        else:  # the last of them, or one it needs that ended within the same second
            assert ends[before] <= steps[n]["start_s"] + 0.1
            assert ends[before] >= max(done, default=0) - (1.2 if before in steps[n]["waits_for"] else 0.2)


@pytest.mark.parametrize(
    "remote,accel,asked", [("off", "auto", False), ("auto", "cpu", False), ("on", "cpu", True), ("auto", "auto", True)]
)
def test_a_run_kept_on_this_device_asks_no_other(remote, accel, asked):
    values = {"hardware.remote": remote, "hardware.accel": accel}
    assert rp.may_ask(SimpleNamespace(p=lambda k, d=None: values.get(k, d))) is asked
