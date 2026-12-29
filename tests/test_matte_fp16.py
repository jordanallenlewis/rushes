"""CUDA/FP16 mechanics for matte/birefnet; no portrait weights or GPU required."""

from __future__ import annotations

import hashlib
import weakref
from types import SimpleNamespace

import numpy as np
import pytest


def test_birefnet_post_lifts_only_shallow_enclosed_subject_uncertainty():
    from rushes.engines.matte_birefnet import birefnet_model
    from rushes.picture.alpha import temporal_filter

    class Session:
        def get_inputs(self):
            return [SimpleNamespace(name="input", shape=[1, 3, 128, 128])]

        def get_outputs(self):
            return [SimpleNamespace(name="output")]

        def get_providers(self):
            return ["CPUExecutionProvider"]

    model, _ = birefnet_model(Session())
    frames = []
    for level in (0.64, 0.75, 0.90):
        alpha = np.zeros((128, 128), np.float32)
        alpha[12:, 20:108] = 1.0
        alpha[72:, 42:70] = level  # shallow shadowed clothing, enclosed by subject and the frame border
        alpha[35:, 72:82] = 0.58
        alpha[35:, 76:78] = 0.20  # a real narrow gap with a low core, open to the frame border
        logits = np.log(np.clip(alpha, 1e-6, 1 - 1e-6) / np.clip(1 - alpha, 1e-6, 1))
        frames.append(model.post(logits))
    assert all(np.allclose(frame[75:, 45:65], 1.0) for frame in frames)
    assert all(float(frame[60, 77]) < 0.21 for frame in frames)
    assert all(np.array_equal(frame[75:, 45:65], frames[0][75:, 45:65]) for frame in frames[1:])
    filtered = list(temporal_filter(frames, [np.zeros_like(frames[0])] * len(frames), 0.6))
    assert np.array_equal(filtered[0], filtered[-1])  # the repaired first frame starts at the steady state


def test_fp16_conversion_keeps_float32_io_and_caches_by_source_and_converter(tmp_path, monkeypatch):
    onnx = pytest.importorskip("onnx")
    pytest.importorskip("onnxconverter_common")
    from onnx import TensorProto, helper, numpy_helper

    from rushes.engines import matte_birefnet as mb

    x = helper.make_tensor_value_info("x", TensorProto.FLOAT, ["n", 2])
    y = helper.make_tensor_value_info("y", TensorProto.FLOAT, ["n", 2])
    weight = numpy_helper.from_array(np.eye(2, dtype=np.float32), "weight")
    graph = helper.make_graph(
        [helper.make_node("MatMul", ["x", "weight"], ["logits"]), helper.make_node("Sigmoid", ["logits"], ["y"])],
        "tiny-matte",
        [x],
        [y],
        [weight],
    )
    source = tmp_path / "tiny.onnx"
    onnx.save_model(helper.make_model(graph), source)
    monkeypatch.setattr(mb, "_converter_version", lambda: "test.1")

    converted, digest = mb._fp16_model(source)
    before = converted.stat().st_mtime_ns
    again, again_digest = mb._fp16_model(source)
    model = onnx.load_model(converted)

    assert (
        converted
        == again
        == mb._fp16_cache_path(source, hashlib.sha256(source.read_bytes()).hexdigest(), mb._fp16_recipe_version())
    )
    assert digest == again_digest == hashlib.sha256(converted.read_bytes()).hexdigest()
    assert converted.with_name(converted.name + ".sha256").read_text().strip() == digest
    assert converted.stat().st_mtime_ns == before
    assert model.graph.input[0].type.tensor_type.elem_type == TensorProto.FLOAT
    assert model.graph.output[0].type.tensor_type.elem_type == TensorProto.FLOAT
    assert any(item.data_type == TensorProto.FLOAT16 for item in model.graph.initializer)
    assert any(node.op_type == "Sigmoid" for node in model.graph.node)
    ort = pytest.importorskip("onnxruntime")
    out = ort.InferenceSession(str(converted), providers=["CPUExecutionProvider"]).run(
        None, {"x": np.array([[0.0, 2.0]], dtype=np.float32)}
    )[0]
    assert out.dtype == np.float32
    assert np.allclose(out, 1 / (1 + np.exp(-np.array([[0.0, 2.0]]))), atol=1e-3)


