"""``matte/birefnet``: BiRefNet (MIT code and weights) on ONNX Runtime, plus the Rushes temporal alpha filter.

``matte.params.model``: ``auto`` (default; the best one that fits the backend and the GPU's total memory, `auto_model`,
ADR 0009 addendum, and is downloaded, `downloaded_model`), or one named explicitly, which always wins: ``hr-matting`` (2048 px square input, the best hair),
``portrait`` (1024 px) or ``general-lite`` (1024 px, swin-tiny, fastest). They are the registry's ``birefnet-<name>``
ONNX exports (``rushes models fetch birefnet-general-lite``). rembg is not used: its default model (BRIA RMBG) is
non-commercial and it downloads its own weights; neither may ever happen implicitly (ADR 0009).

On CUDA, ``matte.params.precision = "auto"`` uses an atomically cached keep-I/O-float32 fp16 model and tuned CUDA EP
options; a remote worker compares the first fp16 alpha with fp32 before keeping it. TensorRT EP is opt-in because its
engine build is slow. Other ONNX Runtime backends stay fp32.

Per frame: the RGB frame squashed to the model's square input, ImageNet-normalised, one inference, a sigmoid and a
connected-component repair of shallow enclosed subject uncertainty (`birefnet_model`; the CPU steps run on a thread
pool so the session never waits), then
`rushes.engines.matte.run_matte` restores the aspect ratio at the model's width (at most the source width), lifts the
matte onto the full-resolution luma and smooths it over time. Needs the ``matte`` extra (onnxruntime). The ONNX
session is kept between pieces and released at the end of the stage (`rushes.engines.matte.release_models`).

On a remote worker (protocol 3) only the squashed S x S frames travel, as a lossless proxy made by the client, and
only the low-resolution alpha comes back (`rushes.engines.matte.run_matte_remote`); the client lifts it onto its own
full-resolution frames. The session's providers are logged with every piece; a GPU backend that onnxruntime cannot
really run on is ``unavailable`` (`rushes.hardware.ort_session`), never a silent CPU run.

Invariants:
- Automatic model selection uses general-lite on CPU and honours explicit overrides. Test: tests/test_matte.py::test_birefnet_auto_model_follows_backend_and_gpu_memory
- It takes the best model that fits and is downloaded, and says when a better one would fit. Test: tests/test_matte_auto_model.py::test_a_large_card_takes_the_best_model_that_is_there
- Enable low-memory session options only on CPU. Test: tests/test_matte.py::test_birefnet_low_memory_session_only_on_cpu
- Stopping Best edge interrupts the current local inference. Test: tests/test_best_edge.py::test_cancel_stops_the_active_onnx_call
- A conversion binds the actual source bytes, recipe and output. Test: tests/test_matte_fp16.py::test_only_verified_conversions_belong_to_a_model
"""

from __future__ import annotations

import functools
import gc
import hashlib
import importlib.metadata
import importlib.util
import itertools
import os
import re
import threading
from pathlib import Path

import numpy as np

from ..picture.alpha_health import DIP_FRACTION_LIMIT, dip_bound, interior_dips, repair_interior, solidify_shallow_interior
from ..schema import MATTE_EDGES
from .face import display_size
from .matte import (
    INFERENCE_HOOKS,
    MATTE,
    OVERLAP_S,
    TEMPORAL,
    Infer,
    MatteLowBatchReq,
    MatteLowBatchRes,
    MatteLowReq,
    MatteLowRes,
    MatteReq,
    MatteRes,
    Model,
    low_size,
    matte_batch_for_backend,
    matte_budget,
    matte_effective_batch,
    on_release,
    prep,
    run_matte,
    run_matte_low,
    run_matte_low_batch,
    run_matte_remote,
)
from .ports import EngineCtx, EngineError

# params.model -> registry model id; the sha256 prefix pins the weights into the engine fingerprint
MODELS = {"hr-matting": "birefnet-hr-matting", "portrait": "birefnet-portrait", "general-lite": "birefnet-general-lite"}
_SHA = {"hr-matting": "45b7d92ce0e2", "portrait": "1ba1c8ff5a7b", "general-lite": "5600024376f5"}
# The square input each export was made with (the ONNX files declare it; used when an export leaves it dynamic).
INPUT_SIZE = {"hr-matting": 2048, "portrait": 1024, "general-lite": 1024}
# Peak memory of one worker on CPU, measured at 1024 px (low_memory session, 8 intra-op threads): general-lite
# 6.0 GB and portrait 7.6 GB for the session alone (weights + activations, about 5.8 GB of them at 1024 px), plus
# about 0.4 GB for decode, guided upsample and encode at 1080p; a portrait run was killed under an 8 GB cap.
# hr-matting's 2048 px input needs about four times the activations (estimated 24 GB; not measured).
MEM_GB = 9.0
_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
_STD = np.array([0.229, 0.224, 0.225], np.float32)
FP32_OPS = ("Resize", "ReduceMean", "Softmax", "Sigmoid")
FP16_RECIPE = 3  # bump when the conversion recipe (converter, block list, output casts) changes: a new cached copy
# fp16 vs fp32 self-check on one frame. A handful of edge pixels always move a few percent in half precision (the
# sigmoid is steepest exactly at the matte edge), so the gate is on the bulk of the frame, not its single worst pixel:
# the mean and the 99.9th percentile must be tiny, and the worst pixel only has to rule out garbage (NaN, inverted or
# collapsed alpha).
MEAN_FP16_ALPHA_DIFF = 0.5 / 255
P999_FP16_ALPHA_DIFF = 4 / 255
MAX_FP16_ALPHA_DIFF = 64 / 255
ALPHA_HEALTH_VERSION = 4
BEST_EDGE_VERSION = 2  # close-up selection, blending and guidance in Best edge range keys and timings
MAX_HEALTH_COMPARISONS = 2
# WebGPU has no whole-number gather, so the sampling positions of the 20 deformable convolutions are worked out on the
# processor: 13 to 15 % of a run (Radeon AI PRO R9700). A frame still takes 0.6 s there instead of 7.9.
WEBGPU_CPU_SHARE = 0.2
BLACK_ALPHA = 0.05  # an alpha that nowhere exceeds this is all black
_FP16_LOCK = threading.Lock()
_NUMERIC_LOCK = threading.Lock()
_NUMERIC_CHECKS: dict[tuple[str, str, str, bool], bool] = {}

# Device memory one more frame in a CUDA inference batch costs, in MiB at a 1024 px input (a worker sizes its batch to
# the GPU memory free when a job starts: `rushes.engines.matte.plan_batch`). hr-matting fp16 at 2048 px measured
# 15116 MiB used from a 903 MiB baseline on a 16 GB RTX 5080: about 14.2 GB for the frame including cuDNN workspace
# outside the ORT arena. Use 3500 MiB per 1024-square fp16 frame, and preserve the prior fp32/fp16 ratio.
BATCH_FRAME_MIB = {"fp16": 3500.0, "fp32": 3500.0 * (5900.0 / 2900.0)}


