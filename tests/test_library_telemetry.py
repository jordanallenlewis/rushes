"""INV-54: the libraries Rushes loads do not report usage to their maker. ONNX Runtime does by default, and MediaPipe
from 0.10.34 on."""

from __future__ import annotations

import importlib.metadata
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import rushes

NAMES = sorted(rushes.LIBRARY_TELEMETRY_OFF)


def _env_seen(code: str, **env: str) -> dict:
    clean = {k: v for k, v in os.environ.items() if k not in (*NAMES, "GLOG_v")}
    out = subprocess.run(
        [sys.executable, "-c", code], env={**clean, **env}, capture_output=True, text=True, check=True, timeout=120
    )
    return json.loads(out.stdout.splitlines()[-1])


SHOW = f"import json, os; print(json.dumps({{n: os.environ.get(n) for n in {NAMES!r}}}))"


def test_importing_rushes_turns_library_telemetry_off():
    assert _env_seen(f"import rushes; {SHOW}") == rushes.LIBRARY_TELEMETRY_OFF


def test_a_child_process_inherits_it():
    code = f"import rushes, subprocess, sys; print(subprocess.run([sys.executable, '-c', {SHOW!r}], capture_output=True, text=True).stdout)"
    out = subprocess.run(
        [sys.executable, "-c", code],
        env={k: v for k, v in os.environ.items() if k not in NAMES},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert json.loads(out.stdout.strip()) == rushes.LIBRARY_TELEMETRY_OFF


def test_the_shared_logger_level_is_set_before_pytorch_and_kept_when_given():
    """PyTorch loaded first made MediaPipe print about 14,000 debug lines into the log of a one-minute take."""
    show = "import json, os; print(json.dumps({'v': os.environ.get('GLOG_v')}))"
    assert _env_seen(f"import rushes; {show}")["v"] == "0"
    assert _env_seen(f"import rushes; {show}", GLOG_v="2")["v"] == "2"


def test_a_value_the_user_set_is_kept():
    assert _env_seen(f"import rushes; {SHOW}", ORT_DISABLE_TELEMETRY="0")["ORT_DISABLE_TELEMETRY"] == "0"


@pytest.mark.parametrize(
    "module", ["rushes.cli", "rushes.worker", "rushes.align", "rushes.hardware", "rushes.engines.matte_birefnet"]
)
def test_onnxruntime_is_never_loaded_before_the_switch(module):
    code = f"""
import builtins, importlib, json, os
real, seen = builtins.__import__, []
def spy(name, *a, **k):
    if name.split('.')[0] == 'onnxruntime':
        seen.append(os.environ.get('ORT_DISABLE_TELEMETRY'))
    return real(name, *a, **k)
builtins.__import__ = spy
importlib.import_module({module!r})
print(json.dumps({{'at': os.environ.get('ORT_DISABLE_TELEMETRY'), 'seen': seen}}))
"""
    got = _env_seen(code)
    assert got["at"] == "1" and all(v == "1" for v in got["seen"])


ROOT = Path(__file__).resolve().parents[1]
FIRST_REPORTING = (0, 10, 34)  # the first MediaPipe release that sends usage data to Google; there is no off switch


def test_every_mediapipe_requirement_stays_below_the_reporting_releases():
    extras = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["optional-dependencies"]
    found = [r for rs in extras.values() for r in rs if r.startswith("mediapipe")]
    assert found and all("<0.10.34" in r.split(";")[0] for r in found), found
    lock = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    locked = [p["version"] for p in lock if p["name"] == "mediapipe"]
    assert locked and all(tuple(int(x) for x in v.split(".")) < FIRST_REPORTING for v in locked), locked


def test_the_installed_mediapipe_holds_no_usage_logger():
    pytest.importorskip("mediapipe")
    libs = [f for f in importlib.metadata.files("mediapipe") or [] if f.name.startswith(("libmediapipe", "_framework_bindings"))]
    assert libs
    for lib in libs:
        assert b"play.googleapis.com/log" not in Path(lib.locate()).read_bytes(), lib


def test_registry_install_excludes_reporting_builds():
    installs = [
        line
        for line in (ROOT / "components/registry.yaml").read_text().splitlines()
        if "install:" in line and "mediapipe" in line
    ]
    assert installs and all("mediapipe<0.10.34" in line for line in installs)


def test_reporting_build_is_unavailable_before_import(monkeypatch, tmp_path):
    from rushes.engines import face, matte_mediapipe
    from rushes.thumbs import assemble, compositor, pick

    monkeypatch.setattr(importlib.metadata, "version", lambda name: "0.10.34")
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(matte_mediapipe, "_model", lambda name: tmp_path)
    monkeypatch.setattr("rushes.models.model_path", lambda name: tmp_path)
    assert matte_mediapipe.unavailable_reason()
    assert not matte_mediapipe._probe("cpu")
    assert not face._have("mediapipe")
    assert pick._landmarker_measure() is None
    assert assemble.detect_landmarks(None) is None
    assert compositor._face_zone(None) is None
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "0.10.33")
    assert matte_mediapipe._probe("cpu")
