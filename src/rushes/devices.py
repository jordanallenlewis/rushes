"""The devices Rushes may use on this computer, for ``rushes setup`` and the studio: what is there (`report`), the
user's choice written as profile keys (`choose`, to `rushes.settings`), what a run does when a chosen one is gone
(`missing`) and a short real test that says what ran where (`check`).

A GPU is named by its model backend (``cuda``, ``rocm`` ...), the value ``hardware.accel`` takes; a worker is the one
``RUSHES_REMOTE_URL`` names (docs/remote-workers.md). Rushes reserves this computer's GPU for one run at a time
(`rushes.lease`); it cannot keep other programs off it, so nothing here calls a device locked.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

from . import hardware, lease, settings

VENDOR = {"cuda": "nvidia", "rocm": "amd", "coreml": "apple"}
ACCEL = {"coreml": "metal"}  # backend -> the hardware.accel value to write (metal also covers PyTorch on Apple)
NOT_GPU = ("cpu", "openvino")  # Rushes sets no OpenVINO device, so it runs on the CPU
CHECK_TIMEOUT_S = 90
ENCODE_S = 2  # seconds of 1080p30 test picture the check encodes


# ------------------------------------------------------------------------------------------------- what is there
def gpu_ready(backend: str) -> bool:
    """This computer has the GPU ``backend`` names and a model runtime for it, asked now (a GPU can be unplugged)."""
    b = hardware.model_backend(backend)
    if b in NOT_GPU or b not in hardware.MODEL_BACKENDS:
        return False
    if b == "mps":
        return platform.system() == "Darwin" and platform.machine() == "arm64"
    runtime = hardware.ort_backend_available(b)
    if b == "cuda":
        runtime = runtime or hardware.asr_device("auto", {"ctranslate2_cuda_devices": _ct2_gpus()})[0] == "cuda"
        if runtime and hardware.which("nvidia-smi"):  # onnxruntime lists CUDA whether or not a card is there
            return "GPU " in hardware._cmd(["nvidia-smi", "-L"])  # noqa: SLF001
    return runtime


def _ct2_gpus() -> int:
    try:
        import ctranslate2  # noqa: PLC0415

        return ctranslate2.get_cuda_device_count()
    except Exception:  # noqa: BLE001 - not installed, or its CUDA libraries do not load
        return 0


def usable_gpu() -> str | None:
    """The backend of the GPU Rushes would use on this computer, or None."""
    return next((b for b in hardware.MODEL_BACKENDS if b not in (*NOT_GPU, "mps") and gpu_ready(b)), None)


def named_gpu(accel: str | None) -> str | None:
    """The GPU backend ``hardware.accel`` names, None for auto, cpu and the encoder-only values."""
    b = hardware.model_backend(accel or "auto")
    return b if b in hardware.MODEL_BACKENDS and b not in NOT_GPU else None


def _gpu_rows(caps: dict, usable: str | None) -> list[dict[str, Any]]:
    """Every GPU found, the one Rushes uses first. Rushes runs models on one GPU at a time."""
    rows = []
    vendor = VENDOR.get(usable or "")
    index = hardware.ort_device(usable) if usable else "0"
    for kind, info in (caps.get("gpus") or {}).items():
        for i, text in enumerate(info.get("devices") or []):
            name, *rest = [x.strip() for x in str(text).split(",")]
            mem = re.match(r"(\d+)\s*MiB", rest[-1]) if rest else None
            mine = usable is not None and (kind == vendor or vendor is None)
            used = mine and str(i) == (index if index.isdigit() else "0") and not any(r["usable"] for r in rows)
            if used:
                why = ""
            elif mine:
                why = "Rushes runs models on one GPU at a time and uses the other one."
            else:
                why = "Found, but no model runtime for it is installed. Video export can still use it."
            rows.append(
                {
                    "id": f"{kind}-{i}",
                    "name": name,
                    "memory_gb": round(int(mem[1]) / 1024) if mem else None,
                    "backend": usable if used else None,
                    "usable": used,
                    "why": why,
                }
            )
    if usable is not None and not any(r["usable"] for r in rows):  # a runtime sees a GPU that detection has no name for
        rows.append({"id": usable, "name": "GPU", "memory_gb": None, "backend": usable, "usable": True, "why": ""})
    return sorted(rows, key=lambda r: not r["usable"])


def _programs(usable: str | None) -> dict[str, Any]:
    """Other programs using a lot of GPU memory. ``known`` is False when this GPU's driver does not say."""
    known = usable == "cuda" and bool(hardware.which("nvidia-smi")) and platform.system() != "Windows"
    pids = [int(m[1]) for d in (lease.STUDIO, lease.LEASE) if (m := re.match(r"pid (\d+):", lease.holder(d)))]
    rows = hardware.gpu_programs(usable, exclude=tuple(pids)) if usable else []
    return {"known": known or bool(rows), "big": [p for p in rows if p["mib"] >= lease.BIG_GPU_PROGRAM_MIB]}


