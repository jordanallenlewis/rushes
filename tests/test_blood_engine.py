"""rushes-engine-screen-blood (blood/engines/screen-blood) against the Python engine qa_alpha/screen."""

import json
import os
import re
import signal
import subprocess
from pathlib import Path

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes.contract import RushesError
from rushes.engines import EngineCtx, EngineError, select
from rushes.engines import matte as mt
from rushes.engines.qa_alpha import SCREEN, QaAlphaReq, screen, shown
from rushes.engines.subprocess_adapter import SubprocessEngine
from rushes.engines.testing import engine_contract
from rushes.picture.alpha_health import DIP_FRACTION_LIMIT, dip_bound
from rushes.pipeline import Ctx
from rushes.profiles import Profile

from .conftest import has_ffmpeg

BLOOD = Path(__file__).resolve().parents[1] / "blood"
EXE = BLOOD / "dist" / ("rushes-engine-screen-blood" + (".exe" if os.name == "nt" else ""))
ID = "qa_alpha/screen-blood"
pytestmark = pytest.mark.skipif(not EXE.is_file(), reason="rushes-engine-screen-blood is not built (blood/build.sh makes it)")


def pgm(frames) -> bytes:  # noqa: ANN001
    """The frames as FFmpeg's pgm encoder writes them one after another."""
    return b"".join(b"P5\n%d %d\n65535\n" % a.shape[::-1] + a.astype(">u2").tobytes() for a in frames)


