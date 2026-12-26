"""What is drawn over a line of a script: a scene document of ``rushes.scenes``, made from the words the line says.

``rushes.scenes.plan`` looks for the few stretches of a long talk that earn a drawing. Here every line stands for itself and
wants a picture, so less is enough: two things, or a thing and its number. A line can also say which pictogram comes with
which word. Either way the document goes through the check of every drawn scene, and what does not pass is not drawn.

Invariants:
- A drawing holds no number and no word the line does not say. Test: tests/test_idea_draw.py::test_a_drawing_says_only_what_the_line_says
- A pictogram comes on the word it was asked for. Test: tests/test_idea_draw.py::test_a_pictogram_comes_on_its_word
- A drawing that does not fit is tried without its words, then the line stands large. Test: tests/test_idea_draw.py::test_what_does_not_fit_is_not_drawn
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from ..phrases import is_function
from ..scenes import doc as D
from ..scenes import plan
from ..scenes import say as Y
from ..scenes import shapes as S

ENOUGH = 2  # changes a line has to give by itself
WHY = "a line of the script"
LETTER_S, WORD_S = 0.055, 0.12  # about how long a word takes to say, before anybody has said it


def timed(text: str) -> list[Y.Word]:
    """The words of a line with likely times, to look a wish over before anything was spoken."""
    out, t = [], 0.3
    for w in text.split():
        end = t + WORD_S + LETTER_S * len(w)
        out.append(Y.Word(round(t, 3), round(end, 3), w))
        t = end + 0.03
    return out


def find(words: Sequence[Y.Word], phrase: str) -> int | None:
    """The first word of ``phrase`` in the line, or None."""
    want = [Y.bare(w) for w in phrase.split() if Y.bare(w)]
    have = [Y.bare(w.text) for w in words]
    return next((k for k in range(len(have) - len(want) + 1) if have[k : k + len(want)] == want), None) if want else None


def _chain(words: Sequence[Y.Word]) -> dict | None:
    """What the words name, by rule."""
    seen = Y.found(words)
    places = [p for p in seen if isinstance(p, Y.Place)]
    if len({p.name for p in places}) >= 2 and (got := plan._map(words, seen, places)):  # noqa: SLF001
        return got[0]
    if (rows := plan._values(words, seen)) is not None:  # noqa: SLF001
        return plan._chart(words, seen, rows)[0]  # noqa: SLF001
    c = plan._Chain(words)  # noqa: SLF001
    for x in seen:
        if isinstance(x, Y.Thing):
            c.thing(x)
        elif isinstance(x, Y.Amount):
            c.amount(x)
        elif isinstance(x, Y.Share):
            c.share(x)
    return {"objects": c.objects, "steps": c.steps} if len(c.steps) >= ENOUGH else None


def _shown(words: Sequence[Y.Word], show: list[dict]) -> dict | None:
    """The pictograms a line asks for, each on its word, and the number that is said of one."""
    c = plan._Chain(words)  # noqa: SLF001
    for s in sorted(show, key=lambda s: k if (k := find(words, s["at"])) is not None else 1 << 20):
        if (at := find(words, s["at"])) is None:
            return None  # the words were cut out of the part
        last = min(len(words) - 1, at + len(s["at"].split()) - 1)
        amount = next((a for a in (Y.amount(words, k) for k in range(at, last + 1)) if a), None)
        names_it = any(not is_function(Y.bare(w.text)) for w in words[at : last + 1])  # "she" is no label
        label = [at, last] if names_it and not amount and last - at < D.LABEL_WORDS else None
        if (id_ := c.bring(s["icon"], at, (label[0], label[1]) if label else None)) is None:
            continue  # no time for it beside the one before
        if amount and amount.size >= 2 and amount.size == int(amount.size) and (k := c.later(amount.i1)) is not None:
            of = list(amount.label) if amount.label else None
            c.step(k, "count", id_, 0.0, number=[amount.i0, amount.i1], label=of)
            if amount.size >= D.MANY:  # a crowd takes the whole stage
                c.stage = [(id_, s["icon"])]
    return {"objects": c.objects, "steps": c.steps} if c.steps else None


def without_labels(doc: dict) -> dict:
    steps = [{k: v for k, v in s.items() if k != "label"} for s in doc["steps"] if s["do"] != "label"]
    return {**doc, "steps": steps}


def document(words: Sequence[Y.Word], picture: dict, english: bool = True) -> dict | None:
    """The scene of one line, or None: the words then stand large. ``english``: whether the rules can read the line."""
    kind = picture["kind"]
    doc = None
    if kind == "drawn":
        doc = picture.get("scene") or _shown(words, picture.get("show") or [])
    if doc is None and english and kind in ("auto", "drawn"):
        doc = _chain(words)
    return doc if doc is not None and not D.problems(doc, words) else None


def scene(words: Sequence[Y.Word], i0: int, i1: int, end: float, picture: dict, fits: Callable[[plan.Scene], bool], english: bool = True) -> plan.Scene | None:  # fmt: skip
    """The scene over words ``i0..i1`` of the video, from the first of them until ``end``."""
    part = words[i0 : i1 + 1]
    doc = document(part, picture, english)
    for d in (doc, without_labels(doc)) if doc else ():
        if D.problems(d, part):
            continue
        s = plan.Scene(part[0].t0, max(end, part[-1].t1), i0, i1, d, 0.0, WHY)
        if fits(s):
            return s
    return None


# ------------------------------------------------------------------------------------------------------ looked over
def names(find_: str = "") -> list[str]:
    """The pictograms there are; with ``find_`` the ones that name it or are filed under it."""
    icons = sorted(S.icons())
    want = find_.lower().strip()
    if not want:
        return icons
    one = Y.single(want)

    def named(n: str) -> bool:
        tags = {Y.single(w) for t in S.icons()[n].get("tags", []) for w in t.lower().split()}
        return one in {Y.single(w) for w in n.split("-")} | tags or want.replace(" ", "-") in n.split("--")

    return [n for n in icons if named(n)]


def wrong(say: str, picture: dict, language: str = "en") -> list[str]:
    """What is wrong with the drawing a line asks for, in plain words."""
    from .script import near_names  # noqa: PLC0415

    words = timed(say)
    show, whole = picture.get("show"), picture.get("scene")
    if bool(show) == bool(whole):
        return ["a drawing needs `show` (pictograms on words) or `scene`, one of the two"]
    if whole:
        return [f"its drawing: {p}" for p in D.problems(whole, words)][:3]
    out = []
    for s in show or []:
        if s["icon"] not in S.icons():
            near = names(s["icon"])[:4] or near_names(s["icon"], sorted(S.icons()))
            out.append(f"there is no pictogram {s['icon']!r}" + (f"; there is {', '.join(near)}" if near else ""))
        if find(words, s["at"]) is None:
            out.append(f"{s['at']!r} is not said in it, so {s['icon']} has no word to come on")
    if not out and (doc := _shown(words, show or [])) is not None:
        out = [f"its drawing: {p}" for p in D.problems(doc, words)][:3]
    return out