def test_only_verified_conversions_belong_to_a_model(tmp_path, monkeypatch):
    import sys

    from rushes import models
    from rushes.engines import matte_birefnet as mb

    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path))
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    mid = mb.MODELS["portrait"]
    source = tmp_path / mid / "portrait.onnx"
    source.parent.mkdir()
    source.write_bytes(b"abcd")
    pin = mb._sha256(source)
    models._stamp(source).write_text(pin)
    monkeypatch.setattr(models, "load", lambda: [{"id": mid, "files": [{"name": source.name, "sha256": pin, "size": 4}]}])
    monkeypatch.setattr(mb, "_fp16_recipe_version", lambda: "test.1")
    monkeypatch.setitem(sys.modules, "onnx", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "onnxconverter_common", SimpleNamespace(float16=SimpleNamespace()))
    builds = []

    def build(model, dest, *_args, **_kwargs):
        builds.append(model)
        dest.write_bytes(b"copy")

    monkeypatch.setattr(mb, "_build_valid_fp16", build)
    dest, digest = mb._fp16_model(source)
    assert mb._fp16_model(source) == (dest, digest) and builds == [source]
    (source.parent / "other.onnx").write_bytes(b"other")
    assert mb.managed_conversions(mid) == [dest, models._stamp(dest), mb._receipt(dest)]
    assert not mb.managed_conversions("other")
    dest.write_bytes(b"oops")
    assert not mb.managed_conversions(mid)
    assert mb._fp16_model(source) == (dest, digest) and builds == [source, source]
    monkeypatch.setattr(mb, "FP16_RECIPE", mb.FP16_RECIPE + 1)
    renamed = mb._fp16_cache_path(source, pin, "test.1")
    for path in (dest, models._stamp(dest), mb._receipt(dest)):
        path.rename(path.with_name(path.name.replace(dest.name, renamed.name)))
    assert not mb.managed_conversions(mid)  # moving the stamp and the graph does not update the recipe
    assert mb.prepare_fp16(source) == renamed and len(builds) == 3
    source.write_bytes(b"efgh")  # matching old stamp and size, different bytes
    with pytest.raises(mb.EngineError, match="model has changed"):
        mb.prepare_fp16(source)
    assert len(builds) == 3
    other = tmp_path / "personal.onnx"
    renamed.rename(other)
    try:
        renamed.symlink_to(other)
    except OSError:
        return  # Windows may not allow creating a symlink
    assert not mb.managed_conversions(mid)


def test_cuda_session_options_and_tensorrt_cache_are_forwarded(tmp_path, monkeypatch):
    from rushes import hardware
    from rushes.engines import matte_birefnet as mb

    source = tmp_path / "model.onnx"
    source.write_bytes(b"model")
    models = tmp_path / "models"
    seen = {}
    monkeypatch.setattr("rushes.models.models_dir", lambda: models)
    monkeypatch.setattr(
        hardware, "ort_session", lambda model, providers, **kwargs: seen.update(model=model, providers=providers, **kwargs)
    )

    mb._session.cache_clear()
    mb._session(str(source), "cuda", 2, "fp32", "heuristic", True, False)
    mb._session.cache_clear()

    cuda = seen["provider_options"]["CUDAExecutionProvider"]
    trt = seen["provider_options"]["TensorrtExecutionProvider"]
    assert seen["providers"] == ["cuda"] and seen["graph_optimization"] == "all"
    assert cuda == {
        "cudnn_conv_algo_search": "HEURISTIC",
        "cudnn_conv_use_max_workspace": "0",
        "use_tf32": "1",
        "arena_extend_strategy": "kSameAsRequested",
    }
    assert seen["prepend_providers"] == ["TensorrtExecutionProvider"]
    assert trt["trt_engine_cache_enable"] == "1" and trt["trt_fp16_enable"] == "0"
    assert str(trt["trt_engine_cache_path"]).startswith(str(models))


def test_measured_batch_frame_estimate_scales_with_model_input():
    from rushes.engines.matte_birefnet import batch_frame_mib

    assert batch_frame_mib(2048, "fp16") == pytest.approx(14000)
    assert batch_frame_mib(2048, "fp32") / batch_frame_mib(2048, "fp16") == pytest.approx(5900 / 2900)


class _ArraySession:
    def __init__(self, value: float):
        self.value = value
        self.calls = 0

    def run(self, outputs, feeds):  # noqa: ANN001
        self.calls += 1
        x = next(iter(feeds.values()))
        return [np.full((len(x), 1, 2, 2), self.value, np.float32)]


def test_runtime_numerics_guard_caches_failure_and_falls_back_to_fp32():
    from rushes.engines import matte_birefnet as mb

    mb._NUMERIC_CHECKS.clear()
    fp16, reference, fallback = _ArraySession(1.0), _ArraySession(0.0), _ArraySession(0.0)
    key = ("source", "device", "converted", False)
    guarded = mb._GuardedFp16Session(fp16, lambda: reference, lambda: fallback, key)
    logs = []
    x = np.zeros((1, 3, 2, 2), np.float32)

    got = guarded.run_array("x", "y", x, logs.append)
    again = guarded.run_array("x", "y", x, logs.append)

    assert np.array_equal(got, np.zeros_like(got)) and np.array_equal(again, got)
    assert mb._NUMERIC_CHECKS[key] is False and fp16.calls == 1 and reference.calls == 1 and fallback.calls == 2
    assert len(logs) == 1 and "falling back to fp32" in logs[0]


