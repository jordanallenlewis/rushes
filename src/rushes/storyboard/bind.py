"""The approved storyboard on the full words of the run (#849).

The storyboard was made from quick words; the edit works on the full ones. Both hear the same recording, so every quick
word is matched with the full word that says the same at the same moment, across the whole recording at once: a word that
was left out next to a kept one is recognised by itself, not by a time that may be off by a few tenths.

``fit`` gives per part the full words it plays and its stretches in take time, or says why the full words do not support
it. ``pins_of`` turns that into what each step is asked (``pins``).

Invariants:
- The same words are found when every time moves by up to 0.3 s. Test: tests/test_storyboard_bind.py::test_words_are_found_when_their_times_move
- A part the full words do not support is named with the reason. Test: tests/test_storyboard_bind.py::test_a_part_the_full_words_do_not_support_is_named
"""

from __future__ import annotations

from bisect import bisect_left
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from ..broll import norm
from ..decision_id import rev_of

NEAR_S = 1.0  # a word may be heard this much earlier or later
SAME_PLACE_S = 0.35  # another word at the same moment is the same sound, heard differently
SUPPORT = 0.5  # share of a part's words the full transcript has to hear too


def alike(a: str, b: str) -> bool:
    a, b = norm(a), norm(b)
    return bool(a and b) and (a == b or SequenceMatcher(None, a, b).ratio() >= 0.6)


def match(light: list[list], full: list[list]) -> dict[int, tuple[int, bool]]:
    """Full word -> (quick word, whether both say the same): the pairs, in the same order on both sides, that agree best.
    Words are ``[text, t0, t1]`` on one clock."""
    mids = [(w[1] + w[2]) / 2 for w in full]
    top: list[tuple[float, int]] = [(0.0, -1)] * (len(full) + 1)  # Fenwick tree over full words: best (score, pair)
    pairs: list[tuple[int, int, bool, int]] = []

    def best(k: int) -> tuple[float, int]:
        got = (0.0, -1)
        while k > 0:
            got = max(got, top[k])
            k -= k & -k
        return got

    for i, w in enumerate(light):
        mid, new = (w[1] + w[2]) / 2, []
        for j in range(bisect_left(mids, mid - NEAR_S), len(full)):
            off = abs(mids[j] - mid)
            if mids[j] > mid + NEAR_S:
                break
            same = norm(w[0]) == norm(full[j][0])
            like = same or alike(w[0], full[j][0])
            score = 3.0 - off if same else 1.5 - off if like else SAME_PLACE_S - off
            if score > 0:
                before, last = best(j)
                pairs.append((i, j, like, last))
                new.append((j + 1, (before + score, len(pairs) - 1)))
        for k, value in new:  # only now, so one quick word never pairs with two full ones
            while k <= len(full):
                top[k] = max(top[k], value)
                k += k & -k
    out, at = {}, best(len(full))[1]
    while at >= 0:
        i, j, like, at = pairs[at]
        out[j] = (i, like)
    return out


def places(ingest: dict) -> dict[str, float]:
    """Recording name -> what to add to its own time to get take time, for every recording the take is made of."""
    offsets = ingest.get("offsets") or {}
    out = {Path(ingest[r]).name: -float(offsets.get(r) or 0.0) for r in ("audio_file", "cam", "main") if ingest.get(r)}
    if ingest.get("clips"):
        out |= {c["file"]: float(c["t0"]) + out[Path(ingest["main"]).name] for c in ingest["clips"]}
    return out


def _inside(part: dict, w: list) -> bool:
    mid = (w[1] + w[2]) / 2
    if w[1] < part["t0"] - 0.02 or w[2] > part["t1"] + 0.02:
        return False
    return not any(a <= mid <= b for a, b in part["trims"])


def _spans(part: dict, add: float, end: float) -> list[list[float]]:
    out, at = [], part["t0"]
    for a, b in sorted(part["trims"]) + [[part["t1"], part["t1"]]]:
        if min(a, part["t1"]) - at > 0.04:
            out.append([at, min(a, part["t1"])])
        at = max(at, b)
    out = [[round(max(0.0, a + add), 4), round(min(end, b + add), 4)] for a, b in out]
    return [s for s in out if s[1] - s[0] > 0.04]