def subject(n: int, holes: dict[int, float], size: tuple[int, int] = (240, 180)) -> list[np.ndarray]:
    """Frames with a solid block, and in some a soft strip across it."""
    w, h = size
    out = []
    for i in range(n):
        a = np.zeros((h, w), np.float32)
        a[h // 12 : -h // 18, w // 8 : -w // 8] = 1
        if i in holes:
            a[h * 2 // 5 : h * 2 // 5 + 4, w // 4 : w * 3 // 4] = holes[i]
        out.append(np.rint(a * 65535).astype(np.uint16))
    return out


def ectx(tmp_path, **kw) -> EngineCtx:  # noqa: ANN001
    return EngineCtx(
        **{"backend": "cpu", "scratch": tmp_path / "scratch", "params": {}, "log": lambda _s: None, "threads": 2, **kw}
    )


def talk(data: bytes | str) -> tuple[list[dict], int]:
    """What the program says to one input, line by line, and its exit status."""
    p = subprocess.run([str(EXE)], input=data.encode() if isinstance(data, str) else data, capture_output=True, timeout=60)
    assert p.returncode in (0, 1) and not p.stderr, p.stderr  # a trap ends with 101 and says so
    return [json.loads(line) for line in p.stdout.splitlines()], p.returncode


def ask(**req) -> list[dict]:  # noqa: ANN003
    return talk(json.dumps({"rushes_engine": 1, "op": "run", "backend": "cpu", "req": req, "params": {}}) + "\n")[0]


def refused(lines: list[dict]) -> tuple[str, str]:
    assert len(lines) == 1 and lines[0]["ok"] is False
    return lines[0]["error"]["kind"], lines[0]["error"]["message"]


def expected(frames, visible, f0: int = 0) -> list[int]:  # noqa: ANN001
    """The Python engine's answer without a video file: its own bound and limit."""
    alphas = [a.astype(np.float32) / np.float32(65535) for a in frames]
    return [i for i, (a, v) in enumerate(zip(alphas, visible), f0) if dip_bound(a, shown(v, a.shape)) <= DIP_FRACTION_LIMIT]


def test_the_engine_contract(tmp_path):
    path = tmp_path / "a.pgm"
    path.write_bytes(pgm(subject(5, {2: 0.45})))
    engine = SubprocessEngine([EXE])
    engine_contract(engine, QaAlphaReq(path, 0, 5, [None] * 5))
    assert engine.run(QaAlphaReq(path, 0, 5, [None] * 5), ectx(tmp_path)).clear == [0, 1, 3, 4]


def test_the_manifest():
    m, python = SubprocessEngine([EXE]).manifest, screen.manifest
    assert (m.id, m.family, m.licence, m.isolation, m.backends) == (ID, "qa_alpha", "Apache-2.0", "subprocess", ("cpu",))
    assert (m.params_schema, m.unit, m.overlap_s, m.weights) == (python.params_schema, python.unit, python.overlap_s, ())
    package = (BLOOD / "engines" / "screen-blood" / "package.blood").read_text(encoding="utf-8")
    assert m.version == re.search(r'version: "([^"]+)"', package)[1]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_stored_matte_gets_the_same_answer_from_both_engines(tmp_path):
    frames = subject(70, {7: 0.45, 20: 0.7, 66: 0.0})
    frames[30][:120, 100:104] = 0  # an opening from the edge
    stored, raw = tmp_path / "a.mkv", tmp_path / "a.pgm"
    mt.write_alpha(stored, frames, (240, 180), 30.0, raw=True)
    cmd = ["ffmpeg", "-v", "error", "-i", str(stored), "-f", "image2pipe", "-c:v", "pgm", "-pix_fmt", "gray16be", str(raw)]
    subprocess.run(cmd, check=True)
    assert raw.read_bytes() == pgm(frames)
    engine = SubprocessEngine([EXE])
    away = [[[0, 80, 240, 100]], None, [], [[-240, 0, 200, 75], [0, 74, 9, 106]]] * 20
    for a, b, visible in ((0, 70, [None] * 70), (5, 70, away[:65]), (60, 90, [None] * 30), (80, 90, [None] * 10)):
        want = screen.run(QaAlphaReq(stored, a, b, visible), ectx(tmp_path))
        assert engine.run(QaAlphaReq(raw, a, b, visible), ectx(tmp_path)) == want


def _cloud(rng: np.random.Generator, h: int, w: int) -> np.ndarray:
    """Soft blobs, or solid with specks of the levels next to 0.5 and 0.9."""
    import cv2  # noqa: PLC0415

    if rng.random() < 0.3:
        levels = np.array([32767, 32768, 58981, 58982, 65535], np.uint16)
        return rng.choice(levels, (h, w), p=[0.01, 0.01, 0.01, 0.485, 0.485])
    a = cv2.GaussianBlur(rng.random((h, w), np.float32), (0, 0), float(rng.uniform(0.6, 12)))
    a = (a - a.min()) / max(float(np.ptp(a)), 1e-9)
    return np.rint(np.clip(a * rng.uniform(1, 6) + rng.uniform(-0.5, 0.6), 0, 1) * 65535).astype(np.uint16)


# 134 and 334: the margin is a whole number, so a distance can equal it. 1 x n: no room for an inside.
@pytest.mark.parametrize("size", [(1, 1), (1, 9), (7, 1), (3, 5), (67, 91), (134, 150), (200, 134), (334, 340), (720, 1280)])
def test_random_frames_get_the_same_answer(tmp_path, size):
    rng = np.random.default_rng(size)
    n = 40 if max(size) < 1000 else 4
    frames = [_cloud(rng, *size) for _ in range(n)]
    crops = [[[int(v) for v in rng.integers(-400, 400, 4)] for _ in range(rng.integers(0, 4))] for _ in range(n)]
    visible = [None if rng.random() < 0.5 else c for c in crops]
    path = tmp_path / "a.pgm"
    path.write_bytes(pgm(frames))
    lines = ask(alpha=str(path), f0=0, f1=n, visible=visible)
    assert lines[-1] == {"ok": True, "res": {"clear": expected(frames, visible)}}
    assert all(0 < line["progress"] <= 1 for line in lines[:-1]) and len(lines) == 1 + n // 32


GOOD = {"f0": 0, "f1": 2, "visible": [None, None]}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"f0": 2}, "do not match"),
        ({"f0": 1}, "do not match"),
        ({"f1": 3}, "do not match"),
        ({"f0": -1, "f1": 1}, "f0 must be"),
        ({"f0": 0.5}, "f0 must be"),
        ({"f1": "2"}, "f1 must be"),
        ({"f1": 10**30}, "f1 must be"),
        ({"visible": 3}, "do not match"),
        ({"visible": [None, 3]}, "shown areas"),
        ({"visible": [None, [[1, 2, 3]]]}, "four whole numbers"),
        ({"visible": [None, [[1, 2, 3, "4"]]]}, "four whole numbers"),
        ({"visible": [None, [[1, 2, 3, 2**63 - 1]]]}, "four whole numbers"),
        ({"visible": [None, [[0, 0, 1, 1]] * 257]}, "at most 256"),
        ({"alpha": None}, "file name"),
        ({"alpha": "/no/such/file.pgm"}, "cannot read"),
        ({"alpha": "a\0b"}, "cannot read"),
        ({"alpha": ""}, "cannot read"),
        ({"alpha": os.path.dirname(__file__)}, "cannot read" if os.name == "nt" else "16-bit PGM"),  # Windows opens no folder
    ],
)
def test_a_bad_request_is_bad_input(tmp_path, change, message):
    path = tmp_path / "a.pgm"
    path.write_bytes(pgm(subject(2, {})))
    kind, said = refused(ask(**{"alpha": str(path), **GOOD, **change}))
    assert kind == "bad_input" and message in said