def test_cuda_inference_uses_io_binding():
    from rushes.engines.matte_birefnet import _ort_run

    class Binding:
        def bind_cpu_input(self, name, value):  # noqa: ANN001
            self.input = (name, value)

        def bind_output(self, name, device, device_id):  # noqa: ANN001
            self.output = (name, device, device_id)

        def copy_outputs_to_cpu(self):
            return [np.ones((1, 1, 2, 2), np.float32)]

    class Session:
        def __init__(self):
            self.binding = Binding()

        def io_binding(self):
            return self.binding

        def run_with_iobinding(self, binding):
            assert binding is self.binding

    session = Session()
    x = np.zeros((1, 3, 2, 2), np.float32)
    got = _ort_run(session, "input", "output", x, io_binding=True)
    assert np.array_equal(got, np.ones((1, 1, 2, 2), np.float32))
    assert session.binding.input[0] == "input" and session.binding.input[1] is x
    assert session.binding.output == ("output", "cuda", 0)


def test_effective_precision_changes_engine_fingerprint(ctx_factory, monkeypatch):
    from rushes.engines import BoundEngine
    from rushes.engines import matte_birefnet as mb

    monkeypatch.setattr(mb, "_trt_available", lambda backend: False)
    monkeypatch.setattr(mb, "_converter_version", lambda: "1.16.0")
    first = BoundEngine(mb.birefnet, ("cuda",)).fingerprint()
    monkeypatch.setattr(mb, "_converter_version", lambda: "1.17.0")
    second = BoundEngine(mb.birefnet, ("cuda",)).fingerprint()
    assert first != second

    auto_ctx = ctx_factory(**{"matte.params.precision": "auto"})
    fp32_ctx = ctx_factory(**{"matte.params.precision": "fp32"})
    auto = BoundEngine(mb.birefnet, ("cuda",))
    fp32 = BoundEngine(mb.birefnet, ("cuda",))
    assert fp32.params(fp32_ctx)["precision"] == "fp32"
    assert auto.fingerprint(ctx=auto_ctx, req=SimpleNamespace()) != fp32.fingerprint(ctx=fp32_ctx, req=SimpleNamespace())


class _EdgeSession:
    """Logits equal to the reference except a few pixels, as half precision moves a matte's steepest edge pixels."""

    def __init__(self, edge: float):
        self.edge = edge
        self.calls = 0

    def run(self, outputs, feeds):  # noqa: ANN001
        self.calls += 1
        x = next(iter(feeds.values()))
        y = np.zeros((len(x), 1, 64, 64), np.float32)
        y[:, 0, 0, :3] = self.edge
        return [y]


def test_runtime_numerics_guard_keeps_fp16_when_only_a_few_edge_pixels_move():
    from rushes.engines import matte_birefnet as mb

    mb._NUMERIC_CHECKS.clear()
    fp16, reference, fallback = _EdgeSession(0.35), _EdgeSession(0.0), _EdgeSession(0.0)
    key = ("source", "device", "converted-edge", False)
    guarded = mb._GuardedFp16Session(fp16, lambda: reference, lambda: fallback, key)
    logs = []

    guarded.run_array("x", "y", np.zeros((1, 3, 64, 64), np.float32), logs.append)

    assert mb._NUMERIC_CHECKS[key] is True and fallback.calls == 0  # max ~22 codes on 3 of 4096 pixels: fp16 kept
    assert len(logs) == 1 and "passed" in logs[0] and "p99.9" in logs[0]


def test_runtime_numerics_guard_rejects_non_finite_fp16():
    from rushes.engines import matte_birefnet as mb

    mb._NUMERIC_CHECKS.clear()
    fp16, reference, fallback = _EdgeSession(float("nan")), _EdgeSession(0.0), _EdgeSession(0.0)
    key = ("source", "device", "converted-nan", False)
    guarded = mb._GuardedFp16Session(fp16, lambda: reference, lambda: fallback, key)
    logs = []

    guarded.run_array("x", "y", np.zeros((1, 3, 64, 64), np.float32), logs.append)

    assert mb._NUMERIC_CHECKS[key] is False and "non-finite" in logs[0]


