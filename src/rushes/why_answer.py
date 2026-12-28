"""The answer to "why this cut?" (#813): what was written down when the decision was made, and one change to offer.

``about`` finds the decision a question is about, its recorded reason in the words every place shows (``rushes.why_cut``)
and the change that takes it back. The conversation (``rushes.conversation``) puts that reason first in its answer whatever a
language model says, so an answer never invents one, and works without a model. ``offer`` turns the words a model would offer
into a change of the edit by the grammar of the steer tools (``rushes.directions``) and tries it without writing: what would
change nothing, or does not fit the edit, is never offered.

Invariants:
- The recorded reason is in the answer whatever the model says. Test: tests/test_why_answer.py::test_the_recorded_reason_is_named_whatever_the_model_says
- An offer changes nothing until it is taken. Test: tests/test_why_answer.py::test_an_offer_is_taken_or_left
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, NamedTuple

from . import directions, feedback, review_pack, thread, why_cut

# another part of the video than the cut: a "why" about it is not answered with the reason of the cut
_ELSE = re.compile(
    r"\b(?:music|songs?|sounds?|volume|noise|quiet|loud|voice|captions?|subtitles?|titles?|chapters?|zoom\w*|cameras?|colou?rs?|"
    r"blur\w*|background|graphics?|cards?|thumbnails?|fonts?|pictures?|musik|untertitel|musique|sous-titres|música|musica)\b",
    re.I,
)
_CUTS = re.compile(
    r"\b(?:cuts?|cutting|trim\w*|left out|leave out|take out|took out|taken out|removed?|removing|gone|missing|jumps?|"
    r"geschnitten|schnitte?|weg|raus|coup[eé]e?s?|cort\w+|tagli\w*)\b",
    re.I,
)
_HERE = re.compile(r"\b(?:this|that|these|those|here|it)\b", re.I)
_BARE = re.compile(
    r"\W*(?:why|how come|warum|wieso|pourquoi|perch[eé]|waarom)(?: (?:this|that|here|not|so|das|hier|ça|questo))?\W*", re.I
)
_ASKS = re.compile(r"[?？؟]\s*$|^\W*(?:explain|describe|tell me|say why)\b", re.I)
_COUNTS = re.compile(r"\b(?:how (?:long|many|much)|when|where)\b", re.I)
ASKS_WHY = re.compile(
    r"\b(?:why|reasons?|how come|what for|warum|wieso|weshalb|pourquoi|por qu[eé]|perch[eé]|waarom|dlaczego|varf[öo]r)\b", re.I
)
NEAR_S = 1.0  # a moment this close to a join is about that join
CUTS = ("cuts", "removed", "trims", "gaps")
_BACK = re.compile(
    r"(?:please )?(?:(?:put|bring) (?P<a>.+?) back(?: in)?|(?:put|bring) back (?P<b>.+)|restore (?P<c>.+)|undo (?:the|this) cut)",
    re.I,
)
_ROUND = re.compile(r"(?:,? please| (?:in|into) the (?:video|edit))+$", re.I)
_IT = re.compile(r"(?:it|this|that|them|(?:the|this|that|these|those) (?:words?|sentence|line|part|cut))", re.I)


class About(NamedTuple):
    id: str | None  # the decision; None for a wait between two parts
    what: str
    reason: str  # what was written down, whole sentences; empty when nothing was
    offer: list[dict]  # the change that takes the cut back, as ``directions.parse`` returns it; empty when there is none


def about_the_cut(text: str, section: str | None) -> bool:
    """Whether a question asks for the reason of the decision it points at. ``section``: of a selected one; None: only the
    playhead is there, which is always somewhere, so the words have to say that a cut is meant."""
    cut, other, why = _CUTS.search(text), _ELSE.search(text), ASKS_WHY.search(text)
    if section is None:
        return bool(why and cut and not other) or bool(_BARE.fullmatch(text))
    if section in ("removed", "trims"):  # what is selected is a cut: whatever language the question is in
        if why:
            return bool(cut or not other or _HERE.search(text))
        return bool(_ASKS.search(text)) and not (other or _COUNTS.search(text))
    return bool(why) and not (section == "cuts" and other and not cut)


def _restorations(words: str, found: About) -> list[dict] | None:
    """The restorations requested, [] for an unclear target, None for a different kind of request."""
    request = _ROUND.sub("", " ".join(words.split()).rstrip(".! "))
    m = _BACK.fullmatch(request)
    if not m or directions.WORD_TIME.search(request):
        return None
    back = [c for c in found.offer if c["decision"]["id"].startswith("removed:") or "back" in c["decision"].get("words", {})]
    what = (m["a"] or m["b"] or m["c"] or "it").strip()
    if _IT.fullmatch(what):
        return back if len(back) == 1 or what.lower() in ("them", "these words", "those words", "the words") else []
    name = review_pack.text_key(re.sub(r"^the (?:words?|sentence|line) ", "", what, flags=re.I))
    matches = [c for c in back if review_pack.text_key(c["say"].removeprefix("Put back ")) == name]
    return matches if name and len(matches) == 1 else []


def cuts_now(ctx: Any, pack: dict) -> dict:
    """``pack`` with what is cut in the edit as it is now, and why. Nothing is written."""
    if not (Path(ctx.outdir) / "work/edl.json").is_file():
        return pack
    now = review_pack.build(ctx.outdir, take=ctx.take, cuts_only=True)
    return {**pack, **{k: now[k] for k in CUTS if k in now}}


def _said(entry: dict) -> str:
    return why_cut.line(entry) + "."


def _words(pack: dict, trim: dict) -> list[dict]:
    """The change that puts the words of a trim back, or takes them out when they stayed."""
    cut = trim["action"] == "cut"
    for piece in pack.get("cuts") or []:
        if piece.get("cold_open"):
            continue
        there = [w for w in piece.get("words") or []]
        if cut:
            refs = [w["ref"] for w in there if w.get("trim") == trim["ref"]]
        else:
            mid = lambda w: (w["src0"] + w["src1"]) / 2  # noqa: E731
            refs = [w["ref"] for w in there if not w.get("out") and trim["src0"] <= mid(w) <= trim["src1"]]
        if refs:
            entry = {"id": piece["id"], "rev": piece["rev"], "action": "change", "words": {"back" if cut else "out": refs}}
            say = f"{'Put back' if cut else 'Take out'} “{trim['text'].strip(' ,;:')}”"
            return [{"decision": entry, "say": say, "stage": "cut", "t": float(piece["out0"])}]
    return []


def about(pack: dict, at: float | None, selected: str | None) -> About | None:
    """What a question means: the ``selected`` decision, else the cut nearest to ``at`` (output seconds)."""
    gaps = pack.get("gaps") or []
    if selected:
        for sec in feedback.KINDS:
            e = next((x for x in pack.get(sec) or [] if x["id"] == selected), None)
            if e is None:
                continue
            if sec == "removed":
                return About(selected, directions.name(sec, e), _said(e), _back(pack, selected))
            if sec == "trims":
                return About(selected, f"“{e['text'].strip(' ,;:')}”", _said(e), _words(pack, e))
            if sec == "cuts":
                before = next(
                    (g for g in gaps if g["rush"] == e["rush"] and abs(g["src1"] - e["src0"]) < review_pack.GAP_S), None
                )
                after = next((g for g in gaps if g["rush"] == e["rush"] and abs(g["src0"] - e["src1"]) < review_pack.GAP_S), None)
                said = [f"{where}: {_said(g)}" for where, g in (("Before this part", before), ("After it", after)) if g]
                own = [f"{e['reason']}."] if e.get("reason") else []
                return About(selected, directions.name(sec, e), " ".join([*own, *said]), [])
            reason = str(e.get("reason") or "").strip().rstrip(".")
            shown = f"{reason[0].upper()}{reason[1:]}." if " " in reason and not why_cut.INTERNAL.search(reason) else ""
            return About(selected, directions.name(sec, e), shown, [])
        return None
    if at is None:
        return None
    near = min(gaps, key=lambda g: abs(g["out0"] - at), default=None)
    if near is None or abs(near["out0"] - at) > NEAR_S:
        return None
    back = [x for i in near["of"] for x in _back(pack, i)]
    return About(near["of"][0] if len(near["of"]) == 1 else None, "the cut here", _said(near), back)


def _back(pack: dict, key: str) -> list[dict]:
    if key.startswith("removed:"):
        if any(e["id"] == key and "scan" in (e.get("reasons") or []) for e in pack.get("removed") or []):
            return []
        return directions.parse("put this back", pack, selected=key)["changes"]
    return next((_words(pack, t) for t in pack.get("trims") or [] if t["id"] == key), [])


def answer(reason: str, said: str | None) -> str:
    """The recorded reason first, then what a model ``said`` about it; without a repeat."""
    said = (said or "").strip()
    bare = lambda s: re.sub(r"\W+", " ", s).casefold().strip()  # noqa: E731
    if not reason or bare(reason) in bare(said):
        return said
    if bare(said) in bare(reason):
        return reason
    return f"{reason} {said}"


def fits(tried: dict) -> bool:
    return bool(tried["edits_changed"] and not tried["conflicts"] and not tried["for_agent"]["unmapped"])


def offer(ctx: Any, found: About, words: str | None, pack: dict, at: float | None, selected: str | None) -> list[dict]:
    """The changes to offer: what ``words`` (a model's) ask for, or without them the one that takes the cut back. Empty when
    they are not understood or would change nothing."""
    if words is None:
        changes = found.offer
    elif (changes := _restorations(words, found)) is None:
        scene = lambda moves_camera: directions.caption_scene(ctx, moves_camera=moves_camera)  # noqa: E731
        read = directions.parse(words, pack, at=at, selected=selected, scene=scene)
        changes = read["changes"] if read["understood"] else []
    if not changes:
        return []
    index = feedback._index(pack)
    if any(feedback.check_entry(c["decision"], index) for c in changes if "decision" in c):
        return []
    direction = thread._merge({}, {"changes": changes}, None)
    tried = feedback.apply_to_run(ctx, ctx.profile, dry_run=True, peek=True, direction=direction)
    return changes if fits(tried) else []