def batch_frame_mib(size: int, precision: str) -> float:
    """`BATCH_FRAME_MIB` for an S x S input (activations grow with the pixel count)."""
    return BATCH_FRAME_MIB.get(precision, BATCH_FRAME_MIB["fp32"]) * (size / 1024) ** 2


# model = "auto" (ADR 0009 addendum): chosen from the backend and the total memory of the GPU ONNX Runtime uses
# (`rushes.hardware.gpu_vram_gb`), against the measured peaks per worker.
AUTO_PORTRAIT_VRAM_GB = 10.0  # portrait needs about 7.6 GB for the session at 1024 px
AUTO_HR_VRAM_GB = 24.0  # hr-matting's 2048 px input needs about four times the activations

PARAMS = {
    "edge": {
        "type": "string",
        "enum": MATTE_EDGES,
        "default": "standard",
        "description": "Standard uses the whole picture. Best edge also looks closely at hair and clothing. "
        "It takes longer and uses the same BiRefNet model.",
    },
    "model": {
        "type": "string",
        "enum": ["auto", *MODELS],
        "default": "auto",
        "description": "BiRefNet model: auto (CPU or a GPU with under 10 GB of memory -> general-lite; 10 GB or more "
        "-> portrait; 24 GB or more -> hr-matting; where that one is not downloaded, the next smaller one that is), or one named "
        "explicitly (always wins): hr-matting (2048 px input, best hair), portrait (1024 px) or general-lite (1024 px, "
        "fastest). Fetch it first: rushes models fetch birefnet-<model>.",
    },
    "precision": {
        "type": "string",
        "enum": ["auto", "fp32", "fp16"],
        "default": "auto",
        "description": "ONNX precision. auto uses fp16 on CUDA when onnxconverter-common is installed, otherwise "
        "fp32. FP16 is never used on non-CUDA backends; the first remote-worker frame is checked against fp32.",
    },
    "cuda_algo": {
        "type": "string",
        "enum": ["exhaustive", "heuristic"],
        "default": "exhaustive",
        "description": "CUDA EP cuDNN convolution search. exhaustive gives the fastest steady state; heuristic starts faster.",
    },
    "trt": {
        "type": "boolean",
        "default": False,
        "description": "Use TensorRT EP ahead of CUDA when ONNX Runtime exposes it. Off by default because engine build is slow.",
    },
    **TEMPORAL,
}


def _model(name: str) -> Path:
    from ..models import model_path  # noqa: PLC0415

    mid = MODELS[name]
    try:
        return model_path(mid)
    except Exception as e:  # noqa: BLE001 - missing_tool and registry problems alike
        raise EngineError("unavailable", f"model {mid} is not downloaded", fix=f"rushes models fetch {mid}") from e


def missing_model(model: str = "auto", backend: str = "cpu") -> str | None:
    """The registry id of the BiRefNet model ``model`` (``auto``: what `downloaded_model` picks on ``backend``) when
    onnxruntime is installed here but the model is not downloaded (a download fixes it); None otherwise."""
    if importlib.util.find_spec("onnxruntime") is None:
        return None
    name = downloaded_model(backend)[0] if model == "auto" else model
    try:
        _model(name)
    except EngineError:
        return MODELS.get(name)
    return None


def unavailable_reason(model: str = "auto", backend: str = "cpu") -> str:
    """Why ``matte/birefnet`` with ``model`` (``auto``: what `downloaded_model` picks on ``backend``) cannot run here (with
    the fix), or ""."""
    if model == "auto":
        model = downloaded_model(backend)[0]
    if importlib.util.find_spec("onnxruntime") is None:
        return "matte/birefnet needs onnxruntime: install the matte extra (pip install 'rushes[matte]')"
    try:
        _model(model)
    except EngineError as e:
        return f"matte/birefnet needs its model: {e.fix}"
    return ""


def _converter_version() -> str:
    """Installed converter version, or ``""`` when the optional converter cannot be imported."""
    try:
        if importlib.util.find_spec("onnxconverter_common") is None:
            return ""
        return importlib.metadata.version("onnxconverter-common")
    except (ImportError, importlib.metadata.PackageNotFoundError, ValueError):
        return ""


def _fp16_recipe_version() -> str:
    """What the fp16 copy is built with: the converter, and ``+native`` where ONNX Runtime can run `native_form`."""
    from .birefnet_graph import native_supported  # noqa: PLC0415

    if not (version := _converter_version()):
        return ""
    try:
        import onnxruntime as ort  # noqa: PLC0415 - optional matte dependency
    except ImportError:
        return version
    return version + ("+native" if native_supported(str(getattr(ort, "__version__", ""))) else "")


def _effective_precision(requested: str, backend: str, *, auto: str | None = None) -> str:
    """Resolve a requested precision. Only CUDA can use fp16; an explicit unavailable fp16 is an engine error."""
    from ..hardware import model_backend  # noqa: PLC0415

    if model_backend(backend) != "cuda":
        return "fp32"
    if requested == "fp32":
        return "fp32"
    if requested == "auto" and auto in ("fp16", "fp32"):
        return auto
    if requested == "fp16" and auto == "fp16":
        return "fp16"
    if requested == "fp16" and auto == "fp32":
        raise EngineError(
            "unavailable",
            "the remote CUDA worker cannot build the requested fp16 BiRefNet model",
            fix='install the matte extra on the worker, or set matte.params.precision = "fp32"',
        )
    if _converter_version():
        return "fp16"
    if requested == "auto":
        return "fp32"
    raise EngineError(
        "unavailable",
        "matte/birefnet fp16 needs onnxconverter-common",
        fix="install the matte extra (pip install 'rushes[matte]'), or set matte.params.precision = \"fp32\"",
    )


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _source_sha(path: Path) -> str:
    """A sidecar cannot vouch for the bytes to be converted, even when the size is unchanged."""
    from .. import models  # noqa: PLC0415

    mid = path.parent.name
    if mid in MODELS.values() and path.parent == models.models_dir() / mid:
        entry = models._entry(mid, None)["files"][0]
        if path.name != entry["name"] or not models._intact(path, entry, deep=False):
            raise EngineError("unavailable", "The model has changed. Download it again.", fix=f"rushes models fetch {mid}")
        return entry["sha256"]
    return _sha256(path)


def _fp16_cache_path(model: Path, source_sha: str, converter_version: str) -> Path:
    version = re.sub(r"[^A-Za-z0-9_.-]+", "-", converter_version).strip("-") or "unknown"
    return model.with_name(f"{model.stem}.rushes-fp16-{source_sha}-occ-{version}-r{FP16_RECIPE}.onnx")


def _conversion_stamp(dest: Path) -> Path:
    return dest.with_name(dest.name + ".sha256")


def _receipt(dest: Path) -> Path:
    return dest.with_name(dest.name + ".rushes")


def _conversion_hash(dest: Path) -> str:
    """The receipt ties the output hash to the exact source, converter and recipe in the file name."""
    stamp, receipt = _conversion_stamp(dest), _receipt(dest)
    try:
        if any(p.is_symlink() or not p.is_file() or p.stat().st_nlink != 1 for p in (dest, stamp, receipt)):
            return ""
        if stamp.stat().st_size > 66 or receipt.stat().st_size > 512:
            return ""
        digest = stamp.read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or receipt.read_text(encoding="utf-8") != f"{digest}  {dest.name}\n":
            return ""
        return digest if _sha256(dest) == digest else ""
    except (OSError, UnicodeError):
        return ""