def test_runtime_health_guard_reruns_damaged_batch_framewise_and_stays_fp32():
    from rushes.engines import matte_birefnet as mb

    class DippedSession(_ArraySession):
        def run(self, outputs, feeds):  # noqa: ANN001
            self.calls += 1
            x = next(iter(feeds.values()))
            y = np.full((len(x), 1, 128, 128), 8.0, np.float32)
            y[:, :, 48:51, 24:104] = 0.4
            return [y]

    class SolidSession(_ArraySession):
        def run(self, outputs, feeds):  # noqa: ANN001
            self.calls += 1
            x = next(iter(feeds.values()))
            return [np.full((len(x), 1, *x.shape[-2:]), self.value, np.float32)]

    mb._FP16_FALLBACKS.clear()
    fp16, fallback = DippedSession(0.0), SolidSession(8.0)
    guarded = mb._GuardedFp16Session(fp16, None, lambda: fallback, None, "portrait.onnx", lambda: fp16)
    logs, warnings = [], []
    x = np.zeros((4, 3, 128, 128), np.float32)
    got = guarded.run_array("x", "y", x, logs.append, warnings.append)
    again = guarded.run_array("x", "y", x[:1], logs.append, warnings.append)

    assert got.shape == (4, 1, 128, 128) and again.shape == (1, 1, 128, 128)
    assert fp16.calls == 1 and fallback.calls == 6  # compare one frame, rerun four, then serve the next call
    assert warnings == ["matte: fp16 output had interior dips that fp32 avoided, using fp32"]
    assert mb._FP16_FALLBACKS["portrait.onnx"] == warnings[0]


def test_runtime_health_guard_keeps_fp16_for_the_same_dip_and_bounds_comparisons():
    from rushes.engines import matte_birefnet as mb

    class DippedSession(_ArraySession):
        def run(self, outputs, feeds):  # noqa: ANN001
            self.calls += 1
            x = next(iter(feeds.values()))
            y = np.full((len(x), 1, 128, 128), 8.0, np.float32)
            y[:, :, 48:56, 24:104] = 0.0
            return [y]

    fp16, fp32 = DippedSession(0.0), DippedSession(0.0)
    reloads = []

    def reload_fp16():
        reloads.append(True)
        return fp16

    guarded = mb._GuardedFp16Session(fp16, None, lambda: fp32, None, reload_fp16=reload_fp16)
    logs, warnings = [], []
    x = np.zeros((3, 3, 128, 128), np.float32)
    first = guarded.run_array("x", "y", x, logs.append, warnings.append)
    second = guarded.run_array("x", "y", x, logs.append, warnings.append)

    assert first.shape == second.shape == (3, 1, 128, 128)
    assert fp32.calls == 1 and len(reloads) == 1 and guarded._health_comparisons == 1
    assert warnings == [] and "keeping fp16" in logs[0]


def test_runtime_health_guard_has_a_hard_comparison_cap_for_different_dips():
    from rushes.engines import matte_birefnet as mb

    class VariableDipSession(_ArraySession):
        def run(self, outputs, feeds):  # noqa: ANN001
            self.calls += 1
            x = next(iter(feeds.values()))
            height = int(round(float(x[0, 0, 0, 0])))
            y = np.full((len(x), 1, 128, 128), 8.0, np.float32)
            y[:, :, 32 : 32 + height, 24:104] = -0.4
            return [y]

    fp16, fp32 = VariableDipSession(0.0), VariableDipSession(0.0)
    guarded = mb._GuardedFp16Session(fp16, None, lambda: fp32, None, reload_fp16=lambda: fp16)
    for height in (3, 20, 45, 60):
        x = np.full((1, 3, 128, 128), height, np.float32)
        guarded.run_array("x", "y", x, lambda _s: None)

    assert guarded._health_comparisons == mb.MAX_HEALTH_COMPARISONS == 2
    assert fp32.calls == 2


def test_runtime_health_guard_sends_all_black_fp16_straight_to_fp32():
    from rushes.engines import matte_birefnet as mb

    fp16, fp32 = _ArraySession(-20.0), _ArraySession(8.0)
    guarded = mb._GuardedFp16Session(fp16, None, lambda: fp32, None)
    warnings = []
    got = guarded.run_array("x", "y", np.zeros((2, 3, 2, 2), np.float32), lambda _s: None, warnings.append)

    assert np.all(got == 8.0) and fp32.calls == 2
    assert warnings == ["matte: fp16 output was non-finite or all black, using fp32"]


def test_first_frame_numerics_guard_counts_dips_inside_fp32_subject():
    from rushes.engines import matte_birefnet as mb

    class InteriorSession(_EdgeSession):
        def run(self, outputs, feeds):  # noqa: ANN001
            self.calls += 1
            x = next(iter(feeds.values()))
            y = np.full((len(x), 1, 64, 64), 8.0, np.float32)
            y[:, 0, 30, 30:33] = self.edge
            return [y]

    mb._NUMERIC_CHECKS.clear()
    fp16, reference, fallback = InteriorSession(2.0), InteriorSession(8.0), InteriorSession(8.0)
    key = ("source", "device", "converted-interior", False)
    guarded = mb._GuardedFp16Session(fp16, lambda: reference, lambda: fallback, key)
    logs = []
    guarded.run_array("x", "y", np.zeros((1, 3, 64, 64), np.float32), logs.append)

    assert mb._NUMERIC_CHECKS[key] is False and fallback.calls == 1
    assert "interior dip fraction" in logs[0]


