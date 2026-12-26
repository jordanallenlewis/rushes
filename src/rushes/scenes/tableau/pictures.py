"""The pictures of a made scene: one for each thing the words name, all in one material, made once and kept.

Any image service of ``[generate]`` that follows a prompt can make them. The first picture is the style of the others,
where the service takes one. Each is looked over by rule; a bad one is made again once. A scene has all its pictures or
none: `NoPictures` says in plain words why there are none, and the scene is drawn with icons.

The pictures are kept beside the recording (``_rushes/.scene-pictures``) under what they show and their style, so another
cut, another render and the storyboard use the same ones.

Invariants:
- A picture that breaks a rule is made again once, and then there are none.
  Test: tests/test_scenes_pictures.py::test_a_bad_picture_is_made_again_once
- What was made is used again without asking anybody. Test: tests/test_scenes_pictures.py::test_pictures_are_kept
- Nothing travels backwards: ships, planes, trains and road vehicles are drawn (`vehicles`); the picture of anything else
  that has a front is taken only when a second look says which way it points. Test: tests/test_scenes_pictures.py::test_nothing_travels_backwards
- No name that was said goes into a prompt, and no person is drawn. Test: tests/test_scenes_pictures.py::test_no_names_and_no_people
"""

from __future__ import annotations

import base64
import contextvars
import hashlib
import importlib.util
import json
import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ...cache import atomic_write
from ...util import log
from .. import say as Y
from . import cut, vehicles
from .check import reach
from .cut import BadPicture, Cutout
from .direct import DOES, EACH, HOLDS, Art, compared
from .look import Look, rgb

RECIPE = 1  # a change to the prompts or the rules makes new pictures
SIZE = (1536, 1536)
VERSIONS = 4  # different ones of a crowd, on one sheet
MOST = 6  # pictures in a scene
SAID = 170  # characters of what is said, so that the service knows which cherry is meant
FOLDER = ".scene-pictures"
GROUND = "pale blue-grey"
# general kinds of pictogram, not subjects: who is never drawn, what has no body, what is open at the top, what steams
PEOPLE = re.compile(r"^(person|user|users|student|detective|baby|chalkboard-teacher|people|head-circuit|gender)(-|$)")
SIGNS = re.compile(
    r"^(percent|question|pi|warning|play|record|wifi|download|upload|notification|navigation|chart|graph|equalizer)(-|$)"
)
OPEN = frozenset("basket bathtub beer-stein bowl-food bowl-steam coffee cooking-pot flask jar jar-label paint-bucket pint-glass "
                 "shopping-cart swimming-pool tip-jar tote trash treasure-chest wine martini brandy".split())  # fmt: skip
COUNTED = frozenset([*Y._ONES, *Y._TENS, *Y._SCALE, "single", "dozen"])  # how many is said by the number
WARM = frozenset("coffee bowl-steam cooking-pot".split())


class NoPictures(Exception):
    """Why a scene has no pictures, in plain words."""


class OnlyDrawn(NoPictures):
    """What this scene shows is always drawn, whatever service is there: no picture was missed."""


class NotAllowed(NoPictures):
    """This edit may not have them made: a rule said no, and no service failed."""


class DoesNotFit(NotAllowed):
    """They were made, and a rule of the picture keeps them out: no service failed, and asking it again changes nothing."""


@dataclass(frozen=True)
class Need:
    """One picture to make."""

    id: str
    icon: str
    words: str  # what the speaker calls it
    many: bool = False  # a sheet of ``VERSIONS`` of it
    takes: bool = False  # others go into it
    goes: bool = False  # it travels, to the right in its picture
    rolls: bool = False  # it drives over the stage: drawn, so that its wheels turn


@dataclass(frozen=True)
class Picture:
    id: str
    file: str  # beside the list that names it
    provider: str
    model: str | None
    prompt: str
    sha256: str
    faces: str = ""  # which way the front points, "" when nobody asked
    version: str | None = None  # of the service that made it
    stand_in: str = ""  # why it is not quite the one that was asked for
    refused: bool = False  # and a rule of this edit is the reason

    @property
    def drawn(self) -> bool:
        """Drawn by Rushes itself, no service made it."""
        return not self.file


