"""The devices Rushes may use on this computer, for ``rushes setup`` and the studio: what is there (`report`), the
user's choice written as profile keys (`choose`, to `rushes.settings`), what a run does when a chosen one is gone
(`missing`) and a short real test that says what ran where (`check`).

A GPU is named by its model backend (``cuda``, ``rocm`` ...), the value ``hardware.accel`` takes; a worker is the one
``RUSHES_REMOTE_URL`` names (docs/remote-workers.md). Rushes reserves this computer's GPU for one run at a time
(`rushes.lease`); it cannot keep other programs off it, so nothing here calls a device locked.
"""

from __future__ import annotations

import calendar
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from . import hardware, lan, lease, settings, workers
from .cache import read_text_shared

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
    if b == "cuda" and os.getenv("RUSHES_DESKTOP") == "cpu":
        return False  # a driver alone can make CTranslate2 report a device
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


BUILTIN = "Built-in graphics"
DOES = {
    "models_and_export": "Runs models and exports video",
    "models": "Runs models",
    "export": "Exports video",
    "none": "Not used",
}
CPU_DOES = "Always used"
ENCODER_VENDOR = {"cuda": "nvidia", "qsv": "intel", "amf": "amd", "videotoolbox": "apple"}  # vaapi: the render node's
PLACEHOLDERS = ("AMD GPU", "Intel GPU", "NVIDIA GPU (driver tools not found)")  # `hardware.detect` without a name
# AMD graphics built into a Ryzen: "AMD Radeon(TM) Graphics", "AMD Radeon 780M", "Radeon Vega 8 Graphics"
_AMD_BUILTIN = re.compile(r"Radeon(?:\(TM\)|™)?\s+(?:Vega\s+\d+\s+|\d{3}M\s+)?Graphics|Radeon\s+\d{3}M\b", re.I)


def _vulkan_for(caps: dict, kind: str, name: str, i: int, count: int) -> dict | None:
    """What Vulkan says about the ``i``-th of ``count`` GPUs of vendor ``kind``: by name, else by place."""
    vks = [d for d in caps.get("vulkan_devices") or [] if d.get("vendor") == kind]
    same = [d for d in vks if name.lower() in d["name"].lower() or d["name"].lower() in name.lower()]
    return same[0] if same and name not in PLACEHOLDERS else (vks[i] if len(vks) == count else None)


def _builtin(kind: str, name: str, vk: dict | None, cpu: str) -> bool:
    """Graphics built into the processor (sharing its memory), not a card of its own."""
    if kind == "apple":
        return True
    if vk is not None:
        return vk["type"] == "integrated"
    if kind == "intel":  # Intel's own cards are all called Arc (or Data Center GPU)
        return not re.search(r"\bArc\b|Data Center", name)
    if kind == "amd":
        return bool(_AMD_BUILTIN.search(name)) or (name == "AMD GPU" and "radeon" in cpu.lower())
    return False


def export_vendor(accel: str, caps: dict) -> str | None:
    """The `detect` gpus key of the GPU an encoder ``accel`` runs on; None for the processor (or no such GPU)."""
    if accel != "vaapi":
        return ENCODER_VENDOR.get(accel)
    kinds = list(caps.get("gpus") or {})  # the render node's vendor; else the one GPU there is, unless NVIDIA's
    return caps.get("vaapi_vendor") or (kinds[0] if len(kinds) == 1 and kinds[0] != "nvidia" else None)


HIDDEN_BY = {"nvidia": ("CUDA_VISIBLE_DEVICES",), "amd": ("HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES")}


