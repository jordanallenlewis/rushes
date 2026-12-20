"""Sample the edit by shot and rank real pictures without portrait measurements."""

from __future__ import annotations

import numpy as np
from PIL import Image


def phash(image: Image.Image) -> int:
    gray = np.asarray(image.convert("L").resize((9, 8), Image.Resampling.LANCZOS), np.int16)
    return int("".join("1" if value else "0" for value in (gray[:, 1:] > gray[:, :-1]).ravel()), 2)


def samples(
    windows: list[tuple[float, float]],
    moments: list[tuple[float, float]],
    excluded: list[tuple[float, float]],
    budget: int,
    offset: float,
) -> dict[float, tuple[int, float]]:
    """Rush time -> (shot, story weight). Keep even short shots and include named moments exactly."""
    result = {}
    for shot, (start, end) in enumerate(windows):
        margin = min(0.25, (end - start) / 4)
        lo, hi = start + margin, end - margin
        if hi < lo:
            continue
        count = max(1, min(round((end - start) * 5) + 1, budget // len(windows)))
        times = list(np.linspace(lo, hi, count)) if count > 1 else [(lo + hi) / 2]
        times.extend((max(a, lo) + min(b, hi)) / 2 for a, b in moments if a <= hi and b >= lo)
        for value in times:
            t = round(float(value) + offset, 3)
            take = t - offset
            if t < 0 or any(a - 0.2 <= take <= b + 0.2 for a, b in excluded):
                continue
            distance = min((max(a - take, take - b, 0) for a, b in moments), default=2)
            result[t] = (shot, max(0.0, 1 - distance / 1.5))
    return result


def picture(rgb: np.ndarray, quality: dict, position: str) -> tuple[dict, np.ndarray]:
    """Score detail, tonal range and how concentrated the detail is outside the headline."""
    image = Image.fromarray(rgb)
    gray = np.asarray(image.convert("L").resize((160, 90)), np.float32)
    clipped = float(((gray < 12) | (gray > 245)).mean())
    contrast = min(1.0, float(gray.std()) / 65)
    # A vivid focal patch matters even on a largely neutral background.
    chroma = np.ptp(rgb, axis=2).astype(np.float32)
    colour = min(1.0, float(np.sqrt(np.mean(chroma**2))) / 80)
    edges = np.hypot(*np.gradient(gray))
    tiles = edges.reshape(6, 15, 8, 20).mean(axis=(1, 3))
    detail = float(tiles.mean())
    subject = min(1.0, float(tiles.max()) / (detail + 1) / 4) * min(1.0, detail / 5)
    # Keep the headline off vivid highlights, even when their interiors have few edges.
    small = np.asarray(image.resize((160, 90)), np.float32)
    vivid = np.ptp(small, axis=2) * small.max(axis=2) / 255
    busy = tiles + vivid.reshape(6, 15, 8, 20).mean(axis=(1, 3)) / 4
    regions = {"top": busy[:2], "bottom": busy[-2:], "left": busy[:, :4], "right": busy[:, 4:]}
    costs = {side: float(region.mean()) for side, region in regions.items()}
    if position not in costs:
        sides = ("left", "right") if position == "side" else ("top", "bottom")
        position = min(sides, key=costs.__getitem__)
    cost = costs[position]
    room = 1 / (1 + cost / 8)
    exposure = (1 - clipped) ** 2 * (0.5 + 0.5 * quality["exposure"])
    total = (
        quality["motion_clarity"]
        * exposure
        * (0.32 * colour + 0.28 * contrast + 0.24 * subject + 0.16 * room)
        * min(1.0, detail / 3)
    )
    metrics = dict(
        headline_position=position,
        sharpness=quality["sharpness"],
        motion_clarity=quality["motion_clarity"],
        exposure=exposure,
        colour=colour,
        contrast=contrast,
        subject=subject,
        headline_room=room,
        total=total,
    )
    return metrics, np.asarray(image.resize((24, 14)), np.float32)


def distinct(rows: list[dict], previews: dict[float, np.ndarray], n: int, minimum: int) -> list[dict]:
    """Prefer new views from different shots, then allow a second view within a shot."""
    # During a dissolve the middle picture closely approximates a blend of two different views.
    for left, row, right in zip(rows, rows[1:], rows[2:], strict=False):
        if left["shot"] == right["shot"] and right["t"] - left["t"] <= 2:
            a, b, c = (previews[r["t"]] for r in (left, row, right))
            delta = c - a
            mix = float(((b - a) * delta).mean() / max(1, float((delta**2).mean())))
            if 0.15 < mix < 0.85 and (delta**2).mean() > 400 and ((b - a - mix * delta) ** 2).mean() < 0.04 * (delta**2).mean():
                row["transition"] = True
                row["total"] *= 0.1
    usable = [row for row in rows if not row.get("transition") and row["total"] > 0]
    ranked = sorted(usable or rows, key=lambda r: -r["total"])
    # Horizontal differences alone miss changes along the vertical axis (e.g. a moved horizon).
    hashes = {}
    for t, rgb in previews.items():
        image = Image.fromarray(rgb.astype(np.uint8))
        hashes[t] = (phash(image), phash(image.transpose(Image.Transpose.TRANSPOSE)))

    selected: list[dict] = []
    for first in (True, False):
        for row in ranked:
            if first and any(old["shot"] == row["shot"] for old in selected):
                continue
            if any(
                max((a ^ b).bit_count() for a, b in zip(hashes[row["t"]], hashes[old["t"]], strict=True)) < minimum
                or np.mean(np.abs(previews[row["t"]] - previews[old["t"]])) < 14
                for old in selected
            ):
                continue
            selected.append(row)
            if len(selected) == n:
                return selected
    return selected