def folder(take: Path) -> Path:
    return Path(take) / "_rushes" / FOLDER


# ------------------------------------------------------------------------------------------------- what is needed
def needs(doc: dict, resolved: dict, words: Sequence[Y.Word], size: tuple[int, int]) -> list[Need]:
    """The pictures of a scene, or `NoPictures` when this stage cannot play it. ``resolved``: ``doc`` with its words read."""
    if min(abs(size[0] / size[1] - r) for r in (16 / 9, 9 / 16)) > 0.02:
        raise OnlyDrawn("made scenes are for wide (16:9) and upright (9:16) pictures")
    if other := sorted({s["do"] for s in resolved["steps"]} - DOES):
        raise OnlyDrawn(f"a made scene has no {' and no '.join(other)} yet")
    if resolved["sources"]:
        raise OnlyDrawn("a number with a source of its own is written into the drawn scene")
    doing = [s["do"] for s in resolved["steps"]]
    heaps = {s["of"] for s in resolved["steps"] if s["do"] == "count" and s["n"] > EACH}
    if "map" in doing and set(doing[doing.index("map") + 1 :]) - {"place", "number", "label"}:
        raise OnlyDrawn("a made scene does not go on after its map yet")
    if "bar" in doing and set(doing[doing.index("bar") + 1 :]) - {"bar"}:
        raise OnlyDrawn("a made scene does not go on after its chart yet")
    if any(s["do"] == "share" and s["of"] in heaps for s in resolved["steps"]):
        raise OnlyDrawn(f"a share of more than {EACH} cannot be shown one by one")
    if len(resolved["objects"]) > MOST:
        raise OnlyDrawn(f"it needs more than {MOST} pictures")
    out, side_by_side = [], compared(resolved["steps"])
    for id_, o in resolved["objects"].items():
        icon = o.get("icon", "")
        if o["kind"] in ("map", "chart"):
            continue  # land, water and columns are drawn from what is known
        if PEOPLE.match(icon):
            raise OnlyDrawn("it shows people, and Rushes makes no pictures of people")
        if o["kind"] != "icon" or SIGNS.match(icon):
            raise OnlyDrawn("it shows a sign and not a thing")
        steps = [s for s in resolved["steps"] if s["of"] == id_]
        if not steps:
            continue
        many = any(s["do"] == "count" and s["n"] > 1 for s in steps) or any(s["do"] == "flow" and _held(s, words) for s in steps)
        crowds = {s["of"] for s in resolved["steps"] if s["do"] == "count" and s["n"] > 1}
        takes = any(s["do"] == "flow" and not _held(s, words) and s.get("from") in crowds for s in steps)
        goes = "map" in doing and steps[-1] is resolved["steps"][doing.index("map") - 1]
        rolls = id_ in side_by_side and vehicles.rolls(icon)
        out.append(Need(id_, icon, _called(icon, steps[0]["word"], words), many, takes, goes, rolls))
    return out


def _held(step: dict, words: Sequence[Y.Word]) -> bool:
    return bool({Y.bare(w.text) for w in words[max(0, step["word"] - 6) : step["word"]]} & HOLDS)


def _names(words: Sequence[Y.Word]) -> set[int]:
    """The words that are written as names: with a capital inside a sentence, or at its start and unknown."""
    known = Y._names()
    out = set()
    for i, w in enumerate(words):
        t = w.text.strip("\"'([“‘")
        if not t[:1].isupper() or t in ("I", "I'm", "I've", "I'll", "I'd"):
            continue
        b = Y.bare(t)
        starts = i == 0 or Y.stops(words[i - 1].text)
        plain = Y.is_function(b) or b in Y._ONES or b in Y._TENS or b in Y._LEAD or Y.single(b) in known
        if not (starts and plain):
            out.add(i)
    return out


def _called(icon: str, at: int, words: Sequence[Y.Word]) -> str:
    """What the speaker calls the thing, without names; with the pictogram's fuller name where that says more."""
    plain = icon.replace("-", " ")
    order = [*range(at, min(len(words), at + 7)), *range(len(words))]
    thing = next((t for i in order if (t := Y.thing(words, i)) and t.icon == icon), None)
    if thing is None:
        return plain
    span = Y.phrase(words, thing) or (thing.i, thing.j)
    names = _names(words)
    row = [Y.bare(words[i].text) for i in range(span[0], span[1] + 1) if i not in names]
    said = " ".join(w for w in row if w not in COUNTED) or plain
    mine, full = {Y.single(w) for w in said.split()}, {Y.single(w) for w in plain.split()}
    return f"{said} ({plain})" if mine & full and full - mine else said


