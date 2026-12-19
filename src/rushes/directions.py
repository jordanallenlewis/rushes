"""Typed directions (#453): a reviewer's words about the selected decision or the playhead, as a proposed change.

A small deterministic parser understands the common requests: longer or shorter by N seconds (a graphic's hold, a
B-roll span's length, a piece of the cut), remove this, put this back (a removed sentence), and move the camera or the
captions to a place. Each becomes a normal feedback entry (``rushes.feedback/1``) or per-take profile value, said in
plain words, that the reviewer sees before Apply; nothing is written here. Anything it does not understand goes to the
language model through the feedback ``propose`` path when the profile sets one up (``rushes feedback parse
--propose``); otherwise it stays a note, and the answer says plainly that it was NOT applied (ADR 0002: a model only
proposes, and code checks every proposal like a feedback entry).
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from . import feedback as fb

NOT_APPLIED = "NOT applied"
KEPT = "It stays a note for whoever drives Rushes."
# where the captions' last line sits (captions.position, a share of the height from the top) for a named place
CAPTION_PLACES = {"top": 0.2, "middle": 0.55, "bottom": 0.915}
# the stage that draws each kind of decision (what a re-run starts from; feedback.EDIT_STAGE for what apply writes)
STAGE = {"cuts": "cut", "removed": "cut", "graphics": "graphics", "broll": "broll", "moves": "moves"}
STAGE |= {"captions": "captions", "chapters": "plan", "cards": "cards", "layout": "layout", "intro": "cut"}
# on screen at the playhead, in the order a "this" picks them: what lies on top first, the piece of the cut last
ON_SCREEN = ("graphics", "broll", "cards", "moves", "overlays", "layout", "captions", "cuts")
LENGTHS = ("graphics", "broll", "cuts")

_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}
_NUM |= {"nine": 9, "ten": 10, "a couple of": 2, "a few": 3}
_N = r"\d+(?:[.,]\d+)?|" + "|".join(sorted(map(re.escape, _NUM), key=len, reverse=True))
SECONDS = re.compile(rf"\b(?:(?P<half>half an?|a half) second|(?P<n>{_N})(?P<plus> and a half)? ?(?:s|secs?|seconds?)\b)")
LONGER = re.compile(r"\b(longer|lengthen|extend|more time)\b")
SHORTER = re.compile(r"\b(shorter|shorten|less time|trim)\b")
BACK = re.compile(r"\b(put (it|this|that) back|bring (it|this|that) back|put back|bring back|restore|undo the cut)\b")
# a removal names what goes ("cut this", "remove the map") or opens the sentence ("remove"): "a tighter cut" is not one
REMOVE = re.compile(
    r"^(please )?(remove|delete|drop|lose|hide|cut|get rid of|take out)\b"
    r"|\b(remove|delete|drop|lose|hide|cut|get rid of|take) (this|it|that|the [a-z]+)( out)?\b"
)
CAMERA = re.compile(r"\b(camera|webcam|cam|facecam)\b")
CAPTIONS = re.compile(r"\b(captions?|subtitles?)\b")
CORNER = re.compile(r"\b(top|upper|bottom|lower)[ -](left|right)\b")
SIDE = re.compile(r"\b(top|bottom|middle|centre|center)\b")


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.,-]", " ", text.lower())).strip(" .")


def seconds(text: str) -> float | None:
    """The amount of time a direction names ("two seconds", "2 s", "half a second", "1.5 seconds"), or None."""
    m = SECONDS.search(_clean(text))
    if not m:
        return None
    if m["half"]:
        return 0.5
    n = m["n"]
    v = float(_NUM[n]) if n in _NUM else float(n.replace(",", "."))
    return v + (0.5 if m["plus"] else 0.0)


def _fmt(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def name(sec: str, e: dict) -> str:
    """A decision in plain words: "the lower third", "the map insert", "piece 2"."""
    if sec == "graphics":
        return f"the {str(e.get('kind', 'graphic')).replace('-', ' ')}"
    if sec == "broll":
        return f"the {e.get('insert', 'B-roll')} insert"
    if sec == "cuts":
        return f"piece {e.get('n', '')}".strip()
    if sec == "removed":
        return f"“{e.get('text', '')}”"
    if sec == "captions":
        return f"the caption “{e.get('text', '')}”"
    if sec == "chapters":
        return f"the chapter “{e.get('title', '')}”"
    if sec == "moves":
        return f"the camera {str(e.get('kind', 'move')).replace('-', ' ')}"
    if sec == "overlays":
        return f"the {str(e.get('kind', '')).replace('-', ' ')} overlay"
    return f"the {sec.rstrip('s')}"


def _span(sec: str, e: dict) -> tuple[float, float] | None:
    a, b = (e.get("t0"), e.get("t1")) if sec == "captions" else (e.get("out0"), e.get("out1"))
    return (float(a), float(b)) if a is not None and b is not None else None


def _index(pack: dict) -> dict[str, tuple[str, dict]]:
    return {e["id"]: (sec, e) for sec in fb.KINDS for e in pack.get(sec) or []}


def _target(pack: dict, kinds: tuple[str, ...], text: str, selected: str | None, at: float | None) -> tuple[str, dict] | str:
    """The decision a "this" means: the selected one, else the one on screen at the playhead (one the words name
    first, e.g. "the map" for the map insert). A string says why there is none."""
    if selected:
        hit = _index(pack).get(selected)
        if hit is None:
            return f"the selected decision {selected} is not in the current review pack"
        if hit[0] in kinds:
            return hit
        if at is None:
            return f"{name(*hit)} cannot be changed that way"
        # the studio's current decision may be the piece under the playhead: what is on screen there may fit
    if at is None:
        return "select a decision, or move the playhead onto it"
    on = [(sec, e) for sec in kinds for e in pack.get(sec) or [] if (s := _span(sec, e)) and s[0] <= at < s[1]]
    if not on:
        return f"nothing that can be changed that way is on screen at {_fmt(at)}"
    filler = {"the", "a", "an", "this", "that", "it", "on", "of"}
    words = set(re.findall(r"[a-z0-9]+", text)) - filler
    named = [x for x in on if words & set(re.findall(r"[a-z0-9]+", name(*x).lower()))]
    return (named or on)[0]


def _removed_at(pack: dict, at: float) -> list[dict]:
    """The removed sentences at the cut nearest the playhead (within a second): between the two pieces that meet there."""
    cuts = sorted(pack.get("cuts") or [], key=lambda c: c["out0"])
    joins = [(abs(b["out0"] - at), a, b) for a, b in zip(cuts, cuts[1:]) if abs(b["out0"] - at) <= 1.0]
    if not joins:
        return []
    _, a, b = min(joins, key=lambda j: j[0])
    return [r for r in pack.get("removed") or [] if a["src1"] - 1e-6 <= r["src0"] and r["src1"] <= b["src0"] + 1e-6]


def _change(entry: dict, sec: str, say: str, t: float | None = None, e: dict | None = None) -> dict:
    return {"decision": entry, "say": say, "stage": stage_of(sec, e or {}), "t": t}


def stage_of(sec: str, e: dict) -> str | None:
    """Where a re-run starts for a decision of section ``sec``; overlays and sounds by the profile key apply writes."""
    if sec in STAGE:
        return STAGE[sec]
    if sec == "overlays":
        return fb.rerun_from([{"path": f"profile.{e.get('owner')}.enabled"}])
    if sec == "sound":
        return fb.rerun_from([{"path": "profile.sound.sfx_mute" if e.get("kind") == "sfx" else "profile.sound.music"}])
    return None


def _say(*parts: str) -> str:
    s = " ".join(p for p in parts if p)
    return s[:1].upper() + s[1:]


def parse(text: str, pack: dict, *, at: float | None = None, selected: str | None = None) -> dict:
    """``text`` about the ``selected`` decision id or the playhead ``at`` (output seconds) -> ``{"understood", "changes",
    "message"}``. Each change is ``{"decision": <feedback entry>}`` or ``{"profile": {key: value}}`` with ``say`` (plain
    words), ``stage`` (where a re-run starts) and ``t``. Pure: nothing is written."""
    low = _clean(text)
    no = lambda why: {"understood": False, "changes": [], "message": why}  # noqa: E731
    if CAMERA.search(low):
        m = CORNER.search(low)
        side = re.search(r"\b(left|right)\b", low)
        if not m and not side:
            return no("say which corner the camera goes to, for example “move the camera to the top left”")
        v, h = (("top" if m[1] in ("top", "upper") else "bottom"), m[2]) if m else ("bottom", side[1])
        place = f"{v}-{h}"
        ch = {"profile": {"camoverlay.corner": place}, "say": f"Move the camera to the {v} {h} corner", "t": None}
        return {
            "understood": True,
            "changes": [ch | {"stage": fb.rerun_from([{"path": "profile.camoverlay.corner"}])}],
            "message": ch["say"],
        }
    if CAPTIONS.search(low) and (m := SIDE.search(low)):
        where = {"centre": "middle", "center": "middle"}.get(m[1], m[1])
        say = f"Put the captions at the {where}"
        stage = fb.rerun_from([{"path": "profile.captions.position"}])
        ch = {"profile": {"captions.position": CAPTION_PLACES[where]}, "say": say, "stage": stage, "t": None}
        return {"understood": True, "changes": [ch], "message": say}
    if BACK.search(low):
        hit = _index(pack).get(selected) if selected else None
        if hit is not None and hit[0] == "removed":
            found = [hit[1]]
        elif selected and at is None:
            return no("only a sentence the cut left out can be put back: select it under Removed")
        elif at is not None:
            found = _removed_at(pack, at)
            if not found:
                return no(f"no sentence was left out at the cut nearest {_fmt(at)}")
        else:
            return no("select the removed sentence, or move the playhead to the cut where it was")
        chs = [_change({"id": r["id"], "rev": r["rev"], "action": "reject"}, "removed", f"Put back “{r['text']}”") for r in found]
        return {"understood": True, "changes": chs, "message": "; ".join(c["say"] for c in chs)}
    longer, shorter = bool(LONGER.search(low)), bool(SHORTER.search(low))
    if longer or shorter:
        n = seconds(low)
        if n is None or n <= 0:
            return no("say by how much, for example “2 seconds longer”")
        hit = _target(pack, LENGTHS, low, selected, at)
        if isinstance(hit, str):
            return no(hit)
        return _length(pack, *hit, n if longer else -n)
    if REMOVE.search(low):
        hit = _target(pack, ON_SCREEN, low, selected, at)
        if isinstance(hit, str):
            return no(hit)
        sec, e = hit
        when = f" at {_fmt(s[0])}" if (s := _span(sec, e)) else ""
        say = _say("remove", name(sec, e)) + when
        return {
            "understood": True,
            "changes": [_change({"id": e["id"], "rev": e["rev"], "action": "reject"}, sec, say, s and s[0], e)],
            "message": say,
        }
    return no(
        "Rushes did not understand this; it understands longer or shorter by some seconds, remove this, put this back, "
        "and move the camera or the captions to a place"
    )


def _length(pack: dict, sec: str, e: dict, n: float) -> dict:
    more = "longer" if n > 0 else "shorter"
    amt = f"{abs(n):g} s {more}"
    if sec in ("graphics", "broll"):
        cur = float(e["out1"]) - float(e["out0"])
        new = round(max(0.5, cur + n), 3)
        entry = {"id": e["id"], "rev": e["rev"], "action": "change", "hold": new}
        say = (
            f"Hold {name(sec, e)} {amt} ({new:g} s on screen)"
            if sec == "graphics"
            else f"Keep {name(sec, e)} on screen {amt} ({new:g} s)"
        )
        return {"understood": True, "changes": [_change(entry, sec, say, float(e["out0"]))], "message": say}
    # a piece of the cut: its end moves; the cut keeps whole sentences, so check there is an effect first
    end = round(max(float(e["src0"]) + 0.04, float(e["src1"]) + n), 3)
    entry = {"id": e["id"], "rev": e["rev"], "action": "change", "edges": {"src1": end}}
    ch, why, warn = fb._edges(e, entry, {}, pack)
    if why:
        return {"understood": False, "changes": [], "message": f"making {name(sec, e)} {amt} would change nothing: {why}"}
    removed = {int(r["sid"]): r for r in pack.get("removed") or []}
    back = next((c["value"] for c in ch if c["path"] == "keep" and c["op"] == "add"), [])
    gone = next((c["value"] for c in ch if c["path"] == "cut" and c["op"] == "add"), [])
    what = [
        f"brings back “{removed[back[0]]['text']}”"
        if len(back) == 1 and back[0] in removed
        else f"brings back {len(back)} sentences"
        if back
        else "",
        f"leaves out {len(gone)} sentence{'s' if len(gone) > 1 else ''}" if gone else "",
    ]
    say = _say(f"make {name(sec, e)} {amt}: ", ", ".join(w for w in what if w)) + (f" ({'; '.join(warn)})" if warn else "")
    return {"understood": True, "changes": [_change(entry, sec, say, float(e["out1"]))], "message": say}


def describe(entry: dict, pack: dict) -> str:
    """Any feedback entry in plain words (a model's proposal, before the reviewer takes it)."""
    hit = _index(pack).get(str(entry.get("id")))
    sec, e = hit if hit else (fb._section(str(entry.get("id"))) or "decision", {})
    what = name(sec, e)
    act = entry.get("action")
    if act == "approve":
        return _say("keep", what, "as it is")
    if act == "reject":
        return f"Put back {what}" if sec == "removed" else _say("remove", what)
    parts = []
    if "text" in entry:
        parts.append(f"change {what} to “{entry['text']}”")
    if "title" in entry:
        parts.append(f"rename {what} to “{entry['title']}”")
    if "hold" in entry:
        parts.append(f"hold {what} {float(entry['hold']):g} s")
    if "time" in entry:
        parts.append(f"start {what} at {_fmt(float(entry['time']))}")
    if "place" in entry:
        parts.append(f"move {what} to the {str(entry['place']).replace('-', ' ')}")
    if "params" in entry:
        parts.append(f"set {what}: " + ", ".join(f"{k} {v}" for k, v in entry["params"].items()))
    if "edges" in entry:
        parts.append(f"move the edges of {what} to " + ", ".join(f"{k} {float(v):g} s" for k, v in entry["edges"].items()))
    if "move" in entry:
        parts.append(f"move {what} to {entry['move'].get('out0')}-{entry['move'].get('out1')} s")
    return _say("; ".join(parts) or f"change {what}")


def parse_to_run(
    ctx: Any, base_profile: Any, text: str, *, at: float | None = None, selected: str | None = None, llm: bool = False
) -> dict:
    """``rushes feedback parse``: the current review pack of the run, then ``parse``; with ``llm`` and a language model
    set up in the profile (``[llm]``; never from edits.json), what the parser does not understand goes to the model
    through ``feedback.propose``, each proposal checked like a feedback entry. Writes nothing."""
    from . import review_pack  # noqa: PLC0415
    from .artifacts import read_artifact  # noqa: PLC0415
    from .llm import Provider  # noqa: PLC0415
    from .overlays import live  # noqa: PLC0415
    from .profiles import with_take_values  # noqa: PLC0415

    take, run = Path(ctx.take), Path(ctx.outdir)
    pack = review_pack.build(
        run,
        take=take,
        max_chars=int(ctx.p("captions.max_chars", 32)),
        lines=int(ctx.p("captions.lines", 1)),
        live=lambda owner: live(ctx, owner),
    )
    r = parse(text, pack, at=at, selected=selected)
    if r["understood"]:
        return {**r, "via": "rules", "text": text}
    why = r["message"]
    if not llm:
        return {**r, "via": None, "text": text, "message": f"{NOT_APPLIED}: {why}. {KEPT}"}
    provider = Provider(base_profile.section("llm"))  # the base profile's [llm]: edits.json never picks where notes go
    if not getattr(provider, "enabled", False):
        msg = f"{NOT_APPLIED}: {why}. There is no language model set up ([llm] in the profile) to read it. {KEPT}"
        return {**r, "via": None, "text": text, "message": msg}
    ep = take / "edits.json"
    take_prof = with_take_values(
        base_profile, (read_artifact(ep, "edits") if ep.exists() else {}).get("profile") or {}, "edits.json"
    )
    t = float(at or 0.0)
    for_agent = {"notes": [{"t": t, "text": text, "near": fb._near(pack, t)}], "text": None, "unmapped": []}
    props, prof, warns = fb.propose(provider, pack, for_agent, take_prof)
    changes = []
    for p in props:
        entry = {k: v for k, v in p.items() if k not in ("why", "proposed")}
        sec = fb._section(str(entry["id"])) or ""
        e = _index(pack).get(entry["id"], ("", {}))[1]
        say = describe(entry, pack) + f" (proposed by the language model{': ' + p['why'] if p.get('why') else ''})"
        span = _span(sec, e)
        changes.append(_change(entry, sec, say, span[0] if span else None, e))
    for k, v in prof.items():
        changes.append(
            {
                "profile": {k: v},
                "say": f"Set {k} to {v} (proposed by the language model)",
                "stage": fb.rerun_from([{"path": f"profile.{k}"}]),
                "t": None,
            }
        )
    if not changes:
        msg = f"{NOT_APPLIED}: {why}, and the language model proposed nothing that checks out ({'; '.join(warns) or 'no proposal'}). {KEPT}"
        return {"understood": False, "changes": [], "message": msg, "via": None, "text": text, "warnings": warns}
    return {
        "understood": True,
        "changes": copy.deepcopy(changes),
        "message": "; ".join(c["say"] for c in changes),
        "via": "model",
        "text": text,
        "warnings": warns,
    }