@pytest.mark.parametrize("field", ["alpha", "f0", "f1", "visible"])
def test_a_missing_field_is_named(tmp_path, field):
    req = {"alpha": str(tmp_path / "a.pgm"), **GOOD}
    del req[field]
    assert refused(ask(**req)) == ("bad_input", f"the request has no {field}")


ONE = pgm(subject(1, {}))


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "16-bit PGM"),
        (b"\x1aE\xdf\xa3 a Matroska file", "16-bit PGM"),
        (b"P5\n4 1\n255\nabcd", "16-bit PGM"),
        (b"P5\n2 1\n65535", "16-bit PGM"),
        (b"P5\n0 4\n65535\n", "0x4"),
        (b"P5\n16385 1\n65535\n", "16385x1"),
        (b"P5\n16384 16384\n65535\n", "16384x16384"),
        (b"P5\n9000 7000\n65535\nshort", "middle of a frame"),
        (ONE[:-1], "middle of a frame"),
        (ONE + b"P5\n", "16-bit PGM"),
        (ONE + b"\n", "16-bit PGM"),
        (ONE + pgm(subject(1, {}, (120, 90))), "more than one size"),
    ],
)
def test_a_bad_file_is_bad_input(tmp_path, data, message):
    path = tmp_path / "a.pgm"
    path.write_bytes(data)
    kind, said = refused(ask(alpha=str(path), **GOOD))
    assert kind == "bad_input" and message in said


def test_errors_reach_rushes_as_engine_errors(tmp_path):
    engine, path = SubprocessEngine([EXE]), tmp_path / "a.pgm"
    path.write_bytes(ONE)
    for req in (QaAlphaReq(path, 5, 5, []), QaAlphaReq(path, 0, 9, [None]), QaAlphaReq(tmp_path / "gone.pgm", 0, 1, [None])):
        with pytest.raises(EngineError) as e:
            engine.run(req, ectx(tmp_path))
        assert e.value.kind == "bad_input"
    with pytest.raises(EngineError) as e:
        engine.run(QaAlphaReq(path, 0, 1, [None]), ectx(tmp_path, backend="cuda"))
    assert e.value.kind == "unavailable"


@pytest.mark.parametrize(
    "line",
    [
        "",
        "{",
        "nonsense",
        "[]",
        "3",
        '{"op": "manifest"}',
        '{"rushes_engine": 2, "op": "manifest"}',
        '{"rushes_engine": 1}',
        '{"rushes_engine": 1, "op": 7}',
        '{"rushes_engine": 1, "op": "delete"}',
        '{"rushes_engine": 1, "op": "manifest"} {}',
        "[" * 100_000,
        " " * 1_048_577,
        b'{"rushes_engine": 1, "op": "\xff"}',
    ],
)
def test_a_line_outside_the_protocol(line):
    lines, code = talk((line if isinstance(line, bytes) else line.encode()) + b"\n")
    assert refused(lines)[0] == "protocol" and code == 0


