"""The page a person votes on: both sides beside each other, in one file that opens anywhere.

It is as blind as the judge: which side is which version is only in ``key.json``. The votes come back as one short line
(``a1b2c3-lrs-``: left, right, same, skipped), so the page needs no server and works on a phone.
"""

from __future__ import annotations

import base64
import hashlib
import json
import random
import re
from pathlib import Path

from PIL import Image

from . import plain
from .views import Side, Storyboard, _clock, _fit, _no_picture, jpeg

VOTES = {"l": 0, "r": 1, "s": None}
KNOWN_ON_PAGE, KNOWN_MOST = 4, 9  # a person is checked too, with little extra work
ASK = {"storyboards": "Which video would you rather watch?", "thumbnails": "Which set would you rather click?", "edits": "Which video would you rather watch?"}


def _data(im: Image.Image, width: int, quality: int) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg(_fit(im, (width, round(width * 9 / 16))), quality)).decode()


def _side(s: Side) -> dict:
    if not isinstance(s, Storyboard):
        return {"pictures": [_data(p, 960, 82) for p in s.pictures]}
    parts, at = [], 0.0
    for p in s.parts:
        when = f"{_clock(at)}, {p.seconds:.0f} s"
        parts.append({"when": when, "heard": p.heard, "seen": p.seen, "words": p.words, "join": p.join,
                      "picture": _data(p.picture or _no_picture(), 400, 72)})  # fmt: skip
        if p.more:
            parts[-1]["more"] = [_data(pic or _no_picture(), 400, 72) for pic in p.more]
        at += p.seconds
    return {"parts": parts, "long": f"{_clock(at)} long"}


def _judges(pair: dict, sides: tuple[str, str]) -> str:
    if not pair.get("looks"):
        return ""
    if pair["outcome"] is None:
        return "The judges gave no opinion on this pair."
    names = {sides[0]: "the left one", sides[1]: "the right one"}
    why = re.sub(r"\{(new|old)\}", lambda m: names[m[1]], pair["why"])
    return f"The judges chose {names.get(pair['outcome'], 'neither')}. {why[:1].upper()}{why[1:]}"


def _checks(known: list[dict], needed: set[str], rng: random.Random) -> list[dict]:
    """The few known pairs a person sees: as few as leave no plain thing (``plain.py``) by which all of them are found. Two
    of them are the same in every plain thing."""
    alike = [p for p in known if p.get("alike")]
    alike = rng.sample(alike, min(2, len(alike)))
    known = [p for p in known if all(p is not x for x in alike)]
    traps = {p["id"]: needed & set(p.get("traps", ())) for p in known}
    tries = []
    for _ in range(40):  # each time the one that covers most of what is open, or the next best
        some, open_ = [], set(needed)
        while len(some) + len(alike) < min(KNOWN_MOST, len(known) + len(alike)) and (
            open_ or len(some) + len(alike) < KNOWN_ON_PAGE
        ):
            rest = rng.sample([p for p in known if all(p is not x for x in some)], len(known) - len(some))
            rest.sort(key=lambda p, left=open_: -len(left & traps[p["id"]]))
            some.append(rng.choice(rest[:2]))
            open_ -= traps[some[-1]["id"]]
        tries.append((len(open_), len(some), some))
    return min(tries, key=lambda t: t[:2])[2] + alike


def write(what: str, pairs: list[dict], seed: int, dst: Path, believed: bool = True) -> dict:
    """Write the page and return its key: ``{id, pairs: [{pair, sides}]}``, sides from left to right. ``believed``: the judges
    passed their check; what the others said is not shown."""
    rng = random.Random(f"page {seed}")  # draws of its own: the known pairs use the bare seed
    real = [p for p in pairs if not p["known"] and not p["settled"]]
    known = [p for p in pairs if p["known"] and p["expect"] != "same"]
    shown = real + _checks(known, {s for s in plain.needed(pairs) if s[1:] not in plain.PLACES}, rng) if real else []
    rng.shuffle(shown)
    key, rows = [], []
    for p in shown:
        sides = ("new", "old") if rng.random() < 0.5 else ("old", "new")
        key.append({"pair": p["id"], "sides": list(sides)})
        rows.append({"kind": p["kind"], "about": p["about"], "left": _side(p[sides[0]]), "right": _side(p[sides[1]]),
                     "credit": p["credit"], "judges": _judges(p, sides) if believed else ""})  # fmt: skip
    content = json.dumps([[r["kind"], r["about"], r["left"], r["right"]] for r in rows])
    page_id = hashlib.sha256((str(seed) + content).encode()).hexdigest()[:6]
    data = json.dumps({"id": page_id, "ask": ASK[what], "pairs": rows}, ensure_ascii=False).replace("<", "\\u003c")
    html = Path(__file__).with_name("page.html").read_text(encoding="utf-8").replace("__DATA__", data)
    if rows:
        dst.write_text(html, encoding="utf-8")
    else:  # nothing to choose between
        dst.unlink(missing_ok=True)
    return {"id": page_id, "pairs": key}


def read(line: str, key: dict) -> dict[str, str]:
    """{pair id: new, old or same} of one person's line of votes."""
    page_id, _, votes = line.strip().lower().partition("-")
    if page_id != key["id"]:
        raise SystemExit(f"these votes belong to another page ({page_id or 'no number'}); this one is {key['id']}")
    if len(votes) != len(key["pairs"]) or set(votes) - {*VOTES, "-"}:
        raise SystemExit(f"this line of votes is not complete: {len(key['pairs'])} letters are needed after {page_id}-")
    out = {}
    for v, row in zip(votes, key["pairs"], strict=True):
        if v != "-":
            side = VOTES[v]
            out[row["pair"]] = "same" if side is None else row["sides"][side]
    return out
