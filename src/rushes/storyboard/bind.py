"""The approved storyboard on the full words of the run (#849).

The edit takes the storyboard's words when nothing changed since (``rushes.hearing``); after another setting or another
recogniser the full ones differ from those, the "quick" ones here. Both hear the same recording, so every quick word is
matched with the full word that says the same at the same moment, across the whole recording at once: a word that was left
out next to a kept one is recognised by itself, not by a time that may be off by a few tenths.

``fit`` gives per part the full words it plays and its stretches in take time, or says why the full words do not support
it. ``pins_of`` turns that into what each step is asked (``pins``).

Invariants:
- The same words are found when every time moves by up to 0.3 s. Test: tests/test_storyboard_bind.py::test_words_are_found_when_their_times_move
- A part the full words do not support is named with the reason. Test: tests/test_storyboard_bind.py::test_a_part_the_full_words_do_not_support_is_named
- Each word of a timed plugin phrase has to be heard in full. Test: tests/test_storyboard_plugins.py::test_approval_and_pins
"""

from __future__ import annotations

from bisect import bisect_left
from difflib import SequenceMatcher
from typing import Any

from ..broll import norm
from ..trims import is_filler
from .edits import taken_out
from .pins import places

NEAR_S = 1.0  # a word may be heard this much earlier or later
SAME_PLACE_S = 0.35  # another word at the same moment is the same sound, heard differently
STEPS = (
    "cut",
    "broll",
    "graphics",
    "moves",
    "captions",
    "spokentype",
    "package",
    "thumbnails",
    "audio",
)  # whom ``pins_of`` can ask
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