def said_for(words: Sequence[Y.Word]) -> str:
    """What is said, without names, short."""
    names = _names(words)
    text = " ".join(w.text for i, w in enumerate(words) if i not in names)
    return text if len(text) <= SAID else text[:SAID].rsplit(" ", 1)[0]


def prompt_of(n: Need, look: Look, said: str) -> str:
    if n.many:
        what = (
            f"Four loose {n.words}, each a little different in shape and turn, set far apart in two rows of two, "
            "none touching another, and nothing else."
        )
    else:
        head, _, rest = n.words.partition(" of ")
        *before, noun = head.split(" (")[0].split()
        one = " ".join([*before, Y.single(noun)]) + (f" of {rest}" if rest else "")
        seen = "seen from a little above, so that its open top and what is in it are visible" if n.takes else "seen from the side"
        if n.goes and vehicles.has_front(n.icon):
            seen = "seen exactly from the side, level with it, its front pointing to the right, as if it moves to the right"
        what = f"One single {one}, whole, {seen}, and nothing else."
    return (
        f"{what} The whole object is in view with empty room on every side, on a perfectly flat, even {GROUND} background "
        f"without any shadow, ground, frame or texture. No letters or numbers. It is for a film that says: {said} "
        f"Style: {look.says}"
    )


# ------------------------------------------------------------------------------------------------- looking one over
@lru_cache(maxsize=1)
def _reader() -> Any:
    if importlib.util.find_spec("rapidocr") is None:
        return None
    from ...signs import engine  # noqa: PLC0415

    return engine()


