"""Faster, value-preserving forms of two parts of a BiRefNet ONNX export, for the fp16 copy CUDA runs load.

The exports are opset 17, which has no deformable convolution, and spell some steps out one tile at a time:

- each of the 20 deformable convolutions of the decoder is about sixty small nodes (four gathered corners, their weights
  and masks). ONNX Runtime 1.25 and later runs ``DeformConv`` (opset 22) on CUDA as one node;
- the decoder cuts the picture into up to 1024 patches with one split, unsqueeze and concat input each. A reshape, a
  transpose and a reshape give the same tensor.

Measured with the portrait model on an RTX 5080: 177 to 115 ms a frame in fp16, and the mean difference from fp32 falls
about 19 times, since the replaced nodes rounded at every step. Everything is checked before it is replaced; a part that
does not look exactly as expected stays as it is.
"""

from __future__ import annotations

import collections

import numpy as np

NATIVE_OPSET = 22  # the first with DeformConv kernels in ONNX Runtime
NATIVE_ORT = (1, 25)  # the first release whose CUDA provider has them
_MIN_PATCHES = 16


def native_supported(version: str) -> bool:
    """Whether this onnxruntime release runs ``DeformConv`` on CUDA."""
    try:
        return tuple(int(p) for p in version.split(".")[:2]) >= NATIVE_ORT
    except ValueError:
        return False


class _Graph:
    """The lookups both rewrites need."""

    def __init__(self, graph) -> None:  # noqa: ANN001 - onnx.GraphProto
        self.nodes = list(graph.node)
        self.producer = {o: n for n in self.nodes for o in n.output}
        self.readers = collections.defaultdict(list)
        for n in self.nodes:
            for i in n.input:
                self.readers[i].append(n)
        self._initializers = {i.name: i for i in graph.initializer}

    def constant(self, name: str) -> np.ndarray | None:
        from onnx import numpy_helper  # noqa: PLC0415 - optional matte dependency

        if name in self._initializers:
            return numpy_helper.to_array(self._initializers[name])
        node = self.producer.get(name)
        if node is None:
            return None
        if node.op_type == "Identity":
            return self.constant(node.input[0])
        value = self.attribute(node, "value") if node.op_type == "Constant" else None
        return None if value is None else numpy_helper.to_array(value)

    @staticmethod
    def attribute(node, name: str, default: object = None):  # noqa: ANN001, ANN205
        from onnx import helper  # noqa: PLC0415 - optional matte dependency

        return next((helper.get_attribute_value(a) for a in node.attribute if a.name == name), default)