def fit(approved: dict, words: list[dict], ingest: dict) -> list[dict]:
    """Per approved part ``{id, words, sure, spans, why}``: indices of the full words it plays (``sure``: also heard by the
    quick read), its stretches in take time, and why the full words do not support it ("" when they do)."""
    add, end = places(ingest), float(ingest["duration"])
    full = [[w["w"], float(w["t0"]), float(w["t1"])] for w in words]
    heard = approved["heard"]
    found: dict[str, dict[int, tuple[int, bool]]] = {}
    for name, light in heard.items():
        if name in add:
            found[name] = match([[w[0], w[1] + add[name], w[2] + add[name]] for w in light], full)
    out = []
    for p in approved["parts"]:
        row: dict[str, Any] = {"id": p["id"], "words": [], "sure": [], "spans": [], "why": ""}
        out.append(row)
        if p["file"] not in add:
            row["why"] = (
                f"{p['file']} is not one of the recordings this video is cut from; it can be shown over the voice, "
                "but not play by itself"
            )
            continue
        row["spans"] = _spans(p, add[p["file"]], end)
        if not row["spans"]:
            row["why"] = "it lies after the end of the recording"
            continue
        light = heard.get(p["file"]) or []
        own = {i for i, w in enumerate(light) if _inside(p, w)}
        if not own:
            continue
        pairs = found[p["file"]]
        row["words"] = _own_words(own, pairs, light, full, add[p["file"]])
        said = [i for i in own if norm(light[i][0])]
        agree = {i for i, like in pairs.values() if like}
        text = [" ".join(norm(w) for w in ws) for ws in ([light[i][0] for i in sorted(own)], [full[j][0] for j in row["words"]])]
        row["sure"] = [j for j in row["words"] if j in pairs]
        if sum(i in agree for i in said) < SUPPORT * len(said) and SequenceMatcher(None, *text).ratio() < SUPPORT:
            theirs = " ".join(full[j][0] for j in row["words"])
            ours = " ".join(w[0] for w in p["words"]) or p["text"]
            row["why"] = (
                f'the full transcript hears "{_short(theirs)}" there, not "{_short(ours)}"'
                if theirs
                else f'the full transcript hears no words there, not "{_short(ours)}"'
            )
    return out


def _short(text: str, most: int = 60) -> str:
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + " ..."


def _own_words(own: set[int], pairs: dict[int, tuple[int, bool]], light: list, full: list, add: float) -> list[int]:
    """The full words of a part: those matched with its quick words, and the ones only the full read heard, where their
    neighbours on both sides are its words or the nearer one is."""
    mine = {j for j, (i, _) in pairs.items() if i in own}
    if not mine:  # heard as something else altogether: the words at that time
        t0, t1 = light[min(own)][1] + add, light[max(own)][2] + add
        return [j for j, w in enumerate(full) if j not in pairs and t0 <= (w[1] + w[2]) / 2 <= t1]
    out = set(mine)
    known = sorted(pairs)
    for j in range(max(0, min(mine) - 40), min(len(full), max(mine) + 40)):
        if j in pairs:
            continue
        k = bisect_left(known, j)
        before, after = (known[k - 1] if k else None), (known[k] if k < len(known) else None)
        sides = [(b, gap) for b, gap in (
            (before, full[j][1] - full[before][2] if before is not None else 0.0),
            (after, full[after][1] - full[j][2] if after is not None else 0.0),
        ) if b is not None]  # fmt: skip
        if (
            min(sides, key=lambda s: (s[1], s[0] not in mine))[0] in mine
            if len(sides) == 2
            else _within(own, light, full[j], add)
        ):
            out.add(j)
    return sorted(out)


def _within(own: set[int], light: list, w: list, add: float) -> bool:
    return light[min(own)][1] + add - 0.3 <= (w[1] + w[2]) / 2 <= light[max(own)][2] + add + 0.3


def problems(approved: dict, rows: list[dict]) -> list[dict]:
    """The parts the full words do not support: ``{id, n, title, why}``."""
    return [
        {"id": p["id"], "n": p["n"], "title": p["title"], "why": r["why"]} for p, r in zip(approved["parts"], rows) if r["why"]
    ]


def problems_rev(found: list[dict]) -> str:
    return rev_of([[p["id"], p["why"]] for p in found]) if found else ""


# ----------------------------------------------------------------------------------------------- what each step is asked
def pins_of(approved: dict, rows: list[dict]) -> dict[str, list[dict]]:
    """Step -> what the approved storyboard asks of it (``pins.write``)."""
    cut: list[dict] = []
    for p, r in zip(approved["parts"], rows):
        ask = {"key": f"{p['id']}/words", "id": p["id"], "words": r["words"], "sure": r["sure"], "spans": r["spans"]}
        if p["again"]:
            ask["again"] = True
        if not r["spans"]:
            ask["why"] = r["why"]
        cut.append(ask)
    if approved["chapters"]:
        named = [{"part": c["beat"], "title": c["title"]} for c in approved["chapters"]]
        cut.append({"key": "chapters", "id": "", "chapters": named})
    return {"cut": cut}
