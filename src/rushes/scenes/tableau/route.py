"""Places on a made map: the ground the pictures stand on becomes the land, seen from higher and higher, and the thing that
travels goes the way itself, from place to place as they are said, with the camera behind it.

Lengths are those of a picture whose short side is 1080, places are degrees on the flat map (`shapes.flat_map`), times are
frames. The camera (`View`) looks down at a slant; near the start it is close to what travels, at the end it shows the
whole way.

- What travels is a solid (`solid`) under the same camera as the ground, on the stage and on the map. Its bow and its stern
  both stay on the way, so it turns as the way does. What Rushes has no solid of stands on the map as the picture it is.
- It leaves from beside the first place and stops before the last one, so that both can be seen.
- Ships go by sea (`relief.by_water`), what drives goes over land, everything else in a bow. What cannot go the way
  does not: then only the line does.
- A longer leg takes longer, as far as the words leave room, and no place is left before its name could be read. It may
  still be under way when what is said next begins.
- A name comes on its word, is never blurred, and stays off the way, the traveller, the other names and the captions.

Invariants:
- Names are clear of the traveller, of each other and of the way. Test: tests/test_scenes_route.py::test_names_are_clear_on_every_frame
- It points where it goes and never flips. Test: tests/test_scenes_route.py::test_it_points_where_it_goes
- A ship's way that crosses land is no way. Test: tests/test_scenes_route.py::test_a_way_over_land_is_refused
- Such a scene is not made. Test: tests/test_scenes_route.py::test_the_scene_is_not_made_when_the_way_would_cross_land
- A place is in the picture when it is named.
  Test: tests/test_scenes_route.py::test_a_place_is_in_the_picture_when_it_is_named
- It stops beside the last place. Test: tests/test_scenes_route.py::test_it_stops_beside_its_port
- The longer leg gets the more time. Test: tests/test_scenes_route.py::test_a_leg_takes_as_long_as_it_is
- Names stay sharp while the map goes by. Test: tests/test_scenes_route.py::test_names_are_never_blurred
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

from .. import sea
from .. import shapes as S
from ..build import evenly, travel
from . import film, letters, relief, solid, vehicles
from .cut import Cutout
from .direct import ALOFT, FOOT, GONE_S, HORIZON, Cam, Pose, Window, glide, number, out, rock, settle
from .look import Look, rgb

LONG = 2100.0  # from the eye to what it looks at
PITCH, UPRIGHT = math.radians(54), math.radians(66)  # how steeply it looks down on the map, and in an upright picture
PUSH = 0.05  # how much closer it comes after the last place
LEAST = 11.0  # degrees across the picture at the end: the land is not known finely enough for less
CLOSE = 0.40  # of the width at the end is seen at the start
AFTER_S = 0.47  # it may come to a place so long after its name
LAST_S = 1.55  # and to the last one, but it is there before a number is said
COMES = 210.0  # so far it still goes on its stage
RIM = 3.0  # of light paper round it on the map, to be found at once
GROWS = (0.12, 0.82)  # from when to when in the rise the map comes out of the ground
SHUT = 0.30  # of the usual exposure: the map goes by fast, and its coasts have to be seen
READ_S = 0.45  # and a place is left no sooner than so long after it
CRANE_S, LEAD_S = 1.15, 0.50  # the camera rises so long, and so long before the first name
NAME, NUMBER = 50.0, 190.0  # heights of a capital
FLAT = Cam(960.0, 1.0, 0.0)  # no camera: what is placed is already where it is seen
GAP = 16.0  # between a name and what is near it
POINTS = 2400
FLOW = 15  # points of the way from one that is looked at to the next
MOST = 32e6  # pixels of one sheet of the map
MOMENTS = 36  # of one frame
TRIES = (1.0, 1.18, 1.4, 1.7)  # how much wider than needed the last view is


class NoWay(Exception):
    """Why the places cannot be shown, in plain words."""


@dataclass(frozen=True)
class View:
    """The camera over the flat map: it looks at ``x``, ``y``, which is at ``cx``, ``cy`` in the picture and there ``per``
    units a degree large; ``pitch``: how steeply it looks down."""

    x: float
    y: float
    per: float
    pitch: float
    cx: float
    cy: float
    head: float = 0.0  # how far the map is turned, clockwise

    @property
    def _turn(self) -> np.ndarray:
        c, s = math.cos(self.head), math.sin(self.head)
        return np.array([[c, -s], [s, c]])

    def __call__(self, p: np.ndarray) -> np.ndarray:
        """Where points of the map are in the picture, and how much smaller things are there (x, y, scale)."""
        q = (np.asarray(p, float).reshape(-1, 2) - (self.x, self.y)) @ self._turn.T * self.per
        z = np.maximum(LONG - q[:, 1] * math.cos(self.pitch), 1.0)
        return np.stack([self.cx + LONG * q[:, 0] / z, self.cy + LONG * q[:, 1] * math.sin(self.pitch) / z, LONG / z], 1)

    def back(self, x: Any, y: Any) -> np.ndarray:
        """The points of the map at points of the picture (below the horizon)."""
        dy = np.asarray(y, float) - self.cy
        v = dy * LONG / np.maximum(LONG * math.sin(self.pitch) + dy * math.cos(self.pitch), 1.0)
        z = LONG - v * math.cos(self.pitch)
        q = np.stack(np.broadcast_arrays((np.asarray(x, float) - self.cx) * z / LONG / self.per, v / self.per), -1)
        return q @ self._turn + (self.x, self.y)

    @property
    def horizon(self) -> float:
        return self.cy - LONG * math.tan(self.pitch)

    def matrix(self, box: relief.Box, per: float, k: float) -> np.ndarray:
        """From the pixels of a sheet of ``box`` (``per`` a degree) to those of the picture (``k`` a unit)."""
        s, c, u = math.sin(self.pitch), math.cos(self.pitch), self.per
        to = np.array([[1 / per, 0, box[0] - self.x], [0, 1 / per, box[1] - self.y], [0, 0, 1]])
        round_ = np.eye(3)
        round_[:2, :2] = self._turn
        eye = np.array(
            [[LONG * u, -self.cx * c * u, self.cx * LONG], [0, LONG * s * u - self.cy * c * u, self.cy * LONG], [0, -c * u, LONG]]
        )
        return np.diag([k, k, 1.0]) @ eye @ round_ @ to


@dataclass
class Name:
    text: str
    f: float
    at: np.ndarray  # its place on the map
    size: float
    box: tuple[float, float, float, float]  # round the words from where they start
    track: np.ndarray = field(default_factory=lambda: np.zeros((1, 3)))  # when, and how far from the place its middle is

    def off(self, f: Any) -> np.ndarray:
        return np.stack([np.interp(f, self.track[:, 0], self.track[:, k]) for k in (1, 2)], -1)

    @property
    def half(self) -> tuple[float, float]:
        return _half(self.box, self.size)


@dataclass(frozen=True)
class Ride:
    """What travels, in the picture: where it stands on the ground, its length, the way its front points (radians
    clockwise from the right, on the ground) and how steeply it is seen."""

    x: float
    y: float
    long: float
    head: float
    pitch: float
    box: tuple[float, float, float, float]
    lies: float = 1.0  # 0 on the stage, 1 when the camera has risen
    lift: float = 0.0  # how high it is over the ground
    lean: float = 0.0  # degrees, on the stage


@dataclass
class Said:
    """A number and its words, at rest in the picture."""

    text: str
    size: float
    x: float
    y: float
    f: float
    role: str
    until: float
    box: tuple[float, float, float, float]
    half: tuple[float, float]  # of its card


@dataclass
class Trip:
    """Everything the painter needs."""

    frames: int
    fps: float
    wide: float
    high: float
    middle: float
    way: np.ndarray  # POINTS places along it
    names: list[Name]
    said: list[Said]
    ports: list[float]  # how far along the way each place is, 0 to 1
    lands: list[tuple[str, float]]  # countries that were named, and when
    rises: tuple[float, float]  # the camera, from the stage to the map
    rider: str | None = None
    ship: bool = False
    aspect: float = 1.0  # its width by its height
    aloft: bool = False
    solid: solid.Model | None = None
    flash: float = 1e9  # when a light runs along the whole way
    start: tuple[float, float, float] = (960.0, FOOT, 0.0)  # what travels, on the stage: middle, foot and height
    long: tuple[float, float] = (0.0, 0.0)  # its length at the start and at the end of the way
    facts: list[dict] = field(default_factory=list)
    last: tuple[float, float, float] = (0.0, 0.0, 1.0)  # x, y and units a degree of the last view
    head: float = 0.0  # how far the map is turned in it

    @property
    def steep(self) -> float:
        return UPRIGHT if self.high > self.wide else PITCH

    gaps: tuple[float, float] = (0.0, 0.0)  # its middle stays so far from the first and the last place, as shares of the way
    leaves: float = 0.0  # when it leaves the first place and comes to the last
    comes: float = 0.0
    wide_at: float = 0.0  # when the whole way is seen
    push: float = PUSH  # how much closer it comes after the last place
    _goes: Any = None
    _opens: Any = None  # how the camera goes back, where it has to be sooner than usual

    def far(self, f: Any) -> Any:
        """How far along the way it is at ``f``, 0 to 1."""
        return np.clip(self._goes(f), 0, 1) if self._goes is not None else np.zeros_like(np.asarray(f, float))

    def mid(self, f: Any) -> Any:
        """Where on the way its middle is."""
        a, b = self.gaps
        return a + self.far(f) * (1 - a - b)

    def gone(self, f: float) -> float:
        """How much of the way is drawn: up to what travels, and when it has arrived, to the place itself."""
        if self.rider is None or self._goes is None:
            return float(self.far(f))
        way = float(self.mid(f)) * glide((f - self.leaves + 2.0) / (0.4 * self.fps))  # none before it leaves
        return way + self.gaps[1] * glide((f - self.comes) / (0.3 * self.fps))

    def at(self, s: Any) -> np.ndarray:
        u = np.linspace(0, 1, len(self.way))
        return np.stack([np.interp(s, u, self.way[:, 0]), np.interp(s, u, self.way[:, 1])], -1)

    def _share(self, f: float) -> float:
        """How much of the last view there is at ``f``."""
        if self._goes is None:
            return 1.0
        a, b = min(self.leaves, self.names[0].f + 0.25 * self.fps), self.wide_at
        if self._opens is not None:
            return float(np.clip(self._opens(min(max(f, a), b)), 0, 1))
        return glide((f - a) / max(1.0, b - a)) ** 0.9

    def view(self, f: float) -> View:
        u = self._share(f)
        slow = 1.0 + 0.03 * f / self.frames  # it never stands quite still
        if self._goes is not None and f > self.comes:  # and in the end it goes on towards where the way ends
            slow *= 1.0 + self.push * _on((f - self.comes) / max(1.0, self.frames - self.comes))
        per1 = self.last[2]
        per0 = per1 / CLOSE if self._goes is not None else per1
        cx, cy, pitch = self.wide / 2, self.high / 2, self.steep
        per = math.exp(math.log(per0) * (1 - u) + math.log(per1) * u)
        head = self.head * u
        here = np.array(self.last[:2])
        if self._goes is not None:  # it goes with what travels first, and then back to the view of all of the way
            near = self.at(self.mid(f)) - View(0.0, 0.0, per * slow, self.steep, cx, cy, head).back(cx, 0.62 * self.high)
            part = (1 / per0 - 1 / per) / (1 / per0 - 1 / per1)
            here = near + (here - near) * part
            if f > self.comes:  # in the end it goes on towards where the way ends
                u = _on((f - self.comes) / max(1.0, self.frames - self.comes))
                port = View(*self.last[:2], per1, self.steep, cx, cy, self.head)(self.at([1 - self.gaps[1]]))[0, :2]
                to = port + (np.array([cx, 0.56 * self.high]) - port) * 0.7 * self.push * u
                closer = View(0.0, 0.0, per1 * (1.0 + self.push * u), self.steep, cx, cy, self.head).back(*to)
                here = here + self.at(1 - self.gaps[1]) - closer - self.last[:2]
        a, b = self.rises
        if b > a and f < b:  # up from the ground
            v = glide((f - a) / (b - a))
            low = math.atan((FOOT - HORIZON) / LONG)  # the horizon of the stage
            pitch = low + (self.steep - low) * v
            per *= 2.4 ** (1 - v)
            spot = np.array(self.start[:2]) * (1 - v) + np.array([cx, 0.62 * self.high]) * v
            cy = self.start[1] * (1 - v) + cy * v
            here = self.at(self.mid(f)) - View(0.0, 0.0, per * slow, pitch, cx, cy, head).back(*spot)
        return View(float(here[0]), float(here[1]), per * slow, pitch, cx, cy, head)

    @property
    def side(self) -> int:
        """Where it looks on the stage: 1 to the right, -1 to the left."""
        first = self.at([0.0, 0.25 * (self.ports[1] if len(self.ports) > 1 else 1.0)])
        return -1 if first[1, 0] < first[0, 0] else 1

    def _long(self, u: float) -> float:
        return math.exp(math.log(self.long[0]) * (1 - u) + math.log(self.long[1]) * u)

    def pose(self, f: float) -> Ride | None:
        """What travels, in the picture."""
        if self.rider is None:
            return None
        v, s = self.view(f), float(self.mid(f))
        x, y, near = (float(q) for q in v(self.at([s]))[0])
        long = self._long(self._share(f)) * (0.6 + 0.4 * near)
        a, b = self.rises
        rise = b > a and f < b
        lies = glide((f - a) / (b - a)) if rise else 1.0
        head, box = 0.0, np.array([-0.5, -1 / self.aspect, 0.5, 0.0])
        if self.solid is not None:  # its bow and its stern are both on the way
            half = 0.5 * long / (v.per * near) / self.length
            wait = 0.18 * self.fps  # it begins to turn before a bend and ends after it
            p = v(self.at(np.clip([min(s - half, self.mid(f - wait)), max(s + half, self.mid(f + wait))], 0, 1)))
            head = math.atan2((p[1, 1] - p[0, 1]) / math.sin(v.pitch), p[1, 0] - p[0, 0])
            begin = 0.0 if self.side > 0 else math.pi
            if rise:
                turned = glide((f - a - 0.15 * (b - a)) / (0.85 * (b - a)))
                head = begin + ((head - begin + math.pi) % (2 * math.pi) - math.pi) * turned
            box = self.solid.spread(head, v.pitch)
        if rise:  # from where and how large it is on the stage
            first = self.solid.spread(begin, v.pitch) if self.solid is not None else box
            w = out((f - a) / (0.8 * (b - a)))
            long = self.start[2] / float(first[3] - first[1]) * (1 - w) + long * w
            x -= float(first[0] + first[2]) / 2 * long * (1 - lies)
            y += (6.0 + 10.0 * self.ship - float(first[3]) * long) * (1 - lies)
        lean, up = rock(f, self.fps) if self.ship or self.aloft else (0.0, 0.0)
        lift = (ALOFT * (1 - lies) + (0.10 * long + 8) * lies if self.aloft else 0.0) + up * (1 - lies)
        l, t, r, d = (float(q) for q in box * long)
        return Ride(x, y, long, head, v.pitch, (x + l - 3, y - lift + t - 3, x + r + 3, y + d + 5), lies, lift, lean * (1 - lies))

    @property
    def runs(self) -> float:
        """How long the light runs along the way: it has gone before the scene ends."""
        return max(6.0, min(0.72 * self.fps, (self.frames - 0.6 * self.fps - self.flash) / 1.25))

    @property
    def length(self) -> float:
        """Of the way, in degrees."""
        return max(1e-9, float(np.hypot(*np.diff(self.way, axis=0).T).sum()))


class Planner:
    """The trip for the steps of a scene from its map on."""

    def __init__(self, steps: Sequence[dict], on: Sequence[int], frames: int, fps: float, size: tuple[float, float], look: Look,
                 rider: tuple[str, str, float] | None, start: tuple[float, float, float] | None, floor: float, wider: float = 1.0):  # fmt: skip
        """``rider``: what travels, its pictogram, its width by its height, and its breadth by its length as it
        is seen from above (0: there is no such picture). ``start``: where it stands on the stage."""
        self.w, self.h, self.look, self.fps, self.frames, self.floor = *size, look, fps, frames, floor
        self.wider = wider
        places = [s for s in steps if s.get("place")]
        at = [(float(s["place"]["lon"]), float(s["place"]["lat"])) for s in places]
        icon = rider[1] if rider else ""
        ways, goes = travel(icon, at)
        lons = np.array([q[0] for q in [*at, *(q for way in ways or () for q in way)]])
        middle = float(
            min(
                range(-180, 180, 5),
                key=lambda m: (float(np.ptp((lons - m + 540) % 360)), abs(float(((lons - m + 540) % 360 - 180).mean()))),
            )
        )
        spots = [np.array(S.flat_map(*q, middle)) for q in at]
        legs = []
        for k, (a, b) in enumerate(zip(spots, spots[1:])):
            if ways:
                leg = relief.by_water(np.array([a, *(S.flat_map(*q, middle) for q in ways[k]), b]), middle)
                if leg is None or relief.ashore(leg, middle):
                    raise NoWay("the way over the sea would cross land")
                legs.append(leg)
            else:
                bow = np.array([-(b - a)[1], (b - a)[0]]) * (0.0 if icon in sea.ROAD else 0.16)
                bow = -bow if bow[1] > 0 else bow  # it bends to the north
                u = np.linspace(0, 1, 40)[:, None]
                legs.append(a + (b - a) * u + bow * 4 * u * (1 - u))
        long = [float(np.hypot(*np.diff(q, axis=0).T).sum()) for q in legs]
        if legs and min(long) < 0.02:
            raise NoWay("two of the places are the same on a map")
        way = np.vstack([evenly(q, 1200) for q in legs]) if legs else np.array([spots[0], spots[0]])
        ports = [0.0, *np.cumsum(long) / max(sum(long), 1e-9)] if legs else [0.0]
        words = [float(on[s["word"]]) for s in places]
        first = words[0]
        rises = (max(0.0, first - LEAD_S * fps), 0.0)
        rises = (rises[0], rises[0] + CRANE_S * fps) if start is not None else (0.0, 0.0)
        self.trip = t = Trip(frames, fps, self.w, self.h, middle, evenly(way, POINTS) if legs else way, [], [], ports, [], rises)
        if rider is not None and goes:
            t.rider, t.ship, t.aspect = rider[0], icon in sea.SHIPS, rider[2]
            t.aloft = vehicles.flies(icon)
            t.solid = solid.Model(icon, look) if solid.known(icon) else None
            long = 0.21 * self.w if t.solid else 0.6 * min(0.27 * self.h * min(1.0, rider[2]), 0.21 * self.w)
            t.long = (0.80 * long, 0.58 * long) if self.h > self.w else (0.48 * long, 0.31 * long)
        if start is not None:
            t.start = start
        for s, p, f in zip(places, spots, words):
            text = " ".join((s.get("label") or {}).get("words", []))
            t.names.append(Name(text, f, p, NAME, letters.measure(text, NAME, look)))
            if s["place"]["land"].lower() == text.lower():
                t.lands.append((s["place"]["land"], f))
        t.facts = [{"f": float(on[s["word"]]), "word": s["word"], "do": s["do"], "of": s["of"]} for s in steps]
        if legs:
            says = [float(on[s["word"]]) for s in steps if s["do"] == "number" and on[s["word"]] > words[-1]]
            self._go(words, min(says, default=1e9))
        self._last()
        if legs and t.rider is not None:
            self._fits()
            self._ends()
        if legs:
            self._open()
        self._close()
        self._names()
        t.flash = min((float(on[s["word"]]) for s in steps if s["do"] == "number"), default=1e9)
        t.flash = max(t.flash, t.comes + 0.1 * fps)  # when it has arrived
        for s in steps:
            if s["do"] in ("number", "label"):
                self._say(s, float(on[s["word"]]), float(on[min((s.get("label") or {}).get("on") or [s["word"]])]))

    def _go(self, words: list[float], says: float) -> None:
        """When it is where: at each place on its word, and it only slows down there. To the last of several it has
        longer, but it is there when a number is said (``says``)."""
        from scipy.interpolate import PchipInterpolator  # noqa: PLC0415

        t, fps = self.trip, self.fps
        ports, last = (
            t.ports,
            max(
                words[-1] + 0.12 * fps,
                min(words[-1] + (LAST_S if len(t.ports) > 2 else AFTER_S) * fps, self.frames - 1.1 * fps, says - 0.08 * fps),
            ),
        )
        t.leaves = max(words[0] + 0.10 * fps, min(words[0] + READ_S * fps, words[1] - 0.6 * fps))
        if words[1] - t.leaves < 0.35 * fps:
            t.leaves = words[1] - 0.35 * fps
        xs = [t.leaves]
        for k in range(1, len(ports)):  # as fast as on the rest of the way, but not before the word nor long after it
            even = xs[-1] + (last - xs[-1]) * (ports[k] - ports[k - 1]) / max(1e-9, 1 - ports[k - 1])
            soon = words[k] + 0.12 * fps
            late = last if k == len(ports) - 1 else min(words[k] + AFTER_S * fps, max(soon, words[k + 1] - READ_S * fps))
            if len(xs) > 1:  # it does not dawdle on a short leg after a long one
                late = min(
                    late, xs[-1] + 1.1 * (xs[-1] - xs[-2]) * (ports[k] - ports[k - 1]) / max(1e-9, ports[k - 1] - ports[k - 2])
                )
            xs.append(max(xs[-1] + 2.0, soon, min(even, late)))
        t.comes, t.wide_at = xs[-1], min(xs[-1], words[-1] + 0.12 * fps) + 0.35 * fps
        t._goes = PchipInterpolator([xs[0] - 20 * fps, *xs, xs[-1] + 20 * fps], [0.0, *map(float, ports), 1.0])

    def _fits(self) -> None:
        """How large a ship is in the last view: as large as the waters it goes through there have room for."""
        t = self.trip
        if not t.ship or t.solid is None:
            return
        at = t.at(np.linspace(0.5, 1.0, 40))
        ahead = np.gradient(at, axis=0)
        ahead /= np.maximum(np.hypot(*ahead.T), 1e-9)[:, None]
        for much in (1.0, 0.86, 0.74, 0.64):
            half = 0.5 * much * t.long[1] / t.last[2]
            hull = at[:, None] + ahead[:, None] * np.linspace(-half, half, 9)[None, :, None]
            if relief.dry(hull.reshape(-1, 2), t.middle).mean() < 0.12:
                break
        t.long = (t.long[0], t.long[1] * much)

    def _ends(self) -> None:
        """It stands clear of the first and the last place: half its length, and a little."""
        t = self.trip
        v = t.last[2]
        first, last = 0.56 * t._long(0.0) / (v / CLOSE) / t.length, (0.5 * t._long(1.0) + 15.5) / v / t.length
        need, port = last * t.length, t.at(1.0)
        while last < 0.4 and float(np.hypot(*(t.at(1 - last) - port))) < need:  # where the way bends before the port
            last += 0.002
        much = max(1.0, (first + last) / 0.5)
        t.gaps = (first / much, last / much)

    def _open(self) -> None:
        """The camera goes back as soon as the next place needs it: a place is in the picture when it is named, and it
        stays there."""
        from scipy.interpolate import PchipInterpolator  # noqa: PLC0415

        t, fps = self.trip, self.fps
        xs, us = [min(t.leaves, t.names[0].f + 0.25 * fps)], [0.0]
        marks = [n.f + 0.06 * fps for n in t.names]
        low = min(self.floor - 40, 0.90 * self.h)  # without captions the strip under them is free, but not up to the edge
        for f in sorted({*marks[1:], *np.arange(marks[1], t.wide_at - 2, 0.25 * fps)}):
            if not xs[-1] + 2 < f < t.wide_at - 2:
                continue
            named = np.array([n.at for n, m in zip(t.names, marks) if m <= f])
            usual = max(us[-1], t._share(f))
            for u in np.linspace(usual, 1, 40):
                t._opens = lambda _, u=u: u
                x, y = t.view(f)(named)[:, :2].T
                if 0.08 * self.w < x.min() and x.max() < 0.92 * self.w and 0.10 * self.h < y.min() and y.max() < low:
                    break
            t._opens = None
            xs.append(f), us.append(float(u))
        if len(xs) > 1:
            t._opens = PchipInterpolator([xs[0] - 9.0, *xs, t.wide_at, t.wide_at + 9.0], [0.0, *us, 1.0, 1.0])

    def _close(self) -> None:
        """The camera comes closer in the end only as far as the whole way stays well inside the picture."""
        t = self.trip
        side = 0.07 * self.w
        for t.push in (PUSH, 0.02):
            q = t.view(t.frames - 1.0)(t.way[::FLOW])[:, :2]
            if (q.min(0) > side).all() and q[:, 0].max() < self.w - side and q[:, 1].max() < self.floor - 40:
                return

    def _last(self) -> None:
        """The last view. In an upright picture the map is turned when the way then fills it much better, and never upside
        down; in a wide one north stays up."""
        best = 0.0
        for turn in (0, 10, -10, 20, -20, 30, -30) if self.h > self.w else (0,):
            got = self._all(math.radians(turn))
            if (worth := got[2] * (1 - 0.002 * abs(turn)) * (1 if turn == 0 else 0.95)) > best:
                best, self.trip.last, self.trip.head = worth, got, math.radians(turn)

    def _all(self, head: float) -> tuple[float, float, float]:
        """The view of all of the way, with room for names."""
        t = self.trip
        pts = t.way[:: max(1, len(t.way) // 160)]
        side, top = (0.12 if self.h > self.w else 0.17) * self.w, (0.27 if self.h > self.w else 0.24) * self.h
        room = (side, top, self.w - side, min(self.floor - 0.09 * self.h, 0.80 * self.h))
        (x, y), per = (pts.min(0) + pts.max(0)) / 2, 8.0
        cx, cy = self.w / 2, self.h / 2
        for _ in range(60):
            q = View(float(x), float(y), per, t.steep, cx, cy, head)(pts)
            lo, hi = q[:, :2].min(0), q[:, :2].max(0)
            much = min((room[2] - room[0]) / max(hi[0] - lo[0], 1e-3), (room[3] - room[1]) / max(hi[1] - lo[1], 1e-3))
            per = min(per * min(1.25, much), self.w / LEAST)
            mid = View(float(x), float(y), per, t.steep, cx, cy, head).back(
                (lo[0] + hi[0]) / 2 + cx - (room[0] + room[2]) / 2, (lo[1] + hi[1]) / 2 + cy - (room[1] + room[3]) / 2
            )
            x, y = np.array([x, y]) * 0.4 + mid * 0.6
        return float(x), float(y), float(per / self.wider)

    # ------------------------------------------------------------------------------------------- where words can stand
    def _walls(self, f: np.ndarray) -> tuple[list[View], np.ndarray, list[np.ndarray]]:
        """The camera, the box of what travels and the points of the way that has been gone, at each of ``f``."""
        t = self.trip
        views = [t.view(v) for v in f]
        box = np.array([p.box if (p := t.pose(v)) else (1e6, 1e6, 1e6, 1e6) for v in f])
        ways = []
        for v, view in zip(f, views):
            n = int(t.gone(v) * (POINTS - 1))
            ways.append(view(t.way[: n + 1 : FLOW])[:, :2] if t._goes is not None else np.zeros((0, 2)))
        return views, box, ways

    def _names(self) -> None:
        """Each name beside its place; it moves aside when something comes by."""
        t = self.trip
        fs = np.unique(np.concatenate([np.arange(max(0.0, t.names[0].f), t.frames, 2.0), [t.frames - 1.0]]))
        views, box, ways = self._walls(fs)
        pins = [np.array([v(n.at)[0, :2] for v in views]) for n in t.names]
        late = fs > t.comes
        if any(((p < 34) | (p > (self.w - 34, self.floor)))[late].any() for p in pins):
            raise NoWay("a place would leave the picture")
        order, wrong = list(range(len(t.names))), ""
        for _ in range(4):
            done: dict[int, np.ndarray] = {}  # the boxes of the names that have a place
            for i in order:
                n, there = t.names[i], fs >= t.names[i].f
                walls = [(box, GAP), *((np.where(fs[:, None] >= t.names[k].f, b, 1e6), GAP) for k, b in done.items())]
                walls += [(np.concatenate([p, p], 1), 20.0) for k, p in enumerate(pins) if k != i]
                track = self._track(n, fs, there, pins[i], walls, ways)
                if track is None:
                    wrong = n.text
                    order = [i, *(k for k in order if k != i)]  # the hardest first
                    break
                n.track = track
                m = pins[i] + n.off(fs)
                done[i] = np.concatenate([m - n.half, m + n.half], 1)
            else:
                return
        raise NoWay(f"there is no clear place for {wrong!r} on the map")

    def _track(
        self, n: Name, fs: np.ndarray, there: np.ndarray, pin: np.ndarray, walls: list, ways: list[np.ndarray]
    ) -> np.ndarray | None:
        """Where the name is all the time: the cheapest way through the places that are clear, near its own and seldom moving."""
        half = np.array(n.half)
        spots, dear = [], []  # clear of its own place
        for far in (26.0, 60.0, 110.0, 170.0, 240.0):
            for a in np.radians(np.arange(0, 360, 15)):
                x, y = math.cos(a) * (half[0] + far), math.sin(a) * (half[1] + far)
                if max(abs(x) - half[0], abs(y) - half[1]) < 18.0:
                    continue
                spots.append((x, y))
                dear.append(far + 10 * abs(math.sin(a)) + 5 * (math.sin(a) > 0))
        off, first = np.array(spots), int(np.argmax(there))
        time = np.arange(first, len(fs))
        inner = np.array([28.0, 28.0]), np.array([self.w - 28.0, self.floor - 8.0])

        def bad(m: np.ndarray, j: int, more: float) -> np.ndarray:
            """Which of the middles ``m`` are not clear at moment ``j``."""
            b = np.concatenate([m - half, m + half], 1)
            no = np.zeros(len(m), bool)
            if -120 < pin[j, 0] < self.w + 120 and -80 < pin[j, 1] < self.h + 80 and fs[j] > n.f + 3:
                no |= (b[:, :2] < inner[0]).any(1) | (b[:, 2:] > inner[1]).any(1)
            for w, gap in walls:
                no |= _meet(b, w[j : j + 1], gap * more)
            if len(q := ways[j]):
                dx = np.maximum(np.maximum(b[:, :1] - q[None, :, 0], q[None, :, 0] - b[:, 2:3]), 0)
                dy = np.maximum(np.maximum(b[:, 1:2] - q[None, :, 1], q[None, :, 1] - b[:, 3:4]), 0)
                no |= (np.hypot(dx, dy) < 11.0 * more).any(1)
            return no

        step = np.hypot(*(off[:, None] - off[None]).transpose(2, 0, 1))
        move = np.where(step > 95.0, np.inf, 0.9 * step + 90.0 * (step > 0))
        cost = np.where(bad(pin[first] + off, first, 1.0), np.inf, dear)
        came, shut = [], bad(pin[first] + off, first, 1.0)
        for j in time[1:]:
            total = cost[:, None] + move
            came.append(total.argmin(0))
            shut |= (no := bad(pin[j] + off, j, 1.0))
            cost = total.min(0) + np.where(no, np.inf, np.array(dear) * 0.3)
        k = int(np.argmin(cost))
        if (still := np.where(~shut, dear, np.inf)).min() < np.inf:  # a name moves only when it has to
            return np.concatenate([[fs[first]], off[int(np.argmin(still))]])[None]
        if not np.isfinite(cost[k]):
            return None
        row = [k]
        for c in reversed(came):
            row.append(int(c[row[-1]]))
        at = off[row[::-1]]
        for wide in (6, 4, 2, 1, 0):  # round its corners as far as it stays clear
            soft = np.stack(
                [
                    np.convolve(np.pad(at[:, c], wide, mode="edge"), np.ones(2 * wide + 1) / (2 * wide + 1), "valid")
                    for c in (0, 1)
                ],
                1,
            )
            if not any(bad(pin[j : j + 1] + soft[i : i + 1], j, 0.35)[0] for i, j in enumerate(time)):
                return np.concatenate([fs[time][:, None], soft], 1)
        return None

    def _say(self, step: dict, f: float, own: float = 0.0) -> None:
        """A number where the map has room for it as long as it is there."""
        t = self.trip
        for w in t.said:
            w.until = min(w.until, max(f - GONE_S * self.fps, w.f + 0.5 * self.fps))
        big = number(step) if step.get("value") is not None else ""
        words = " ".join((step.get("label") or {}).get("words", []))
        late = max(f + 2.0, min(own, t.frames - 0.9 * self.fps)) if big else f  # on its own word
        fs = np.unique(np.concatenate([np.arange(max(0.0, f), t.frames, 3.0), [t.frames - 1.0]]))
        views, box, ways = self._walls(fs)
        tags = [_strip(n, v, g) for n in t.names for v, g in zip(views, fs) if g >= n.f]
        inner = np.stack(np.meshgrid(np.linspace(0.05, 0.95, 7), np.linspace(0.05, 0.95, 7)), -1).reshape(-1, 2)
        whole = np.vstack([v(t.way[::FLOW])[:, :2] for v in views[:: max(1, len(views) // 6)]])
        spots = []
        for size in (NUMBER, 160.0, 130.0, 104.0):
            small = 74.0 if big else 70.0
            b = self._measure(big, size, "number") if big else (0.0, 0.0, 0.0, 0.0)
            c = self._measure(words, small, "label") if words else (0.0, 0.0, 0.0, 0.0)
            hw, hh = _half(c, small) if words else (0.0, 0.0)  # its words are on a strip, as the names are
            bw, bh = _card(b, size) if big else (0.0, 0.0)  # so is the number: it can be read over any land and sea
            wide = 2 * max(bw, hw)
            below = (bh - size / 2 + 5.0 + hh + small / 2) if big else 0.0  # from line to line
            up, down = (bh + size / 2 if big else hh + small / 2), (below + hh - small / 2 if words else bh - size / 2)
            best = None
            for x in np.linspace(70, self.w - 70 - wide, 24):
                for y in np.linspace(60 + up, self.floor - 30 - down, 18):
                    r = np.array([x, y - up, x + wide, y + down])
                    if (
                        any(_meet(r[None], np.array(q)[None], 26.0)[0] for q in tags)
                        or _meet(np.tile(r, (len(box), 1)), box, 30.0).any()
                    ):
                        continue
                    if (gap := _near(r, whole)) < 22:
                        continue
                    cost = (
                        0.35 * abs((r[0] + r[2]) / 2 - self.w / 2) + 0.25 * abs((r[1] + r[3]) / 2 - self.h / 2) - min(gap, 90.0)
                    )
                    q = views[-1].back(*(r[:2] + inner * (r[2:] - r[:2])).T)
                    cost += 900 * relief.dry(q, t.middle).mean()  # in the open sea if there is any, and not off the map
                    cost += 600 * (q[:, 1] > relief.SOUTH - 16).mean()
                    if best is None or cost < best[0]:
                        best = (cost, x, y)
            if best is None:
                continue
            spots.append((best[0] + 1.6 * (NUMBER - size), size, small, b, c, wide / 2, below, *best[1:]))
        if spots:  # a little smaller if it then lies in the open sea, and not on the land it is about
            _, size, small, b, c, half, below, x, y = min(spots)  # both cards are as wide as the wider one
            if big:
                t.said.append(Said(big, size, x + half - (b[0] + b[2]) / 2, y, f, "number", 1e9, b, (half, _card(b, size)[1])))
            if words:
                t.said.append(
                    Said(words, small, x + half - (c[0] + c[2]) / 2, y + below, late, "label", 1e9, c, (half, _half(c, small)[1]))
                )
            return
        raise NoWay(f"the map has no room for {big or words!r}")

    def _measure(self, text: str, size: float, role: str) -> tuple[float, float, float, float]:
        return letters.measure(text, size, self.look, role)


def _on(u: float) -> float:
    """A move that starts gently and does not come to rest: 0 to 1 at 1, and further."""
    return u * u * (3 - u) / 2 if u < 1 else 1 + 1.5 * (u - 1) if u > 1 else 1.0


def _half(box: tuple[float, float, float, float], size: float) -> tuple[float, float]:
    """Half the width and height of the strip for words of that box."""
    return (box[2] - box[0]) / 2 + 0.64 * size, 0.96 * size


def _card(box: tuple[float, float, float, float], size: float) -> tuple[float, float]:
    """The same for a number."""
    return (box[2] - box[0]) / 2 + 0.26 * size, 0.74 * size


def _strip(n: Name, v: View, f: float) -> tuple[float, float, float, float]:
    x, y, _ = v(n.at)[0]
    (hw, hh), (dx, dy) = n.half, n.off(f)
    return x + dx - hw, y + dy - hh, x + dx + hw, y + dy + hh


def _meet(a: np.ndarray, b: np.ndarray, gap: float) -> np.ndarray:
    return (a[:, 0] < b[:, 2] + gap) & (b[:, 0] < a[:, 2] + gap) & (a[:, 1] < b[:, 3] + gap) & (b[:, 1] < a[:, 3] + gap)


def _near(b: np.ndarray, q: np.ndarray) -> float:
    dx = np.maximum(np.maximum(b[0] - q[:, 0], q[:, 0] - b[2]), 0)
    dy = np.maximum(np.maximum(b[1] - q[:, 1], q[:, 1] - b[3]), 0)
    return float(np.hypot(dx, dy).min())


class Film(film.Film):
    """Paints a `Trip`: first the stage it begins on, then the land. The shutter's moments are whole pictures here, as many
    as the fastest point needs."""

    def __init__(self, trip: Trip, stage: film.Film | None, art: dict[str, Cutout], look: Look, size: tuple[int, int]):
        self.trip, self.stage, self.look, (self.w, self.h) = trip, stage, look, size
        self.k, self.win = size[1] / trip.high, Window(0.0, 0.0, trip.wide, trip.high)
        if trip.rider is not None:
            c = art[trip.rider]
            self.art = {trip.rider: c}
            self.levels, self.soft = {trip.rider: film._levels(c.rgba)}, {trip.rider: film._soft(c.rgba[..., 3])}
            self.feet = {trip.rider: film._foot(c.rgba[..., 3], self.soft[trip.rider].shape)}
        self._finish()
        self.sheets = self._sheets()
        self.strips_ = [letters.strip(n.text, n.size, look, self.k, n.half, 5 + i) for i, n in enumerate(trip.names)]
        self.said = [
            [self._note(w, 40 + i), *(letters.parts(w.text, w.size, w.role, look, self.k) if w.role == "number" else [])]
            for i, w in enumerate(trip.said)
        ]
        self.pin = letters.pin(look, self.k)
        self.far_in: tuple[np.ndarray, relief.Box, float] | None = None
        self.lit = [relief.rings_in((-540.0, -180.0, 540.0, 180.0), trip.middle, name) for name, _ in trip.lands]

    def _note(self, w: Said, seed: int) -> letters.Part:
        big = w.role == "number"  # its signs are cut out one by one and lie on the card
        rgba, shade, up = letters.strip("" if big else w.text, w.size, self.look, self.k, w.half, seed)
        x, y = (w.box[0] + w.box[2]) / 2 - rgba.shape[1] / up / 2, -w.size / 2 - rgba.shape[0] / up / 2
        return letters.Part(rgba, shade, x, y, up)

    def _sheets(self) -> list[tuple[np.ndarray, relief.Box, float]]:
        """The map, large near the start of the way and smaller for all of it, each only as far as it is seen."""
        t = self.trip
        fs = np.arange(0, t.frames + 1.0)
        views = [v for f in fs if (v := t.view(f)).pitch > math.radians(14)]
        most, least = max(v.per for v in views), min(v.per for v in views)
        steps = max(1, math.ceil(math.log(most / least, 2) - 0.2))
        thick = 3.6 / math.sqrt(most * least)  # a sheet of paper: degrees
        out = []
        for n in range(steps):
            per = most / 2**n
            mine = [v for v in views if (n == 0 or v.per <= per * 1.02) and (n == steps - 1 or v.per >= per / 2 * 0.70)]
            pts = []
            for v in mine:  # a finer sheet is only laid where the ground is near
                top = max(0.0, v.horizon + 130)
                if n < steps - 1:
                    top = max(
                        top, float(View(0.0, 0.0, 1.0, v.pitch, v.cx, v.cy)(np.array([[0.0, -LONG / math.cos(v.pitch)]]))[0, 1])
                    )
                pts.append(v.back([0, t.wide, 0, t.wide], [top] * 2 + [t.high] * 2))
            pts = np.vstack(pts)
            (x0, y0), (x1, y1) = pts.min(0) - 0.5, pts.max(0) + 0.5
            y0, y1 = max(y0, -168.0), min(y1, 139.0)
            x0, x1 = max(x0, -400.0), min(x1, 400.0)
            per *= self.k * (1.0 if n < steps - 1 else 1.12)
            per *= min(1.0, math.sqrt(MOST / ((x1 - x0) * (y1 - y0) * per * per)))
            box = (float(x0), float(y0), float(x1), float(y1))
            out.append((relief.sheet(self.look, box, t.middle, per, thick, bool(t.lands)), box, per))
        if t.rises[1] > t.rises[0]:  # when the camera rises it sees as far as the land goes
            x = float(t.at(0.0)[0])
            per = min(12.0 * self.k, 0.5 * out[-1][2])
            if out[-1][1][0] > x - 175 or out[-1][1][2] < x + 175 or out[-1][1][1] > -168:
                box = (max(-400.0, x - 175), -168.0, min(400.0, x + 175), 139.0)
                out.append((relief.sheet(self.look, box, t.middle, per, max(thick, 1.2 / per), False), box, per))
        return out

    # -------------------------------------------------------------------------------------------- the land
    def _land(self, v: View, behind: np.ndarray | None = None, edge: float = 0.0) -> np.ndarray:
        """The map as it is seen; far away it fades into what is ``behind`` it, or, with an ``edge``,
        ends where things are so small."""
        rows = self.sheets
        want = v.per * self.k
        sea_ = tuple(float(c) * 255 for c in rgb(self.look.sea[0]))
        size, img, last = (self.w, self.h), None, 1.0
        for sheet, box, per in reversed(rows):  # each finer one over the last, as soon as it says more
            part = 1.0 if img is None else min(1.0, max(0.0, want / last - 0.80) / 0.18)
            if part <= 0:
                break
            m = v.matrix(box, per, self.k)
            if img is None:
                img = cv2.warpPerspective(
                    sheet, m, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=sea_
                )
            else:
                got = cv2.warpPerspective(
                    sheet, m, size, dst=img.copy(), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_TRANSPARENT
                )
                img = got if part >= 1 else cv2.addWeighted(img, 1 - part, got, part, 0)
            last = per
        assert img is not None
        across = [0.0, self.trip.wide] if v.head else [v.cx]  # along a row it changes evenly
        y = np.stack([v.back(np.full(self.h, x), np.maximum(np.arange(self.h) / self.k, v.horizon + 1))[:, 1] for x in across], 1)
        if v.head:
            y = y[:, :1] + (y[:, 1:] - y[:, :1]) * np.linspace(0, 1, self.w)[None]
        fade = np.clip(np.maximum((relief.NORTH - 14.0 - y) / 14.0, (y - relief.SOUTH) / 22.0), 0, 1)
        # round the pole there is water, and in the south ice
        far = rgb(self.look.sea[0]) if y.mean() < 0 else rgb(self.look.sky[1])
        if fade.any():
            rows = np.flatnonzero(fade.any(1))
            part = (fade[rows] ** 2 * (3 - 2 * fade[rows]))[..., None].astype(np.float32)
            img[rows] = (img[rows] * (1 - part) + far * 255 * part + 0.5).astype(np.uint8)
        if v.pitch < self.trip.steep - 1e-6:  # far away it fades into the sky
            y = np.arange(self.h) / self.k - v.cy
            z = 1 - y * math.cos(v.pitch) / np.maximum(LONG * math.sin(v.pitch) + y * math.cos(v.pitch), 1.0)
            fade = np.clip((z - 1.9) / 5.0, 0, 1) ** 0.7 if edge <= 0 else np.clip((z * edge - 0.93) / 0.16, 0, 1)
            fade = fade[:, None, None]
            under = rgb(self.look.sky[1]) * 255 if behind is None else behind
            img = (img * (1 - fade) + under * fade + 0.5).astype(np.uint8)
        return img

    def _light(self, img: np.ndarray, v: View, t: float) -> None:
        """A country that was named is lit."""
        for (_, f), rings in zip(self.trip.lands, self.lit):
            u = out((t - f) / (0.35 * self.trip.fps))
            if u <= 0:
                continue
            m = np.zeros((self.h, self.w), np.uint8)
            for q in rings:
                p = v(q)[:, :2] * self.k
                if p[:, 0].max() > 0 and p[:, 1].max() > 0 and p[:, 0].min() < self.w and p[:, 1].min() < self.h:
                    cv2.fillPoly(m, [np.int32(np.clip(p, -9000, 9000) * 16)], 255, cv2.LINE_AA, 4)
            m = cv2.convertScaleAbs(m, alpha=0.46 * u)
            film._over(img, cv2.merge([*(cv2.convertScaleAbs(m, alpha=float(c)) for c in rgb(self.look.way)), m]))

    def _way(self, img: np.ndarray, v: View, t: float) -> None:
        """The thread that lies where it has been: stitches of the same length all the way."""
        trip, k = self.trip, self.k
        if trip._goes is None or (s := trip.gone(t)) <= 0:
            return
        long = float(np.hypot(*np.diff(trip.way, axis=0).T).sum())
        step = 0.0155 * trip.wide / trip.last[2]
        n = max(6, round(long / step))
        row = []
        for i in range(math.ceil(s * n)):
            a, b = i / n, min(s, (i + 0.64) / n)
            if b > a:
                p = v(trip.at(np.linspace(a, b, 14)))
                row.append((np.int32(p[:, :2] * k * 16), float(p[0, 2])))
        box = np.zeros((self.h, self.w), np.uint8)
        wide = lambda z, more=0.0: max(1, round((8.5 * min(1.25, z) + more) * k))  # noqa: E731
        for p, z in row:
            cv2.polylines(box, [p + np.int32([round(2.5 * k * 16), round(4 * k * 16)])], False, 255, wide(z), cv2.LINE_AA, 4)
        dark = cv2.convertScaleAbs(cv2.blur(box, (film._odd(5 * k),) * 2), alpha=0.42)
        cv2.multiply(img, cv2.LUT(cv2.merge([dark, dark, dark]), self.tint), img, 1 / 255)
        for colour, more, up in ((self.look.way, 0.0, 0.0), ("#ffffff", -6.0, -1.4)):
            box[:] = 0
            for p, z in row:
                cv2.polylines(box, [p + np.int32([0, round(up * k * 16)])], False, 255, wide(z, more), cv2.LINE_AA, 4)
            m = box if more == 0 else cv2.convertScaleAbs(box, alpha=0.16)
            if more and s >= 1:  # a light goes slowly along it as long as it lies there
                box[:] = 0
                for i, (p, z) in enumerate(row):
                    glow = max(0.0, math.sin(2 * math.pi * (2.0 * i / n - t / trip.fps / 2.2))) ** 3
                    cv2.polylines(
                        box, [p + np.int32([0, round(up * k * 16)])], False, round(40 + 90 * glow), wide(z, more), cv2.LINE_AA, 4
                    )
                m = box
            film._over(img, cv2.merge([*(cv2.convertScaleAbs(m, alpha=float(c)) for c in rgb(colour)), m]))

        u = (t - trip.flash) / trip.runs
        if 0 < u < 1.25:  # with the number the whole way is run once more, from its start to its end
            tip = glide(min(1.0, u)) if u < 1 else 1.0
            back = max(0.0, tip - 0.30 * min(1.0, 4 * u) * (1 if u < 1 else 1 - (u - 1) / 0.25))
            at = v(trip.at(np.linspace(back, tip, 60)))
            box[:] = 0
            for i in range(59):
                p = np.int32(at[i : i + 2, :2] * k * 16)
                cv2.polylines(box, [p], False, round(255 * ((i + 1) / 59) ** 1.3), wide(1.0, 3.0 * i / 59), cv2.LINE_AA, 4)
            film._over(img, cv2.merge([*(cv2.convertScaleAbs(box, alpha=float(c)) for c in rgb(self.look.cloud)), box]))

    def _wake(self, img: np.ndarray, p: Ride, t: float) -> None:
        """The water a ship leaves behind it: two light lines that part, as long as it is fast."""
        trip, k = self.trip, self.k
        if not trip.ship or trip._goes is None:
            return
        gone = float(np.hypot(*np.diff([trip.view(t)(trip.at([trip.mid(q)]))[0, :2] for q in (t - 1.5, t)], axis=0)[0]))
        fast = min(1.0, gone / 5.0) * p.lies
        if fast < 0.05:
            return
        c, s, flat = math.cos(p.head), math.sin(p.head), math.sin(p.pitch)
        box = np.zeros((self.h, self.w), np.uint8)
        back, away = np.linspace(0, 1, 14), np.linspace(0, 1, 14) ** 0.8
        for side in (-1, 1):
            x, y = -(0.30 + 0.75 * fast * back) * p.long, side * (0.10 + 0.17 * away) * p.long
            q = np.stack([p.x + x * c - y * s, p.y + (x * s + y * c) * flat], 1) * k
            for i in range(13):
                cv2.line(box, *(tuple(int(v) for v in np.round(q[j] * 16)) for j in (i, i + 1)), round(215 * fast * (1 - back[i])),
                         max(1, round((3.4 - 2.0 * back[i]) * k)), cv2.LINE_AA, 4)  # fmt: skip
        film._over(img, cv2.merge([*(cv2.convertScaleAbs(box, alpha=float(c)) for c in rgb(self.look.cloud)), box]))

    def _comes(self, img: np.ndarray, v: View, t: float) -> None:
        """A ring goes out from the place where it has arrived."""
        trip, u = self.trip, (t - self.trip.comes) / (0.55 * self.trip.fps)
        if trip.rider is None or trip._goes is None or not 0 < u < 1:
            return
        x, y, _ = v(trip.names[-1].at)[0] * self.k
        box, far = np.zeros((self.h, self.w), np.uint8), (12 + 58 * out(u)) * self.k
        cv2.ellipse(box, (round(x * 16), round(y * 16)), (round(far * 16), round(far * math.sin(v.pitch) * 16)), 0, 0, 360,
                    round(235 * (1 - u) ** 0.8), thickness=max(1, round((7 - 4 * u) * self.k)), lineType=cv2.LINE_AA,
                    shift=4)  # fmt: skip
        film._over(img, cv2.merge([*(cv2.convertScaleAbs(box, alpha=float(c)) for c in rgb(self.look.way)), box]))

    def _thread(self, img: np.ndarray, n: Name, v: View, t: float) -> None:
        """From a place to its name, when the name had to go further away."""
        u = min(1.0, (t - n.f + 0.5) / (0.24 * self.trip.fps))
        x, y, _ = v(n.at)[0]
        l, top, r, low = _strip(n, v, t)
        to = np.array([min(max(x, l + 24), r - 24), min(max(y, top + 12), low - 12)])
        far = float(np.hypot(max(l - x, x - r, 0.0), max(top - y, y - low, 0.0)))
        if u <= 0 or far < 44.0:
            return
        line = np.int32(np.array([[x, y], to]) * self.k * 16)
        box = np.zeros((self.h, self.w), np.uint8)
        dark = round(255 * u * min(1.0, (far - 44.0) / 16.0))
        cv2.polylines(box, [line], False, dark, max(1, round(4.0 * self.k)), cv2.LINE_AA, 4)
        film._over(img, cv2.merge([*(cv2.convertScaleAbs(box, alpha=float(c)) for c in rgb(self.look.line)), box]))

    # -------------------------------------------------------------------------------------------- what stands on it
    def _flat(self, img: np.ndarray, src: np.ndarray, shade: np.ndarray, x: float, y: float, s: float, turn: float, fade: float,
              off: float, sy: float = 1.0) -> None:  # fmt: skip
        """A small sheet round ``x``, ``y`` with its shadow."""
        h, w = src.shape[:2]
        a = math.radians(turn)
        c, q = math.cos(a) * s, math.sin(a) * s
        m = np.array([[c, -q, 0], [q * sy, c * sy, 0]], np.float64)
        m[:, 2] = np.array([x * self.k, y * self.k]) - m[:, :2] @ (w / 2, h / 2)
        d = m.copy()
        d[:, 2] += (0.7 * off * self.k, off * self.k)
        self._darken([img], shade, d, 0.62 * fade)
        self._put(img, src, m, fade)

    def _moment(self, t: float) -> np.ndarray:
        trip = self.trip
        v = trip.view(t)
        a, b = trip.rises
        img = self._rise(v, t) if t < b and self.stage is not None else self._land(v)
        self._light(img, v, t)
        self._way(img, v, t)
        self._comes(img, v, t)
        return img

    def _pins(self, img: np.ndarray, v: View, t: float) -> None:
        """The dot of each place."""
        for n in self.trip.names:
            u = (t - n.f + 0.5) / (0.22 * self.trip.fps)
            if u > 0:
                x, y, z = v(n.at)[0]
                s = settle(u, 1.5) * min(1.1, 0.5 + 0.5 * z)
                self._flat(img, self.pin[0], self.pin[1], x, y, s, 0.0, min(1.0, u * 3), 3.0, 0.86)

    def _travels(self, img: np.ndarray, t: float) -> None:
        """What travels, sharp as the words are: the eye goes with it."""
        for n in self.trip.names:
            self._thread(img, n, self.trip.view(t), t)
        v, p = self.trip.view(t), self.trip.pose(t)
        over = p is not None and (self.trip.aloft or self.trip.solid is None)  # it flies over a place, or stands on it
        if p is None or over:
            self._pins(img, v, t)
        if p is None:
            return
        self._wake(img, p, t)
        self._ride(img, p)
        if not over:  # what passes a place does not hide it
            self._pins(img, v, t)
        a, b = self.trip.rises
        u = (t - a) / (0.24 * max(1.0, b - a))
        fade = 1 - glide((u - 0.6) / 0.4)
        if self.stage is not None and self.stage.waves and fade > 0.01:  # it still lies in the water
            low = p.y - self.trip.pose(a).y + 46 * glide(u / 0.6)  # type: ignore[union-attr]
            self._put(img, self.stage.waves[-1].rgba, self._wave_at(self.stage.waves[-1], t, low), fade)

    def _words(self, img: np.ndarray, t: float) -> None:
        """What is read: painted once and sharp, however fast the map goes by."""
        trip, fps = self.trip, self.trip.fps
        v = trip.view(t)
        for i, n in enumerate(trip.names):
            u = (t - n.f + 0.5) / (0.24 * fps)
            if u > 0:
                x, y, _ = v(n.at)[0]
                grown = settle(u, 1.4)
                away = 1 - out(u)
                src, shade, up = self.strips_[i]
                dx, dy = n.off(t) * (1 - 0.35 * away)
                self._flat(img, src, shade, x + dx, y + dy, self.k / up * (0.5 + 0.5 * grown),
                           (-1.2 if i % 2 else 1.0) * (1 + 6 * away), 1.0, 5.0 + 14 * away)  # fmt: skip
        self._speak(img, t)

    def _ride(self, img: np.ndarray, p: Ride) -> None:
        """What travels, and the shadow under it."""
        trip, k = self.trip, self.k
        assert trip.rider is not None
        if trip.solid is None:
            self._stands(img, p)
            return
        a = math.radians(p.lean)
        ring = trip.solid.ground(p.head, p.pitch) * p.long + (p.x + 0.5 * p.lift, p.y + 0.4 * p.lift)
        x0, y0 = (int(v) for v in np.floor(ring.min(0) * k - 30 * k))
        x1, y1 = (int(v) for v in np.ceil(ring.max(0) * k + 30 * k))
        if x1 - x0 < 6 * self.w and y1 - y0 < 6 * self.h:
            m = np.zeros((y1 - y0, x1 - x0), np.uint8)
            cv2.fillPoly(m, [np.int32((ring * k - (x0, y0)) * 16)], 255, cv2.LINE_AA, 4)
            m = cv2.GaussianBlur(m, (0, 0), (2.5 + 0.12 * p.lift) * k)
            fade = p.lies if trip.ship or trip.aloft else 1.0
            self._darken([img], m, np.array([[1.0, 0, x0], [0, 1.0, y0]]), self.look.depth * (0.7 if trip.aloft else 1.25) * fade)
        rgba, at = trip.solid.paint(p.long * k, p.head, p.pitch, k, RIM * p.lies)
        q = np.array([[math.cos(a), -math.sin(a), 0.0], [math.sin(a), math.cos(a), 0.0]])
        q[:, 2] = np.array([p.x, p.y - p.lift]) * k - q[:, :2] @ at
        self._put(img, rgba, q)

    def _stands(self, img: np.ndarray, p: Ride) -> None:
        """A picture on the map, upright on its foot as on the stage."""
        trip, tall = self.trip, p.long / self.trip.aspect
        assert trip.rider is not None
        pose = Pose(p.x, p.y, tall, 0.0, sx=float(trip.side), ground=p.y, lift=p.lift)
        self._shadow([img], trip.rider, "stand", pose, FLAT, 1.0)
        levels, n = self.levels[trip.rider], 0
        while n + 1 < len(levels) and levels[n + 1].shape[1] >= p.long * self.k:
            n += 1
        h, w = levels[n].shape[:2]
        s = p.long * self.k / w
        q = np.array([[s * trip.side, 0.0, 0.0], [0.0, s, 0.0]])
        q[:, 2] = np.array([p.x, p.y - p.lift]) * self.k - q[:, :2] @ (w / 2, h)
        self._put(img, levels[n], q)

    def _speak(self, img: np.ndarray, t: float) -> None:
        for w, parts in zip(self.trip.said, self.said):
            gone = 1 - (t - w.until) / (GONE_S * self.trip.fps)
            if t < w.f - 0.5 or gone <= 0:
                continue
            big = w.role == "number"
            for n, part in enumerate(parts):
                u = (t - w.f + 0.5 - n * (0.25 if big else 1.6)) / (0.20 * self.trip.fps)
                if u <= 0:
                    continue
                h, wide = part.rgba.shape[:2]
                x, y = w.x + part.x + wide / part.up / 2, w.y + part.y + h / part.up / 2 + (1 - out(u)) * 46
                s = self.k / part.up * (0.55 + 0.45 * settle(u, 1.5))
                turn = (1 - out(u)) * (-14 if n % 2 else 11) if big and n else 0.0
                self._flat(img, part.rgba, part.shade, x, y, s, turn, min(1.0, gone), 5.0 + 3.0 * big + 22 * (1 - out(u)))

    def _inland(self) -> tuple[np.ndarray, relief.Box, float]:
        """How far every point near the start is from the coast in degrees: more than 0 on what the stage does not stand on
        (land for a ship, water for what goes over land)."""
        if self.far_in is None:
            t = self.trip
            a, b = t.rises
            row = []
            for f in np.linspace(a, b, 9):
                v = t.view(f)
                top = max(0.0, v.horizon + 25)
                row.append(v.back([0, t.wide, 0, t.wide], [top] * 2 + [t.high] * 2))
            near = t.at(0.0)
            pts = np.clip(np.vstack(row), near - 170, near + 170)
            (x0, y0), (x1, y1) = pts.min(0) - 4, pts.max(0) + 4
            per = min(24.0, 4000 / max(x1 - x0, y1 - y0))
            box = (float(x0), float(y0), float(x1), float(y1))
            rings = [(q - (x0, y0)) * per for q in relief.rings_in(box, t.middle)]
            dry = (relief._filled(rings, math.ceil((x1 - x0) * per), math.ceil((y1 - y0) * per)) > 0.5).astype(np.uint8)
            deep = cv2.distanceTransform(dry, cv2.DIST_L2, 5) - cv2.distanceTransform(1 - dry, cv2.DIST_L2, 5)
            # it does not come in straight lines where a land goes on and on
            rng, rough = np.random.default_rng(11), np.zeros(dry.shape, np.float32)
            for part, much in ((0.34, 0.6), (0.12, 0.3), (0.045, 0.1)):  # of what is seen
                n = [max(4, math.ceil(q / per / (part * t.wide / t.view(b).per)) + 3) for q in dry.shape]
                rough += much * cv2.resize(
                    rng.uniform(-1, 1, n).astype(np.float32), dry.shape[::-1], interpolation=cv2.INTER_CUBIC
                )
            self.far_in = (np.dstack([deep.astype(np.float32) / per * (1.0 if self._wet else -1.0), rough]), box, per)
        return self.far_in

    @property
    def _wet(self) -> bool:
        return bool(self.stage is not None and self.stage.waves)

    def _plain(self, img: np.ndarray, cam: Cam, v: View, t: float) -> None:
        """The stage's ground all the way to the horizon, wherever that is now; it takes the colour of the map's."""
        stage, k, trip = self.stage, self.k, self.trip
        assert stage is not None
        a, b = trip.rises
        u = (t - a) / max(1.0, b - a)
        old = np.zeros_like(img)
        stage._ground(old, cam, 0.0)
        for s in stage.waves[:-1]:
            self._put(old, s.rgba, self._wave_at(s, t, 0.0))
        look = self.look
        colour = np.float32(rgb(look.sea[0] if self._wet else look.land[0]) * 255)
        part = glide(u / 0.45)
        # a row of the stage is as far from its horizon as it is now, only that the camera has come up
        top, tall = v.horizon, trip.high - (HORIZON - stage.win.y)
        more = tall / max(1.0, trip.high - top)
        first = max(0, math.floor(top * k) + 1)
        if first >= self.h:
            return
        m = np.array([[1.0, 0, 0], [0, 1 / more, (top - (HORIZON - stage.win.y) / more) * k]])
        got = cv2.warpAffine(old, m, (self.w, self.h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)[first:]
        img[first:] = (got * (1 - part) + colour * part + 0.5).astype(np.uint8)

    def _wave_at(self, s: film.land.Strip, t: float, down: float) -> np.ndarray:
        assert self.stage is not None
        win = self.stage.win
        x, y, zoom = film.seen(s.x + s.drift * t, s.y, self.stage.set.camera(t), s.par)
        r = zoom / film.land.WIDE
        return np.array([[r, 0, (x - win.x) * self.k], [0, r, (y + down - win.y) * self.k]], np.float64)

    def _grows(self, img: np.ndarray, v: View, t: float) -> None:
        """The map comes out of the ground from the middle of its lands: they are cut sharp, and where the sea follows it
        has the ground's own colour already, so that there is no seam."""
        trip, k = self.trip, self.k
        a, b = trip.rises
        u = (t - a) / max(1.0, b - a)
        if u < GROWS[0]:
            return
        deep, box, per = self._inland()
        first = max(0, math.floor(v.horizon * k) + 1)
        m = v.matrix(box, per, k)
        m = np.array([[1.0, 0, 0], [0, 1.0, -first], [0, 0, 1.0]]) @ m
        size = (self.w, self.h - first)
        here = cv2.warpPerspective(deep, m, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(-1e3, 0))
        here, rough = here[..., 0], here[..., 1]
        mid = trip.view(a + 0.55 * (b - a))  # the same measure all the time: land only grows
        wide = trip.wide / mid.per  # of the picture, in degrees
        cap = 0.10 * wide
        w = glide((u - GROWS[0]) / (GROWS[1] - GROWS[0]))
        y = (np.arange(first, self.h) / k - v.cy).astype(np.float32)
        z = 1 - y * math.cos(v.pitch) / np.maximum(LONG * math.sin(v.pitch) + y * math.cos(v.pitch), 1.0)
        away = (0.05 * wide * np.clip(z - 1, 0, 8))[:, None] * (1 - w)  # what is near comes first
        away = away - 0.13 * wide * rough * (1 - w) * np.clip(z - 1, 0, 1)[:, None]
        # far inland it goes on, only slower: an edge is always somewhere, and never a land that fades in
        inner = np.minimum(here, cap) + 0.30 * np.clip(here - cap, 0, 3 * cap) + 0.25 * cap * rough
        # the first land near the start comes at once, whether it is a wide one or an island
        x, y = mid.back(trip.wide / 2, 0.62 * trip.high)
        i, j, n = int((y - box[1]) * per), int((x - box[0]) * per), max(2, int(0.4 * wide * per))
        most = float(deep[max(0, i - n) : i + n, max(0, j - n) : j + n, 0].max(initial=0.0)) / cap
        begin = min(1.9, min(most, 1.0) + 0.30 * max(0.0, most - 1) + 0.1)
        far = (
            np.maximum(inner, -0.6 * cap) - begin * cap + (begin + 1.1) * cap * w - away
        )  # over 0 where the map is there already
        px = np.maximum(z, 0.3)[:, None] / (v.per * k) / max(0.25, math.sin(v.pitch))  # a pixel, in degrees
        far = far.astype(np.float32)
        steep = np.hypot(cv2.Sobel(far, cv2.CV_32F, 1, 0), cv2.Sobel(far, cv2.CV_32F, 0, 1)) / 8
        sharp = np.clip(far / np.maximum(1.4 * steep, 1e-5) + 0.5, 0, 1)
        water = np.clip(-here / (0.02 * wide), 0, 1)  # over the sea it comes softly
        soft = np.clip(far / (0.30 * cap) + 0.2, 0, 1)
        # a coast has its shallows round it from the first: they are a sheet as the land is. Only over land it is soft
        there = (sharp if self._wet else sharp * (1 - water) + soft * water)[..., None]
        near = np.clip(2 - z, 0, 1)[:, None]  # far away its shadow would be a cloud
        shade = np.clip(1 + far / (5 * k * px), 0, 1) * (1 - there[..., 0]) * (1 - water) * near * 0.35 * self.look.depth
        ground = self._land(v, img, 0.05)[first:]
        under = img[first:] * (1 - shade)[..., None]
        img[first:] = (under * (1 - there) + ground * there + 0.5).astype(np.uint8)

    def _rise(self, v: View, t: float) -> np.ndarray:
        """The camera leaves the stage: its ground goes on to the horizon, the hills sink behind that, and out of the
        ground comes the map."""
        stage, k, trip = self.stage, self.k, self.trip
        assert stage is not None
        cam, win = stage.set.camera(t), stage.win
        a, b = trip.rises
        sink = 190.0 * glide((t - a) / (0.75 * max(1.0, b - a)))
        img = stage.sky.copy()
        if v.horizon > -60:
            for s in stage.strips:
                x, y, zoom = film.seen(s.x + s.drift * t, s.y, cam, s.par)
                r = zoom / film.land.WIDE
                self._put(
                    img, s.rgba, np.array([[r, 0, (x - win.x) * k], [0, r, (y + v.horizon - HORIZON + sink) * k]], np.float64)
                )
        self._plain(img, cam, v, t)
        self._grows(img, v, t)
        gone = 1 - out((t - trip.rises[0]) / (0.28 * trip.fps))
        if gone > 0.02:  # what does not travel lies down
            for th in sorted(stage.set.things, key=lambda q: (q.row, q.key)):
                if th.art.split("#")[0] == trip.rider or (p := th.pose(t)) is None or p.h < 1:
                    continue
                p.h, p.sx = p.h * (gone if th.kind == "item" else 1.0), p.sx
                p.sy *= gone if th.kind != "item" else 1.0
                level, m, under = stage._place(th, p, cam, t / trip.fps)
                stage._put(img, stage.levels[th.art][level], m, under=under)
        return img

    # -------------------------------------------------------------------------------------------- a frame
    def paint(self, f: float, open_: float = film.OPEN) -> np.ndarray:
        if self.stage is not None and f + open_ <= self.trip.rises[0]:
            return self.stage.paint(f, open_)
        open_ *= SHUT
        n = self._many(f, open_)
        if n == 1:
            img = self._moment(f + open_ / 2)
        else:
            total = np.zeros((self.h, self.w, 3), np.uint16)
            for i in range(n):
                cv2.add(total, self._moment(f + open_ * (i + 0.5) / n), total, dtype=cv2.CV_16U)
            img = cv2.convertScaleAbs(total, alpha=1 / n)
        self._travels(img, f + open_ / 2)
        self._words(img, f + open_ / 2)
        cv2.multiply(img, self.dim, img, 1 / 255)
        return img

    def _many(self, f: float, open_: float) -> int:
        """How many moments the blur needs."""
        if open_ <= 0:
            return 1
        a, b = self.trip.view(f), self.trip.view(f + open_)
        low = max(0.0, a.horizon + 60)
        grid = np.array([[x, y] for x in (0.0, a.cx, self.trip.wide) for y in (low, (low + self.trip.high) / 2, self.trip.high)])
        far = float(np.hypot(*(b(a.back(grid[:, 0], grid[:, 1]))[:, :2] - grid).T).max())
        if a.horizon > 0:
            far = max(far, abs(b.horizon - a.horizon))
        return int(min(MOMENTS, max(1, math.ceil(far * self.k / (2.0 + 1.4 * self.k)))))