def _no_runtime(kind: str, os_name: str) -> str:
    """Why models do not run on a GPU of vendor ``kind`` that has no runtime here, with the next step."""
    for var in HIDDEN_BY.get(kind, ()):  # switched off outside Rushes: installing something would not change it
        if os.environ.get(var, "0").strip() in ("", "-1"):
            return f"Hidden from Rushes where it was started ({var}), so models run on the processor."
    install = {"nvidia": "rushes[cuda]", "apple": "rushes[apple]"}.get(kind)
    if kind in ("amd", "intel") and os_name == "Windows":
        install = "rushes[directml]"
    elif kind == "amd" and os_name == "Linux":
        install = "rushes[webgpu]"
    if kind == "nvidia" and hardware.nvidia_download_mb():
        return "Models run on the processor. NVIDIA support is available in Hardware."
    if os.getenv("RUSHES_DESKTOP"):
        return "This engine cannot run models on this graphics card. Models run on the processor."
    if install:
        return f'No model runtime for it is installed, so models run on the processor. To use it: pip install "{install}".'
    vendor = {"amd": "AMD", "intel": "Intel"}.get(kind, "these")
    return f"Rushes has no model runtime for {vendor} graphics on {os_name or 'this system'}, so models run on the processor."


def _gpu_rows(caps: dict, usable: str | None, *, models: bool = True, export: str | None = None) -> list[dict[str, Any]]:
    """Every GPU found, the one Rushes uses first, each with what it does (#778): ``does`` (a `DOES` key) and
    ``does_text``, and ``why`` it does not run models (the reason and the next step). Rushes runs models on one GPU at a
    time (``usable``) unless ``models`` is off (``hardware.accel = cpu``); ``export`` is the vendor whose first GPU the
    video encoder uses (None: the processor)."""
    rows = []
    vendor = VENDOR.get(usable or "")
    index = hardware.ort_device(usable) if usable else "0"
    cpu = str(caps.get("cpu_name") or "")
    for kind, info in (caps.get("gpus") or {}).items():
        found = info.get("devices") or []
        for i, text in enumerate(found):
            name, *rest = [x.strip() for x in str(text).split(",")]
            mem = re.match(r"(\d+)\s*MiB", rest[-1]) if rest else None
            vk = _vulkan_for(caps, kind, name, i, len(found))
            builtin = _builtin(kind, name, vk, cpu)
            if vk is not None and (name in PLACEHOLDERS or builtin):
                name = vk["name"]
            elif kind == "apple" and cpu.startswith("Apple"):
                name = cpu  # the chip: its graphics have no other name
            if name in PLACEHOLDERS and builtin:
                name = BUILTIN
            mine = usable is not None and (kind == vendor or vendor is None)
            used = mine and str(i) == (index if index.isdigit() else "0") and not any(r["usable"] for r in rows)
            rows.append(
                {
                    "id": f"{kind}-{i}",
                    "name": name,
                    "kind": BUILTIN if builtin else "GPU",
                    "builtin": builtin,
                    "memory_gb": round(int(mem[1]) / 1024) if mem else None,
                    "backend": usable if used else None,
                    "usable": used,
                    "mine": mine,
                    "exports": kind == export and i == 0,
                }
            )
    if usable is not None and not any(r["usable"] for r in rows):  # a runtime sees a GPU that detection has no name for
        rows.append(
            {"id": usable, "name": "GPU", "kind": "GPU", "builtin": False, "memory_gb": None, "backend": usable}
            | {"usable": True, "mine": True, "exports": False}
        )
    rows.sort(key=lambda r: not r["usable"])
    by_models = next((r["name"] for r in rows if r["usable"]), "")
    by_export = next((r["name"] for r in rows if r["exports"]), "the processor")
    for r in rows:
        runs = r["usable"] and models
        r["does"] = "models_and_export" if runs and r["exports"] else "models" if runs else "export" if r["exports"] else "none"
        r["does_text"] = DOES[r["does"]]
        del r["exports"]
        mine = r.pop("mine")
        if runs:
            why = ""
        elif r["usable"] or (mine and not models):
            why = "Turned off: models run on the processor."
        elif models and by_models:
            why = f"Rushes runs models on one GPU at a time and uses {by_models}."
        elif r["id"].startswith("nvidia-") and caps["gpus"]["nvidia"].get("driver_missing"):
            why = hardware.NO_NVIDIA_DRIVER
        else:
            why = _no_runtime(r["id"].split("-")[0], str(caps.get("os") or ""))
        if r["does"] == "none":
            why += f" Video export runs on {by_export}."
        r["why"] = why.strip()
    return rows


