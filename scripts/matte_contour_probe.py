#!/usr/bin/env python3
"""Compare BiRefNet precision, batch-shape and TF32 combinations for interior alpha contours."""

from __future__ import annotations

import argparse
import gc
import os
from pathlib import Path

import numpy as np
from PIL import Image

from rushes.engines import matte_birefnet as mb
from rushes.picture.alpha_health import DIP_FRACTION_LIMIT, interior_dips


def _copies(rgb: np.ndarray) -> list[np.ndarray]:
    flipped = rgb[:, ::-1].copy()
    right = np.empty_like(rgb)
    right[:, :8] = rgb[:, :1]
    right[:, 8:] = rgb[:, :-8]
    down = np.empty_like(rgb)
    down[:8] = rgb[:1]
    down[8:] = rgb[:-8]
    return [rgb, flipped, right, down]


def _run(session, images: list[np.ndarray]) -> list[np.ndarray]:  # noqa: ANN001
    model, _ = mb.birefnet_model(session, images[0].shape[0])
    xs = [model.pre(image) for image in images]
    raw = model.batch(xs) if len(xs) > 1 else [model.run(xs[0])]
    return [model.post(np.asarray(item)) for item in raw]


def _session(source: Path, precision: str, backend: str, tf32: bool):  # noqa: ANN202
    os.environ["RUSHES_CUDA_TF32"] = "1" if tf32 else "0"
    model = source if precision == "fp32" else mb._fp16_model(source)[0]
    return mb._new_session(model, source, backend, 1, "exhaustive", False)


def main() -> int:
    try:  # the CUDA provider needs the CUDA/cuDNN DLLs loaded first on Windows
        import onnxruntime as ort

        getattr(ort, "preload_dlls", lambda: None)()
    except ImportError:
        pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--image", type=Path, required=True)
    ap.add_argument("--model", choices=tuple(mb.MODELS), required=True)
    ap.add_argument("--backend", choices=("cuda", "cpu"), required=True)
    ap.add_argument("--limit", type=float, default=DIP_FRACTION_LIMIT)
    args = ap.parse_args()

    source = mb._model(args.model)
    size = mb.INPUT_SIZE[args.model]
    base = np.asarray(Image.open(args.image).convert("RGB").resize((size, size), Image.Resampling.BILINEAR))
    variants = _copies(base)

    cpu = _session(source, "fp32", "cpu", False)
    references = _run(cpu, variants)
    del cpu
    gc.collect()

    rows = []
    batches = (("one", [variants[0]], [references[0]]), ("repeat", [variants[0]] * 4, [references[0]] * 4),
               ("varied", variants, references))  # fmt: skip
    tf32_values = (False, True) if args.backend == "cuda" else (False,)
    for precision in ("fp32", "fp16"):
        for batch_name, images, refs in batches:
            for tf32 in tf32_values:
                session = _session(source, precision, args.backend, tf32)
                alphas = _run(session, images)
                del session
                gc.collect()
                health = [interior_dips(alpha) for alpha in alphas]
                worst = max(health, key=lambda item: float(item["dip_fraction"]))
                diff = max(float(np.max(np.abs(alpha - ref), initial=0.0)) for alpha, ref in zip(alphas, refs, strict=True))
                rows.append((precision, batch_name, "on" if tf32 else "off", worst, diff))

    print(f"{'precision':9} {'batch':8} {'tf32':5} {'dip_fraction':>14} {'dip_pixels':>11} {'max_abs_diff':>13}")
    print("-" * 68)
    for precision, batch_name, tf32, health, diff in rows:
        print(f"{precision:9} {batch_name:8} {tf32:5} {health['dip_fraction']:14.7f} {health['dip_pixels']:11d} {diff:13.7f}")
    return int(any(p == "fp16" and float(h["dip_fraction"]) > args.limit for p, _, _, h, _ in rows))


if __name__ == "__main__":
    raise SystemExit(main())