def managed_conversions(mid: str) -> list[Path]:
    """Only complete copies Rushes built for this pin. Never follow links or remove a whole directory."""
    from .. import models  # noqa: PLC0415

    if mid not in MODELS.values():
        return []
    entry = models._entry(mid, None)["files"][0]
    source = models.models_dir() / mid / entry["name"]
    if not models._safe(source) or not source.parent.is_dir():
        return []
    prefix = f"{source.stem}.rushes-fp16-{entry['sha256']}-occ-"
    files = []
    for dest in source.parent.iterdir():
        if re.fullmatch(re.escape(prefix) + r"[A-Za-z0-9_.-]+-r\d+\.onnx", dest.name) and _conversion_hash(dest):
            files.extend([dest, _conversion_stamp(dest), _receipt(dest)])
    return files


def _float32_outputs(model):  # noqa: ANN001, ANN202 - onnx.ModelProto
    """Every graph output declared float32, whatever the converter left. With ``keep_io_types`` and an output produced
    by a blocked (fp32) op, onnxconverter-common can still declare that output float16, which then fails to load or
    hands back half floats. A final Cast to float32 per such output makes the declared type true either way (a Cast
    from float32 to float32 is a no-op)."""
    from onnx import TensorProto, helper  # noqa: PLC0415

    graph = model.graph
    for out in graph.output:
        tt = out.type.tensor_type
        if tt.elem_type != TensorProto.FLOAT16:
            continue
        pre = f"{out.name}__rushes_fp16_out"
        for node in graph.node:
            node.output[:] = [pre if o == out.name else o for o in node.output]
            node.input[:] = [pre if i == out.name else i for i in node.input]
        graph.node.append(helper.make_node("Cast", [pre], [out.name], to=TensorProto.FLOAT, name=f"{pre}_cast"))
        tt.elem_type = TensorProto.FLOAT
    return model


# model path -> why it runs in fp32; every job that uses the cached fallback session repeats it as a run warning
_FP16_FALLBACKS: dict[str, str] = {}


class Fp16Invalid(Exception):  # noqa: N818 - internal: no converter produced a loadable graph
    """No fp16 conversion of this model loaded; the caller falls back to fp32."""


def _fp16_loads(path: Path) -> str:
    """ "" when onnxruntime can load the converted graph (type-checks every node), else the reason. A converter can write a
    graph whose Cast or Div nodes disagree on float16/float32; it only shows when a session is built."""
    import onnxruntime as ort  # noqa: PLC0415

    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    opts.log_severity_level = 4
    try:
        ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
    except Exception as e:  # noqa: BLE001 - any load failure means do not use this file
        return f"{type(e).__name__}: {str(e)[:300]}"
    return ""


def _fp16_converters(onnx, float16):  # noqa: ANN001, ANN202
    """``(name, convert(model_proto))`` in the order tried: onnxconverter-common first (proven on the smaller BiRefNets),
    then onnxruntime's own converter, which handles the Cast placement the first one gets wrong on some Swin graphs."""

    def occ(m):  # noqa: ANN001, ANN202
        return float16.convert_float_to_float16(m, keep_io_types=True, op_block_list=list(FP32_OPS))

    yield "onnxconverter-common", occ
    try:
        from onnxruntime.transformers.float16 import convert_float_to_float16 as ort_convert  # noqa: PLC0415
    except ImportError:
        return
    yield (
        "onnxruntime.transformers",
        lambda m: ort_convert(m, keep_io_types=True, op_block_list=list(FP32_OPS), disable_shape_infer=False),
    )


def _build_valid_fp16(model: Path, dest: Path, onnx, float16, native: bool = False) -> None:  # noqa: ANN001
    """Convert ``model`` to ``dest`` with the first converter whose result loads, its `native_form` first when ``native``
    and then the export as it is; never leave an unloadable file at
    ``dest`` (it would be cached and reused). Raises `Fp16Invalid` when none loads."""
    from ..cache import atomic_write  # noqa: PLC0415
    from ..util import log  # noqa: PLC0415
    from .birefnet_graph import native_form  # noqa: PLC0415

    problems = []
    for form, (name, convert) in itertools.product((native_form, None) if native else (None,), _fp16_converters(onnx, float16)):
        graph = onnx.load_model(str(model))
        if form is not None:
            graph, name = form(graph), f"{name} (native operators)"
            if graph is None:
                continue
        converted = _float32_outputs(convert(graph))
        why = ""
        try:
            with atomic_write(dest) as tmp:  # renamed into place only when the block finishes
                onnx.save_model(converted, str(tmp))
                why = _fp16_loads(tmp)
                if why:
                    raise Fp16Invalid(why)
        except Fp16Invalid:
            problems.append(f"{name}: {why}")
            continue
        if problems:
            log(f"matte/birefnet: fp16 of {model.name} built with {name} after: {'; '.join(problems)}")
        return
    raise Fp16Invalid(f"no fp16 conversion of {model.name} loads ({'; '.join(problems)})")


def _fp16_model(model: Path) -> tuple[Path, str]:
    """Build or verify the atomic fp16 model cache next to ``model``; return its path and content hash."""
    from .. import models  # noqa: PLC0415

    mid = model.parent.name
    if mid in MODELS.values() and model.parent == models.models_dir() / mid:
        with models._one_at_a_time(mid):  # do not remove or replace the source during conversion
            return _convert(model)
    return _convert(model)


def _convert(model: Path) -> tuple[Path, str]:
    from .. import models  # noqa: PLC0415

    source_sha, version = _source_sha(model), _fp16_recipe_version()
    if not version:
        raise EngineError(
            "unavailable",
            "matte/birefnet fp16 needs onnxconverter-common",
            fix="install the matte extra (pip install 'rushes[matte]'), or set matte.params.precision = \"fp32\"",
        )
    dest = _fp16_cache_path(model, source_sha, version)
    lock = dest.with_name(dest.name + ".lock")
    if model.parent.parent == models.models_dir() and any(
        not models._safe(p) for p in (dest, _conversion_stamp(dest), _receipt(dest), lock)
    ):
        raise EngineError("unavailable", "This conversion would replace a shared file.", fix="Check the local model folder.")
    with _FP16_LOCK:
        if digest := _conversion_hash(dest):
            return dest, digest
        try:
            import onnx  # noqa: PLC0415 - optional matte dependency
            from onnxconverter_common import float16  # noqa: PLC0415 - optional matte dependency
        except ImportError as e:
            raise EngineError(
                "unavailable",
                "matte/birefnet fp16 needs onnx and onnxconverter-common",
                fix="install the matte extra (pip install 'rushes[matte]'), or set matte.params.precision = \"fp32\"",
            ) from e
        from ..cache import atomic_write, file_lock  # noqa: PLC0415

        with file_lock(lock):
            if digest := _conversion_hash(dest):
                return dest, digest
            _build_valid_fp16(model, dest, onnx, float16, native=version.endswith("+native"))
            if _source_sha(model) != source_sha:
                raise EngineError("unavailable", "The model changed during conversion.", fix="Try again.")
            digest = _sha256(dest)
            with atomic_write(_conversion_stamp(dest)) as tmp:
                tmp.write_text(digest + "\n", encoding="utf-8")
            with atomic_write(_receipt(dest)) as tmp:
                tmp.write_text(f"{digest}  {dest.name}\n", encoding="utf-8")
            return dest, digest