def worker_components(backends: list[str], caps: dict) -> list[dict]:
    """Names for the worker's model devices, plus the processor and any other graphics (``caps``: `hardware.detect`)."""
    components = []
    used = set()
    for backend in backends:
        gpu = next((g for g in _gpu_rows(caps, backend) if g["usable"]), None)
        if gpu:
            used.add(gpu["id"])
            components.append({"name": gpu["name"], "kind": gpu["kind"], "backend": backend})
    components.append({"name": caps.get("cpu_name") or "Processor", "kind": "CPU", "backend": "cpu"})
    components.extend({"name": g["name"], "kind": g["kind"]} for g in _gpu_rows(caps, None) if g["id"] not in used)
    return components


def describe(caps: dict, *, accel: str, encode: str, usable: str | None) -> dict[str, Any]:
    """What each device does with these ``hardware.accel`` and ``hardware.encode`` values: the GPUs (`_gpu_rows`) and
    the processor. The Hardware page, `rushes setup`, `rushes doctor` and the run summary all say this."""
    enc_accel, _ = hardware.delivery_encoder(encode or "auto", accel or "auto", "h264", caps)
    gpus = _gpu_rows(caps, usable, models=accel != "cpu", export=export_vendor(enc_accel, caps))
    cpu = {"cores": caps.get("cpu_count"), "name": caps.get("cpu_name") or None, "does_text": CPU_DOES}
    return {"gpus": gpus, "cpu": cpu}


def cpu_label(cpu: dict) -> str:
    return f"CPU: {cpu.get('name') or 'Processor'}"


def gpu_label(g: dict) -> str:
    return g["kind"] if g["name"] == g["kind"] else f"{g['kind']}: {g['name']}"


def lines(desc: dict) -> list[str]:
    """What each device does, one line each: the words of the Hardware page."""
    cpu = desc["cpu"]
    out = [f"{cpu_label(cpu)}, {cpu['cores']} cores: {cpu['does_text']}"]
    for g in desc["gpus"]:
        size = f", {g['memory_gb']} GB" if g.get("memory_gb") else ""
        out.append(f"{gpu_label(g)}{size}: {g['does_text']}" + (f". {g['why']}" if g.get("why") else ""))
    return out


def torch_lines(caps: dict) -> list[str]:
    """Frame processing uses PyTorch independently of the ONNX model and encoder runtimes."""
    builds = {"nvidia": "CUDA"}
    if caps["gpus"].get("apple", {}).get("metal", True):
        builds["apple"] = "MPS"
    if caps.get("os") == "Linux":
        builds["amd"] = "ROCm"
    wanted = [build for vendor, build in builds.items() if vendor in caps["gpus"]]
    if not wanted:
        return []
    available = set()
    try:
        import torch  # noqa: PLC0415

        if torch.cuda.is_available():
            available.add("ROCm" if torch.version.hip else "CUDA")
        if "MPS" in wanted and torch.backends.mps.is_available():
            available.add("MPS")
    except Exception:  # noqa: BLE001 - optional runtime absent or failed to load
        pass
    lines = []
    for build in wanted:
        if build in available:
            status = f"{build} available"
        elif os.getenv("RUSHES_DESKTOP"):
            status = "Skin and bokeh run on the processor."
        elif build == "MPS":
            status = "MPS unavailable. On Apple silicon install the standard macOS arm64 torch wheel from PyPI"
        else:
            status = (
                f"{build} unavailable. For supported GPUs install the {build} build from https://pytorch.org/get-started/locally/"
            )
        lines.append(f"PyTorch (skin and bokeh): {status}")
    return lines


