"""Sample the edit by shot and rank real pictures without portrait measurements."""

from __future__ import annotations

import re
from collections.abc import Callable

import cv2  # type: ignore[import-not-found]
import numpy as np
from PIL import Image

# Below these a picture is black, white or empty, or blurred over its whole area. Good shots score 0.2 to 0.7,
# fog about 0.05.
MIN_TOTAL = 0.03
MIN_CLARITY = 0.6
LARGE_LETTERS = 0.045  # of the picture height: letters a viewer reads on a cover
SIGN_FACTOR, SAME_WORDS_FACTOR = 0.5, 0.3  # what large words, and the headline's own words, leave of the score
ANOTHER_PORTRAIT = 0.85  # after the first portrait, for a middling one: something else goes before an about equal picture
STRONG_PORTRAIT = 0.8  # needs no such handicap
MAX_READS = 16
SAME_LIGHT = 14  # mean difference (0 to 255) of two small previews: below it, nearly the same picture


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


PLACES = ("bottom", "top", "left", "right")
FOCUS_EDGE = 5.0  # mean Laplacian of a tile in focus, at 320 px wide
LIT, BURNT = 18.0, 240.0  # a darker tile (a black sky) or a brighter one (a flame) is neither sharp nor blurred
SHARP_FACE = 400.0  # Laplacian variance of a face in focus, on a crop 96 px tall
SURE_FACE = 0.7  # detector score: below it, a glove or a bolt pattern
NEAR_EDIT_S = 30.0  # a portrait this close to the edit belongs to its scene
SAME_PLACE = 0.8  # `resemblance` to the edit's own pictures that a portrait from the rest of the recording needs
PALETTE_BINS = ((0, 0, 255, 43), (1, 64, 127, 11), (2, 64, 127, 11))  # Lab channel, first value, range, step
MAX_FAR = 16  # portraits read from the rest of the recording
SMALL_FACE, FULL_FACE = 0.10, 0.28  # face height over the cover's: below the first nobody is the subject
PORTRAIT_GAP_S = 1.0  # between two looks at the same person
MAX_PORTRAITS = 40  # frames of people read beside the edit's own samples


def outside_edit(t: float, windows: list[tuple[float, float]]) -> float:
    """Seconds between take time ``t`` and the nearest piece of the edit; 0 inside it."""
    return min((max(a - t, t - b, 0.0) for a, b in windows), default=0.0)


def portraits(
    faces: list[dict], windows: list[tuple[float, float]], scenes: list[float], offset: float, budget: int = MAX_PORTRAITS
) -> dict[float, int]:
    """Rush time -> shot of the frames that may hold a strong portrait: a face large enough to be the subject, at most
    one a second, the largest and most frontal ones when there are too many, few from far outside the edit. A frame outside the edit
    has the number of the edit's shot when no cut lies between them, else one below zero per camera shot."""
    found = []
    for sample in faces:
        box, t = sample.get("box"), float(sample["t"])
        if not box or box[3] < SMALL_FACE or (sample.get("score") or 0) < SURE_FACE:
            continue
        found.append((box[3] * (1.5 - abs(float(sample.get("yaw") or 0.0))), t))
    kept: list[float] = []
    far = 0
    for _rank, t in sorted(found, key=lambda row: (-row[0], row[1])):
        away = outside_edit(t, windows) > NEAR_EDIT_S
        gap = 10 * PORTRAIT_GAP_S if away else PORTRAIT_GAP_S
        if len(kept) >= budget or (away and far >= MAX_FAR) or any(abs(t - old) < gap for old in kept):
            continue
        kept.append(t)
        far += away

    def shot(t: float) -> int:
        for index, (a, b) in enumerate(windows):
            if a <= t < b or not any(min(t, a) < cut <= max(t, a) for cut in scenes):
                return index
        return -1 - sum(cut <= t for cut in scenes)

    return {round(t + offset, 3): shot(t) for t in sorted(kept)}


