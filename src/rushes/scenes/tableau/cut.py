"""A made picture off its flat ground: exact, because the ground's colour is known."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

FLAT = 9.0  # how much the ground may vary (of 255) to count as flat
NEAR, FAR = 14.0, 52.0  # distance from the ground's colour: nothing of the picture, all of it
SPECK = 0.0006  # of the picture: smaller pieces are crumbs


class BadPicture(Exception):
    """A made picture that breaks a rule; the reason is in plain words."""


@dataclass
class Cutout:
    """Premultiplied RGBA, 0 to 1, trimmed to the picture."""

    rgba: np.ndarray

    @property
    def shape(self) -> tuple[float, float]:
        return self.rgba.shape[1], self.rgba.shape[0]


def ground_of(rgb: np.ndarray) -> np.ndarray:
    """The flat colour round the picture; raises when the edge is not flat or the picture touches it."""
    m = max(4, min(rgb.shape[:2]) // 100)
    edge = np.concatenate(
        [rgb[:m].reshape(-1, 3), rgb[-m:].reshape(-1, 3), rgb[:, :m].reshape(-1, 3), rgb[:, -m:].reshape(-1, 3)]
    )
    colour = np.median(edge, 0)
    off = np.abs(edge.astype(np.float32) - colour).max(1)
    if (off > 40).mean() > 0.002:
        raise BadPicture("something touches the edge of the picture")
    if np.percentile(off, 99) > FLAT:
        raise BadPicture("its ground is not one flat colour")
    return colour.astype(np.float32)


def cut_out(rgb: np.ndarray, pieces: int = 1) -> list[Cutout]:
    """The ``pieces`` separate things of the picture, largest first."""
    bg = ground_of(rgb)
    img = rgb.astype(np.float32)
    far = np.sqrt(((img - bg) ** 2).sum(-1))
    a = np.clip((far - NEAR) / (FAR - NEAR), 0, 1)
    solid = cv2.morphologyEx((a > 0.9).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    a = np.maximum(a, cv2.erode(solid, np.ones((5, 5), np.uint8)).astype(np.float32))  # inside it is whole
    a = a * a * (3 - 2 * a)
    count, part, stats, _ = cv2.connectedComponentsWithStats((a > 0.05).astype(np.uint8), connectivity=8)
    area = stats[1:, cv2.CC_STAT_AREA] / a.size
    big = [i + 1 for i in np.argsort(-area) if area[i] > max(SPECK, area.max() * 0.08)] if count > 1 else []
    if len(big) != pieces:
        raise BadPicture(f"it shows {len(big)} separate things, not {pieces}")
    front, a = _edge(img, a, bg)
    out = []
    for i in big:
        x, y, w, h = (int(stats[i, k]) for k in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP, cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT))
        s = np.s_[y : y + h, x : x + w]
        own = np.where(part[s] == i, a[s], 0.0).astype(np.float32)
        rgba = np.concatenate([front[s] / 255.0 * own[..., None], own[..., None]], -1).astype(np.float32)
        out.append(Cutout(cv2.copyMakeBorder(rgba, 3, 3, 3, 3, cv2.BORDER_CONSTANT)))
    return out


def _edge(img: np.ndarray, a: np.ndarray, bg: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The picture's own colour and how much of each edge point it covers. Along the edge the ground shines through, more
    than its difference in colour tells, and would be a light line on anything dark: the colour comes from a little
    further in, and how far the point lies between that and the ground is what it covers."""
    core = cv2.erode((a > 0.98).astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2)
    far, near = cv2.distanceTransformWithLabels(1 - core, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    at = np.flatnonzero(core)
    front = np.clip((img - (1 - a[..., None]) * bg) / np.maximum(a[..., None], 0.15), 0, 255)
    if not len(at):
        return front, a
    of = np.zeros(int(near.max()) + 1, np.int64)
    of[near.ravel()[at]] = at
    band = (far > 0) & (far < 7) & (a > 0)
    own = img.reshape(-1, 3)[of[near[band]]]
    way = own - bg
    length = (way**2).sum(1)
    part = np.clip(((img[band] - bg) * way).sum(1) / np.maximum(length, 1), 0, 1)
    sure = length > 60.0**2  # a pale petal on the pale ground keeps what it had
    cover = np.where(sure, part, a[band])
    a, front = a.copy(), front.copy()
    a[band] = cover
    clean = np.clip((img[band] - (1 - cover[:, None]) * bg) / np.maximum(cover[:, None], 0.35), 0, 255)
    front[band] = np.where(sure[:, None], clean, front[band])
    return front, a


def halves(c: Cutout, inside: tuple[float, float, float], seed: int = 1) -> tuple[Cutout, Cutout]:
    """The picture broken open from top to bottom: both parts at the whole's size, with some of the inside showing."""
    h, w = c.rgba.shape[:2]
    a = c.rgba[..., 3]
    rng = np.random.default_rng(seed)
    knots = rng.uniform(-1, 1, 7) * 0.045 * w
    edge = w / 2 + np.interp(np.arange(h), np.linspace(0, h, 7), knots)
    edge = cv2.GaussianBlur(edge.astype(np.float32).reshape(-1, 1), (1, 2 * (h // 24) + 1), 0).ravel()
    x = np.arange(w)[None]
    left = np.clip(edge[:, None] - x + 0.5, 0, 1).astype(np.float32)
    wide = 0.10 * w * np.sqrt(np.clip(1 - ((np.arange(h) / h - 0.5) * 2) ** 2, 0, 1))  # the thickness that shows
    out = []
    for keep, sign in ((left, 1), (1 - left, -1)):
        lip = np.clip((edge + sign * wide)[:, None] - x + 0.5, 0, 1).astype(np.float32)
        lip = lip * (1 - left) if sign > 0 else (1 - lip) * left
        body = c.rgba * keep[..., None]
        shade = 1.0 - 0.45 * np.clip(np.abs(x - edge[:, None]) / np.maximum(wide[:, None], 1), 0, 1)
        flesh = np.concatenate([np.asarray(inside, np.float32) * shade[..., None], np.ones((h, w, 1), np.float32)], -1)
        out.append(Cutout((body + flesh.astype(np.float32) * (lip * a)[..., None]).astype(np.float32)))
    return out[0], out[1]
