"""Cold open: the strongest line from later in the take, played first (``cut.cold_open``).

One self-contained kept sentence, or two in a row, is **copied** to the head of the edit. It stays in its place in the
body too, so the story is whole. The copies are ordinary EDL pieces with ``cold_open: true``; ``rushes.timeline`` maps
take time to the body and treats the copies as a run of their own.

The pick is deterministic (``pick``): complete sentences only, no opening that leans on what came before ("and", "but",
"this"), no pronoun before anything it could stand for, and the highest salience (``work/salience.json``: the plan's
rules, or its model's picks when ``plan.llm`` is on). A phrase or a sentence id picks by hand.

Invariants:
- The copies end on the last word of a whole sentence and start on the first. Test: tests/test_cold_open.py::test_gate_fails_a_cold_open_cut_mid_word
- The body keeps every piece it had. Test: tests/test_cold_open.py::test_the_line_is_copied_not_moved
"""

from __future__ import annotations

import re

from .decision_id import decision_key, ms
from .trims import FUNCTION_WORDS, norm

LATER_S = 20.0  # the line is from later in the take: it starts at least this far into the edit
LATER_SHARE = 0.25  # and past this share of it
MIN_SCORE = 0.35  # salience under this is no reason to open on a line
GOOD_S = 5.0  # a shorter line loses SHORT_COST per missing second: it is over before it lands
SHORT_COST = 0.03
MIN_S = 2.0
SETTINGS = ("off", "auto")
_END = re.compile(r"[.?!][\"')\]]*$")
# openings that continue something, and words that point back when nothing before them in the line can be meant
_LEADS = {"and", "so", "but", "or", "because", "which", "also", "then", "well", "yeah", "yes", "no", "okay", "ok", "right"}
_POINTS = {"it", "its", "they", "them", "their", "he", "she", "him", "her", "his", "this", "these", "those", "such", "there"}
_BACK = re.compile(r"\b(as i said|like i (?:said|mentioned)|earlier|that one|this one|the other one|the second one)\b", re.I)
_AFTER_THAT = {"is", "was", "has", "had", "will", "would", "can", "could", "means", "makes", "made", "does", "did", "said"}


def points_back(tokens: list[str], text: str) -> str | None:
    """Why the line needs what came before it, or None: it opens on a connective, or a pronoun comes before any
    content word it could stand for."""
    if not tokens:
        return "no words"
    if tokens[0] in _LEADS:
        return f"opens with '{tokens[0]}'"
    if m := _BACK.search(text):
        return f"refers back ('{m[0]}')"
    content = 0
    for k, t in enumerate(tokens):
        bare = t.split("'")[0]
        that = bare == "that" and (k == 0 or "'" in t or (k + 1 < len(tokens) and tokens[k + 1] in _AFTER_THAT))
        if (bare in _POINTS or that) and content < 2:
            return f"'{t}' points back"
        content += bare not in FUNCTION_WORDS
    return None


def _scores(salience: object) -> dict[int, dict]:
    rows = salience.get("sentences") if isinstance(salience, dict) else None
    return {int(r["id"]): r for r in rows or [] if isinstance(r, dict) and "id" in r}


def pick(
    sents: list[dict],
    kept: set[int],
    out_at: dict[int, float],
    total: float,
    length: dict[int, float],
    salience: object,
    max_s: float,
) -> tuple[list[int] | None, str]:
    """``(sentence ids, why)``, or ``(None, why not)``. ``out_at``: where each kept sentence starts in the edit (s);
    ``length``: how long it plays there."""
    sal = _scores(salience)
    if not sal:
        return None, "no salience scores for this take"
    after = max(LATER_S, LATER_SHARE * total)
    order = [s for s in sents if int(s["id"]) in kept and int(s["id"]) in out_at]
    best: tuple[float, list[int], str] | None = None
    late = False
    for k, s in enumerate(order):
        if out_at[int(s["id"])] < after:
            continue
        late = True
        for run in (order[k : k + 1], order[k : k + 2]):
            ids = [int(x["id"]) for x in run]
            if len(ids) == 2 and (k + 1 >= len(order) or ids[1] != ids[0] + 1):
                continue
            dur = sum(length[i] for i in ids)
            text = " ".join(str(x["text"]).strip() for x in run)
            if not MIN_S <= dur <= max_s or not all(_END.search(str(x["text"]).strip()) for x in run):
                continue
            if points_back([n for w in text.split() if (n := norm(w))], text):
                continue
            rows = sorted((sal.get(i, {"score": 0.0}) for i in ids), key=lambda r: -float(r["score"]))
            top = float(rows[0]["score"])
            score = top if len(rows) == 1 else 0.7 * top + 0.3 * float(rows[1]["score"])
            if top < MIN_SCORE:
                continue
            value = round(score - SHORT_COST * max(0.0, GOOD_S - dur), 6)
            if best is None or value > best[0]:  # a tie keeps the earlier, shorter line
                cues = ", ".join(str(c) for c in rows[0].get("cues") or []) or str(rows[0].get("reason", ""))
                best = (value, ids, f"salience {top:.2f} ({cues}), {dur:.1f} s, stands on its own")
    if best is None:
        why = (
            "no complete line that stands on its own is strong enough" if late else "the edit has nothing later than its opening"
        )
        return None, why
    return best[1], best[2]


