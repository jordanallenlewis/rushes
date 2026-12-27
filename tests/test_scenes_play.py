import json
import os
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from rushes.scenes import play
from rushes.storyboard.drawn import plain
from tests.scene_words import TEXTS, made

MOMENTS = Path(__file__).resolve().parents[1] / "ui" / "tests" / "unit" / "scene-moments.json"


@given(st.sampled_from(["lin", "in", "out", "io", "hold"]), st.floats(-5, 25), st.floats(-9, 9), st.floats(-9, 9))
def test_a_track_stays_between_its_keys(name, f, a, b):
    v = play.value([[0, a, "lin"], [10, b, name]], f)
    assert min(a, b) - 1e-9 <= v <= max(a, b) + 1e-9


def moments() -> dict:
    """One small scene and what is painted at some of its frames, for the browser's player."""
    score = plain(made("coffee").score)
    keep = [0, 11, 33, 57.5, 90, score["frames"] - 1]
    rows = []
    for f in keep:
        ops = []
        for op in play.moment(play.ready(json.loads(json.dumps(score))), f):
            row = {k: round(float(op[k]), 3) for k in ("x", "y", "s", "head", "u") if k in op}
            row |= {"id": op["id"], "mix": [[r, round(v, 3)] for r, v in op["mix"]]}
            if "clip" in op:
                row["clip"] = [round(v, 3) for v in op["clip"]]
            if op["kind"] == "many":
                row["at"] = [round(float(v), 3) for v in op["at"][:: max(1, len(op["at"]) // 12)].ravel()]
                row["count"] = len(op["at"])
            if op["kind"] == "line":
                row["points"] = [round(float(v), 3) for v in op["points"].ravel()]
            ops.append(row)
        rows.append({"f": f, "ops": ops})
    # the outlines are not compared: leave them out of the file
    score["shapes"] = {}
    for n in score["nodes"]:
        n.pop("pairs", None)
    return {"score": score, "moments": rows}


def test_the_player_in_the_browser_agrees():
    now = moments()
    if os.environ.get("RUSHES_WRITE_MOMENTS"):
        MOMENTS.write_text(json.dumps(now, separators=(",", ":")) + "\n", encoding="utf-8")
    kept = json.loads(MOMENTS.read_text(encoding="utf-8"))
    assert [m["f"] for m in kept["moments"]] == [m["f"] for m in now["moments"]], "RUSHES_WRITE_MOMENTS=1 pytest writes it again"
    # the letters' outlines depend on the FreeType version, the plan does not
    assert [n["id"] for n in kept["score"]["nodes"]] == [n["id"] for n in now["score"]["nodes"]]
    assert [[o["id"] for o in m["ops"]] for m in kept["moments"]] == [[o["id"] for o in m["ops"]] for m in now["moments"]]


@pytest.mark.parametrize("name", TEXTS)
def test_a_score_is_plain_json(name):
    assert json.loads(json.dumps(plain(made(name).score)))["nodes"]


def test_signs():
    """The same rows as in ui/tests/unit/scene-player.test.ts."""
    fmt = {"decimals": 2, "group": False, "before": "", "after": " °C", "sign": True}
    got = [play.digits({"format": fmt}, v) for v in (1.28, -0.17, 0.0, -0.001)]
    assert got == ["+1.28 °C", "\u22120.17 °C", "0.00 °C", "0.00 °C"]


# value, decimals, as it is written: the same rows as in ui/tests/unit/scene-player.test.ts
ROUNDED = [
    (2.5, 0, "3"), (-2.5, 0, "\u22123"), (0.5, 0, "1"), (1.005, 2, "1.01"), (62.25, 1, "62.3"), (0.125, 2, "0.13"), (1e-7, 2, "0.00"),
    (2.9e-8, 9, "0.000000029"), (999.95, 1, "1000.0"), (-0.04, 1, "0.0"), (1e21, 0, "1000000000000000000000"), (12.0, 0, "12"),
    (0.05, 1, "0.1"), (8045311447.0, 0, "8045311447"),
]  # fmt: skip


@pytest.mark.parametrize("v, decimals, want", ROUNDED)
def test_a_half_is_rounded_up_as_in_the_browser(v, decimals, want):
    assert play.digits({"format": {"decimals": decimals, "group": False, "before": "", "after": ""}}, v) == want


def test_a_minus_stands_before_the_money():
    assert play.digits({"format": {"decimals": 2, "group": True, "before": "$", "after": ""}}, -1234.5) == "\u2212$1,234.50"


def test_the_globe_in_the_browser_agrees(tmp_path):
    """The places and reaches of the globe, written for ui/tests/unit/scene-player.test.ts."""
    from tests.number_scenes import made as numbers

    score = numbers(tmp_path, "globe").score
    node = next(n for n in score["nodes"] if n["kind"] == "globe")
    row = {k: v for k, v in plain({"n": node})["n"].items() if k != "land"} | {"land": []}
    rows = []
    for f in (0, 60, 150.5, 300, score["frames"] - 1):
        (op,) = play.moment({**score, "nodes": [node]}, f)
        rows.append(
            {"f": f, "lon": round(op["lon"], 4), "lat": round(op["lat"], 4), "spots": op["spots"].round(4).ravel().tolist()}
        )
    of = [-74.0, 38.0, 2500.0, -20.0, 10.0]
    now = {"node": row, "moments": rows, "ring": {"of": of, "points": play.reach_ring(*of).round(5).ravel().tolist()}}
    path = MOMENTS.with_name("globe-moments.json")
    if os.environ.get("RUSHES_WRITE_MOMENTS"):
        path.write_text(json.dumps(now, separators=(",", ":")) + "\n", encoding="utf-8")
    kept = json.loads(path.read_text(encoding="utf-8"))
    assert kept["ring"] == now["ring"] and len(kept["moments"]) == len(rows), "RUSHES_WRITE_MOMENTS=1 pytest writes it again"
    for a, b in zip(kept["moments"], rows):
        assert a["spots"] == pytest.approx(b["spots"], abs=0.01)


def test_a_reach_is_a_true_distance_on_the_ball():
    ring = play.reach_ring(0.0, 0.0, 6371.0088 * np.pi / 6, 0.0, 0.0)
    assert np.hypot(*ring.T) == pytest.approx(0.5)  # thirty degrees away
    assert play.reach_ring(180.0, 0.0, 500.0, 0.0, 0.0) is None
    edge = play.reach_ring(90.0, 0.0, 1000.0, 0.0, 0.0)
    assert np.hypot(*edge.T).max() <= 1 + 1e-9  # what is behind the edge does not hang out