def prepare_fp16(model: Path) -> Path:
    """Build (or verify) the cached fp16 copy of a fetched BiRefNet model that CUDA runs load, and return its path.

    The conversion takes about a minute of CPU; done here (``rushes models fetch <id> --fp16``) it happens once when a
    GPU worker image is built instead of on the first job of every fresh worker (issue 61)."""
    return _fp16_model(Path(model))[0]


def _trt_cache_dir(model: Path, graph_sha: str) -> Path:
    from ..models import models_dir  # noqa: PLC0415

    path = models_dir() / "tensorrt" / f"{model.stem}-{graph_sha}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _new_session(model: Path, source: Path, backend: str, threads: int, cuda_algo: str, trt: bool):  # noqa: ANN202
    from ..hardware import cuda_arena_limit_mib, gpu_memory_mib, model_backend, ort_session  # noqa: PLC0415

    low = model_backend(backend) == "cpu"
    if model_backend(backend) == "webgpu":
        from .birefnet_graph import webgpu_form  # noqa: PLC0415

        try:
            graph = webgpu_form(model)
        except ImportError as e:
            raise EngineError("unavailable", "matte/birefnet on WebGPU needs onnx", fix="pip install 'rushes[matte]'") from e
        return ort_session(model, [backend], threads=threads, graph=graph, cpu_share=WEBGPU_CPU_SHARE)
    if model_backend(backend) != "cuda":
        return ort_session(model, [backend], low_memory=low, threads=threads)
    cuda = {
        "cudnn_conv_algo_search": cuda_algo.upper(),
        "cudnn_conv_use_max_workspace": "0",
        "use_tf32": "0" if os.environ.get("RUSHES_CUDA_TF32") == "0" else "1",
        "arena_extend_strategy": "kSameAsRequested",
    }
    if (limit := cuda_arena_limit_mib(gpu_memory_mib(backend))) is not None:
        cuda["gpu_mem_limit"] = str(limit * (1 << 20))
    prepend: list[str] = []
    options: dict[str, dict[str, object]] = {"CUDAExecutionProvider": cuda}
    if trt:
        prepend.append("TensorrtExecutionProvider")
        options["TensorrtExecutionProvider"] = {
            "trt_fp16_enable": "1" if model != source else "0",
            "trt_engine_cache_enable": "1",
            "trt_engine_cache_path": str(_trt_cache_dir(source, _sha256(model))),
        }
    return ort_session(
        model,
        [backend],
        low_memory=False,
        threads=threads,
        graph_optimization="all",
        provider_options=options,
        prepend_providers=prepend,
    )


def _ort_run(sess, inp: str, out: str, x: np.ndarray, *, io_binding: bool) -> np.ndarray:  # noqa: ANN001
    """One ONNX call. CUDA binds the CPU input and GPU output explicitly, then performs the one required readback."""

    def run(**kwargs: object) -> np.ndarray:
        if not io_binding or not all(hasattr(sess, name) for name in ("io_binding", "run_with_iobinding")):
            return np.asarray(sess.run([out], {inp: x}, **kwargs)[0])
        binding = sess.io_binding()
        binding.bind_cpu_input(inp, x)
        binding.bind_output(out, "cuda", 0)
        sess.run_with_iobinding(binding, **kwargs)
        return np.asarray(binding.copy_outputs_to_cpu()[0])

    active = INFERENCE_HOOKS.get()
    if active is None or not hasattr(sess, "get_session_options"):
        return run()
    import onnxruntime as ort  # noqa: PLC0415

    # Reuse the CUDA arena until the stage releases the session. Only the stop flag is needed per call.
    options = ort.RunOptions()

    def stop() -> None:
        options.terminate = True

    hooks, cancelled = active
    hooks.add(stop)
    try:
        if not cancelled():  # A stop between precision checks has already fired the hooks.
            result = run(run_options=options)
            if not options.terminate:
                return result
    except Exception:
        if not options.terminate:
            raise
    finally:
        hooks.discard(stop)
    raise EngineError("failed", "The cut-out was cancelled.")


def _input_picture(x: np.ndarray, i: int) -> np.ndarray:
    """Recover camera RGB from the corresponding ImageNet-normalised model input."""
    rgb = x[i, :3].transpose(1, 2, 0) * _STD + _MEAN
    return np.clip(rgb, 0.0, 1.0).astype(np.float32)


def _cannot_dip(alpha: np.ndarray) -> bool:
    """Whether no picture could make `interior_dips` fail this alpha (`dip_bound`). The full measurement takes about
    0.1 s and runs between two model calls, so the GPU waits for it; most frames do not need it."""
    try:
        return dip_bound(alpha) <= DIP_FRACTION_LIMIT
    except ImportError:  # no OpenCV here: measure
        return False


def _gpu_memory_full(error: Exception) -> bool:
    text = str(error).lower()
    return any(t in text for t in ("available memory of", "failed to allocate memory", "out of memory"))