# ------------------------------------------------------------------------------------------------ after a run
LONG_ON_CPU_S = 60.0  # a step that may use a GPU and took longer than this on the processor gets the hint
EXPORT_STEPS = ("render", "shorts")  # on this computer their device is the video encoder's, not their lane's


def _read(path: Any) -> Any:
    try:
        return json.loads(read_text_shared(path))
    except (OSError, ValueError):
        return None


def _encoder_accel(doc: Any) -> str | None:
    items = doc if isinstance(doc, list) else [doc] if isinstance(doc, dict) else []
    found = [str((x.get("encoder") or {}).get("accel")) for x in items if isinstance(x, dict) and x.get("encoder")]
    return next((a for a in found if a != "cpu"), found[0] if found else None)


def _encoder_device(accel: str, gpus: list[dict]) -> str | None:
    """The device label of the GPU an encoder ``accel`` ran on; None for the processor."""
    if accel == "cpu":
        return None
    vendor = ENCODER_VENDOR.get(accel)
    mine = [g for g in gpus if g["id"].split("-")[0] == vendor] if vendor else []
    if accel == "vaapi":  # the render node's GPU: the one that exports, else the one GPU that is not NVIDIA's
        mine = [g for g in gpus if g["does"] in ("export", "models_and_export")] or [
            g for g in gpus if not g["id"].startswith("nvidia")
        ]
    return gpu_label(mine[0]) if mine else f"GPU: {accel}"