def _worker_row(remote: str) -> dict[str, Any] | None:
    """The worker set up by address, asked once with a short timeout; None when there is none and none was chosen."""
    from .engines.remote import doctor_probe  # noqa: PLC0415

    st = doctor_probe()  # whatever the choice is, so a worker that is switched off can be switched on again
    if st.state == "none":
        if remote != "on" or _paired():  # paired workers have their own rows (GET /api/workers)
            return None
        why = "You chose a worker, but RUSHES_REMOTE_URL is not set where Rushes was started."
        return {"address": "", "name": "", "memory_gb": None, "state": "missing", "why": why, "chosen": True}
    mem = [v for v in st.device_memory_gb.values() if isinstance(v, (int, float))]
    return {
        "address": st.worker,
        "name": st.machine,
        "memory_gb": round(mem[0]) if mem else None,
        "state": st.state if st.state in ("ok", "busy") else "missing",
        "why": st.reason,
        "chosen": remote != "off",
    }


def report() -> dict[str, Any]:
    """What the hardware step shows: the devices, what is chosen, who holds the GPU and what else is using it."""
    chosen = settings.read()
    accel, remote = chosen.get("hardware.accel", "auto"), chosen.get("hardware.remote", "auto")
    caps = hardware.detect(probe_encoders=False, accel=str(accel))
    usable = usable_gpu()
    named = named_gpu(accel)
    gone = named is not None and not gpu_ready(named)
    studio = lease.studio_held() or lease.reserved_by_studio()
    run = lease.busy(lease.LEASE) and not lease.reserved_by_studio()
    return {
        "gpus": _gpu_rows(caps, usable),
        "gpu": {
            "available": usable is not None,
            "chosen": accel != "cpu",
            "missing": f"The GPU you chose ({named}) is not found on this computer now." if gone else None,
        },
        "cpu": {"cores": caps.get("cpu_count")},
        "worker": _worker_row(remote),
        "reserve": chosen.get("hardware.reserve", "run"),
        "reserved": {"studio": studio, "run": lease.holder(lease.LEASE) if run else None},
        "programs": _programs(usable),
    }


# ------------------------------------------------------------------------------------------------- the choice
def choose(*, gpu: bool | None = None, worker: bool | None = None, reserve: str | None = None) -> dict[str, Any]:
    """Write the choice as profile keys. None leaves a device as it is. A device chosen by name is waited for, not
    replaced: ``hardware.missing = "stop"``."""
    now = settings.read()
    new: dict[str, Any] = {}
    if gpu is False:
        new |= {"hardware.accel": "cpu", "hardware.encode": "cpu"}
    elif gpu:
        backend = usable_gpu()
        kept = now.get("hardware.accel") if named_gpu(now.get("hardware.accel")) else None
        new |= {"hardware.accel": ACCEL.get(backend, backend) if backend else kept, "hardware.encode": None}
    if worker is not None:
        new["hardware.remote"] = "on" if worker else "off"
    if reserve is not None:
        new["hardware.reserve"] = reserve
    both = {**now, **new}
    by_name = named_gpu(both.get("hardware.accel")) is not None or both.get("hardware.remote") == "on"
    new["hardware.missing"] = "stop" if by_name else None
    return settings.write(new)


def hold_for_studio() -> bool:
    """Make the studio's reservation match the settings; True when it holds the GPU now."""
    chosen = settings.read()
    if chosen.get("hardware.reserve") != "studio" or chosen.get("hardware.accel") == "cpu" or usable_gpu() is None:
        lease.release_all_of(lease.STUDIO)
        return False
    try:
        return lease.hold_studio()
    except OSError:
        return False


def missing(get: Callable[..., Any], *, ask_worker: bool = True) -> tuple[list[str], str | None]:
    """``(what is gone, the GPU that is left)`` for a run's profile values: the devices chosen by name (a GPU backend in
    ``hardware.accel``, ``hardware.remote = "on"``) that are not there now. A busy worker is there. Asking the worker may
    run its wake command; ``ask_worker=False`` (doctor, which asks it without waking) only looks at its address."""
    gone: list[str] = []
    left = None
    accel = str(get("hardware.accel", "auto") or "auto")
    named = named_gpu(accel)
    if named is not None and not gpu_ready(named):
        gone.append(f"the GPU you chose (hardware.accel = {accel}) is not found on this computer")
    elif named is not None or (accel == "auto" and get("hardware.remote", "auto") == "on" and usable_gpu()):
        left = "this computer's GPU"
    if get("hardware.remote", "auto") == "on":
        why = _worker_gone(ask_worker)
        if why:
            gone.append(why)
        else:
            left = left or "the worker"
    return gone, left


