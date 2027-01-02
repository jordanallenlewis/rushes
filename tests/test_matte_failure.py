"""Show the worst failing part of a cut-out at its place in the finished video."""

import json

import pytest

from rushes.cli import main
from rushes.events import validate
from rushes.failed_checks import failed_checks
from rushes.stages import qa
from rushes.timeline import master_offset_s

GATE = "matte_interior_dips"
FPS = 30000 / 1001
PIECE = {"engine": "matte/mediapipe", "backend": "cpu", "out": [1084, 1267], "frames": 183, "fps": FPS}
WORST = {
    "file": "0012.mkv",
    "frame": 85,
    "source_frame": 1443,
    "between": True,
    "dip_fraction": 0.018773314066301578,
    "dip_pixels": 34298,
    "largest_dip_component": 34298,
    "interior_pixels": 1826955,
    "hole_pixels": 0,
}


def test_failed_matte_check_shows_the_worst_frame_in_the_master(tmp_path, monkeypatch, capsys):
    take = tmp_path / "take"
    run = take / "_rushes" / "talking-head"
    folder = run / "work" / "matte"
    folder.mkdir(parents=True)
    (folder / WORST["file"]).touch()

    def gates(r):
        r._arts["work/edl.json"] = {"fps": 60, "out_fps": FPS, "lead_pad_s": 0.5}
        r._arts["out/master.json"] = {"intro_frames": 4}
        r._arts["work/matte.json"] = {"engine": "matte/birefnet", "pieces": {"0012": PIECE}}
        qa.interior_alpha_family(r)

    # The worst frame is beyond the first 30 failures saved for inspection.
    rows = [{**WORST, "frame": i, "dip_fraction": 0.002} for i in range(30)] + [WORST]
    monkeypatch.setattr(qa, "_alpha_health_rows", lambda *a, **kw: rows)
    monkeypatch.setattr(qa, "GATE_FAMILIES", [gates])
    monkeypatch.setattr(qa, "probe", lambda path: {"format": {"duration": 52.82}})
    monkeypatch.setattr(qa, "_engines", lambda r: {})
    args = ["run", str(take), "--only", "qa", "--set", "qa.contact_sheet=false", "--json"]
    assert main(args) == 1
    result = json.loads(capsys.readouterr().out)
    report = json.loads((run / "out/qa.json").read_text())
    assert report["failed"] == [GATE] and not report["pass"]
    assert WORST not in report["info"][GATE]["failures"]
    (check,) = report["failed_checks"]
    assert check["value"] == WORST["dip_fraction"] and check["limit"] == 0.0005
    assert check["time"] == 39.139
    assert (check["engine"], check["backend"]) == ("matte/mediapipe", "cpu")
    assert all(s in check["sentence"] for s in ("1.8773%", "0.05%", "MediaPipe on CPU", "0:39.139"))
    assert check["profile_key"] == "matte.engine"
    assert result["data"]["failed_checks"] == [check]
    events = [json.loads(line) for line in (run / "work/events.ndjson").read_text().splitlines()]
    error = next(e for e in events if e["type"] == "error")
    validate(error)
    assert error["failed_checks"] == [check]
    for fix in (check["fix"], error["fix"], result["error"]["fix"]):
        assert "matte.engine" in fix and "CUDA" not in fix and "fp32" not in fix
    assert main(["qa", str(take), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["failed_checks"] == [check]

    assert main([*args, "--set", f'qa.warn_only=["{GATE}"]']) == 0
    warned = json.loads((run / "out/qa.json").read_text())
    assert warned["pass"] and warned["warned"] == [GATE] and not warned.get("failed_checks")


def test_scoped_matte_uses_the_shown_frame_even_when_the_source_is_held_or_repeated():
    # Both ranges use the same camera frames. The still comes from a later frame in the recording.
    key = "0002-000030-000040"
    first = {"out": [0, 10], "frames": 10, "src": [500, 510], "engine": "matte/mediapipe", "backend": "cpu"}
    again = {**first, "out": [90, 100], "engine": "matte/birefnet", "backend": "cuda"}
    matte = {"pieces": {"0000": first, key: again}}
    row = {**WORST, "file": f"{key}.mkv", "frame": 0, "source_frame": 506}
    info = {GATE: {"worst": row, "limit": 0.0005}}
    master = {"intro_place": "after_hook", "timeline_intro_frames": 30, "intro_frames": 0}
    offset = master_offset_s({"fps": 30}, master)
    (check,) = failed_checks([GATE], info, offset=offset, fps=30, matte=matte)
    assert check["time"] == 3
    assert (check["engine"], check["backend"]) == ("matte/birefnet", "cuda")


def test_larger_exempt_dip_does_not_hide_the_frame_that_failed():
    brief = {**WORST, "dip_fraction": 0.0009}
    fault = {**WORST, "dip_fraction": 0.0007, "frame": 0, "between": False}
    ok, detail = qa._alpha_health_result([brief, fault], GATE)
    assert not ok and detail["worst"] == brief and detail["failures"] == [fault]
    assert detail["worst_failure"] == fault
    older = {k: v for k, v in detail.items() if k != "worst_failure"}
    for record in (detail, older):
        (check,) = failed_checks([GATE], {GATE: record}, fps=FPS, matte={"pieces": {"0012": PIECE}})
        assert check["value"] == fault["dip_fraction"]
        assert check["time"] == round(1084 / FPS, 3)


@pytest.mark.parametrize("piece", [{}, {"out": [1084, 1100]}, {**PIECE, "frames": 100}, {**PIECE, "fps": 25}])
def test_no_guessed_time_without_matching_bounds(piece):
    info = {GATE: {"worst": WORST, "limit": 0.0005}}
    (check,) = failed_checks([GATE], info, fps=FPS, matte={"pieces": {"0012": piece}})
    assert check["time"] is None and check["value"] == WORST["dip_fraction"]
    assert check["engine"] is check["backend"] is None
    assert "precision" not in check["fix"]


@pytest.mark.parametrize("change", [None, "render", "matte", "cut", "missing"])
def test_qa_reads_an_older_failure_without_mixing_in_a_later_edit(tmp_path, capsys, change):
    run = tmp_path / "_rushes" / "talking-head"
    (run / "work").mkdir(parents=True)
    (run / "out").mkdir()
    old = {"id": GATE, "sentence": "Check the cut-out.", "value": None, "time": None, "limit": 0.0005}
    other = {"id": "another", "sentence": "Another check failed."}
    report = {
        "pass": False,
        "failed": [GATE, "another"],
        "failed_checks": [old, other],
        "info": {GATE: {"worst": WORST, "limit": 0.0005}},
    }
    stages = {name: {"status": "done", "at": str(i)} for i, name in enumerate(("cut", "matte", "render"))}
    stages["qa"] = {"status": "failed", "at": "3"}
    if change in stages:
        stages[change]["at"] = "4"
    (run / "state.json").write_text(json.dumps({"stages": stages}))
    (run / "out/qa.json").write_text(json.dumps(report))
    if change != "missing":
        (run / "work/matte.json").write_text(json.dumps({"pieces": {"0012": PIECE}}))
    (run / "work/edl.json").write_text(json.dumps({"out_fps": FPS}))
    (run / "out/master.json").write_text(json.dumps({"intro_frames": 4}))
    assert main(["qa", str(tmp_path), "--json"]) == 0
    check, rest = json.loads(capsys.readouterr().out)["data"]["failed_checks"]
    assert rest == other and json.loads((run / "out/qa.json").read_text()) == report
    assert check["value"] == WORST["dip_fraction"]
    assert check["time"] == (None if change else 39.139)
    assert check["engine"] == (None if change else "matte/mediapipe")