def palette(rgb: np.ndarray) -> np.ndarray:
    """The picture's colours, for `resemblance`."""
    small = cv2.cvtColor(cv2.resize(rgb, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2LAB)
    bins = [np.clip(small[..., i].astype(int) - low, 0, high) // step for i, low, high, step in PALETTE_BINS]
    counts = np.bincount((bins[0] * 144 + bins[1] * 12 + bins[2]).ravel(), minlength=6 * 144).astype(np.float32)
    return np.sqrt(counts / counts.sum())


def resemblance(one: np.ndarray, others: list[np.ndarray]) -> float:
    """0 to 1: the overlap of a palette with the closest of ``others``. Other places score 0.65 to 0.76, the same place
    on another day or from another side 0.83 and more."""
    return max((float(one @ other) for other in others), default=1.0)


def subject_map(rgb: np.ndarray) -> np.ndarray:
    """Where the subject is, as a 90 x 160 map that sums to 1: what differs in colour and light from its surroundings at
    the size of a head or a tool, is in focus, and is not at the very edge. A wide even area (sky, a wall) counts little."""
    small = cv2.resize(rgb, (160, 90), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_RGB2LAB).astype(np.float32) * np.array([0.5, 1.0, 1.0], np.float32)
    found = np.zeros((90, 160), np.float32)
    for size in (3.0, 6.0):
        near, around = cv2.GaussianBlur(lab, (0, 0), size), cv2.GaussianBlur(lab, (0, 0), size * 3.5)
        found += np.linalg.norm(near - around, axis=2)
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY).astype(np.float32)
    detail = cv2.GaussianBlur(np.abs(cv2.Laplacian(gray, cv2.CV_32F)), (0, 0), 5)
    y, x = np.mgrid[0:90, 0:160]
    middle = np.exp(-(((x - 80) / 95) ** 2) - ((y - 45) / 45) ** 2)
    found = (found * np.sqrt(detail) * middle) ** 1.5
    return found / max(1e-6, float(found.sum()))


def face_quality(rgb: np.ndarray, face: dict, looks: dict | None = None) -> float:
    """0 to 1: how good a portrait the face (``box`` in pixels, ``yaw``) makes: in focus, lit, the whole head, not in
    full profile and, when ``looks`` measured it (empty: no face found), open eyes and a mouth that is not mid-word. Looking past the camera is fine."""
    x, y, w, h = (int(round(v)) for v in face["box"])
    crop = rgb[max(0, y) : y + h, max(0, x) : x + w]
    if min(crop.shape[:2]) < 12:
        return 0.0
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    tall = min(96, gray.shape[0])  # never enlarged: that would make a small face look soft
    gray = cv2.resize(gray, (max(12, round(tall * gray.shape[1] / gray.shape[0])), tall), interpolation=cv2.INTER_AREA)
    light = float(gray.mean())
    # detail relative to the face's own brightness: dark skin and a face in shade are not soft
    relative = float(np.clip(light / 110, 0.4, 1.0)) ** 2
    sharp = min(1.0, float(cv2.Laplacian(gray.astype(np.float32), cv2.CV_32F).var()) / (SHARP_FACE * relative))
    lit = float(np.clip((light - 15) / 30, 0, 1) * np.clip((250 - light) / 40, 0, 1))
    turned = float(np.clip((abs(float(face.get("yaw") or 0.0)) - 0.5) / 0.5, 0, 1))
    # a face that the upper or lower edge cuts off is no portrait (boxes end at the edge of the picture)
    head = float(np.clip(y / (0.15 * h), 0, 1))
    chin = float(np.clip((rgb.shape[0] - (y + h)) / (0.2 * h), 0, 1))
    good = sharp * lit * (1 - 0.4 * turned) * (0.4 + 0.6 * head) * (0.4 + 0.6 * chin)
    if looks is not None:
        if not looks:  # the landmarks found no face where the detector saw one: from behind, behind a visor, or hidden
            good *= 0.6
        if looks.get("blink") is not None and looks["blink"] > 0.5:
            good *= 0.3
        if (looks.get("smile") or 0) < 0.4:  # a half-open mouth reads as mid-word; closed lips measure under 0.05
            good *= 1 - 0.5 * float(np.clip(((looks.get("mar") or 0) - 0.05) / 0.1, 0, 1))
        good *= 1 + 0.3 * float(looks.get("smile") or 0)
    return min(1.0, good)


def crispness(rgb: np.ndarray, core: np.ndarray) -> float:
    """Fine over coarse detail where the subject is (``core``, a 90 x 160 mask): about 0.7 to 0.9 in focus, 0.55 and
    less when the subject or the camera moved. A blur of a few pixels does not show in the picture's overall sharpness."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    levels = []
    for level in (gray, cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)):
        energy = cv2.resize(cv2.Laplacian(level, cv2.CV_32F) ** 2, (160, 90), interpolation=cv2.INTER_AREA)
        levels.append(float(energy[core].mean()) if core.any() else 0.0)
    return float((levels[0] / max(levels[1], 1e-6)) ** 0.5)


def lighting(gray: np.ndarray, where: np.ndarray, screen: bool = False) -> float:
    """0 to 1: how well the subject (``where``, summing to 1) is lit. Dark surroundings are no fault, and white is one only
    when the whole picture is bright (washed out): with darker surroundings it is a light, a flame, the sun or its glint.
    On a recorded ``screen`` white is a page, never too much light."""
    if screen:
        return 1.0 - 0.5 * float(np.clip((40 - float(gray.max() - gray.min())) / 40, 0, 1))
    washed_out = float(np.clip((float(np.median(gray)) - 100) / 80, 0, 1))
    lost = float((gray > 245).mean()) * washed_out + float((where * (gray < 12)).sum())
    light = min(1.0, float((gray * where).sum()) / 120) * (1 - max(0.0, float(gray.mean()) - 120) / 120)
    return (1 - min(1.0, lost)) ** 2 * (0.5 + 0.5 * max(0.05, light))


def picture(
    rgb: np.ndarray,
    quality: dict,
    position: str,
    faces: list[dict] | None = None,
    looks: dict | None = None,
    height_share: float = 0.47,
    keep_clear: list[list[float]] | None = None,
    screen: bool = False,
) -> tuple[dict, np.ndarray]:
    """Score what a viewer sees of a cover, with or without people, on one scale: a clear subject beside the words, in
    focus, lit, in colour. ``position`` is the headline's place; ``auto`` takes the one that hides least of the subject
    (``wide``: left and right too), ``side`` the better of left and right. ``faces``: ``box`` in pixels and ``yaw``.
    ``height_share``: how far from the top or bottom edge the headline and its shade reach.
    ``keep_clear``: boxes that may be a face (a visor, a mask, an animal): no portrait, but the words stay off them.
    ``screen``: a recorded screen. ``scene`` in the result is the total without what a good portrait adds."""
    height, width = rgb.shape[:2]
    image = Image.fromarray(rgb)
    small = np.asarray(image.resize((160, 90)), np.uint8)
    gray = np.asarray(image.convert("L").resize((160, 90)), np.float32)
    contrast = min(1.0, float(gray.std()) / 65)
    detail = float(np.hypot(*np.gradient(gray)).mean())
    chroma = np.ptp(small.astype(np.int16), axis=2).astype(np.float32)
    scaled = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (320, 180), interpolation=cv2.INTER_AREA).astype(np.float32)
    edges = cv2.resize(np.abs(cv2.Laplacian(scaled, cv2.CV_32F)), (160, 90), interpolation=cv2.INTER_AREA)
    edges = edges.reshape(9, 10, 16, 10).mean(axis=(1, 3)).repeat(10, 0).repeat(10, 1)  # whole tiles, per pixel
    lit = (gray > LIT) & (gray < BURNT)
    where = subject_map(rgb)
    core = where >= np.sort(where, axis=None)[-int(where.size * 0.06)]  # the middle of it: the words never go here
    crisp = float(np.clip((crispness(rgb, core) - 0.4) / 0.26, 0.3, 1.0))
    portrait, share = 0.0, 0.0
    people = [face for face in faces or [] if face["box"][3] >= SMALL_FACE * height]
    if people:
        main = max(people, key=lambda face: face["box"][3])
        share = float(np.clip((main["box"][3] / height - SMALL_FACE) / (FULL_FACE - SMALL_FACE), 0, 1))
        portrait = face_quality(rgb, main, looks)
        heads = np.zeros((90, 160), bool)
        for face in people:
            x, y, w, h = face["box"]  # hair and chin included
            heads[
                max(0, int((y - 0.2 * h) * 90 / height)) : int((y + 1.05 * h) * 90 / height) + 1,
                max(0, int((x - 0.1 * w) * 160 / width)) : int((x + 1.1 * w) * 160 / width) + 1,
            ] = True
        core = heads if share > 0.3 else core | heads

    guard = np.zeros((90, 160), bool)
    for x, y, w, h in keep_clear or []:
        guard[
            max(0, int(y * 90 / height)) : int((y + h) * 90 / height) + 1,
            max(0, int(x * 160 / width)) : int((x + w) * 160 / width) + 1,
        ] = True
    reach = round(90 * height_share)
    words = {"bottom": np.s_[90 - reach :, :], "top": np.s_[:reach, :], "left": np.s_[:, :80], "right": np.s_[:, 80:]}

    def seen(place: str) -> dict[str, float]:
        shown = np.ones((90, 160), bool)
        shown[words[place]] = False
        subject = float(0.4 * where[shown].sum() + 0.6 * (core & shown).sum() / max(1, core.sum()))
        if guard.any():
            subject *= 1 - 0.7 * float((guard & ~shown).sum() / guard.sum())
        return {
            "subject": subject,
            "focus": float((lit & shown & (edges > FOCUS_EDGE)).sum() / max(1, (lit & shown).sum())),
            # a vivid focal patch matters even on a largely neutral background
            "colour": min(1.0, float(np.sqrt(np.mean(chroma[shown] ** 2))) / 80),
        }

    choices = {"auto": ["bottom", "top"], "wide": ["bottom", "top", "right", "left"], "side": ["left", "right"]}
    places = [position] if position in PLACES else choices.get(position, choices["auto"])
    views = {place: seen(place) for place in places}

    def look(view: dict[str, float]) -> float:
        return 0.25 * view["colour"] + 0.2 * contrast + 0.55 * view["subject"] ** 1.5

    place = max(places, key=lambda k: (round(look(views[k]) * (0.4 + 0.6 * views[k]["focus"]), 3), -places.index(k)))
    view = views[place]
    clarity = quality["motion_clarity"]
    if portrait:  # a portrait's soft background is not a blurred picture
        view["focus"] = max(view["focus"], portrait * share)
        clarity = max(clarity, min(1.0, 0.5 + portrait) * share)
        crisp = max(crisp, min(1.0, 0.3 + portrait) * share)
    exposure = lighting(gray, where, screen)
    # people draw the eye: a strong portrait beats a good view, a large face that is soft, dark or turned away loses to it
    people_factor = 1 + share * (1.2 * portrait - 0.5)
    if guard.any() and not people:  # perhaps a face, and the words leave it free
        hidden = np.zeros((90, 160), bool)
        hidden[words[place]] = True
        people_factor = 1.15 if (guard & hidden).sum() < 0.3 * guard.sum() else 1.0
    total = clarity * crisp * exposure * look(view) * (0.4 + 0.6 * view["focus"]) * min(1.0, detail / 3) * people_factor
    metrics = dict(
        headline_position=place,
        sharpness=quality["sharpness"],
        motion_clarity=clarity,
        crisp=crisp,
        exposure=exposure,
        contrast=contrast,
        portrait=round(portrait * share, 4) if people else None,
        **view,
        total=total,
        scene=total / max(1.0, people_factor),
    )
    return metrics, np.asarray(image.resize((24, 14)), np.float32)


def words_in_picture(
    read: list[tuple[str, float, float]] | None, size: tuple[int, int], headline: list[str], screen: bool = False
) -> float:
    """What large readable words (a banner, a sign, a slide) leave of a picture's score: they compete with the headline,
    most of all when they say the same. ``read``: (text, confidence, share of the picture) per line.
    On a recorded ``screen`` large words are the subject: only the headline's own count against it."""
    width, height = size
    ours = {re.sub(r"\W", "", word).upper() for word in headline}
    keep = 1.0
    for text, confidence, share in read or []:
        letters = re.sub(r"[\W_]", "", text).upper()
        if confidence < 0.6 or len(letters) < 3:
            continue
        tall = (share * width * height / (0.6 * len(letters))) ** 0.5 / height  # a letter is about 0.6 as wide as its line
        if tall >= LARGE_LETTERS and not screen:
            keep = min(keep, SIGN_FACTOR)
        if tall >= LARGE_LETTERS / 2 and any(len(word) >= 3 and word in letters for word in ours):
            keep = min(keep, SAME_WORDS_FACTOR)
    return keep


def views_hash(rgb: np.ndarray) -> tuple[int, int]:
    """Horizontal differences alone miss changes along the vertical axis (e.g. a moved horizon)."""
    image = Image.fromarray(rgb.astype(np.uint8))
    return phash(image), phash(image.transpose(Image.Transpose.TRANSPOSE))


def alike(one: np.ndarray, other: np.ndarray, minimum: int) -> bool:
    """Whether two small previews are nearly the same picture."""
    pairs = zip(views_hash(one), views_hash(other), strict=True)
    return max((a ^ b).bit_count() for a, b in pairs) < minimum or float(np.mean(np.abs(one - other))) < SAME_LIGHT


def distinct(
    rows: list[dict],
    previews: dict[float, np.ndarray],
    n: int,
    minimum: int,
    reread: Callable[[dict], float] | None = None,
    unusable: list[dict] | None = None,
) -> list[dict]:
    """The best pictures first: new views from different shots, then a second view within a shot. After a first portrait
    a view of something else goes before an equal second one. A dissolve, a (nearly) blank or washed-out picture and a
    blurred one are never used, so the list can be shorter than ``n`` or empty. ``reread(row)`` gives the factor for the
    words in a picture; it is slow, so only the pictures about to be chosen are read, at most ``MAX_READS``.
    ``unusable`` receives the best row of each shot that has no usable picture, best first."""
    # During a dissolve the middle picture closely approximates a blend of two different views.
    for left, row, right in zip(rows, rows[1:], rows[2:], strict=False):
        if left["shot"] == right["shot"] and right["t"] - left["t"] <= 2:
            a, b, c = (previews[r["t"]] for r in (left, row, right))
            delta = c - a
            mix = float(((b - a) * delta).mean() / max(1, float((delta**2).mean())))
            if 0.15 < mix < 0.85 and (delta**2).mean() > 400 and ((b - a - mix * delta) ** 2).mean() < 0.04 * (delta**2).mean():
                row["transition"] = True
                row["total"] *= 0.1
    usable = [row for row in rows if not row.get("transition") and row["total"] >= MIN_TOTAL]
    usable = [row for row in usable if row.get("motion_clarity", 1.0) >= MIN_CLARITY]
    if unusable is not None:
        lost = {row["shot"] for row in rows} - {row["shot"] for row in usable}
        by_shot = [max((row for row in rows if row["shot"] == shot), key=lambda row: row["total"]) for shot in lost]
        unusable += sorted(by_shot, key=lambda row: (-row["total"], row["t"]))
    hashes = {t: views_hash(rgb) for t, rgb in previews.items()}

    def is_portrait(row: dict) -> bool:
        return (row.get("portrait") or 0) >= 0.3

    def handicap(row: dict) -> float:
        weak = is_portrait(row) and row["portrait"] < STRONG_PORTRAIT
        return ANOTHER_PORTRAIT if weak and any(is_portrait(old) for old in selected) else 1.0

    selected: list[dict] = []
    reads = 0
    for first in (True, False):
        pool = [row for row in usable if row not in selected]
        while pool:
            row = max(pool, key=lambda r: r["total"] * handicap(r))
            same_shot = first and any(old["shot"] == row["shot"] for old in selected)
            if same_shot or any(
                max((a ^ b).bit_count() for a, b in zip(hashes[row["t"]], hashes[old["t"]], strict=True)) < minimum
                or np.mean(np.abs(previews[row["t"]] - previews[old["t"]])) < SAME_LIGHT
                for old in selected
            ):
                pool.remove(row)
                continue
            if reread is not None and "words_factor" not in row and reads < MAX_READS:
                reads += 1
                row["words_factor"] = reread(row)
                for key in ("total", "strength", "scene"):
                    if key in row:
                        row[key] *= row["words_factor"]
                if row["words_factor"] < 1:
                    continue  # it may no longer be the best
            pool.remove(row)
            selected.append(row)
            if len(selected) == n:
                return selected
    return selected
