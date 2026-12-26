"""Matching the light may never do worse than it did before (#1101, #996).

Every case found by a review of this change, and the made-up rooms that once came out worse, go through the planner and the
filters of before (``light_before.py``, a copy that is never changed) and those of today. What counts is what is delivered,
in 8-bit RGB, surface by surface: how far each part is from the good exposure, and the parts from each other.

- A surface is worse when it is further off than before by more than a tenth and 2 codes, and by more than 10 codes at all.
  One that the camera had blown out has lost its colour for good; it is judged by its mean and, where the part is named, may
  be 11 codes further off, because no curve can know what was there.
- The worst surface and the average of all may not be worse either, and never may the average distance from the good light
  grow by more than 5 codes, however well the two parts agree: then the wrong one leads.
- A surface that is left as it was recorded is not worse if the whole picture is better: before, a face was made brighter by
  making the room wrong. The average decides."""

import itertools
import subprocess

import numpy as np
import pytest

from rushes import exposure_match as today
from rushes.timeline import frame_pieces
from tests import light_before as before

FPS, W, H = 10, 160, 90
BOX = [0.42, 0.2, 0.16, 0.26]
LIGHT = dict(
    window=(1.25, 1.5, 1.6), wall=(0.42, 0.40, 0.37), card=(0.18, 0.18, 0.18), skin=(0.42, 0.25, 0.18),
    shirt=(0.36, 0.46, 0.62), dark=(0.02, 0.02, 0.025),
)  # fmt: skip
PERSON = dict(skin=(67, 18, 93, 42), shirt=(55, 46, 105, 90))
AREA = dict(PERSON, window=(4, 6, 28, 50), card=(134, 60, 154, 80), dark=(136, 8, 156, 40))
BRIGHT = dict(board=(110, 4, 130, 24), cream=(34, 4, 54, 24), fold1=(4, 56, 14, 84), fold2=(16, 56, 28, 84))
SKIN = dict(light=(0.62, 0.45, 0.37), mid=(0.42, 0.25, 0.18), dark=(0.08, 0.04, 0.025))
SHIRT = dict(blue=(0.36, 0.46, 0.62), white=(0.9, 0.9, 0.9), pale=(0.5, 0.68, 0.88), black=(0.05, 0.05, 0.05))


def camera(light, exposure=1.0):
    z = np.array(light, float) * exposure
    return 255 * np.clip(np.where(z < 0.018, 4.5 * z, 1.099 * np.power(np.maximum(z, 0.018), 0.45) - 0.099), 0, 1)


def light_of(rgb):
    x = np.array(rgb) / 255
    return np.where(x < 0.081, x / 4.5, np.power((x + 0.099) / 1.099, 1 / 0.45))


def room(look, area=AREA):
    rgb = np.empty((H, W, 3))
    rgb[:] = look("wall")
    for name, (x0, y0, x1, y1) in area.items():
        rgb[y0:y1, x0:x1] = look(name)
    return np.clip(np.rint(rgb), 0, 255).astype(np.uint8)


def seen(exposure=1.0, **other):
    light = dict(LIGHT, **other)
    return lambda name: camera(light[name], exposure)


def graded(gain, tone, power=1.06):
    return lambda name: 255 * np.clip(gain * np.power(seen()(name) / 255, power) * np.array(tone), 0, 1)


def with_colours(look, exposure, **rgb):
    """Some surfaces given by their colour in the good exposure."""
    return lambda name: camera(light_of(rgb[name]), exposure) if name in rgb else look(name)


def person(skin, shirt, exposure=1.0, **other):
    return seen(exposure, skin=SKIN[skin], shirt=SHIRT[shirt], **other)


# name -> (the first part, the rest, their frames, the surfaces, what the first part would be in the good light)
CASES: dict[str, tuple] = {}


def case(name, first, rest, frames=(60, 120), area=AREA, good=None):
    CASES[name] = (room(first, area), room(rest, area), frames, area, room(good or rest, area))


for (skin, shirt), exposure in itertools.product(itertools.product(SKIN, SHIRT), (0.7, 0.55, 0.45, 1.6, 2.0)):
    case(f"exposure {exposure}, {skin} skin, {shirt} shirt", person(skin, shirt, exposure), person(skin, shirt))