def find_phrase(phrase: str, words: list[dict], sents: list[dict], kept: set[int]) -> list[int] | None:
    """The kept sentences in a row that hold ``phrase`` (case and punctuation ignored), or None."""
    want = [n for w in phrase.split() if (n := norm(w))]
    sent_of = {i: int(s["id"]) for s in sents for i in range(int(s["w0"]), int(s["w1"]) + 1)}
    said = [(n, sent_of.get(k)) for k, w in enumerate(words) if (n := norm(w["w"]))]
    for k in range(len(said) - len(want) + 1 if want else 0):
        if [n for n, _ in said[k : k + len(want)]] == want:
            ids = list(dict.fromkeys(sid for _, sid in said[k : k + len(want)]))
            if all(i is not None and i in kept for i in ids):
                return [int(i) for i in ids if i is not None]
    return None


def choose(
    setting: str,
    by_id: object,
    words: list[dict],
    sents: list[dict],
    kept: set[int],
    out_at: dict[int, float],
    total: float,
    length: dict[int, float],
    salience: object,
    max_s: float,
) -> tuple[list[int] | None, str, str]:
    """``(ids, why, source)`` from edits.json ``cold_open`` (``by_id``: a sentence id or "off"), else the profile's
    ``cut.cold_open`` (off, auto or a phrase). ``ids`` None: no cold open, and why."""
    if by_id == "off" or (by_id is None and setting == "off"):
        return None, "", "off"
    if by_id is None and setting == "auto":
        ids, why = pick(sents, kept, out_at, total, length, salience, max_s)
        return ids, why, "auto"
    if by_id is not None:
        source, what = "edits", f"edits.json cold_open {by_id}"
        ids = [int(str(by_id))] if int(str(by_id)) in kept else None
        missing = "is not a sentence the edit keeps"
    else:
        source, what = "phrase", f'cut.cold_open "{setting}"'
        ids = find_phrase(setting, words, sents, kept)
        missing = "is not said in the sentences the edit keeps"
    return manual(ids, source, what, missing, out_at, length, max_s)


def manual(
    ids: list[int] | None, source: str, what: str, missing: str, out_at: dict[int, float], length: dict[int, float], max_s: float
) -> tuple[list[int] | None, str, str]:
    """Check the requested line against the actual edit before copying it."""
    if ids is None:
        return None, f"{what} {missing}", source
    if any(i not in out_at for i in ids):
        return None, f"{what} {missing}", source
    if ids[0] == min(out_at, key=lambda i: out_at[i]):
        return None, f"{what} already opens the edit", source
    dur = sum(length[i] for i in ids)
    if dur > max_s:
        return None, f"{what} plays {dur:.1f} s, over cut.cold_open_max_s {max_s:g}", source
    return ids, f"chosen by {what}", source


def record(ids: list[int], why: str, source: str, sents: list[dict], copies: list[dict], fps: float) -> dict:
    """The EDL's ``cold_open`` object. Its key is the line's take time, so the id survives a new cut."""
    S = {int(s["id"]): s for s in sents}
    key = ["main", ms(float(S[ids[0]]["t0"])), ms(float(S[ids[-1]]["t1"]))]
    end = int(copies[-1]["f1"])
    return {
        "id": decision_key("cold_open", key),
        "key": key,
        "sids": ids,
        "source": source,
        "reason": why,
        "text": " ".join(str(S[i]["text"]).strip() for i in ids),
        "pieces": len(copies),
        "end_frame": end,
        "end": round(end / fps, 6),
    }


def gate(edl: dict, words: list[dict], sents: list[dict], frame: float) -> tuple[bool, list[str]]:
    """QA ``cold_open_complete``: the copies at the head play every word of the chosen sentences, whole, and not one
    half word more; the last sentence ends like one (an automatic pick)."""
    co = edl["cold_open"]
    copies = [p for p in edl["pieces"] if p.get("cold_open")]
    if not copies or any(p.get("cold_open") for p in edl["pieces"][len(copies) :]):
        return False, ["the copied line is not at the head of the edit"]
    ids = {int(i) for i in co["sids"]}
    own = {i for s in sents if int(s["id"]) in ids for i in range(int(s["w0"]), int(s["w1"]) + 1)}
    if co.get("words"):  # the approved storyboard may open with a part of a sentence
        own = {i for a, b in co["words"] for i in range(a, b + 1)}
    trimmed = {int(i) for i in edl.get("trimmed_words") or []}
    errs = []
    for k, w in enumerate(words):
        a, b = float(w["t0"]), float(w["t1"])
        if int(w.get("i", k)) in own and int(w.get("i", k)) not in trimmed:
            if not any(p["src0"] - frame <= a and b <= p["src1"] + frame for p in copies):
                errs.append(f"'{w['w']}' at {a:.2f}s is not whole in the cold open")
        elif int(w.get("i", k)) not in own:
            inside = sum(max(0.0, min(b, p["src1"]) - max(a, p["src0"])) for p in copies)
            if b > a and inside > max(frame, 0.25 * (b - a)):
                errs.append(f"'{w['w']}' at {a:.2f}s is cut off in the cold open")
    last = next((s for s in sents if int(s["id"]) == co["sids"][-1]), None)
    if co.get("source") == "auto" and (last is None or not _END.search(str(last["text"]).strip())):
        errs.append("the cold open does not end on a finished sentence")
    return not errs, errs
