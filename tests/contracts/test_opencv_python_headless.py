"""Layer-1 contract: every OpenCV call passes its options as components/registry.yaml states (DESIGN 8.3).

OpenCV has no single entry point, so the capture is of every ``cv2.<function>(...)`` in the package's source, and of
real calls at run time."""

from __future__ import annotations

import ast
from pathlib import Path

import cv2
import numpy as np
import pytest

from rushes import contracts
from rushes.engines import matte
from rushes.thumbs import assemble

CONTRACT = contracts.invocation("opencv-python-headless")
SRC = Path(__file__).resolve().parents[2] / "src" / "rushes"


def cv2_calls(source: str) -> list[tuple[str, ast.Call]]:
    """``(function, call)`` for each call on the cv2 module, under whatever name it was imported."""
    tree = ast.parse(source)
    names = {"cv2"} | {
        a.asname for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.name == "cv2" and a.asname
    }
    return [
        (n.func.attr, n)
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id in names
    ]


def mismatches(source: str) -> list[str]:
    out = []
    for name, call in cv2_calls(source):
        if name in CONTRACT["never"]:
            out.append(f"{name}: must not be called")
            continue
        if name not in CONTRACT["positional"]:
            out.append(f"{name}: not in the contract")
            continue
        if (n := len(call.args)) > CONTRACT["positional"][name]:
            out.append(f"{name}: {n} positional arguments (contract: at most {CONTRACT['positional'][name]})")
        keywords = {k.arg: k.value for k in call.keywords}
        out += [f"{name}: {k} missing" for k in CONTRACT["keywords"].get(name, []) if k not in keywords]
        if (value := keywords.get("connectivity")) is not None and ast.literal_eval(value) != CONTRACT["connectivity"]:
            out.append(f"{name}: connectivity {ast.literal_eval(value)}")
        if name == "cvtColor" and (code := getattr(call.args[1], "attr", "")) not in CONTRACT["colour_codes"]:
            out.append(f"cvtColor: {code or 'computed code'} is not an RGB-order code")
        if name == "setNumThreads" and ast.literal_eval(call.args[0]) != CONTRACT["threads"]:
            out.append(f"setNumThreads: {ast.literal_eval(call.args[0])}")
    return out


def test_every_call_honours_the_contract():
    sources = {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8") for p in SRC.rglob("*.py")}
    assert sum(len(cv2_calls(s)) for s in sources.values()) > 100  # the scan really sees the calls
    assert {name: bad for name, s in sources.items() if (bad := mismatches(s))} == {}


@pytest.mark.parametrize(
    ("mutated", "problem"),
    [
        ("cv2.resize(x, size)", "resize: interpolation missing"),
        ("cv2.resize(x, size, cv2.INTER_AREA)", "resize: 3 positional arguments"),
        ("cv2.connectedComponentsWithStats(m, 8)", "2 positional arguments"),
        ("cv2.connectedComponentsWithStats(m, connectivity=4)", "connectivity 4"),
        ("cv2.dilate(m, k, 2)", "dilate: 3 positional arguments"),
        ("import cv2 as _cv2\n_cv2.GaussianBlur(x, (0, 0), 2, 3)", "GaussianBlur: 4 positional arguments"),
        ("cv2.cvtColor(x, cv2.COLOR_BGR2GRAY)", "not an RGB-order code"),
        ("cv2.setNumThreads(8)", "setNumThreads: 8"),
        ("cv2.imshow('a', x)", "must not be called"),
        ("cv2.medianBlur(x, 3)", "not in the contract"),
    ],
)
def test_a_dropped_or_wrong_option_fails_the_contract(mutated, problem):
    assert any(problem in found for found in mismatches(mutated))


def test_opencv_drops_an_option_given_in_an_output_slot():
    """Why the positional limits matter: the value lands in ``labels`` and 8-way connectivity runs all the same."""
    diagonal = np.eye(2, dtype=np.uint8)
    assert cv2.connectedComponentsWithStats(diagonal, 4)[0] == 2
    assert cv2.connectedComponentsWithStats(diagonal, connectivity=4)[0] == 3


def test_a_real_call_passes_connectivity_by_name(monkeypatch):
    seen = []
    real = cv2.connectedComponentsWithStats

    def record(*args, **kw):
        seen.append((len(args), kw))
        return real(*args, **kw)

    monkeypatch.setattr(cv2, "connectedComponentsWithStats", record)
    assemble._likely_text_bearing(np.zeros((90, 160, 3), np.uint8), np.ones((90, 160), np.float32))
    assert seen
    for positional, kw in seen:
        assert positional == CONTRACT["positional"]["connectedComponentsWithStats"]
        assert contracts.kwarg_mismatches(kw, {"connectivity": CONTRACT["connectivity"]}) == []


def test_flow_workers_use_one_opencv_thread(monkeypatch):
    seen = []
    monkeypatch.setattr(cv2, "setNumThreads", seen.append)
    matte._dis_flow()
    assert seen == [CONTRACT["threads"]]