for (skin, shirt), exposure in itertools.product(itertools.product(SKIN, ("blue", "white")), (0.7, 0.45)):
    case(f"long dark part {exposure}, {skin}, {shirt}", person(skin, shirt, exposure), person(skin, shirt), (110, 70))
for exposure in (0.35, 0.25):
    case(f"exposure {exposure}", seen(exposure), seen())
DETAIL = dict(board=(233, 250, 253), cream=(252, 248, 235), fold1=(238, 238, 236), fold2=(252, 252, 250))
MINT = dict(DETAIL, board=(225, 254, 240), cream=(255, 248, 205))
for (what, colours), window, exposure in itertools.product(
    dict(detail=DETAIL, mint=MINT).items(), (True, False), (0.7, 0.55, 0.45, 1.3)
):
    other = {} if window else dict(window=LIGHT["wall"])
    case(
        f"bright {what} {'beside a window' if window else 'alone'}, {exposure}",
        with_colours(seen(exposure, **other), exposure, **colours),
        with_colours(seen(**other), 1.0, **colours),
        area=AREA | BRIGHT,
    )
for wall, exposure in (((0.52, 0.51, 0.53), 2.0), ((0.62,) * 3, 1.7), ((0.5,) * 3, 2.2), ((0.42, 0.4, 0.37), 2.0)):
    for frames in ((40, 200), (120, 60)):
        case(f"wall {wall[0]} blown at {exposure}, {frames}", seen(exposure, wall=wall), seen(wall=wall), frames)
for gain, tone in itertools.product((0.6, 0.72, 0.85), ((1, 1, 1), (0.97, 1.02, 0.98), (1.03, 1, 0.94))):
    case(f"grade {gain} {tone}", graded(gain, tone), seen())
for rgb, exposure in itertools.product(((199, 204, 210), (225, 228, 230), (150, 165, 185)), (1.0, 0.7)):
    look = lambda name, rgb=rgb, e=exposure: np.array(rgb, float) if name == "window" else seen(e)(name)  # noqa: E731
    case(f"window {rgb}, {exposure}", look, seen())
for sky, exposure in itertools.product(
    ((1.15, 1.6, 2.2), (1.05, 1.6, 2.6), (0.42, 0.66, 1.15), (0.9, 1.3, 1.1)), (0.7, 0.55, 0.45)
):
    case(f"sky {sky}, {exposure}", seen(exposure, window=sky), seen(window=sky))
for (one, two), exposure in itertools.product(
    ((("light", "blue"), ("dark", "blue")), (("dark", "blue"), ("light", "blue")), (("light", "black"), ("dark", "white")),
     (("mid", "blue"), ("light", "white"))), (1.0, 0.7, 0.55),
):  # fmt: skip
    case(f"{one} then {two}, {exposure}", person(*one, exposure), person(*two), good=person(*one))
for face, shirt in ((0.35, 0.85), (0.4, 0.4), (0.6, 0.6), (0.5, 0.9)):
    share = dict(skin=face, shirt=shirt)
    case(f"a lamp on the person, face {face}, shirt {shirt}", lambda n, s=share: seen(s.get(n, 1.0))(n), seen())
case("a lamp of their own", lambda n: seen(0.75 if n in PERSON else 0.5)(n), seen())
# Before a wall that is close to white: a lamp of their own, and another person when the long part is the dark one.
LAMP = dict(wall=(0.7374, 0.8157, 0.7898), window=(0.7374, 0.8157, 0.7898), skin=SKIN["light"], shirt=SHIRT["white"])
for exposure, share in ((0.7, 0.6), (0.8, 0.6), (0.7, 0.7)):
    look = lambda n, e=exposure, s=share: seen(e * (s if n in PERSON else 1), **LAMP)(n)  # noqa: E731
    case(f"light wall, a lamp of their own, {exposure}, {share}", look, seen(**LAMP))