def _letters(img: np.ndarray) -> str:
    """Writing in the picture, when a reader is installed."""
    if (read := _reader()) is None:
        return ""
    small = cv2.resize(img, (768, 768 * img.shape[0] // img.shape[1]), interpolation=cv2.INTER_AREA)
    got = read(small[..., ::-1])
    rows = zip(got.txts, got.scores, strict=True) if got.boxes is not None else []
    return next((t for t, score in rows if score > 0.9 and len(re.findall(r"\w", t)) >= 3), "")


def look_over(img: np.ndarray, n: Need) -> list[Cutout]:
    """The picture's things off their ground, or `BadPicture` with the rule it breaks."""
    got = cut.cut_out(img, VERSIONS if n.many else 1)
    for c in got:
        w, h = c.shape
        if not 0.12 < w / h < 7:
            raise BadPicture("the thing is only a thin line")
        if w * h < (0.01 if n.many else 0.08) * img.shape[0] * img.shape[1]:
            raise BadPicture("the thing is too small")
    if text := _letters(img):
        raise BadPicture(f"there is writing on it ({text[:20]!r})")
    return got


def _read(path: Path) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise BadPicture("it cannot be read")
    return img[..., ::-1]


# ------------------------------------------------------------------------------------------------- making and keeping
def key_of(wanted: Sequence[Need], look: Look) -> str:
    rows = [{k: v for k, v in asdict(n).items() if v is not False} for n in wanted]
    text = json.dumps([RECIPE, look.name, look.says, rows], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:20]


def kept(root: Path, wanted: Sequence[Need], look: Look) -> list[Picture] | None:
    """The pictures that were made for this before; none are needed for a map or a chart alone."""
    if any(_own(n) for n in wanted):
        others = kept(root, [n for n in wanted if not _own(n)], look)
        return None if others is None else [_drawn(n) if _own(n) else others.pop(0) for n in wanted]
    if not wanted:
        return []
    try:
        rows = json.loads((root / f"{key_of(wanted, look)}.json").read_text(encoding="utf-8"))["pictures"]
        got = [Picture(**r) for r in rows]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    there = [p.id for p in got] == [n.id for n in wanted] and all(p.drawn or (root / p.file).is_file() for p in got)
    return got if there else None


def _keep(root: Path, wanted: Sequence[Need], look: Look, got: list[Picture]) -> list[Picture]:
    root.mkdir(parents=True, exist_ok=True)
    with atomic_write(root / f"{key_of(wanted, look)}.json") as tmp:
        tmp.write_text(json.dumps({"look": look.name, "pictures": [asdict(p) for p in got]}, indent=1), encoding="utf-8")
    return got


def _drawn(n: Need) -> Picture:
    return Picture(n.id, "", "rushes", None, "", "")


ASK = (
    "You look at two pictures of the same {what}. One is the other in a mirror. In which of them does its front (the bow, the nose, "
    "the end that goes first when it moves forward) point to the RIGHT edge of the picture? Look for what tells the front from the "
    'back. When you are not certain, say so. Reply: {{"picture": "first" | "second" | "unsure", "because": "..."}}'
)


def points(ctx: Any, img: np.ndarray, n: Need) -> str | None:
    """Which way the front points, "right" or "left", asked once of a model that sees pictures (``[llm]``): the picture
    and its mirror, so that a model that always gives the same answer is not believed more often than half the time. None
    when there is no such model or it is not sure."""
    from ... import llm  # noqa: PLC0415
    from ...disclosure import bound  # noqa: PLC0415

    small = cv2.resize(img, (640, 640 * img.shape[0] // img.shape[1]), interpolation=cv2.INTER_AREA)[..., ::-1]
    swap = int(hashlib.sha256(small.tobytes()).hexdigest(), 16) % 2 == 1
    pair = [small[:, ::-1], small] if swap else [small, small[:, ::-1]]
    shown = [base64.b64encode(cv2.imencode(".jpg", p, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()).decode() for p in pair]
    schema = {
        "type": "object", "additionalProperties": False, "required": ["picture", "because"],
        "properties": {"picture": {"enum": ["first", "second", "unsure"]}, "because": {"type": "string", "maxLength": 200}},
    }  # fmt: skip
    try:
        cfg = {**ctx.profile.section("llm"), "job": "ideas", "max_tokens": 300, "images": shown}
        with bound(ctx):
            got = llm.ask_tiers(cfg, "You look at pictures carefully.", ASK.format(what=n.words), schema, label="scenes facing")
    except Exception as e:  # noqa: BLE001 - without an answer nothing is known
        log(f"scenes: nobody could be asked which way {n.words!r} points: {e}")
        return None
    if got.data is None or got.data["picture"] == "unsure":
        log(f"scenes: it is not known which way {n.words!r} points ({got.why if got.data is None else got.data['because']})")
        return None
    return "right" if (got.data["picture"] == "first") != swap else "left"


def make(ctx: Any, root: Path, wanted: Sequence[Need], look: Look, said: str) -> list[Picture]:
    """The pictures of a scene. What drives over the stage or travels over a map is drawn, whoever makes the others."""
    others = [n for n in wanted if not _own(n)]
    got = iter(_made(ctx, root, others, look, said) if others else [])
    return [_drawn(n) if _own(n) else next(got) for n in wanted]


def _own(n: Need) -> bool:
    """What drives over the stage or travels over a map: it is seen from more than one side, so Rushes draws it."""
    return n.rolls or (n.goes and vehicles.can_draw(n.icon))


def _made(ctx: Any, root: Path, wanted: Sequence[Need], look: Look, said: str) -> list[Picture]:
    """The pictures of a scene: the kept ones, else new ones from the image service of ``[generate]``."""
    from ... import generate  # noqa: PLC0415

    if (old := kept(root, wanted, look)) is not None:
        for p in (p for p in old if not p.drawn):
            generate.record_use(root / p.file, ctx)
        return old
    who, why = generate.image_ready(ctx, prompted=True)
    if who is None and not any(root.glob("*/*.png.json")):  # what was made before can still be used
        raise NoPictures(f"no service that makes pictures is ready ({'; '.join(why)[:200]})")
    local = bool(who) and generate.get(who).kind == generate.ProviderKind.LOCAL
    prompts = [prompt_of(n, look, said) for n in wanted]

    def one(n: Need, prompt: str, style: Path | None) -> tuple[Path, Picture]:
        wrong = ""
        for again in ("", " The last try was no good: {}. Keep to every point above."):
            asked = prompt + again.format(wrong)
            refs = [style] if style else []
            got = generate.image(asked, SIZE, ctx=ctx, refs=refs, cache_dir=root, prompted=True, cleared=True)
            if got.refused and not got.stand_in:  # else an older one is there, and a rule says why it is not a new one
                raise NotAllowed(f"no picture of {n.words!r} may be made: {got.refused}")
            if got.path is None or got.provider == "none":
                raise NoPictures(f"no picture of {n.words!r} could be made ({'; '.join(got.notices)[-200:]})")
            for note in got.notices if got.cached else ():  # one made before is used again
                log(f"scenes: {note}")
            try:
                look_over(_read(got.path), n)
            except BadPicture as e:
                wrong = str(e)
                continue
            faces = ""
            if n.goes and vehicles.has_front(n.icon) and not (faces := points(ctx, _read(got.path), n) or ""):
                raise DoesNotFit(f"nobody could tell which way the made {n.words} points")
            sha = hashlib.sha256(got.path.read_bytes()).hexdigest()
            file = got.path.resolve().relative_to(root.resolve()).as_posix()
            made = (n.id, file, got.provider, got.model, got.prompt, sha, faces, got.version)
            return got.path, Picture(*made, **got.stands_in)
        raise NoPictures(f"the picture of {n.words!r} was no good twice: {wrong}")

    style, first = one(wanted[0], prompts[0], None)
    with ThreadPoolExecutor(1 if local else 3) as pool:
        jobs = [
            pool.submit(contextvars.copy_context().run, one, n, p, style) for n, p in zip(wanted[1:], prompts[1:], strict=True)
        ]
        out = [first, *(j.result()[1] for j in jobs)]
    if any(p.stand_in for p in out):  # asked again the next time
        return out
    return _keep(root, wanted, look, out)


# ------------------------------------------------------------------------------------------------- for the stage
def load(root: Path, wanted: Sequence[Need], pictures: Sequence[Picture], look: Look) -> tuple[dict[str, Cutout], Art]:
    """The cut-outs, and what the director has to know of them."""
    cuts: dict[str, Cutout] = {}
    crown, mouth, wheels = {}, {}, {}
    inside = tuple(float(v) for v in rgb(look.inside))
    for n, p in zip(wanted, pictures, strict=True):
        try:
            got = (
                [(vehicles.flat if n.rolls else vehicles.draw)(n.icon, look)]
                if p.drawn
                else cut.cut_out(_read(root / p.file), VERSIONS if n.many else 1)
            )
            if p.faces == "left":
                got = [Cutout(c.rgba[:, ::-1].copy()) for c in got]
        except (BadPicture, OSError) as e:
            raise NoPictures(f"the picture of {n.words!r} cannot be used: {e}") from e
        cuts[n.id] = got[0]
        if n.rolls:
            cuts[f"{n.id}:body"], cuts[f"{n.id}:wheel"], wheels[n.id] = vehicles.apart(n.icon, look)
        if n.many:
            cuts |= {f"{n.id}#{i}": c for i, c in enumerate(got)}
        cuts[f"{n.id}:left"], cuts[f"{n.id}:right"] = cut.halves(got[0], inside)  # type: ignore[arg-type]
        a = got[0].rgba[..., 3]
        h, w = a.shape
        y, x = np.nonzero(a[: int(0.72 * h)] > 0.9)
        pick = np.random.default_rng(5).integers(len(y), size=400)
        crown[n.id] = [(float(x[i]) / w, float(1 - y[i] / h)) for i in pick]
        top = np.nonzero(a[int(0.05 * h)] > 0.5)[0]
        mouth[n.id] = (float(top.mean()) / w if len(top) else 0.5, 0.83) if n.icon in OPEN else (0.5, 0.60)
    return cuts, Art(
        aspect={k: c.shape[0] / c.shape[1] for k, c in cuts.items()},
        versions={n.id: VERSIONS for n in wanted if n.many},
        crown=crown, mouth=mouth, reach={k: reach(c) for k, c in cuts.items()},
        warm=frozenset(n.id for n in wanted if n.icon in WARM),
        wheels=wheels, long={n.id: vehicles.long(n.icon) for n in wanted if n.rolls},
    )  # fmt: skip
