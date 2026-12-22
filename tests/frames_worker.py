"""A real skin/bokeh worker process for the tests, on a machine without a GPU: PyTorch's CPU stands in for the GPU.

    python -m tests.frames_worker serve --port N --token-file F --root DIR --engines skin/torch,bokeh/torch

The worker offers the ``cuda`` backend and runs it on ``torch.device("cpu")`` (the same torch code path a GPU runs), and
skin's face models are the tests' fake landmarker (`tests.test_skin.FakeLandmarker`). Everything else is
`rushes.worker` as a user starts it: its own process, HTTP on loopback, its own blob store.
"""

from __future__ import annotations

import os
import sys


def main(argv: list[str]) -> int:
    import torch

    import rushes.picture.bokeh_torch as bt
    from rushes import worker
    from rushes.engines import builtin_ports, frames
    from rushes.stages import skin

    from . import test_skin as ts

    os.environ["RUSHES_WORKER_ISOLATE"] = "0"  # the jobs run in this process, with the stand-ins above
    builtin_ports()
    cpu = torch.device("cpu")
    for eng in (frames.skin_piece, frames.bokeh_piece):
        eng._probe = lambda b: b in ("cuda", "cpu")
    skin.skin_device = lambda *a: (cpu, "torch:cpu")
    bt.torch_device = lambda *a: cpu
    skin.open_models = lambda ctx: (ts.FakeLandmarker, None, {"landmarker": "fake", "segmenter": None})
    return worker.main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