def _inside(part: dict, w: list) -> bool:
    if w[1] < part["t0"] - 0.02 or w[2] > part["t1"] + 0.02:
        return False
    return not taken_out(w[1], w[2], part["trims"])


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
    quick read; an "uh" it heard as part of another word was never approved), its stretches in take time, and why the full words do not support it ("" when they do)."""
    add, end = places(ingest), float(ingest["duration"])
    full = [[w["w"], float(w["t0"]), float(w["t1"])] for w in words]
    heard = approved["heard"]
    found: dict[str, dict[int, tuple[int, bool]]] = {}
    for name, light in heard.items():
        if name in add:
            found[name] = match([[w[0], w[1] + add[name], w[2] + add[name]] for w in light], full)
    out = []
    for p in approved["parts"]:
        row: dict[str, Any] = {"id": p["id"], "words": [], "sure": [], "spans": [], "why": "", "at": {}}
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
        partner = {i: j for j, (i, _) in found.get(p["file"], {}).items()}
        for t in _moments(p):  # a picture or a card that starts on a word starts on the word of the full transcript
            i = next((i for i, w in enumerate(light) if abs(w[1] - t) < 0.05), None)
            row["at"][t] = full[partner[i]][1] if i in partner else round(t + add[p["file"]], 3)
        own = {i for i, w in enumerate(light) if _inside(p, w)}
        if not own:
            continue
        pairs = found[p["file"]]
        row["words"] = _own_words(own, pairs, light, full, add[p["file"]])
        said = [i for i in own if norm(light[i][0])]
        agreed = {j for j, (_, like) in pairs.items() if like}
        agree = {pairs[j][0] for j in agreed}
        text = [" ".join(norm(w) for w in ws) for ws in ([light[i][0] for i in sorted(own)], [full[j][0] for j in row["words"]])]
        whole = _written_apart(row["words"], pairs, light, full, add[p["file"]])
        row["sure"] = [j for j in row["words"] if j in agreed | whole or (j in pairs and not is_filler(full[j][0]))]
        if sum(i in agree for i in said) < SUPPORT * len(said) and SequenceMatcher(None, *text).ratio() < SUPPORT:
            theirs = " ".join(full[j][0] for j in row["words"])
            ours = " ".join(w[0] for w in p["words"]) or p["text"]
            row["why"] = (
                f'the full transcript hears "{_short(theirs)}" there, not "{_short(ours)}"'
                if theirs
                else f'the full transcript hears no words there, not "{_short(ours)}"'
            )
        for anchor in p.get("plugin", {}).get("anchors", []):
            # The sentence may agree as a whole while a key word or the total has changed.
            at = next((i for i in own if light[i] == anchor), None)
            if at not in partner or anchor[0].casefold().strip(".,!?;:") != str(full[partner[at]][0]).casefold().strip(".,!?;:"):
                row["why"] = "the full transcript does not confirm the words chosen for the plugin"
                break
    return out


def _written_apart(mine: list[int], pairs: dict[int, tuple[int, bool]], light: list, full: list, add: float) -> set[int]:
    """The first halves of words the quick read wrote as one: "t-" of "t- test", where it heard "t-test" or "t-tests".
    Also a piece said while the quick read heard a word with a hyphen that has a half like it ("grey-" of "gray-haired")."""
    said = [j for j in mine if not is_filler(full[j][0])]
    out: set[int] = set()
    for n, b in enumerate(said):
        last, front, a = norm(full[b][0]), "", n
        while a and full[said[a - 1]][0].endswith("-"):
            a -= 1
            front = norm(full[said[a]][0]) + front  # "re- re- record"
            for one in {norm(light[pairs[j][0]][0]) for j in said[a : n + 1] if j in pairs}:
                rest = one.removeprefix(front)
                if rest != one and rest[:2] == last[:2] and alike(rest, last):
                    out |= set(said[a : n + 1])
    for one, t0, t1 in light:
        halves = [norm(h) for h in one.split("-")[:-1]]
        for j, after in zip(said, said[1:]) if any(halves) else []:
            piece, at = norm(full[j][0]), (full[j][1] + full[j][2]) / 2
            if norm(full[after][0]).startswith(piece):
                continue  # "clim- climate-change": a stutter
            if full[j][0].endswith("-") and t0 + add - 0.2 <= at <= t1 + add + 0.2:
                if any(h[:1] == piece[:1] and 2 * len(piece) >= len(h) for h in halves):
                    out.add(j)
    return out


def _shown(p: dict) -> list[dict]:
    """The pictures laid over a part; what was filmed there is none."""
    seen = p["seen"]
    if "otherwise" not in seen and "more" not in seen:
        return []
    return [s for s in (seen, *seen.get("more", [])) if s["kind"] in ("clip", "still", "screen") and s.get("file")]


def _moments(p: dict) -> list[float]:
    return (
        [s["start"]["t"] for s in _shown(p) if s.get("start")]
        + [c["t"] for c in p["cards"] if c.get("t") is not None]
        + [g["t"] for g in p.get("type") or []]
        + ([p["plugin"]["t"], *(w[1] for w in p["plugin"]["anchors"][1:])] if "plugin" in p else [])
    )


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


# ----------------------------------------------------------------------------------------------- what each step is asked
def pins_of(approved: dict, rows: list[dict], ingest: dict | None = None, *, beat: bool = False) -> dict[str, list[dict]]:
    """Step -> what the approved storyboard asks of it (``pins.write``). ``only``: what the profile would add of the same
    kind stays out, because the storyboard shows every picture and card there is. ``beat``: the cut listens to the music."""
    parts = approved["parts"]
    others = {i for p, r in zip(parts, rows) if not p["again"] for i in r["words"]}
    out: dict[str, list[dict]] = {
        "cut": [],
        "broll": [{"key": "only", "id": ""}],
        "graphics": [{"key": "only", "id": ""}],
        "moves": [],
    }
    if any(p.get("plugin_phrases") for p in parts):
        out["graphics"][0]["plugin_phrases"] = True
    where = []
    for k, (p, r) in enumerate(zip(parts, rows)):
        place = {"id": p["id"], "words": r["words"], "spans": r["spans"]}
        if k == 0 and p["again"] and r["words"] and set(r["words"]) <= others:
            place["front"] = True  # its copy at the start, not its own place
        where.append(place)
        ask = {"key": f"{p['id']}/words", **{a: b for a, b in place.items() if a != "front"}, "sure": r["sure"]}
        out["cut"].append(ask | ({"again": True} if p["again"] else {}) | ({} if r["spans"] else {"why": r["why"]}))
    if approved["chapters"]:
        named = [{"part": c["beat"], "title": c["title"]} for c in approved["chapters"]]
        out["cut"].append({"key": "chapters", "id": "", "chapters": named})
    if any(c["kind"] == "end-card" for p in parts for c in p["cards"]):
        out["cut"].append({"key": "end", "id": ""})  # it leaves room for the card after the last word
    for k, (p, r) in enumerate(zip(parts, rows)):
        if not r["spans"]:
            continue  # the cut says why it is not there
        shown, after = _shown(p), parts[k + 1] if k + 1 < len(parts) else None
        if shown:
            rows_ = [
                {"file": s["file"], "still": s["kind"] == "still", "from": s.get("from") or 0.0, "hold": s.get("hold") or p["seconds"],
                 "at": r["at"][s["start"]["t"]] if s.get("start") else None, "word": (s.get("start") or {}).get("word", ""),
                 **{k: s[k] for k in ("layout", "insert") if s.get(k)}}
                for s in shown
            ]  # fmt: skip
            joins = {"in": parts[k - 1]["join"] if k else None, "out": p["join"] if after else None}
            out["broll"].append({"key": f"{p['id']}/picture", **where[k], "shows": rows_, **joins})
        elif p["join"] == "dissolve" and after and not _shown(after) and rows[k + 1]["spans"]:
            out["moves"].append({"key": f"{p['id']}/join", **where[k], "next": where[k + 1]})
        if (p["camera"] or {}).get("kind") == "push-in":
            out["moves"].append({"key": f"{p['id']}/camera", **where[k]})
        elif (p["camera"] or {}).get("kind") == "still":  # somebody decided it; no camera at all leaves it to the profile
            out["moves"].append({"key": f"{p['id']}/still", **where[k]})
        for n, c in enumerate(p["cards"]):
            at = r["at"].get(c["t"]) if c.get("t") is not None else None
            card = {"kind": c["kind"], "text": c["text"], "sub": c.get("sub") or "", "at": at}
            out["graphics"].append({"key": f"{p['id']}/card{n}", **where[k], **card})
        if choice := p.get("plugin"):
            card = {
                "kind": choice["kind"],
                "text": choice["params"].get("title", ""),
                "sub": choice["params"].get("subtitle", ""),
                "at": r["at"][choice["t"]],
                "plugin": choice,
            }
            if choice["anchors"]:
                card["word_times"] = [r["at"][w[1]] for w in choice["anchors"]]
            out["graphics"].append({"key": f"{p['id']}/plugin", **where[k], **card})
    if approved["spelling"]:
        words = [{"heard": s["heard"], "write": s["write"]} for s in approved["spelling"]]
        out["captions"] = [{"key": "spelling", "id": "", "spelling": words}]
    if any("type" in p for p in parts):  # these words stand large, and no others
        from . import large_type  # noqa: PLC0415

        out["spokentype"] = [{"key": "only", "id": ""}]
        for k, (p, r) in enumerate(zip(parts, rows)):
            if r["spans"] and p.get("type"):
                out["spokentype"] += large_type.asks(p, r["words"], r["at"], where[k])
    if approved["title"]:
        out["package"] = [{"key": "title", "id": "", "title": approved["title"]}]
    if thumb := approved.get("thumbnail"):
        add = places(ingest).get(thumb["file"]) if ingest else None
        at = None if add is None else round(max(0.0, thumb["time"] + add), 3)
        out["thumbnails"] = [{"key": "thumbnail", "id": "", **thumb, "at": at}]
    heard = approved.get("sound") or {}
    if approved["music"] and not heard.get("music"):
        out["audio"] = [{"key": "music", "id": "", "music": approved["music"]}]
    if heard:
        out.setdefault("audio", []).append({"key": "sound", "id": "", **heard})
        if beat and heard.get("music"):
            out["cut"].append({"key": "sound", "id": "", "music": heard["music"]})
    return out