CREAM = dict(wall=(0.76, 0.83, 0.69))
case(
    "light wall, another person after a long dark part",
    person("light", "black", 0.45, **CREAM),
    person("dark", "white", **CREAM),
    (110, 70),
    good=person("light", "black", **CREAM),
)
DIM = dict(wall=(0.09, 0.085, 0.08), window=(0.09, 0.085, 0.08), card=(0.05,) * 3, dark=(0.02,) * 3)
for skin, exposure in itertools.product(SKIN, (0.7, 0.5)):
    case(f"dim room, {skin}, {exposure}", person(skin, "blue", exposure, **DIM), person(skin, "blue", **DIM))
for skin, shirt, exposure in (
    ("dark", "black", 0.45), ("dark", "black", 0.5), ("dark", "black", 0.55), ("mid", "blue", 0.55), ("light", "white", 2.0),
):  # fmt: skip
    case(f"plain, {skin}, {shirt}, {exposure}", person(skin, shirt, exposure), person(skin, shirt), area=PERSON)


def made_up(seed):
    """A room of any surfaces, in another exposure or grade."""
    g = np.random.default_rng(seed)

    def surface(lo, hi, colourful):
        level = np.exp(g.uniform(np.log(lo), np.log(hi)))
        return tuple(np.clip(level * np.exp(g.uniform(-colourful, colourful, 3)), 0.004, 3))

    d = dict(wall=surface(0.04, 0.9, 0.12), card=surface(0.03, 0.6, 0.5), dark=surface(0.01, 0.1, 0.3))
    d |= dict(skin=SKIN[str(g.choice(list(SKIN)))], shirt=surface(0.03, 1, 0.4))
    kind = str(g.choice(["white", "none", "sky", "near"]))
    d["window"] = dict(white=surface(1.1, 3, 0.15), none=d["wall"], sky=surface(0.6, 1.6, 0.5), near=surface(0.7, 1.05, 0.06))[
        kind
    ]
    d |= dict(board=surface(0.6, 1, 0.1), cream=surface(0.6, 1.0, 0.1), fold1=surface(0.2, 1, 0.2), fold2=surface(0.5, 1.1, 0.05))
    exposure = float(np.exp(g.uniform(np.log(0.35), np.log(2.2))))
    frames = [(60, 120), (40, 200), (110, 70), (90, 90)][g.integers(4)]
    first = lambda name: camera(d[name], exposure)  # noqa: E731
    if g.random() < 0.3:
        gain, tone = g.uniform(0.6, 0.95), 1 + g.uniform(-0.05, 0.05, 3)
        first = lambda name: 255 * np.clip(gain * (camera(d[name]) / 255) ** 1.05 * tone, 0, 1)  # noqa: E731
    return first, lambda name: camera(d[name]), frames


# Each of them was worse with an earlier state of this change.
FOUND = (17, 24, 28, 46, 48, 53, 58, 60, 61, 80, 114, 145, 167, 174, 187, 230, 246, 265, 344, 1032, 1067, 1084, 1125, 1177, 1254)
FOUND += (1305, 1309, 2102, 2156, 2163, 3113, 3174)
for seed in FOUND:
    one, two, frames = made_up(seed)
    case(f"made-up room {seed}", one, two, frames, AREA | BRIGHT)


