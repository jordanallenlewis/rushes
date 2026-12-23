"""The run names the devices that could have helped and did not (#866)."""

from __future__ import annotations

from rushes import idle


def _row(seconds: float, cpu: float, remote: float | None = None) -> dict:
    row = {"duration_s": seconds, "allotted_cores": 20, "cpu_busy_cores_steady": {"mean": cpu}}
    return row | ({"remote_gpu_busy_pct_steady": {"mean": remote}} if remote is not None else {})


REMOTE = {"engines": [{"engine": "matte/birefnet", "backend": "remote:cuda", "finished": {"here": 3, "worker": 2}}]}
GPU = {"name": "Radeon 890M", "kind": "Built-in graphics", "usable": False, "why": "Hidden from Rushes where it was started."}


def test_each_idle_device_is_named_with_the_reason_the_run_recorded():
    state = {
        "matte": REMOTE,
        "skin": {"engines": [{"engine": "skin/torch", "backend": "remote:cuda"}]},
        "bokeh": {"engines": [{"backend": "cpu"}], "fallbacks": [{"from": "remote:cuda", "to": "cpu", "error": "asleep"}]},
        "qa": {},
        "captions": {},
    }
    rows = {
        "matte": _row(300, 18, 20.0),
        "skin": _row(200, 5, 10.0),
        "bokeh": _row(90, 5),
        "qa": _row(100, 3),
        "captions": _row(5, 1),
    }
    found = {(r["step"], r["device"]): r["why"] for r in idle.find(state, {"stages": rows}, {"gpus": [GPU]}, True)}
    assert "at its limit" in found.pop(("matte", idle.PAIRED_GPU))
    assert "waited for pieces" in found.pop(("skin", idle.PAIRED_GPU))
    assert found.pop(("bokeh", idle.PAIRED_GPU)) == "asleep"
    assert "yet" in found.pop(("qa", idle.PAIRED_CPU))
    assert "Hidden from Rushes" in found.pop(("bokeh", "Built-in graphics: Radeon 890M"))
    assert not found


def test_nothing_is_named_when_every_device_worked_or_none_is_there():
    rows = {"matte": _row(300, 10, 80.0), "qa": _row(20, 10)}
    assert idle.find({"matte": REMOTE, "qa": {}}, {"stages": rows}, {"gpus": []}, True) == []
    assert idle.find({"matte": {}, "qa": {}}, {"stages": {"qa": _row(500, 10)}}, {"gpus": []}, False) == []
    assert idle.find({}, {}, {}, True) == []


def test_a_paired_processor_that_finished_no_matte_piece_is_named():
    rec = {"engines": [{"backend": "remote:cuda"}]}
    (row,) = idle.find({"matte": rec}, {"stages": {"matte": _row(300, 10, 80.0)}}, {}, True)
    assert row["device"] == idle.PAIRED_CPU and "older Rushes" in row["why"]
    assert idle.lines([row]) == [f"idle: {idle.PAIRED_CPU} during matte: {row['why']}"]


def test_every_paired_computer_is_named():
    why = {"code": "model_missing", "why": "Kitchen does not have the model m", "fix": "On Kitchen, run: x", "models": ["m"]}
    did = {"name": "Attic", "engines": {"matte/birefnet": {"pieces": 9, "frames": 900, "seconds": 30.0}}}
    state = {"matte": {"mesh": {"a": did, "b": {"name": "Kitchen", "left_out": {"matte/birefnet": why}}}}, "qa": {}}
    paired = [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}, {"id": "c", "name": "Barn"}]
    rows = idle.computers(state, paired)
    assert [r["name"] for r in rows] == ["Attic", "Kitchen", "Barn"]
    assert rows[0]["did"][0]["pieces"] == 9 and not rows[0]["idle"]
    assert rows[1]["idle"][0] == {"step": "matte", "engine": "matte/birefnet", **why}
    assert rows[2]["idle"][0]["code"] == idle.NO_WORK
    text = idle.computer_lines(rows)
    assert text[1] == "Kitchen: idle during matte: Kitchen does not have the model m (On Kitchen, run: x)"
    assert idle.computers(state, []) == []