def _paired() -> bool:
    from .engines import remote  # noqa: PLC0415

    return bool(remote.paired_configs())


def _worker_gone(ask: bool) -> str | None:
    """Why no chosen worker is there (``hardware.remote = "on"``), or None: the one ``RUSHES_REMOTE_URL`` names and
    every paired one count, and one that answers (or is busy) is enough."""
    from .engines import remote  # noqa: PLC0415

    paired = remote.paired_configs()
    try:
        cfg = remote.config_from_env()
    except (OSError, ValueError) as e:
        if not paired:
            return f"the worker you chose cannot be used ({remote.printable(remote.redact_url(str(e)))})"
        cfg = None
    cfgs = ([cfg] if cfg is not None else []) + [c for c in paired if cfg is None or c.url != cfg.url]
    if not cfgs:
        return "the worker you chose has no address here (RUSHES_REMOTE_URL is not set)"
    if not ask:
        return None
    whys = []
    for c in cfgs:
        try:
            remote.shared_client(c).health()
        except remote.WorkerBusy:
            return None
        except remote.EngineError as e:
            reason = remote.printable(remote.redact_url(e.message))
            whys.append(f"{remote.display_url(c.url)}, does not answer ({reason})")
        else:
            return None
    if len(whys) == 1:
        return f"the worker you chose, {whys[0]}"
    return "no worker you chose answers: " + "; ".join(whys)


# ------------------------------------------------------------------------------------------------- the short test
def _row(what: str, where: str, state: str, text: str, **extra: Any) -> dict[str, Any]:
    return {"what": what, "where": where, "state": state, "text": text, **extra}  # state: ok, failed or skipped


def check(ai: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Run a short test on what is chosen and say what ran where: a small model calculation, a short video encode, the
    worker's answer and one AI request (``ai()``, a row). Every time in it was measured here, now."""
    from .profiles import load  # noqa: PLC0415

    prof = load("talking-head")
    rows = [_check_model(prof), _check_encode(prof)]
    if prof.get("hardware.remote") != "off" and (w := _check_worker()) is not None:
        rows.append(w)
    rows.append(ai())
    estimate = next((r.pop("estimate") for r in rows if "estimate" in r), None)
    return {"rows": rows, "estimate": estimate, "ok": all(r["state"] != "failed" for r in rows)}


def _check_model(prof: Any) -> dict[str, Any]:
    what = "Model calculation"
    accel = prof.get("hardware.accel", "auto")
    named = named_gpu(accel)
    if named and not gpu_ready(named):
        return _row(what, "GPU", "failed", f"The GPU you chose ({accel}) is not found on this computer now.")
    backend = "cpu" if accel == "cpu" else (named or usable_gpu() or "cpu")
    if not hardware.ort_backend_available(backend):
        why = "onnxruntime is not installed, so there is nothing to try." if backend == "cpu" else "No small test for this GPU."
        return _row(what, "CPU" if backend == "cpu" else "GPU", "skipped", why)
    where = "CPU" if backend == "cpu" else _gpu_name(backend)
    if backend != "cpu" and lease.device_id(backend):
        try:
            if not lease.try_acquire(lease.LEASE, "the setup check"):
                return _row(what, where, "skipped", f"The GPU is reserved now ({lease.holder(lease.LEASE)}). Try again later.")
        except OSError:
            return _measure_model(what, where, backend)
        try:
            return _measure_model(what, where, backend)
        finally:
            lease.release(lease.LEASE)
    return _measure_model(what, where, backend)


def _measure_model(what: str, where: str, backend: str) -> dict[str, Any]:
    """In a process of its own: a GPU runtime keeps memory for as long as its process lives."""
    try:
        p = subprocess.run(
            [sys.executable, "-m", "rushes.devices", backend], capture_output=True, text=True, timeout=CHECK_TIMEOUT_S
        )
        ms = float(json.loads(p.stdout.splitlines()[-1])["ms"]) if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError):
        ms = None
    if ms is None:
        return _row(what, where, "failed", "The test did not run there. `rushes doctor` shows the details.")
    return _row(what, where, "ok", f"Ran in {ms:.3g} ms")