def jobtime(seconds: float) -> str:
    """A step's time as the Hardware page writes a job's: "41 s", "1 min 36 s", "1 h 04 min"."""
    s = max(0, round(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {(s % 3600) // 60:02d} min"


def _worker_reason(rec: dict) -> str | None:
    """Prefer the selection notice. A worker lost during execution may leave only a fallback."""

    def clean(reason: str) -> str:
        from .engines.remote import printable, redact_url  # noqa: PLC0415

        return printable(redact_url(reason))

    for notice in rec.get("notices") or []:
        if isinstance(notice, dict) and notice.get("kind") in ("remote_unused", "remote_busy", "remote_lost"):
            if reason := notice.get("reason") or notice.get("message"):
                return clean(str(reason))
    for fallback in rec.get("fallbacks") or []:
        if not isinstance(fallback, dict) or not str(fallback.get("from")).startswith("remote:"):
            continue
        reason = fallback.get("error") or fallback.get("kind")
        if reason and not str(fallback.get("to")).startswith("remote:"):
            return clean(str(reason))
    return None


def meter_id(backend: str) -> str:
    """The device row of a local backend, respecting the worker's visible GPU selection."""
    backend = hardware.model_backend(backend)
    if backend in NOT_GPU:
        return "cpu"
    vendor = hardware.render_node_vendor() if backend == "vaapi" else VENDOR.get(backend) or ENCODER_VENDOR.get(backend)
    index = hardware.ort_device(backend)
    return f"{vendor}-{index if index.isdigit() else '0'}" if vendor else backend


def completed(sched: dict, state: dict) -> Iterator[tuple[str, dict, dict]]:
    """Stages which ran to completion in this schedule, excluding cache hits."""
    for name, s in sched.items():
        rec = state.get(name) or {}
        if s.get("state") != "done" or s.get("start") is None or rec.get("status") != "done":
            continue
        try:
            at = calendar.timegm(time.strptime(str(rec.get("at")), "%Y-%m-%dT%H:%M:%SZ"))
        except ValueError:
            continue
        if at < float(s["start"]) - 1:  # its record is older than this run: it was cached
            continue
        yield name, s, rec


def ran(outdir: Any, desc: dict) -> dict[str, Any]:
    """Per device, the steps that ran there in the last run of ``outdir`` and for how long (cached steps left out), and
    one ``hint`` when a step that can use a GPU ran long on the processor while the chosen GPU was free."""
    from pathlib import Path  # noqa: PLC0415

    out = Path(outdir)
    sched = ((_read(out / "work" / "schedule.json") or {}).get("stages")) or {}
    state = ((_read(out / "state.json") or {}).get("stages")) or {}
    cpu = cpu_label(desc["cpu"])
    models = next((g for g in desc["gpus"] if g["does"] in ("models", "models_and_export")), None)
    steps: list[dict[str, Any]] = []
    for name, s, rec in completed(sched, state):
        lane = str(s.get("lane") or "cpu")
        device = cpu
        if lane.startswith("gpu:"):
            device = gpu_label(models) if models else f"GPU: {lane[4:]}"
        elif lane.startswith("remote:"):
            device = f"Worker: {lane[7:]}"
        if name in EXPORT_STEPS:  # what the file says ran: a worker that failed leaves the encode to this computer
            doc = _read(out / "out" / ("master.json" if name == "render" else "shorts.json"))
            where = str(((doc.get("encoder") or {}).get("where") if isinstance(doc, dict) else None) or "")
            if where:
                device = f"Worker: {where.removeprefix('remote:')}"
            else:
                device = _encoder_device(_encoder_accel(doc) or "cpu", desc["gpus"]) or cpu
        secs = float(rec.get("secs") or (float(s.get("end") or s["start"]) - float(s["start"])))
        steps.append({"step": name, "seconds": round(secs, 1), "device": device, "lane": lane, "start": float(s["start"])})
        steps[-1]["worker_reason"] = _worker_reason(rec)
        steps[-1]["end"] = float(s.get("end") or steps[-1]["start"] + secs)
    devices_: dict[str, list[dict]] = {}
    for s in steps:
        row = {"step": s["step"], "seconds": s["seconds"]}
        if s.get("worker_reason"):
            row["worker_reason"] = s["worker_reason"]
        devices_.setdefault(s["device"], []).append(row)
    rows = [{"device": d, "steps": st, "seconds": round(sum(x["seconds"] for x in st), 1)} for d, st in devices_.items()]
    hint = None
    if models is not None:
        on_gpu = [s for s in steps if s["lane"].startswith("gpu:")]
        long_ = [
            s
            for s in steps
            if s["lane"] == "cpu"
            and s["step"] in hardware.WHERE_STAGES
            and s["step"] not in EXPORT_STEPS  # its device is the encoder's: hardware.encode, not a model GPU
            and s["seconds"] >= LONG_ON_CPU_S
            and not any(g["start"] < s["end"] and s["start"] < g["end"] for g in on_gpu)
        ]
        if long_:
            s = max(long_, key=lambda x: x["seconds"])
            hint = (
                f"{s['step']} ran {jobtime(s['seconds'])} on the processor while {models['name']} was free. "
                f'`rushes doctor` says why it did not use the GPU; hardware.where.{s["step"]} = "gpu" asks for it.'
            )
    now = {name: rec for name, _, rec in completed(sched, state)}
    from . import idle  # noqa: PLC0415

    return {
        "devices": rows,
        "hint": hint,
        "idle": idle.find(now, _read(out / "work" / "utilization.json") or {}, desc, _worker_set()),
        "mesh": idle.computers(now, paired_names()),
    }


def ran_lines(r: dict) -> list[str]:
    """`ran` as text: one line per device, then the hint."""

    def step(s: dict) -> str:
        why = f" (worker: {s['worker_reason']})" if s.get("worker_reason") else ""
        return f"{s['step']} {jobtime(s['seconds'])}{why}"

    out = [f"{d['device']}: " + ", ".join(map(step, d["steps"])) for d in r["devices"]]
    from . import idle  # noqa: PLC0415

    out += idle.computer_lines(r.get("mesh") or [])
    return out + idle.lines(r.get("idle") or []) + ([f"hint: {r['hint']}"] if r.get("hint") else [])


def paired_names() -> list[dict[str, str]]:
    """``id`` and ``name`` of every worker this computer may use, without asking any of them."""
    from . import workers  # noqa: PLC0415
    from .engines import remote  # noqa: PLC0415

    try:
        configs = remote.configs_from_env()
    except (OSError, ValueError):
        return []
    named = settings.computer_names().get("env") or ""
    out = []
    for c in configs:
        name = (workers.find(c.worker_id) or {}).get("name") if c.worker_id else named
        out.append({"id": c.worker_id or workers.ENV_ID, "name": str(name or remote.display_url(c.url))})
    return out


def _worker_set() -> bool:
    """A worker is paired or named by the environment."""
    from .engines import remote  # noqa: PLC0415

    try:
        return bool(remote.configs_from_env())
    except (OSError, ValueError):
        return False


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
        why = "You chose another device, but RUSHES_REMOTE_URL is not set where Rushes was started."
        return {"address": "", "name": "", "memory_gb": None, "state": "missing", "why": why, "chosen": True}
    mem = [v for v in st.device_memory_gb.values() if isinstance(v, (int, float))]
    return {
        "address": st.worker,
        **workers.identity(st, st.worker),
        "memory_gb": round(mem[0]) if mem else None,
        "state": st.state if st.state in ("ok", "busy") else "missing",
        "checking": st.checking,
        "why": st.reason,
        "chosen": remote != "off",
    }


def report() -> dict[str, Any]:
    """What the hardware step shows: the devices, what is chosen, who holds the GPU and what else is using it."""
    chosen = settings.read()
    accel, remote = chosen.get("hardware.accel", "auto"), chosen.get("hardware.remote", "auto")
    caps = hardware.detect(probe_encoders=True, accel=str(accel))  # which encoder works says what exports (cached)
    usable = usable_gpu()
    named = named_gpu(accel)
    gone = named is not None and not gpu_ready(named)
    studio = lease.studio_held() or lease.reserved_by_studio()
    run = lease.busy(lease.LEASE) and not lease.reserved_by_studio()
    desc = describe(caps, accel=str(accel), encode=str(chosen.get("hardware.encode") or "auto"), usable=usable)
    nvidia = caps.get("gpus", {}).get("nvidia")
    download = hardware.nvidia_download_mb() if nvidia is not None and not nvidia.get("driver_missing") else 0
    return {
        **({"graphics_mb": download} if download else {}),
        "name": workers.local_name(next((g["name"] for g in desc["gpus"]), "")),
        "address": lan.lan_address(),
        "gpus": desc["gpus"],
        "gpu": {
            "available": usable is not None,
            "chosen": accel != "cpu",
            "missing": f"The GPU you chose ({named}) is not found on this computer now." if gone else None,
        },
        "cpu": desc["cpu"],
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
            left = left or "the other device"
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
            return f"the device you chose cannot be used ({remote.printable(remote.redact_url(str(e)))})"
        cfg = None
    cfgs = ([cfg] if cfg is not None else []) + [c for c in paired if cfg is None or c.url != cfg.url]
    if not cfgs and remote.paired_configs(quiet=True):
        return "no paired device is shared now: switch on Others may use this device there"
    if not cfgs:
        return "the device you chose has no address here (RUSHES_REMOTE_URL is not set)"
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
        return f"the device you chose, {whys[0]}"
    return "no device you chose answers: " + "; ".join(whys)


# ------------------------------------------------------------------------------------------------- the short test
def _row(what: str, where: str, state: str, text: str, **extra: Any) -> dict[str, Any]:
    return {"what": what, "where": where, "state": state, "text": text, **extra}  # state: ok, failed or skipped


def check(ai: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Run a short test on what is chosen and say what ran where: a small model calculation, a short video encode, the
    first cut of the sample, workers' answers and one AI request (``ai()``, a row). Every time in it was measured here, now."""
    from .profiles import load  # noqa: PLC0415

    prof = load("talking-head")
    rows = [_check_model(prof), _check_encode(prof)]
    if prof.get("hardware.remote") != "off":
        from .engines.remote import paired_configs  # noqa: PLC0415

        if (w := _check_worker()) is not None:
            rows.append(w)
        for cfg in paired_configs():
            paired = workers.row(cfg)
            state = {"ok": "ok", "busy": "skipped"}.get(paired["state"], "failed")
            text = {"ok": "Answered. No footage was sent.", "busy": "The GPU is busy."}.get(paired["state"], paired["why"])
            rows.append(_row(f"Paired device {paired['address']}", paired["name"] or "Paired device", state, text))
    rows.append(ai())
    estimate = next((r.pop("estimate") for r in rows if "estimate" in r), None)
    edit = _check_edit()
    return {"rows": rows, "estimate": estimate, "edit": edit, "ok": all(r["state"] != "failed" for r in [*rows, edit])}


def _sample_edit(folder: Path) -> dict:
    """Run in a separate process so the check uses only built-in rules and its own cache."""
    import shutil  # noqa: PLC0415

    from .pipeline import Ctx, run  # noqa: PLC0415
    from .profiles import load  # noqa: PLC0415
    from .serve.spec import example_source  # noqa: PLC0415

    source = example_source()
    for name in ("take.mp4", "transcript.json"):
        shutil.copyfile(source / name, folder / name)
    profile = load(
        "talking-head", overrides=["hardware.accel=cpu", "hardware.remote=off", "llm.provider=none", "transcribe.engine=sidecar"]
    )
    ctx = Ctx(take=folder, outdir=folder / "_rushes" / "sample", profile=profile, serial=True)
    start = time.monotonic()
    if not run(ctx, stop="cut"):
        raise RuntimeError("sample edit failed")
    elapsed = time.monotonic() - start
    edl = json.loads(ctx.w("edl.json").read_text(encoding="utf-8"))
    return {"seconds": max(1, round(600 * elapsed / edl["source_duration"])), "cuts": len(edl["pieces"]), "elapsed": elapsed}


def _check_edit() -> dict:
    try:
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run(
                [sys.executable, "-P", "-m", "rushes.devices", "sample", folder],
                env={**os.environ, "RUSHES_PROFILE_SEARCH": "builtin", "RUSHES_CACHE": folder},
                capture_output=True,
                text=True,
                timeout=CHECK_TIMEOUT_S,
                check=True,
                encoding="utf-8",
                errors="replace",
            )
            data = json.loads(result.stdout.splitlines()[-1])
            text = f"Sample cut into {data['cuts']} pieces in {data['elapsed']:.1f} s using its transcript."
            return {"state": "ok", "where": "CPU", "text": text, **data}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError):
        return {"state": "failed", "where": "CPU", "text": "Sample edit failed. Check ffmpeg with rushes doctor."}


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
            [sys.executable, "-P", "-m", "rushes.devices", backend],
            capture_output=True,
            text=True,
            timeout=CHECK_TIMEOUT_S,
            encoding="utf-8",
            errors="replace",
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
    where = workers.identity(st, st.worker)["name"]
    if st.state == "ok":
        return _row("Other device", where, "ok", f"Answered in {ms:.0f} ms. No footage was sent.")
    if st.state == "busy":
        return _row("Other device", where, "skipped", "It answers, but its GPU is busy now.")
    return _row("Other device", where, "failed", f"It does not answer ({st.reason}).")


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


def check_desktop_cuda() -> None:
    """The app runs this in a disposable process before it enables the graphics packages."""
    from .engines.asr import faster_whisper  # noqa: PLC0415

    if not faster_whisper.probe("cuda"):
        raise RuntimeError("The speech engine could not load its CUDA libraries.")
    _run_tiny("cuda")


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
    if sys.argv[1] == "sample":
        print(json.dumps(_sample_edit(Path(sys.argv[2]))))
    else:
        print(json.dumps({"ms": _run_tiny(sys.argv[1])}))