def _deformable(g: _Graph) -> dict[int, list]:
    """``id(last node) -> [DeformConv]`` for every spelled-out deformable convolution (``.../atrous_conv/...``)."""
    from onnx import helper  # noqa: PLC0415 - optional matte dependency

    groups: dict[str, list] = collections.defaultdict(list)
    for n in g.nodes:
        head, mark, _ = n.name.partition("/atrous_conv/")
        if mark and n.op_type == "Conv":
            groups[head + mark].append(n)
    out: dict[int, list] = {}
    for prefix, convs in groups.items():
        offset = [n for n in convs if "/offset_conv/" in n.name]
        mask = [n for n in convs if "/modulator_conv/" in n.name]
        last = [n for n in convs if "/offset_conv/" not in n.name and "/modulator_conv/" not in n.name]
        if not len(offset) == len(mask) == len(last) == 1:
            continue
        kernel = list(g.attribute(offset[0], "kernel_shape", []))
        weight = g.constant(last[0].input[1])
        pads = [k // 2 for k in kernel] * 2
        plain = (
            weight is not None
            and list(weight.shape[2:]) == kernel
            and offset[0].input[0] == mask[0].input[0]
            and list(g.attribute(offset[0], "pads", [])) == pads
            and list(g.attribute(offset[0], "strides", [1, 1])) == [1, 1]
            and g.attribute(last[0], "group", 1) == 1
        )
        # the mask is 2 * sigmoid(modulator)
        sigmoid = [n for n in g.readers[mask[0].output[0]] if n.op_type == "Sigmoid"]
        scaled = [n for n in g.readers[sigmoid[0].output[0]] if n.op_type == "Mul"] if len(sigmoid) == 1 else []
        if not plain or len(scaled) != 1:
            continue
        factor = g.constant(next((i for i in scaled[0].input if i != sigmoid[0].output[0]), ""))
        if factor is None or factor.size != 1 or float(factor.reshape(-1)[0]) != 2.0:
            continue
        bias = last[0].input[2] if len(last[0].input) > 2 else ""
        out[id(last[0])] = [
            helper.make_node(
                "DeformConv",
                [offset[0].input[0], last[0].input[1], offset[0].output[0], bias, scaled[0].output[0]],
                list(last[0].output),
                name=prefix + "DeformConv",
                kernel_shape=kernel,
                pads=pads,
                strides=[1, 1],
                dilations=[1, 1],
                group=1,
                offset_group=1,
            )
        ]
    return out


def _patches(g: _Graph) -> tuple[dict[int, list], list]:
    """``id(Concat) -> [Reshape, Transpose, Reshape]`` for every picture cut into n x n patches, and their constants."""
    from onnx import helper, numpy_helper  # noqa: PLC0415 - optional matte dependency

    out: dict[int, list] = {}
    constants: list = []

    def even(node) -> int:  # noqa: ANN001 - the size of equal parts, else 0
        sizes = g.constant(node.input[1]) if len(node.input) > 1 else None
        same = sizes is not None and len(sizes) == len(node.output) and len(set(sizes.tolist())) == 1
        return int(sizes[0]) if same else 0

    def is_split(node, axes: tuple[int, int]) -> bool:  # noqa: ANN001
        return node is not None and node.op_type == "Split" and g.attribute(node, "axis", 0) in axes

    for concat in g.nodes:
        n = round(len(concat.input) ** 0.5)
        if concat.op_type != "Concat" or len(concat.input) < _MIN_PATCHES or n * n != len(concat.input):
            continue
        lifted = [g.producer.get(i) for i in concat.input]
        if g.attribute(concat, "axis") != 1 or any(u is None or u.op_type != "Unsqueeze" or len(u.input) < 2 for u in lifted):
            continue
        axes = [g.constant(u.input[1]) for u in lifted]
        if any(a is None or a.tolist() != [0] for a in axes):
            continue
        columns = [g.producer.get(u.input[0]) for u in lifted[::n]]
        if not all(is_split(c, (-2, 1)) for c in columns):
            continue
        whole = g.producer.get(columns[0].input[0])
        if not is_split(whole, (-1, 2)) or list(whole.output) != [c.input[0] for c in columns]:
            continue
        if [u.input[0] for u in lifted] != [o for c in columns for o in c.output]:
            continue
        side = {even(s) for s in (whole, *columns)}
        if len(side) != 1 or not (size := side.pop()):
            continue
        base = f"/rushes{concat.name}"
        # (C, H, W) -> (C, row, size, column, size) -> (column, row, C, size, size) -> (1, n * n * C, size, size)
        cut = numpy_helper.from_array(np.array([-1, n, size, n, size], np.int64), f"{base}/cut")
        join = numpy_helper.from_array(np.array([1, -1, size, size], np.int64), f"{base}/join")
        constants += [cut, join]
        out[id(concat)] = [
            helper.make_node("Reshape", [whole.input[0], cut.name], [f"{base}/tiles"], name=f"{base}/Reshape"),
            helper.make_node("Transpose", [f"{base}/tiles"], [f"{base}/order"], name=f"{base}/Transpose", perm=[3, 1, 0, 2, 4]),
            helper.make_node("Reshape", [f"{base}/order", join.name], list(concat.output), name=f"{base}/Reshape_1"),
        ]
    return out, constants


def _chained_sums(g: _Graph) -> dict[int, list]:
    """``id(Sum) -> [Add, ...]``: WebGPU has no ``Sum``, so each of them would go to the processor and back."""
    from onnx import helper  # noqa: PLC0415 - optional matte dependency

    out: dict[int, list] = {}
    for n in g.nodes:
        if n.op_type != "Sum" or len(n.input) < 2:
            continue
        chain, so_far = [], n.input[0]
        for k, term in enumerate(n.input[1:], 1):
            to = n.output[0] if k == len(n.input) - 1 else f"/rushes/{n.output[0]}/{k}"
            chain.append(helper.make_node("Add", [so_far, term], [to], name=f"/rushes/{n.name or n.output[0]}/Add_{k}"))
            so_far = to
        out[id(n)] = chain
    return out


def _replace(model, g: _Graph, replaced: dict[int, list], constants: list) -> None:  # noqa: ANN001
    """Put the new nodes where the old ones were, and drop what only those read."""
    import onnx  # noqa: PLC0415 - optional matte dependency

    graph = model.graph
    nodes = [new for n in g.nodes for new in replaced.get(id(n), [n])]
    live = {o.name for o in graph.output}
    kept = []
    for n in reversed(nodes):
        if any(o in live for o in n.output):
            kept.append(onnx.NodeProto.FromString(n.SerializeToString()))
            live.update(i for i in n.input if i)
    tensors = [onnx.TensorProto.FromString(i.SerializeToString()) for i in (*graph.initializer, *constants) if i.name in live]
    del graph.node[:], graph.initializer[:], graph.value_info[:]
    graph.node.extend(reversed(kept))
    graph.initializer.extend(tensors)


def webgpu_form(path) -> bytes:  # noqa: ANN001 - a path
    """The export at ``path`` as WebGPU can run it: the patches are not one split and concat of up to 1024 parts, which is more
    than a graphics card binds at once, and every step stays on the card. The values are the same."""
    import onnx  # noqa: PLC0415 - optional matte dependency

    model = onnx.load_model(str(path))
    g = _Graph(model.graph)
    patches, constants = _patches(g)
    _replace(model, g, patches | _chained_sums(g), constants)
    onnx.checker.check_model(model)
    return model.SerializeToString()


def native_form(model):  # noqa: ANN001, ANN201 - onnx.ModelProto
    """``model`` (an ``onnx.ModelProto``, changed in place) with both rewrites at opset `NATIVE_OPSET`, or None when no
    deformable convolution was recognised or the result is not a valid model at that opset."""
    import onnx  # noqa: PLC0415 - optional matte dependency

    g = _Graph(model.graph)
    replaced = _deformable(g)
    if not replaced:
        return None
    patches, constants = _patches(g)
    replaced |= patches
    _replace(model, g, replaced, constants)
    for o in model.opset_import:
        if o.domain in ("", "ai.onnx"):
            o.version = max(o.version, NATIVE_OPSET)
    model.ir_version = max(model.ir_version, 10)
    try:
        onnx.checker.check_model(model)  # an operator whose form changed since the export's opset is refused here
    except Exception:  # noqa: BLE001 - any refusal means: keep the export as it is
        return None
    return model
