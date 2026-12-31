"""The native forms of BiRefNet's spelled-out operators compute the same picture, and anything unexpected is left alone."""

from __future__ import annotations

import numpy as np
import pytest

from rushes.engines.birefnet_graph import NATIVE_OPSET, native_form, native_supported, webgpu_form

onnx = pytest.importorskip("onnx")
ort = pytest.importorskip("onnxruntime")
needs_native = pytest.mark.skipif(not native_supported(ort.__version__), reason="this onnxruntime has no DeformConv")
SIDE, TILES = 16, 4


def _model(kernel: int, *, factor: float = 2.0, axis: int = 0):
    """A graph with the names and shapes of the export: a deformable convolution whose spelled-out sampling is cut short
    (only its ends are read), and the picture cut into tiles one split and unsqueeze at a time."""
    from onnx import TensorProto, helper, numpy_helper

    rng = np.random.default_rng(kernel)
    p = "/decoder/block/aspp1/atrous_conv/"
    tensors = {
        "wo": rng.normal(0, 0.4, (2 * kernel**2, 3, kernel, kernel)),
        "wm": rng.normal(0, 0.4, (kernel**2, 3, kernel, kernel)),
        "w": rng.normal(0, 1, (5, 3, kernel, kernel)),
        "b": rng.normal(0, 1, 5),
        "two": np.array(factor),
    }
    init = [numpy_helper.from_array(v.astype(np.float32), k) for k, v in tensors.items()]
    init += [numpy_helper.from_array(np.array(v, np.int64), k) for k, v in
             {"parts": [SIDE // TILES] * TILES, "front": [axis], "flat": [3, SIDE, SIDE]}.items()]  # fmt: skip
    same = {"kernel_shape": [kernel] * 2, "pads": [kernel // 2] * 4, "strides": [1, 1]}
    node = helper.make_node
    nodes = [
        node("Conv", ["x", "wo"], ["offset"], name=p + "offset_conv/Conv", **same),
        node("Conv", ["x", "wm"], ["modulator"], name=p + "modulator_conv/Conv", **same),
        node("Sigmoid", ["modulator"], ["sig"], name=p + "Sigmoid"),
        node("Mul", ["two", "sig"], ["mask"], name=p + "Mul"),
        node("Conv", ["x", "w", "b"], ["y"], name=p + "Conv", **same),
        node("Reshape", ["x", "flat"], ["image"], name="/decoder/Reshape"),
        node("Split", ["image", "parts"], [f"c{i}" for i in range(TILES)], axis=-1, name="/decoder/Split"),
    ]
    for i in range(TILES):
        nodes.append(node("Split", [f"c{i}", "parts"], [f"t{i}_{j}" for j in range(TILES)], axis=-2, name=f"/s{i}"))
    names = [f"t{i}_{j}" for i in range(TILES) for j in range(TILES)]
    nodes += [node("Unsqueeze", [n, "front"], [n + "u"], name=f"/u{n}") for n in names]
    nodes.append(node("Concat", [n + "u" for n in names], ["tiles"], axis=1, name="/decoder/Concat"))
    info = helper.make_tensor_value_info
    shapes = {"y": 5, "tiles": 3 * TILES**2, "offset": 2 * kernel**2, "mask": kernel**2}
    outs = [info(n, TensorProto.FLOAT, [1, c, *[SIDE // TILES if n == "tiles" else SIDE] * 2]) for n, c in shapes.items()]
    graph = helper.make_graph(nodes, "g", [info("x", TensorProto.FLOAT, [1, 3, SIDE, SIDE])], outs, init)
    return helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=8), tensors


def _run(model, x: np.ndarray) -> list[np.ndarray]:
    return ort.InferenceSession(model.SerializeToString(), providers=["CPUExecutionProvider"]).run(None, {"x": x})


def _reference(x, offset, mask, w, b):  # noqa: ANN001
    """Modulated deformable convolution by its definition: bilinear samples, zero outside the picture."""
    k = w.shape[-1]
    _, h, wd = x.shape

    def at(yy: int, xx: int) -> np.ndarray:
        return x[:, yy, xx] if 0 <= yy < h and 0 <= xx < wd else np.zeros(len(x))

    out = np.zeros((len(w), h, wd))
    for i in range(h):
        for j in range(wd):
            for q in range(k * k):
                py = i + q // k - k // 2 + offset[2 * q, i, j]
                px = j + q % k - k // 2 + offset[2 * q + 1, i, j]
                fy, fx = int(np.floor(py)), int(np.floor(px))
                dy, dx = py - fy, px - fx
                s = (at(fy, fx) * (1 - dy) * (1 - dx) + at(fy, fx + 1) * (1 - dy) * dx
                     + at(fy + 1, fx) * dy * (1 - dx) + at(fy + 1, fx + 1) * dy * dx)  # fmt: skip
                out[:, i, j] += w[:, :, q // k, q % k] @ s * mask[q, i, j]
    return out + b[:, None, None]


@needs_native
@pytest.mark.parametrize("kernel", [1, 3, 7])
def test_native_form_matches_the_definition_and_the_tiles(kernel):
    model, t = _model(kernel)
    x = np.random.default_rng(9).normal(size=(1, 3, SIDE, SIDE)).astype(np.float32)
    _, tiles, offset, mask = _run(model, x)
    new = native_form(model)
    assert new is not None and new.opset_import[0].version == NATIVE_OPSET
    ops = [n.op_type for n in new.graph.node]
    assert ops.count("DeformConv") == 1 and ops.count("Conv") == 2 and not {"Split", "Unsqueeze", "Concat"} & set(ops)
    y, new_tiles, *_ = _run(new, x)
    assert np.array_equal(new_tiles, tiles)
    want = _reference(x[0].astype(np.float64), offset[0], mask[0], t["w"], t["b"])
    assert np.abs(y[0] - want).max() < 1e-3


def test_an_unexpected_deformable_convolution_is_left_alone():
    model, _ = _model(3, factor=1.0)
    assert native_form(model) is None


@needs_native
def test_unexpected_tiles_are_left_alone():
    model, _ = _model(3)
    first = next(n for n in model.graph.node if n.op_type == "Concat")
    first.input[0], first.input[1] = first.input[1], first.input[0]  # another order than the plain one
    x = np.random.default_rng(9).normal(size=(1, 3, SIDE, SIDE)).astype(np.float32)
    want = _run(model, x)[1]
    new = native_form(model)
    assert new is not None and "Concat" in [n.op_type for n in new.graph.node]
    assert np.array_equal(_run(new, x)[1], want)


@pytest.mark.parametrize(
    ("version", "native"), [("1.24.4", False), ("1.25.0", True), ("1.32.0", True), ("2.0.0", True), ("dev", False)]
)
def test_native_operators_need_a_recent_onnxruntime(version, native):
    assert native_supported(version) is native


def test_the_webgpu_form_gives_the_same_result_without_a_long_split_or_a_sum(tmp_path):
    from onnx import helper

    model, _ = _model(3)
    out = model.graph.output[0].name
    last = next(n for n in model.graph.node if out in n.output)
    last.output[0] = "before"
    model.graph.node.append(helper.make_node("Sum", ["before", "before", "before"], [out], name="total"))
    path = tmp_path / "model.onnx"
    onnx.save_model(model, str(path))
    new = onnx.load_model_from_string(webgpu_form(path))
    assert not {"Sum", "Split", "Unsqueeze"} & {n.op_type for n in new.graph.node}
    x = np.random.default_rng(9).normal(size=(1, 3, SIDE, SIDE)).astype(np.float32)
    for was, now in zip(_run(model, x), _run(new, x), strict=True):
        assert np.allclose(was, now, atol=1e-6)