def _tiny_onnx(path):
    onnx = pytest.importorskip("onnx")
    from onnx import TensorProto, helper, numpy_helper

    x = helper.make_tensor_value_info("x", TensorProto.FLOAT, ["n", 2])
    y = helper.make_tensor_value_info("y", TensorProto.FLOAT, ["n", 2])
    weight = numpy_helper.from_array(np.eye(2, dtype=np.float32), "weight")
    graph = helper.make_graph([helper.make_node("MatMul", ["x", "weight"], ["y"])], "tiny", [x], [y], [weight])
    onnx.save_model(helper.make_model(graph), path)
    return onnx


def _broken_converter(model):
    """What onnxconverter-common did to HR-matting: a Cast whose declared output type is not its target type."""
    from onnx import TensorProto, helper

    model.graph.node.insert(0, helper.make_node("Cast", ["x"], ["xh"], to=TensorProto.FLOAT))
    model.graph.value_info.append(helper.make_tensor_value_info("xh", TensorProto.FLOAT16, ["n", 2]))
    for node in model.graph.node:
        if node.op_type == "MatMul":
            node.input[0] = "xh"
    return model


def test_a_converter_whose_graph_does_not_load_is_never_cached_and_the_next_one_is_tried(tmp_path, monkeypatch):
    pytest.importorskip("onnxruntime")
    from rushes.engines import matte_birefnet as mb

    source = tmp_path / "tiny.onnx"
    onnx = _tiny_onnx(source)
    monkeypatch.setattr(mb, "_converter_version", lambda: "test.1")
    calls: list[str] = []

    def converters(_onnx, _float16):
        def broken(m):
            calls.append("broken")
            return _broken_converter(m)

        def fine(m):
            calls.append("fine")
            return m

        yield "broken", broken
        yield "fine", fine

    monkeypatch.setattr(mb, "_fp16_converters", converters)
    # onnxconverter_common may be absent; the build only needs the module handle
    monkeypatch.setitem(__import__("sys").modules, "onnxconverter_common", SimpleNamespace(float16=SimpleNamespace()))
    converted, _ = mb._fp16_model(source)
    assert calls == ["broken", "fine"] and mb._fp16_loads(converted) == ""
    assert onnx.load_model(str(converted))


def test_when_no_converter_loads_nothing_is_cached_and_the_session_falls_back_to_fp32(tmp_path, monkeypatch):
    pytest.importorskip("onnxruntime")
    from rushes.engines import matte_birefnet as mb

    source = tmp_path / "tiny.onnx"
    _tiny_onnx(source)
    monkeypatch.setattr(mb, "_converter_version", lambda: "test.1")
    monkeypatch.setattr(mb, "_fp16_converters", lambda _o, _f: iter([("broken", _broken_converter)]))
    monkeypatch.setitem(__import__("sys").modules, "onnxconverter_common", SimpleNamespace(float16=SimpleNamespace()))
    with pytest.raises(mb.Fp16Invalid):
        mb._fp16_model(source)
    assert not list(tmp_path.glob("*rushes-fp16*.onnx*")) or all(p.suffix == ".lock" for p in tmp_path.glob("*rushes-fp16*"))
    built: list[object] = []
    monkeypatch.setattr(mb, "_effective_precision", lambda *_a, **_k: "fp16")
    monkeypatch.setattr(mb, "_new_session", lambda m, *_a, **_k: built.append(m) or "fp32-session")
    mb._session.cache_clear()
    assert mb._session(str(source), "cuda", 1, "fp16") == "fp32-session"
    assert built == [source]
    assert "fp16 conversion invalid, using fp32" in mb._FP16_FALLBACKS[str(source)]


def test_birefnet_repair_uses_each_frames_picture():
    from rushes.engines.matte_birefnet import birefnet_model

    class Session:
        def get_inputs(self):
            return [SimpleNamespace(name="input", shape=[None, 3, 128, 128])]

        def get_outputs(self):
            return [SimpleNamespace(name="output")]

        def run(self, outputs, inputs):
            logits = np.full((len(inputs["input"]), 1, 128, 128), 12, np.float32)
            logits[:, :, 35:85, 35:85] = -1.5
            return [logits]

    model, _ = birefnet_model(Session())
    shirt = np.zeros((128, 128, 3), np.uint8)
    gap = shirt.copy()
    gap[45:75, 45:75] = [198, 170, 120]
    inputs = [model.pre(frame) for frame in (shirt, gap)]
    assert model.batch is not None
    for results in (model.batch(inputs), [model.run(x) for x in inputs]):
        solid, open_gap = map(model.post, results)
        assert solid[60, 60] == 1
        assert open_gap[60, 60] < 0.2