def test_the_longest_line_is_still_read():
    line = '{"rushes_engine": 1, "op": "probe", "backend": "cpu"}'
    assert talk(line.ljust(1_048_575) + "\n") == ([{"ok": True, "available": True}], 0)
    assert talk(line) == ([{"ok": True, "available": True}], 0)  # stdin closed without a line end


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.binary(max_size=80), st.booleans())
def test_no_bytes_make_it_trap(tmp_path, junk, in_file):
    if in_file:
        path = tmp_path / "junk.pgm"
        path.write_bytes(b"P5\n2 1\n65535\n" + junk)
        lines = ask(alpha=str(path), **GOOD)
    else:
        lines = talk(b'{"rushes_engine": 1, "op": "run", "backend": "cpu", "req": ' + junk + b"\n")[0]
    assert len(lines) == 1 and (lines[0]["ok"] is True or refused(lines))


def test_nobody_asks():
    assert talk(b"") == ([], 0)


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals and pipes")
def test_it_ends_when_told_to_or_when_nobody_listens(tmp_path):
    waiting = subprocess.Popen([str(EXE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    waiting.send_signal(signal.SIGTERM)
    assert waiting.communicate(timeout=20)[0] == b"" and waiting.returncode == -signal.SIGTERM
    path = tmp_path / "a.pgm"
    path.write_bytes(pgm(subject(40, {})))
    msg = {"rushes_engine": 1, "op": "run", "backend": "cpu"}
    msg["req"] = {"alpha": str(path), "f0": 0, "f1": 40, "visible": [None] * 40}
    deaf = subprocess.Popen([str(EXE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deaf.stdout.close()
    deaf.stdin.write(json.dumps(msg).encode() + b"\n")
    deaf.stdin.close()
    assert deaf.wait(timeout=60) == 0 and deaf.stderr.read() == b""
    deaf.stderr.close()
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)  # nobody writes to it: it must not wait for one
    assert refused(ask(alpha=str(pipe), **GOOD))[0] == "bad_input"


def test_a_cancelled_run_stops(tmp_path):
    path, frames = tmp_path / "a.pgm", 2000
    with path.open("wb") as f:  # empty frames, which take no room on the disk
        for _ in range(frames):
            f.write(b"P5\n1280 720\n65535\n")
            f.seek(1280 * 720 * 2, os.SEEK_CUR)
        f.truncate()
    asked = []
    stop = ectx(tmp_path, cancelled=lambda: len(asked) > 2 or asked.append(1))
    with pytest.raises(EngineError, match="cancelled"):
        SubprocessEngine([EXE]).run(QaAlphaReq(path, 0, frames, [None] * frames), stop)


def test_it_runs_only_when_a_taste_allows_it(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(EXE.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.setattr(SCREEN, "_engines", {screen.manifest.id: screen})

    def ctx(**values) -> Ctx:  # noqa: ANN003
        prof = Profile(name="t", path=tmp_path / "t.toml", values={"hardware.accel": "auto", "hardware.remote": "off", **values})
        return Ctx(take=tmp_path, outdir=tmp_path / "out", profile=prof)

    assert select("qa_alpha", ctx()).manifest.id == screen.manifest.id
    with pytest.raises(RushesError) as e:
        select("qa_alpha", ctx(), choice=ID)
    assert e.value.kind == "licence_blocked"
    assert select("qa_alpha", ctx(**{"plugins.allow": [ID]})).manifest.id == screen.manifest.id  # auto stays with Python
    assert select("qa_alpha", ctx(**{"plugins.allow": [ID]}), choice=ID).manifest.id == ID