class _GuardedFp16Session:
    """An fp16 CUDA session with one-time numerics and per-batch interior-alpha guards."""

    def __init__(self, fp16, reference, fallback, key: tuple[str, str, str, bool] | None, source: str = "", reload_fp16=None):  # noqa: ANN001
        self._fp16, self._reference, self._fallback, self._key, self._source = fp16, reference, fallback, key, source
        self._reload_fp16 = reload_fp16
        self._fp32 = None
        self._health_comparisons = 0
        self._black_comparisons = 0
        self._accepted_dips: set[tuple[int, int]] = set()

    def __getattr__(self, name: str):  # noqa: ANN204
        active = self._fp16 if self._fp16 is not None else self._fp32
        return getattr(active, name)

    def _fp32_fallback(self):  # noqa: ANN202
        if self._fp32 is None:
            fp16, self._fp16 = self._fp16, None
            del fp16
            gc.collect()  # release the CUDA arena before allocating the full fp32 session
            self._fp32 = self._fallback()
        return self._fp32

    def _fallback_batch(self, inp: str, out: str, x: np.ndarray, done: dict[int, np.ndarray] | None = None) -> np.ndarray:
        """``x`` in fp32, one frame a call; ``done`` holds frames fp32 has already made."""
        session, done = self._fp32_fallback(), done or {}
        return np.concatenate(
            [
                done[i] if i in done else _ort_run(session, inp, out, frame, io_binding=True)
                for i, frame in enumerate(np.split(x, len(x)))
            ]
        )

    @staticmethod
    def _health_signature(health: dict) -> tuple[int, int]:  # noqa: ANN001
        fraction = max(float(health["dip_fraction"]), 1e-9)
        coherence = float(health["largest_dip_component"]) / max(1.0, float(health["dip_pixels"]))
        return int(np.floor(np.log10(fraction))), int(np.clip(round(coherence * 4), 0, 4))

    @staticmethod
    def _clearly_healthier(fp16: dict, fp32: dict) -> bool:  # noqa: ANN001
        before, after = float(fp16["dip_fraction"]), float(fp32["dip_fraction"])
        return after <= DIP_FRACTION_LIMIT or after <= before * 0.5

    def _switch(self, inp: str, out: str, x: np.ndarray, why: str, log, warn, done=None) -> np.ndarray:  # noqa: ANN001
        if self._source:
            _FP16_FALLBACKS[self._source] = why
        log(why)
        if warn is not None:
            warn(why)
        return self._fallback_batch(inp, out, x, done)

    def _restore_fp16(self) -> None:
        fp32, self._fp32 = self._fp32, None
        del fp32
        gc.collect()
        if self._reload_fp16 is None:
            raise RuntimeError("fp16 health comparison cannot restore its session")
        self._fp16 = self._reload_fp16()

    def _fp32_frame(self, inp: str, out: str, frame: np.ndarray) -> np.ndarray | None:
        """One frame in fp32 to compare with, or None when the GPU has no room for it. The caller restores fp16 after
        this returns: until the handler ends, the error's traceback keeps the fp32 session and its memory alive."""
        try:
            return _ort_run(self._fp32_fallback(), inp, out, frame, io_binding=True)
        except Exception as e:  # noqa: BLE001 - onnxruntime raises its own types; only a full GPU is handled here
            if not _gpu_memory_full(e):
                raise
            return None

    def _health_fallback(self, inp: str, out: str, x: np.ndarray, raw: np.ndarray, log, warn) -> np.ndarray:  # noqa: ANN001
        why = "matte: fp16 output was non-finite or all black, using fp32"
        alphas = [1.0 / (1.0 + np.exp(-raw[i, 0].astype(np.float32))) for i in range(len(raw))]
        if not all(np.isfinite(a).all() for a in alphas):
            return self._switch(inp, out, x, why, log, warn)
        black = [i for i, a in enumerate(alphas) if float(a.max(initial=0.0)) <= BLACK_ALPHA]
        # All black is also the right answer for a frame with nobody in it: fp32 decides, on a few such frames only.
        if black and self._black_comparisons < MAX_HEALTH_COMPARISONS:
            self._black_comparisons += 1
            i = black[0]
            checked = self._fp32_frame(inp, out, x[i : i + 1])
            if checked is None:
                self._black_comparisons = MAX_HEALTH_COMPARISONS
                self._restore_fp16()
                log(f"matte: no GPU memory to check the empty frame {i} with fp32, keeping fp16")
            else:
                alpha32 = 1.0 / (1.0 + np.exp(-checked[0, 0].astype(np.float32)))
                if float(alpha32.max(initial=0.0)) > BLACK_ALPHA:
                    return self._switch(inp, out, x, why, log, warn, done={i: checked})
                self._restore_fp16()
                log(f"matte: fp16 and fp32 both see nothing in frame {i}; keeping fp16")
        bad = []
        for i, alpha in enumerate(alphas):
            if i in black or _cannot_dip(alpha):
                continue
            health = interior_dips(alpha, _input_picture(x, i))
            if health["dip_fraction"] > DIP_FRACTION_LIMIT:
                bad.append((i, health))
        if not bad:
            return raw
        worst_i, worst = max(bad, key=lambda item: float(item[1]["dip_fraction"]))
        signature = self._health_signature(worst)
        if signature in self._accepted_dips or self._health_comparisons >= MAX_HEALTH_COMPARISONS:
            return raw

        self._health_comparisons += 1
        fp32_raw = self._fp32_frame(inp, out, x[worst_i : worst_i + 1])
        if fp32_raw is None:
            # A 2048 px frame in fp32 does not fit a 16 GB card. No comparison is no evidence against this alpha: keep
            # it, and leave the verdict on the finished matte to the interior-dip gate, which measures every frame.
            self._health_comparisons = MAX_HEALTH_COMPARISONS
            self._restore_fp16()
            log(f"matte: no GPU memory to compare fp16 with fp32, keeping fp16 (dip_fraction {worst['dip_fraction']:.7f})")
            return raw
        fp32_alpha = 1.0 / (1.0 + np.exp(-fp32_raw[0, 0].astype(np.float32)))
        fp32_health = interior_dips(fp32_alpha, _input_picture(x, worst_i))
        if self._clearly_healthier(worst, fp32_health):
            why = "matte: fp16 output had interior dips that fp32 avoided, using fp32"
            log(f"{why} (frame {worst_i}, dip_fraction {worst['dip_fraction']:.7f} -> {fp32_health['dip_fraction']:.7f})")
            if self._source:
                _FP16_FALLBACKS[self._source] = why
            if warn is not None:
                warn(why)
            return self._fallback_batch(inp, out, x)

        self._accepted_dips.add(signature)
        self._restore_fp16()
        log(
            f"matte: fp16 and fp32 have the same interior dip; keeping fp16 "
            f"(frame {worst_i}, dip_fraction {worst['dip_fraction']:.7f} vs {fp32_health['dip_fraction']:.7f})"
        )
        return raw

    def run_array(self, inp: str, out: str, x: np.ndarray, log, warn=None) -> np.ndarray:  # noqa: ANN001
        if self._fp16 is None:
            return _ort_run(self._fp32_fallback(), inp, out, x, io_binding=True)
        if self._key is None:
            raw = _ort_run(self._fp16, inp, out, x, io_binding=True)
            return self._health_fallback(inp, out, x, raw, log, warn)
        with _NUMERIC_LOCK:
            safe = _NUMERIC_CHECKS.get(self._key)
        if safe is not None:
            if safe:
                self._reference = None
                raw = _ort_run(self._fp16, inp, out, x, io_binding=True)
                return self._health_fallback(inp, out, x, raw, log, warn)
            return _ort_run(self._fp32_fallback(), inp, out, x, io_binding=True)

        fp16_raw = _ort_run(self._fp16, inp, out, x[:1], io_binding=True)
        reference = self._reference()
        try:
            fp32_raw = _ort_run(reference, inp, out, x[:1], io_binding=False)
        finally:
            del reference
            gc.collect()
        self._reference = None
        a16 = 1.0 / (1.0 + np.exp(-fp16_raw.astype(np.float32)))
        a32 = 1.0 / (1.0 + np.exp(-fp32_raw.astype(np.float32)))
        diff = np.abs(a16 - a32)
        finite = bool(np.isfinite(a16).all())
        maximum, mean = float(diff.max(initial=0)), float(diff.mean())
        p999 = float(np.quantile(diff, 0.999)) if diff.size else 0.0
        ref_interior = a32 > 0.99
        dip_fraction = (
            float(np.count_nonzero((a16 < 0.9) & ref_interior) / np.count_nonzero(ref_interior)) if np.any(ref_interior) else 0.0
        )
        safe = (
            finite
            and maximum <= MAX_FP16_ALPHA_DIFF
            and p999 <= P999_FP16_ALPHA_DIFF
            and mean <= MEAN_FP16_ALPHA_DIFF
            and dip_fraction <= DIP_FRACTION_LIMIT
        )
        with _NUMERIC_LOCK:
            _NUMERIC_CHECKS[self._key] = safe
        if safe:
            log(
                f"fp16 numerics check passed (max {maximum * 255:.3f}, p99.9 {p999 * 255:.3f}, mean {mean * 255:.3f} "
                f"alpha codes, interior dip fraction {dip_fraction:.7f})"
            )
            raw = fp16_raw if len(x) == 1 else _ort_run(self._fp16, inp, out, x, io_binding=True)
            return self._health_fallback(inp, out, x, raw, log, warn)
        log(
            f"fp16 numerics check failed (max {maximum * 255:.3f}, p99.9 {p999 * 255:.3f}, mean {mean * 255:.3f} alpha codes"
            f", interior dip fraction {dip_fraction:.7f}{'' if finite else ', non-finite'}); "
            "falling back to fp32 for this model and device"
        )
        return _ort_run(self._fp32_fallback(), inp, out, x, io_binding=True)


