import json
import os
from pathlib import Path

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