def test_models_fetch_fp16_builds_the_cuda_copy_once_at_fetch_time(tmp_path, monkeypatch, capsys):
    """Issue 61: `rushes models fetch <birefnet> --fp16` builds the fp16 copy a CUDA run loads, so a fresh GPU worker
    image never spends its first job converting the model."""
    import json

    from rushes import models
    from rushes.cli import main
    from rushes.engines import matte_birefnet as mb

    weights = tmp_path / "birefnet-portrait.onnx"
    weights.write_bytes(b"model")
    built = []
    monkeypatch.setattr(models, "fetch", lambda mid, **kw: weights)
    monkeypatch.setattr(mb, "_fp16_model", lambda path: (built.append(path) or path.with_suffix(".fp16.onnx"), "0" * 64))

    rc = main(["models", "fetch", "birefnet-portrait", "--fp16", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 0 and env["ok"] is True
    assert env["data"] == {"id": "birefnet-portrait", "path": str(weights), "fp16": str(weights.with_suffix(".fp16.onnx"))}
    assert built == [weights]


@pytest.mark.parametrize(
    "argv",
    [["models", "fetch", "mediapipe-face-landmarker", "--fp16"], ["models", "fetch", "--core", "--fp16"]],
)
def test_models_fetch_fp16_refuses_what_has_no_fp16_copy_before_any_download(argv, monkeypatch, capsys):
    import json

    from rushes import models
    from rushes.cli import main

    monkeypatch.setattr(models, "fetch", lambda *a, **kw: pytest.fail("no download for a usage error"))
    monkeypatch.setattr(models, "fetch_core", lambda *a, **kw: pytest.fail("no download for a usage error"))
    rc = main([*argv, "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 2 and env["error"]["kind"] == "usage"


def test_prepare_fp16_is_the_cache_a_cuda_session_loads(tmp_path, monkeypatch):
    onnx = pytest.importorskip("onnx")
    pytest.importorskip("onnxconverter_common")
    from onnx import TensorProto, helper, numpy_helper

    from rushes.engines import matte_birefnet as mb

    x = helper.make_tensor_value_info("x", TensorProto.FLOAT, ["n", 2])
    y = helper.make_tensor_value_info("y", TensorProto.FLOAT, ["n", 2])
    weight = numpy_helper.from_array(np.eye(2, dtype=np.float32), "weight")
    graph = helper.make_graph([helper.make_node("MatMul", ["x", "weight"], ["y"])], "tiny", [x], [y], [weight])
    source = tmp_path / "tiny.onnx"
    onnx.save_model(helper.make_model(graph), source)
    monkeypatch.setattr(mb, "_converter_version", lambda: "test.1")

    prepared = mb.prepare_fp16(source)
    stamp = prepared.stat().st_mtime_ns
    assert prepared.is_file() and mb._fp16_model(source)[0] == prepared
    assert prepared.stat().st_mtime_ns == stamp  # the job-time lookup reuses it, no second conversion


@pytest.mark.parametrize("failure", ["conversion", "numerics"])
def test_birefnet_records_fp32_fallback(tmp_path, monkeypatch, failure):
    from rushes.engines import EngineCtx
    from rushes.engines import matte_birefnet as mb
    from rushes.engines.matte import MatteReq, Model

    records, logs = [], []
    ctx = EngineCtx("cuda", tmp_path, {"model": "portrait", "precision": "fp16"}, logs.append, diagnostics=records.append)
    monkeypatch.setattr(mb, "_model", lambda name: tmp_path / "model.onnx")
    monkeypatch.setattr(mb, "_effective_precision", lambda *args: "fp16")
    monkeypatch.setattr(mb, "_NUMERIC_CHECKS", {})
    monkeypatch.setattr(mb, "_FP16_FALLBACKS", {})
    session = _ArraySession(0.0)
    if failure == "conversion":
        mb._FP16_FALLBACKS[str(tmp_path / "model.onnx")] = "conversion failed"
    else:
        session = mb._GuardedFp16Session(
            _ArraySession(1.0), lambda: _ArraySession(0.0), lambda: _ArraySession(0.0), ("a", "b", "c", False)
        )
    monkeypatch.setattr(mb, "_session", lambda *args: session)
    monkeypatch.setattr(mb, "birefnet_model", lambda *args: (Model(lambda x: x), 1024))

    def run(*args, **kwargs):
        if failure == "numerics":
            session.run_array("x", "y", np.zeros((1, 3, 2, 2), np.float32), logs.append)

    monkeypatch.setattr(mb, "run_matte", run)
    mb.birefnet.fn(MatteReq(tmp_path / "clip", 0, 1, 30), ctx)
    assert records[-1]["ran"]["precision"] == "fp32"
    assert "effective precision on cuda: fp32" in logs


def test_dropping_the_fp16_session_frees_it():
    """ONNX Runtime's input and output objects keep their session alive; the fp32 comparison needs its GPU memory."""
    import gc

    from rushes.engines import matte_birefnet as mb

    class Session(_ArraySession):
        def get_inputs(self):
            return [SimpleNamespace(name="x", shape=[1, 3, 128, 128], session=self)]

        def get_outputs(self):
            return [SimpleNamespace(name="y", shape=[1, 1, 128, 128], session=self)]

    fp16 = Session(0.0)
    alive = weakref.ref(fp16)
    guarded = mb._GuardedFp16Session(fp16, None, lambda: alive() is None, None)
    del fp16
    model, size = mb.birefnet_model(guarded)
    gc.collect()
    assert size == 128 and model.batch is not None and alive() is not None
    assert guarded._fp32_fallback() is True  # the fp32 session is created only after the fp16 one is gone


def test_health_check_measures_only_frames_that_could_fail(monkeypatch):
    from rushes.engines import matte_birefnet as mb

    pytest.importorskip("cv2")
    measured = []
    original = mb.interior_dips
    monkeypatch.setattr(mb, "interior_dips", lambda a, p: measured.append(1) or original(a, p))
    guarded = mb._GuardedFp16Session(None, None, lambda: None, None)
    guarded._health_comparisons = mb.MAX_HEALTH_COMPARISONS  # report only
    x = np.zeros((1, 3, 128, 128), np.float32)
    solid = np.full((1, 1, 128, 128), 8.0, np.float32)
    assert guarded._health_fallback("x", "y", x, solid, print, None) is solid and not measured
    dipped = solid.copy()
    dipped[:, :, 48:56, 24:104] = 0.0
    assert guarded._health_fallback("x", "y", x, dipped, print, None) is dipped and len(measured) == 1


def test_gpu_memory_is_kept_between_the_calls_of_one_job(monkeypatch):
    from rushes import hardware

    class Session:
        def run(self, outputs, feeds, options=None):  # noqa: ANN001
            return options

    monkeypatch.setattr(hardware._ArenaShrinkSession, "_options", lambda self: "shrink")
    sess = hardware._ArenaShrinkSession(Session())
    assert sess.run(None, {}) == "shrink"
    sess.hold_arena(True)
    assert sess.run(None, {}) is None
    sess.hold_arena(False)
    assert sess.run(None, {}) == "shrink"


def test_fp16_uses_the_native_operators_first_and_the_export_when_they_do_not_load(tmp_path, monkeypatch):
    pytest.importorskip("onnxruntime")
    from rushes.engines import birefnet_graph
    from rushes.engines import matte_birefnet as mb

    source = tmp_path / "tiny.onnx"
    onnx = _tiny_onnx(source)
    monkeypatch.setattr(mb, "_fp16_converters", lambda _o, _f: iter([("fine", lambda m: m)]))
    seen = []
    monkeypatch.setattr(birefnet_graph, "native_form", lambda m: seen.append("native") or _broken_converter(m))
    mb._build_valid_fp16(source, tmp_path / "a.onnx", onnx, None)
    assert not seen and (tmp_path / "a.onnx").exists()
    mb._build_valid_fp16(source, tmp_path / "b.onnx", onnx, None, native=True)
    assert seen == ["native"] and mb._fp16_loads(tmp_path / "b.onnx") == ""


def test_the_fp16_recipe_names_native_operators(monkeypatch):
    from rushes.engines import matte_birefnet as mb

    ort = pytest.importorskip("onnxruntime")
    monkeypatch.setattr(mb, "_converter_version", lambda: "1.16.0")
    monkeypatch.setattr(ort, "__version__", "1.24.4")
    old = mb._precision_material("fp16", "cuda")
    monkeypatch.setattr(ort, "__version__", "1.32.0")
    assert mb._precision_material("fp16", "cuda") != old and mb._fp16_recipe_version() == "1.16.0+native"
    monkeypatch.setattr(mb, "_converter_version", lambda: "")
    assert mb._fp16_recipe_version() == ""


@pytest.mark.parametrize("message", ["BFCArena: Available memory of 1 is smaller than requested bytes of 2", "bad model"])
def test_a_comparison_that_does_not_fit_the_gpu_keeps_fp16(message):
    from rushes.engines import matte_birefnet as mb

    class Dipped(_ArraySession):
        def run(self, outputs, feeds):  # noqa: ANN001
            self.calls += 1
            y = np.full((1, 1, 128, 128), 8.0, np.float32)
            y[:, :, 48:56, 24:104] = 0.0
            return [y]

    class Full(_ArraySession):
        def run(self, outputs, feeds):  # noqa: ANN001
            self.calls += 1
            raise RuntimeError(message)

    fp16, logs, sessions, alive_at_reload = Dipped(0.0), [], [], []

    def fallback():
        fp32 = Full(0.0)
        sessions.append(weakref.ref(fp32))
        return fp32

    def reload_fp16():
        alive_at_reload.append(sessions[0]() is not None)
        return fp16

    guarded = mb._GuardedFp16Session(fp16, None, fallback, None, reload_fp16=reload_fp16)
    x = np.zeros((1, 3, 128, 128), np.float32)
    if message == "bad model":  # any other failure is still an error
        with pytest.raises(RuntimeError, match="bad model"):
            guarded.run_array("x", "y", x, logs.append)
        return
    for _ in range(3):
        assert guarded.run_array("x", "y", x, logs.append).shape == (1, 1, 128, 128)
    assert len(sessions) == 1 and fp16.calls == 3 and guarded._fp32 is None
    assert alive_at_reload == [False]  # its memory is free before fp16 is loaded again
    assert len(logs) == 1 and "no GPU memory to compare" in logs[0]


class _FrameSession(_ArraySession):
    """Logits per frame from the frame's first input value: 0 = nobody (black), 1 = a person."""

    def __init__(self, black: float, person: float):
        super().__init__(person)
        self.black = black

    def run(self, outputs, feeds):  # noqa: ANN001
        self.calls += 1
        x = next(iter(feeds.values()))
        return [np.stack([np.full((1, 2, 2), self.value if f[0, 0, 0] else self.black, np.float32) for f in x])]


def _frames(*person: int):
    return np.stack([np.full((3, 2, 2), p, np.float32) for p in person])


def test_an_empty_frame_that_fp32_also_sees_empty_keeps_fp16():
    from rushes.engines import matte_birefnet as mb

    mb._FP16_FALLBACKS.clear()
    fp16, fp32 = _FrameSession(-20.0, 8.0), _FrameSession(-20.0, 8.0)
    reloads = []
    guarded = mb._GuardedFp16Session(fp16, None, lambda: fp32, None, "m.onnx", lambda: reloads.append(1) or fp16)
    warnings: list[str] = []

    got = guarded.run_array("x", "y", _frames(0, 0), lambda _s: None, warnings.append)

    assert np.all(got == -20.0) and fp32.calls == 1 and reloads == [1]
    assert guarded._fp16 is fp16 and warnings == [] and mb._FP16_FALLBACKS == {}


def test_empty_frames_are_compared_with_fp32_only_a_few_times():
    from rushes.engines import matte_birefnet as mb

    fp16, fp32 = _FrameSession(-20.0, 8.0), _FrameSession(-20.0, 8.0)
    guarded = mb._GuardedFp16Session(fp16, None, lambda: fp32, None, reload_fp16=lambda: fp16)

    for _ in range(10):
        guarded.run_array("x", "y", _frames(0), lambda _s: None)

    assert fp32.calls == mb.MAX_HEALTH_COMPARISONS and guarded._fp16 is fp16


def test_an_empty_frame_that_cannot_be_checked_on_a_full_gpu_keeps_fp16():
    from rushes.engines import matte_birefnet as mb

    class Full(_FrameSession):
        def run(self, outputs, feeds):  # noqa: ANN001
            self.calls += 1
            raise RuntimeError("BFCArena: Available memory of 1 is smaller than requested bytes of 2")

    fp16, fp32, logs = _FrameSession(-20.0, 8.0), Full(0.0, 0.0), []
    guarded = mb._GuardedFp16Session(fp16, None, lambda: fp32, None, reload_fp16=lambda: fp16)

    for _ in range(3):
        assert np.all(guarded.run_array("x", "y", _frames(0), logs.append) == -20.0)

    assert fp32.calls == 1 and guarded._fp16 is fp16 and guarded._fp32 is None
    assert len(logs) == 1 and "no GPU memory" in logs[0]


def test_non_finite_output_after_an_empty_frame_still_switches():
    from rushes.engines import matte_birefnet as mb

    class Broken(_FrameSession):
        def run(self, outputs, feeds):  # noqa: ANN001
            got = super().run(outputs, feeds)[0]
            got[-1] = np.nan
            return [got]

    fp16, fp32 = Broken(-20.0, 8.0), _FrameSession(-20.0, 8.0)
    guarded = mb._GuardedFp16Session(fp16, None, lambda: fp32, None, reload_fp16=lambda: fp16)
    warnings: list[str] = []

    got = guarded.run_array("x", "y", _frames(0, 1), lambda _s: None, warnings.append)

    assert got[1].max() == 8.0 and guarded._fp16 is None and len(warnings) == 1