@functools.lru_cache(maxsize=1)
def _session(
    model: str,
    backend: str,
    threads: int = 1,
    precision: str = "fp32",
    cuda_algo: str = "exhaustive",
    trt: bool = False,
    guard: bool = False,
):  # noqa: ANN202
    """The cached BiRefNet session on ``backend``. CPU uses the low-memory ORT configuration; CUDA uses full graph
    optimisation and its provider tuning, plus the selected fp32/fp16 model and optional TensorRT provider. A remote
    worker asks for the guarded fp16 session so its first frame is compared with a temporary fp32 reference."""
    from ..hardware import model_backend, ort_device  # noqa: PLC0415

    source = Path(model)
    effective = _effective_precision(precision, backend)
    if effective == "fp32":
        return _new_session(source, source, backend, threads, cuda_algo, trt)
    try:
        fp16, fp16_sha = _fp16_model(source)
    except Fp16Invalid as e:
        from ..util import log  # noqa: PLC0415

        log(f"matte/birefnet: WARNING {e}; using fp32 for {source.name} (slower, more GPU memory)")
        _FP16_FALLBACKS[str(source)] = (
            f"matte {source.stem}: fp16 conversion invalid, using fp32 (slower, more GPU memory); {str(e)[:240]}"
        )
        return _new_session(source, source, backend, threads, cuda_algo, trt)
    primary = _new_session(fp16, source, backend, threads, cuda_algo, trt)
    if model_backend(backend) != "cuda":
        return primary
    key = (_source_sha(source), ort_device(backend), fp16_sha, bool(trt))

    def verified_fp32(device: str):  # noqa: ANN202
        if _source_sha(source) != key[0]:
            raise EngineError("unavailable", "The model changed.", fix="Try again.")
        return _new_session(source, source, device, threads, cuda_algo, False)

    reference = functools.partial(verified_fp32, "cpu") if guard else None
    fallback = functools.partial(verified_fp32, backend)

    def reload_fp16():  # noqa: ANN202
        if _conversion_hash(fp16) != fp16_sha:
            raise EngineError("unavailable", "The converted model changed.", fix="Try again.")
        return _new_session(fp16, source, backend, threads, cuda_algo, trt)

    return _GuardedFp16Session(primary, reference, fallback, key if guard else None, str(source), reload_fp16)


on_release(_session.cache_clear)