def _gpu_name(backend: str) -> str:
    rows = _gpu_rows({"gpus": hardware.detect(probe_encoders=False)["gpus"]}, backend)
    return next((r["name"] for r in rows if r["usable"]), "GPU")


def _check_encode(prof: Any) -> dict[str, Any]:
    """Encode a short moving test picture exactly as the final export would, and time it."""
    what = "Video export"
    if not hardware.which("ffmpeg"):
        return _row(what, "CPU", "failed", "ffmpeg was not found. Install ffmpeg 6 or newer.")
    caps = hardware.detect(probe_encoders=prof.get("hardware.encode") != "cpu", accel=str(prof.get("hardware.accel")))
    accel, enc = hardware.delivery_encoder(str(prof.get("hardware.encode")), str(prof.get("hardware.accel")), "h264", caps)
    pre, tail, cargs = hardware.encoder_args(accel, enc, int(prof.get("hardware.quality", 20)))
    src = f"testsrc2=s=1920x1080:r=30:d={ENCODE_S}"
    vf = ",".join(["format=yuv420p", *tail])
    cmd = ["ffmpeg", "-v", "error", *pre, "-f", "lavfi", "-i", src, "-vf", vf, *cargs, "-f", "null", "-"]
    where = "CPU" if accel == "cpu" else "GPU"
    t0 = time.monotonic()
    try:
        ok = subprocess.run(cmd, capture_output=True, timeout=CHECK_TIMEOUT_S).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    took = time.monotonic() - t0
    if not ok:
        return _row(what, where, "failed", f"The {enc} encoder did not work.")
    speed = ENCODE_S / took
    return _row(
        what,
        where,
        "ok",
        f"{ENCODE_S} s of 1080p video in {took:.1f} s ({enc})",
        estimate={"speed": round(speed, 2), "encoder": enc},
    )


def _check_worker() -> dict[str, Any] | None:
    from .engines.remote import doctor_probe  # noqa: PLC0415

    t0 = time.monotonic()
    st = doctor_probe()
    ms = (time.monotonic() - t0) * 1000
    if st.state == "none":
        return None
    where = st.machine or st.worker
    if st.state == "ok":
        return _row("Worker", where, "ok", f"Answered in {ms:.0f} ms. No footage was sent.")
    if st.state == "busy":
        return _row("Worker", where, "skipped", "It answers, but its GPU is busy now.")
    return _row("Worker", where, "failed", f"It does not answer ({st.reason}).")


# A tiny ONNX model written by hand (protobuf: a key, then a varint or a length and bytes), so the check needs no
# download: LAYERS matrix products in a row.
SIZE, LAYERS = 512, 8


def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes([*out, n])


def _int(field: int, n: int) -> bytes:
    return _varint(field << 3) + _varint(n)


def _msg(field: int, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return _varint(field << 3 | 2) + _varint(len(body)) + body


def tiny_model() -> bytes:
    def value(field: int, name: bytes) -> bytes:
        dim = _msg(1, _int(1, SIZE))
        return _msg(field, _msg(1, name), _msg(2, _msg(1, _int(1, 1), _msg(2, dim, dim))))

    nodes = [_msg(1, _msg(1, b"x%d" % i), _msg(1, b"x0"), _msg(2, b"x%d" % (i + 1)), _msg(4, b"MatMul")) for i in range(LAYERS)]
    graph = _msg(7, *nodes, _msg(2, b"check"), value(11, b"x0"), value(12, b"x%d" % LAYERS))
    return _int(1, 8) + graph + _msg(8, _msg(1, b""), _int(2, 13))


def _run_tiny(backend: str) -> float:
    """The best of five runs on ``backend``, in milliseconds. An EngineError when it did not really run there."""
    import tempfile  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    import numpy as np  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="rushes-check-") as d:
        model = Path(d) / "check.onnx"
        model.write_bytes(tiny_model())
        sess = hardware.ort_session(model, [backend])
        x = np.full((SIZE, SIZE), 1.0 / SIZE, np.float32)
        best = float("inf")
        for _ in range(5):
            t0 = time.perf_counter()
            (y,) = sess.run(None, {"x0": x})
            best = min(best, time.perf_counter() - t0)
        if not np.allclose(y, x, atol=1e-4):
            raise RuntimeError(f"wrong result on {backend}")
    return best * 1000


if __name__ == "__main__":
    os.environ.setdefault("RUSHES_QUIET", "1")
    print(json.dumps({"ms": _run_tiny(sys.argv[1])}))