def through(rgb, chain):
    if not chain:
        return rgb
    vf = f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=colorspace=bt709:range=tv{chain}"
    vf += ",scale=in_range=tv:flags=neighbor+accurate_rnd+full_chroma_int,format=rgb24"
    cmd = ["ffmpeg", "-v", "error", "-threads", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-i", "-"]
    out = subprocess.run([*cmd, "-vf", vf, "-f", "rawvideo", "-"], input=rgb.tobytes(), capture_output=True, check=True).stdout
    return np.frombuffer(out, np.uint8).reshape(rgb.shape)


def delivered(planner, one, two, frames):
    """One picture of each part as the video shows it, and the plan."""
    n = sum(frames)
    film = np.concatenate([np.repeat(x[None], k, axis=0) for x, k in zip((one, two), frames, strict=True)])
    rows = planner.samples(film[::2], [dict(t=i / 5, box=BOX) for i in range(n // 2)], 5, 0)
    rec = planner.plan_match(rows, "auto", 1, 0.9, 0, FPS, [{"t": frames[0] / FPS}])
    spans = planner.timeline(dict(exposure=dict(roles={"main": rec})), "main", frame_pieces([(0, n / FPS)], FPS), FPS)
    at = (frames[0] // 3, frames[0] + frames[1] * 2 // 3)
    chains = [planner.filters([(0, 1, p) for a, b, p in spans if a <= k < b], 0, 1) for k in at]
    return [through(x, chain) for x, chain in zip((one, two), chains, strict=True)], rec


def colours(rgb, area):
    spots = dict(area, wall=(32, 60, 50, 84))
    return {k: np.median(rgb[y0 + 2 : y1 - 2, x0 + 2 : x1 - 2].reshape(-1, 3), axis=0) for k, (x0, y0, x1, y1) in spots.items()}


def off(pictures, recorded, good, area):
    """Per surface: how far it is from the good light in the worse part, and how far the two parts are from each other."""
    out, was, want = ([colours(x, area) for x in xs] for xs in (pictures, recorded, good))
    lost = {k: max(x[k].max() for x in was) >= 253 for k in out[0]}
    size = lambda x, k: float(abs(x).mean() if lost[k] else abs(x).max())  # noqa: E731
    apart_in_truth = {k: want[0][k] - want[1][k] for k in want[0]}  # another person is another colour
    error = {k: max(size(o[k] - w[k], k) for o, w in zip(out, want, strict=True)) for k in out[0]}
    step = {k: size(out[0][k] - out[1][k] - apart_in_truth[k], k) for k in out[0]}
    kept = {k: all(abs(o[k] - r[k]).max() <= 2 for o, r in zip(out, was, strict=True)) for k in out[0]}
    return error, step, lost, kept


def worse(name):
    one, two, frames, area, good = CASES[name]
    old, new = (delivered(planner, one, two, frames) for planner in (before, today))
    named = bool(new[1]["steps"])
    (e0, s0, lost, _), (e1, s1, _, kept) = (off(x[0], (one, two), (good, two), area) for x in (old, new))
    # Which part leads can differ, so a surface is worse only if both measures say so.
    mean = lambda d: sum(d.values()) / len(d)  # noqa: E731
    better = mean(e1) < mean(e0)
    out = []
    for k in e0:
        allowed, more = (13, 11 * named) if lost[k] else (10, 0)
        over = all(x[k] > max(allowed, 1.1 * y[k] + 2 + more) for x, y in ((e1, e0), (s1, s0)))
        if over and not (kept[k] and better):
            out.append(k)
    held = [k for k in e0 if kept[k] and better]  # judged by the average, see above
    top = lambda d: max((v for k, v in d.items() if k not in held), default=0.0)  # noqa: E731
    if all(top(x) > max(10, 1.1 * max(y.values()) + 2 + 6 * named) for x, y in ((e1, e0), (s1, s0))):
        out.append("the worst surface")
    if mean(e1) > mean(e0) + 1 and mean(s1) > max(3, mean(s0) + 1):
        out.append("the average")
    if mean(e1) > mean(e0) + 5 and not better:
        out.append("the part that leads")  # evened out, but towards the wrong one
    rounded = [{k: round(v) for k, v in d.items()} for d in (s0, s1)]
    return f"{name}: worse in {', '.join(out)}\n  before {rounded[0]}\n  today  {rounded[1]}" if out else ""


GROUPS = 12


@pytest.mark.parametrize("group", range(GROUPS))
def test_no_case_is_worse_than_before(group):
    found = [text for name in list(CASES)[group::GROUPS] if (text := worse(name))]
    assert not found, "\n" + "\n".join(found)


def varied_room(seed, details=False):
    rng = np.random.default_rng(seed)
    first, rest, _ = made_up(seed)
    cut = 5 if seed % 4 else 10
    one, two = room(first), room(rest)
    if seed % 5 == 0:
        fixed = "shirt" if seed % 2 else "skin"
        x, y, right, bottom = PERSON[fixed]
        one[y:bottom, x:right] = two[y:bottom, x:right]
    if seed % 3:
        start, width = rng.integers(128, 151), rng.integers(2, 9)
        one[:, start : start + width] = first("board")
        two[:, start : start + width] = rest("board")
    rgb = np.repeat(np.stack([one, two]), [cut, 15 - cut], axis=0)
    y = 30 if seed % 2 else 60
    flash = int(rng.choice([1, cut // 2, cut - 1, cut, 13]))
    rgb[flash, y : y + 4, 78:82] = rng.integers(206, 251, 3)
    if details:
        size = 2 + seed % 5
        rgb[:, 18:42, 67:80] = np.maximum(0, rgb[:, 18:42, 67:80].astype(int) - rng.integers(12, 36))
        rgb[:, 56 : 56 + size, 70 : 70 + size] = (209, 220, 214)
        rgb[:cut, 62 : 62 + size, 80 : 80 + size] = 195
        rgb[:cut, 62 + size : 62 + 2 * size, 80 : 80 + size] = 215
        rgb[:, :30, 128:] = np.maximum(0, rgb[:, :30, 128:].astype(int) - 20)
        rgb[:, :, 141:147] = 240
        rgb[:, :24, :24] = 230
        rgb[:, 24:50, 4:28] = (144, 174, 210)
        rgb[cut:, 24:50, 4:28, seed % 3] = 255
    return rgb, cut, flash


def render_rooms(planner, rooms):
    """Check every frame of the plan. Render the three distinct pictures of each room in a single batch."""
    spans, records, pictures = [], [], []
    for rgb, cut, flash in rooms:
        faces = [dict(t=i / 2, box=BOX) for i in range(len(rgb))]
        rows = planner.samples(rgb, faces, 2, 0)
        rec = planner.plan_match(rows, "auto", 1, 0.9, 0, FPS, [{"t": cut / 2}])
        records.append(rec)
        plan = dict(exposure=dict(roles={"main": rec}))
        pieces = frame_pieces([(0, len(rgb) / 2)], FPS)
        changes = planner.timeline(plan, "main", pieces, FPS)
        if planner is today:
            edges = {0, cut * FPS // 2, len(rgb) * FPS // 2}
            assert all(a in edges and b in edges for a, b, _ in changes), changes
        for k in (0, flash, len(rgb) - 1):
            i = len(pictures)
            spans.extend((i, i + 1, p) for a, b, p in changes if a <= k * FPS // 2 < b)
            pictures.append(rgb[k])
    # Both batches must make the same RGB to YUV round trip, even when all corrections were declined.
    film = through(np.stack(pictures), planner.filters(spans, 0, len(pictures)) or ",null")
    return film.reshape(len(rooms), 3, H, W, 3), records


SURFACES = ("wall", "window", "skin", "shirt")


def visible_steps(film):
    a, b = (colours(frame, AREA) for frame in (film[0], film[-1]))
    for name in SURFACES:
        red, green, blue = a[name] - b[name]
        y = 0.2126 * red + 0.7152 * green + 0.0722 * blue
        yield np.abs([y * 219 / 255, (blue - y) * 0.473, (red - y) * 0.558])


@pytest.mark.parametrize("group", range(20))
@pytest.mark.parametrize("details", [False, True])
def test_no_flash_or_larger_unreported_step_in_200_rooms(group, details):
    seeds = range(group * 10, group * 10 + 10)
    rooms = [varied_room(seed, details) for seed in seeds]
    old, _ = render_rooms(before, rooms)
    new, records = render_rooms(today, rooms)
    for i, (seed, (_, cut, flash)) in enumerate(zip(seeds, rooms, strict=True)):
        steady = new[i, 0 if flash < cut else 2]
        assert np.array_equal(steady[:, :50], new[i, 1, :, :50]), seed
        if details:
            size = 2 + seed % 5
            assert new[i, 0, 57, 71].max() < 255, seed
            print_ = new[i, 0, [62 + size // 2, 62 + size + size // 2], 80 + size // 2].astype(int)
            assert print_[1].mean() - print_[0].mean() > 2, seed
        warned = any(cut / 2 in (step["src0"], step["src1"]) for step in records[i]["steps"])
        old_steps, new_steps = visible_steps(old[i]), visible_steps(new[i])
        for name, was, now in zip(SURFACES, old_steps, new_steps, strict=True):
            limit = [18 if name in PERSON else 13, 6, 6]
            assert warned or not (now > np.maximum(limit, was)).any(), (seed, name, was, now)