def birefnet_model(sess, default_size: int = 1024, log=lambda s: None, warn=None) -> tuple[Model, int]:  # noqa: ANN001, B008
    """(`Model`, S) for a BiRefNet session with a square input S (the one the model declares, else ``default_size``,
    the model's `INPUT_SIZE`). The model is given the frame already squashed to S x S (``in_size``); ``pre`` normalises
    it (ImageNet), ``run`` is one inference, ``post`` the sigmoid: the CPU steps run on the matte pool, so the session
    (the GPU) never waits for them. Dynamic-batch exports use one call for several frames; fixed-batch exports keep
    their one-frame calls."""
    # Only names and sizes stay here: ONNX Runtime's input and output objects keep their session alive, and with it the
    # GPU memory that the fp32 comparison needs after the fp16 session is dropped.
    inp, output = sess.get_inputs()[0].name, sess.get_outputs()[0].name
    shape = list(sess.get_inputs()[0].shape)
    size = int(shape[-1]) if isinstance(shape[-1], int) else int(default_size)
    get_providers = getattr(sess, "get_providers", None)
    providers = list(get_providers() or []) if callable(get_providers) else []
    use_io_binding = any(p in providers for p in ("CUDAExecutionProvider", "TensorrtExecutionProvider"))

    def pre(rgb: np.ndarray) -> np.ndarray:
        x = np.asarray(rgb, np.float32) / np.float32(255)
        return np.ascontiguousarray(((x - _MEAN) / _STD).transpose(2, 0, 1)[None], np.float32)

    def run(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        if isinstance(sess, _GuardedFp16Session):
            result = sess.run_array(inp, output, x, log, warn)
        else:
            result = _ort_run(sess, inp, output, x, io_binding=use_io_binding)
        return result[0, 0], x

    can_batch = not (isinstance(shape[0], int) and shape[0] == 1)

    def batch(xs: list[object]) -> list[object]:
        """Use one ONNX call when this export accepts a batch; remember fixed-batch exports and keep their bytes."""
        nonlocal can_batch
        arrays = [np.asarray(x) for x in xs]
        if not can_batch or len(arrays) == 1:
            return [run(x) for x in arrays]
        try:
            joined = np.concatenate(arrays, axis=0)
            if isinstance(sess, _GuardedFp16Session):
                result = sess.run_array(inp, output, joined, log, warn)
            else:
                result = _ort_run(sess, inp, output, joined, io_binding=use_io_binding)
        except Exception as e:  # fixed-batch ONNX exports reject N > 1; do not pay that exception again
            if "dimension" not in str(e).lower() and "shape" not in str(e).lower():
                raise
            can_batch = False
            return [run(x) for x in arrays]
        return [(result[i, 0], x) for i, x in enumerate(arrays)]

    def post(out: object) -> np.ndarray:
        # Carry the matching camera input through serial and batched inference to the CPU post worker.
        logits, x = out if isinstance(out, tuple) else (np.asarray(out), None)
        alpha = (1.0 / (1.0 + np.exp(-logits))).astype(np.float32)
        if x is None:
            return solidify_shallow_interior(alpha)
        return repair_interior(alpha, _input_picture(x, 0))

    def hold(more: bool) -> None:
        keep = getattr(sess, "hold_arena", None)
        if callable(keep):
            keep(more)

    return Model(run=run, pre=pre, post=post, batch=batch, hold=hold), size


def birefnet_infer(sess, default_size: int = 1024) -> tuple[Infer, int]:  # noqa: ANN001
    """(``rgb (H, W, 3) uint8 -> alpha (S, S) float32``, S): `birefnet_model` as one call on a frame of any size."""
    model, size = birefnet_model(sess, default_size)

    def infer(rgb: np.ndarray) -> np.ndarray:
        return model.post(model.run(model.pre(prep(rgb, (size, size)))))

    return infer, size


def _name(ctx: EngineCtx) -> str:
    name = str(ctx.params.get("model") or "")
    if name == "auto":  # BoundEngine.params resolves it; a direct call (tests, plugins) resolves here
        name = downloaded_model(ctx.backend)[0]
    if name not in MODELS:
        raise EngineError(
            "bad_input",
            f"matte/birefnet: model {name!r} is not allowed; name one of {', '.join(MODELS)} explicitly",
            fix='set matte.params.model, e.g. "hr-matting" (rembg\'s default model is non-commercial and never used)',
        )
    return name


@MATTE.engine(
    "matte/birefnet",
    licence="MIT",
    backends=("cuda", "rocm", "coreml", "directml", "webgpu", "cpu"),
    params=PARAMS,
    unit="range",
    overlap_s=OVERLAP_S,
    weights=tuple(f"{MODELS[k]}:{v}" for k, v in _SHA.items()),
    mem_gb=MEM_GB,
)
def birefnet(req: MatteReq | MatteLowReq | MatteLowBatchReq, ctx: EngineCtx) -> MatteRes | MatteLowRes | MatteLowBatchRes:
    # source-version boundary: this function's text is the engine version (cache key, remote match); it covers the per-piece
    # remote-batch contract and the post-processing of `birefnet_model` (picture-guided interior repair, thin contours filled).
    name = _name(ctx)
    from dataclasses import replace  # noqa: PLC0415

    from ..compute import split, thread_count  # noqa: PLC0415

    ort_threads, pipeline_threads = split((2, 3), total=thread_count(ctx.threads))
    precision = _effective_precision(str(ctx.params.get("precision") or "auto"), ctx.backend)
    cuda_algo = str(ctx.params.get("cuda_algo") or "exhaustive")
    trt = bool(ctx.params.get("trt", False))
    session_args = (str(_model(name)), ctx.backend, ort_threads, precision, cuda_algo, trt, ctx.infer_lock is not None)
    if ctx.infer_lock is None:
        sess = _session(*session_args)
    else:
        with ctx.infer_lock:  # two in-flight worker requests must not race the several-GB session construction
            sess = _session(*session_args)
    pipeline_ctx = replace(ctx, threads=pipeline_threads)
    if precision == "fp16" and (why := _FP16_FALLBACKS.get(str(_model(name)))):
        ctx.log(f"warning: {why}")
        if ctx.warn is not None:
            ctx.warn(why)  # reaches the run's events as a notice, not only the worker log
    model, size = birefnet_model(sess, INPUT_SIZE[name], ctx.log, ctx.warn)
    from .. import hardware  # noqa: PLC0415

    arena_limit = (
        hardware.cuda_arena_limit_mib(hardware.gpu_memory_mib(ctx.backend))
        if hardware.model_backend(ctx.backend) == "cuda"
        else None
    )

    def actual_precision() -> str:
        # Only a live guarded session runs fp16. Conversion and runtime checks can both fall back.
        return "fp16" if isinstance(sess, _GuardedFp16Session) and sess._fp16 is not None else "fp32"

    planned = actual_precision()
    model = replace(
        model, frame_mib=batch_frame_mib(size, planned), vram_limit_mib=arena_limit
    )  # a worker sizes its CUDA batch with it
    if isinstance(req, MatteLowBatchReq):
        result = run_matte_low_batch(req, pipeline_ctx, model, in_size=(size, size))
    elif isinstance(req, MatteLowReq):  # a remote worker's half (protocol 3): the client sent the S x S proxy
        result = run_matte_low(req, pipeline_ctx, model, in_size=(size, size))
    else:
        result = run_matte(req, pipeline_ctx, model, work_width=size, in_size=lambda w, h: (size, size))
    precision = actual_precision()
    get = getattr(sess, "get_providers", None)
    ctx.log(f"onnxruntime providers on {ctx.backend}: {', '.join(get()) if callable(get) else 'unknown'}")
    ctx.log(f"effective precision on {ctx.backend}: {precision}")
    if ctx.diagnostics is not None:
        ctx.diagnostics({"ran": {"component": "birefnet", "model": name, "precision": precision, "cuda_algo": cuda_algo,
                                 "trt": trt, "providers": list(get()) if callable(get) else []}})  # fmt: skip
    return result


def _remote_split(req: object, ctx: EngineCtx, send) -> object:  # noqa: ANN001
    """`rushes.engines.remote.RemoteEngine` calls this instead of sending ``req`` whole: only the S x S proxy goes to
    the worker and only the low-resolution alpha comes back (`run_matte_remote`)."""
    if not isinstance(req, MatteReq):
        return send(req, None)
    size = INPUT_SIZE[_name(ctx)]
    return run_matte_remote(req, ctx, send, work_width=size, in_size=lambda w, h: (size, size))


birefnet.remote_split = _remote_split  # type: ignore[attr-defined]
birefnet.remote_batch = True  # type: ignore[attr-defined]  # protocol 3: one pipeline over tiny proxy pieces


def _trt_available(backend: str) -> bool:
    from ..hardware import model_backend  # noqa: PLC0415

    if model_backend(backend) != "cuda":
        return False
    try:
        import onnxruntime as ort  # noqa: PLC0415 - optional matte dependency
    except ImportError:
        return False

    return "TensorrtExecutionProvider" in ort.get_available_providers()


def _precision_material(
    requested: str, backend: str, *, auto: str | None = None, version: str | None = None
) -> dict[str, object]:
    precision = _effective_precision(requested, backend, auto=auto)
    out: dict[str, object] = {"precision": precision}
    converter = _fp16_recipe_version() if version is None else version
    if precision == "fp16":
        out["fp16_converter"] = converter or "unknown"
    return out


def _cache_material(backend: str) -> dict[str, object]:
    """Backend choices that affect local range output even when the profile says ``auto``."""
    return _precision_material("auto", backend) | {
        "tensorrt_available": _trt_available(backend),
        "alpha_health": ALPHA_HEALTH_VERSION,
    }


def _request_cache_material(req: object, backend: str, params: dict, advertised: dict[str, object]) -> dict[str, object]:
    """The effective local precision and TensorRT choice for a concrete request."""
    del req
    precision = str(params.get("precision") or "auto")
    out = _precision_material(precision, backend)
    out["alpha_health"] = ALPHA_HEALTH_VERSION
    if params.get("edge") == "best":
        out["best_edge"] = BEST_EDGE_VERSION
    out["tensorrt"] = bool(params.get("trt", False) and _trt_available(backend))
    return out


def _remote_cache_material(backend: str) -> dict[str, object]:
    """Worker settings needed to derive the exact width for a request before it is sent."""
    return {
        "inference_batch_limit": matte_batch_for_backend(backend),
        "frame_budget": matte_budget(),
        **_cache_material(backend),
    }


def _remote_request_cache_material(req: object, backend: str, params: dict, advertised: dict[str, object]) -> dict[str, object]:
    """The exact ONNX width for this model and source geometry, using the worker's advertised settings."""
    precision = str(params.get("precision") or advertised.get("precision") or "fp32")
    version = str(advertised.get("fp16_converter") or "")
    out = _precision_material(precision, backend, auto=str(advertised.get("precision") or ""), version=version)
    out["alpha_health"] = ALPHA_HEALTH_VERSION
    if params.get("edge") == "best":
        out["best_edge"] = BEST_EDGE_VERSION
    out["tensorrt"] = bool(params.get("trt", False) and advertised.get("tensorrt_available", False))
    if not isinstance(req, MatteReq):
        return out
    name = str(params.get("model") or "")
    if name not in INPUT_SIZE:
        return out
    side = INPUT_SIZE[name]
    lo = low_size(display_size(req.rush), side)
    limit = int(advertised.get("inference_batch_limit") or advertised.get("inference_batch") or 1)
    budget = int(advertised.get("frame_budget") or matte_budget())
    out["inference_batch"] = matte_effective_batch(side, lo[0] * lo[1], backend, budget=budget, limit=limit)
    return out


birefnet.cache_material = _cache_material  # type: ignore[attr-defined]
# the part of the material that is engine code, not a device's choice: a finished stage's record never keeps an old one
birefnet.code_material = {"alpha_health": ALPHA_HEALTH_VERSION}  # type: ignore[attr-defined]
birefnet.request_cache_material = _request_cache_material  # type: ignore[attr-defined]
birefnet.remote_cache_material = _remote_cache_material  # type: ignore[attr-defined]
birefnet.remote_request_cache_material = _remote_request_cache_material  # type: ignore[attr-defined]


@birefnet.prober
def _probe(backend: str) -> bool:
    """onnxruntime is installed and offers this backend's execution provider (models are checked at run time)."""
    from ..hardware import ort_backend_available  # noqa: PLC0415

    return ort_backend_available(backend)


def auto_model(backend: str, vram_gb: float | None = None) -> tuple[str, str]:
    """``(model, why)`` for ``model = "auto"``: CPU, or a GPU whose memory is unknown or under 10 GB -> general-lite;
    10 GB or more -> portrait; 24 GB or more -> hr-matting. ``vram_gb`` defaults to the total memory of the GPU ONNX
    Runtime runs on (`rushes.hardware.gpu_vram_gb`, device `rushes.hardware.ort_device`): total, not free, so the
    choice is the same on every run of the machine."""
    from .. import hardware  # noqa: PLC0415

    b = hardware.model_backend(backend)
    if b == "cpu":
        return "general-lite", "auto on CPU: general-lite, about 6.2 GB peak per worker; portrait and hr-matting do not fit"
        " a typical CPU budget"
    mem = hardware.gpu_vram_gb(b) if vram_gb is None else vram_gb
    # this machine's ONNX Runtime device; a remote worker's GPU (assumed memory from its health) is named by the caller
    dev = b if hardware.assumed_device_memory(b) else f"{b} device {hardware.ort_device(b)}"
    if mem is None:
        return "general-lite", f"auto on {dev}: GPU memory unknown, so general-lite"
    if mem >= AUTO_HR_VRAM_GB:
        return "hr-matting", f"auto on {dev}: {mem:.0f} GB >= {AUTO_HR_VRAM_GB:.0f} GB, so hr-matting"
    if mem >= AUTO_PORTRAIT_VRAM_GB:
        return "portrait", f"auto on {dev}: {mem:.0f} GB >= {AUTO_PORTRAIT_VRAM_GB:.0f} GB, so portrait"
    return "general-lite", f"auto on {dev}: {mem:.1f} GB < {AUTO_PORTRAIT_VRAM_GB:.0f} GB, so general-lite"


def _on_disk(name: str) -> bool:
    try:
        _model(name)
    except EngineError:
        return False
    return True


def downloaded_model(backend: str) -> tuple[str, str]:
    """``(model, why)`` for ``model = "auto"`` on this computer: the best one that fits ``backend`` (`auto_model`) and
    is downloaded. With none of those that fit there it is the best one, so that the run stops and names it. Another
    computer's models are not looked at here: a worker that lacks its model is left out (docs/remote-workers.md)."""
    best, why = auto_model(backend)
    names = list(MODELS)  # best first: whatever comes after one that fits, fits too
    there = next((name for name in names[names.index(best) :] if _on_disk(name)), best)
    if there == best:
        return best, why
    return there, f"{why}; that one is not downloaded, so {there} (rushes models fetch {MODELS[best]})"


def _better_model(params: dict, backend: str) -> dict[str, object] | None:
    """The notice of a run whose ``model = "auto"`` had to do with less than what fits: which one would fit and how to
    get it. None when it has the best one, when none is there (the run stops), and for a model the profile names."""
    if params.get("model", "auto") != "auto":
        return None
    best, used = auto_model(backend)[0], downloaded_model(backend)[0]
    if used == best:
        return None
    return {
        "kind": "better_model",
        "from": best,
        "to": used,
        "models": [MODELS[best]],
        "fix": f"rushes models fetch {MODELS[best]}",
        "message": f"The person is cut out with the {used} model. The better {best} model fits this graphics card too, "
        "but it is not downloaded",
    }


birefnet.better_model = _better_model  # type: ignore[attr-defined]


def _resolve_values(params: dict, backend: str, *, remote: bool = False, remote_precision: str | None = None) -> tuple[dict, str]:
    """Resolve model and precision once for the backend. ``remote``: for a worker, whose downloaded models and converter
    (``remote_precision``) are its own."""
    out, reasons = dict(params), []
    if out.get("edge") == "standard":
        del out["edge"]  # Keep the original range keys and worker requests.
    if out.get("model", "auto") == "auto":
        out["model"], why = auto_model(backend) if remote else downloaded_model(backend)
        reasons.append(why)
    requested = str(out.get("precision") or "auto")
    effective = _effective_precision(requested, backend, auto=remote_precision)
    if effective != requested:
        out["precision"] = effective
        if requested == "auto":
            detail = "onnxconverter-common is available" if effective == "fp16" else "fp16 conversion is unavailable"
            reasons.append(f"auto precision on {backend}: {effective} ({detail})")
        else:
            reasons.append(f"{requested} is CUDA-only; using fp32 on {backend}")
    return out, "; ".join(reasons)


@birefnet.resolver
def _resolve(params: dict, backend: str) -> tuple[dict, str]:
    """Resolve ``model`` and ``precision`` once per backend, including a later fallback backend."""
    return _resolve_values(params, backend)


def _remote_resolve(params: dict, backend: str, advertised: dict[str, object]) -> tuple[dict, str]:
    """Resolve ``precision = auto`` against the worker's converter capability advertised by health."""
    remote_precision = str(advertised.get("precision") or "")
    known = remote_precision if remote_precision in ("fp16", "fp32") else None
    return _resolve_values(params, backend, remote=True, remote_precision=known)


birefnet.remote_resolve_params = _remote_resolve  # type: ignore[attr-defined]


@birefnet.models
def _required_models(params: dict, backend: str) -> tuple[str, ...]:
    """The one concrete registry model selected after ``model = auto`` resolution. Unresolved: the one that fits, which
    is what a client asks a worker for."""
    name = str(params.get("model") or "auto")
    if name == "auto":
        name = auto_model(backend)[0]
    return (MODELS[name],)
