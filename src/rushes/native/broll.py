"""Batch the placement decisions for a whole edit. Only indices, timing and decision codes come back."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection
from functools import lru_cache

from .. import broll as B
from .. import clip_time as CT
from .. import phrases as P
from .. import timeline
from .. import voice_lead as VL
from ..decision_id import decision_key, ms
from ..timeline import Piece
from . import library, text
from .exact import CARRY


@lru_cache(maxsize=1)
def _vocabulary() -> list[str]:
    """Bits 0–19 describe dates and quantities, 20–48 relative time and narration, 49–57 number words."""
    sets = [
        CT._IN,
        CT._MEASURED,
        CT._COUNTED,
        CT._WHEN,
        CT._LITTLE,
        CT._NO_THINGS,
        CT._OF,
        CT._BETWEEN,
        CT._UP_TO,
        "no nothing none never few not",
        CT._IS,
        CT._TIME_OF,
        CT._MONTHS,
        CT._ONES,
        CT._TENS,
        "the of in this half last years days part parts decades stages",
        "more less fewer greater",
        "from by before after around",
        "his her their my your our",
        "the early mid late about around",
        CT._WORLD,
        CT._SHOWS,
        CT._CLICKS,
        CT._OPENERS,
        CT._BETWEEN - {"it", "is", "was", "were"},
        "are were have use need find make we're you're we've you've",
        "how what why where that the",
        "we're you're we've you've",
        "let let's lets we'll you'll",
        "made recorded uploaded",
        "uploaded recorded filmed posted made",
        "if look imagine you called known see understand",
        "for just you we'll let's",
        "can will could should must may",
        "it it's they they're there there's that that's we we're",
        "next first last map question",
        "is are has have",
        "few couple several of",
        "over during through throughout within for",
        "the this over these our in",
        "now today nowadays present",
        "about all special",
        "to until till through at",
        "was were had",
        "so away from apart off in we we've we're you you've you're as good",
        "not is was and",
        "of when that the he she they",
        "the over in",
        "years decade decades century centuries",
        "two",
        "twenty",
        "hundred",
        "hundreds",
        "thousand",
        "thousands",
        "oh o",
        "first",
        "few",
    ]
    return [x if isinstance(x, str) else " ".join(sorted(x)) for x in sets]


def _facts(raw: str) -> tuple:
    """Lexical properties of one spelling, independent of its neighbours and of which words survive the cut."""
    raw = raw.strip()
    t = CT._plain(raw)
    bare = raw.strip('.,;:!?"“”()…–—').strip("'‘’")
    year = last = 0
    decade = False
    if span := CT._YEARS.match(bare):
        year, last = int(span[1]), int(span[2])
    elif (m := CT._YEAR.match(t)) and re.match(r"^(?:mid-|early-|late-)?\d{4}(?:['’]?s)?$", bare.casefold()):
        year, decade = int(m[1]), bool(m[2])
    elif "-" in t and (said := CT._spelled([t])):
        year = said[0]
    ord_ = t.removesuffix("-century")
    century = int(m[1]) if (m := CT._CENTURY.match(ord_)) else CT._ORDINALS.get(ord_, 0)
    tens = 10 * CT._TENS.get(t[:-3] + "y", 0) if t.endswith("ies") else 0
    short = CT._SHORT_DECADE.match(t)
    part = re.match(r"\W*(mid|early|late)-", raw.casefold())
    count = CT._count(t)
    a = t.removesuffix("'s")
    flags = (
        re.search(r"""[.!?]["'”’)]*$""", raw),
        raw.endswith((",", ";", ":")),
        t.isdigit(),
        re.fullmatch(r"\d{4}", t) or t in CT._ONES or t in CT._TEENS or t in CT._TENS,
        len(t) > 3,
        decade,
        tens,
        t.startswith(("degree", "temperature", "fahrenheit", "celsius"))
        or t in ("highs", "lows", "reached", "reach", "hit", "topped", "thermometer"),
        span,
        raw.lstrip('(“"').startswith(("'", "’", "‘")),
        t in ("shortly", "soon", "just", "right", "immediately", "long", "day", "week", "month", "year", "decade", "looked"),
        t in ("now", "today", "nowadays", "currently", "this", "these"),
        t in ("but", "while", "whereas", "yet", "and"),
        CT._in_a_year(t),
        t in ("up", "right", "just", "all", "the", "way"),
        t in CT._BEFORE_TIME,
        t.startswith(("thousand", "million", "billion")),
        a in ("is", "it's"),
        a.startswith(CT._VIDEO) or a in ("topic", "show", "guest", "question", "story", "class", "project", "post"),
        a == "century",
        a == "decade",
        a == "day",
        a in CT._TIME_OF,
        a in CT._TIME_OF or a in ("day", "rate", "level", "levels", "record"),
        a in CT._TIME_OF or a in ("times", "data", "record", "figures"),
    )
    return (
        t,
        sum(1 << i for i, x in enumerate(flags) if x),
        year,
        last,
        int(short[2]) if short else tens,
        century if 10 <= century <= 21 else 0,
        -1 if count is None else count,
        (CT._under_100([t]) or (0,))[0],
        CT._LONG.get(t, 0),
        {"eighteen": 1800, "nineteen": 1900, "twenty": 2000}.get(t, 0),
        {"early": 1, "mid": 2, "late": 3}[part[1]] if part else 0,
    )


def _settings(keys, inserts, reads, details, clip_frames, clip_ids, fps, xfade, xfade_out, screen_s):
    configs, meta, clips = [], [], {}
    for name in keys:
        ic = B.insert_cfg(inserts[name], (reads or {}).get(name))
        screen = B.on_screen_floor(screen_s, (details or {}).get(name))
        read = float(ic["min_read_s"])
        floor = max(ic["min_s"], screen)
        need = read + (B.fades_s(ic, xfade, xfade_out) + 2 / fps) if read > 0 else 0.0
        n = int((clip_frames or {}).get(name) or 0)
        useful = n / fps / (B.MIN_SPEED if ic["overrun"] == "slow" else 1.0) if n else ic["max_s"]
        clip = str((clip_ids or {}).get(name) or name)
        year = CT.running(ic.get("years"), "")
        fade = ic["transition_s"]
        if fade is None or fade < 0:
            fade = xfade if xfade_out is None else xfade_out
        mode = {"start": 1, "end": 2, "auto": 3 if ic["cumulative"] else 0}.get(ic["window"], 0)
        if n < 0 or (ic["at_s"] is not None and float(ic["at_s"]) < 0):
            raise ValueError
        configs.append((ic, screen, floor, need, n))
        meta.append(
            [
                list(map(B.phrase_tokens, ic["phrases"])),
                list(map(B.phrase_tokens, ic["shows"])),
                clips.setdefault(clip, len(clips)),
                bool(ic["repeat"]),
                ic["playback"] == "continue",
                floor,
                read,
                need,
                ic["max_s"],
                useful,
                float(fade),
                n,
                -1 if ic["at_s"] is None else float(ic["at_s"]),
                mode,
                *([v[1] for v in year] if year else [0, 0]),
                {"slow": 1, "loop": 2}.get(ic["overrun"], 0),
            ]
        )
    return configs, meta


def _query_tokens(raw, spellings, lower, roots):
    """Only spelling facts, clause separators and token IDs. Blood ranks phrases in surviving utterances."""
    result = [raw.endswith((".", "!", "?"))]
    if raw == "-":
        return [False, (0, 0, 0, 0, 2)]
    for k, clause in enumerate(P._CLAUSE.split(raw)):
        if k:
            result.append((0, 0, 0, 0, 0))
        if not clause.strip():
            continue
        result.append((0, 0, 0, 0, 1))
        for word in P.tokens(clause):
            low = word.lower()
            tok = low.replace("’", "'")
            root = P.stem(word)
            flags = (
                P.is_function(word),
                tok in P._HANGING,
                tok == "used",
                tok == "to",
                P.is_adverb(word),
                tok in P._WHEN or re.fullmatch(r"\d{4}s?|\d{1,2}(?:st|nd|rd|th)", tok),
                len(tok) > 4 and tok.endswith(("ing", "ed")),
                low in P.FILLERS or low in P._JOINERS,
                low in P._NP_LEAD,
            )
            result.append(
                (
                    spellings.setdefault(word, len(spellings)),
                    lower.setdefault(low, len(lower)),
                    roots.setdefault(root, len(roots)),
                    len(word),
                    sum(1 << i for i, yes in enumerate(flags) if yes),
                )
            )
    return result


def _words(words, sentences, pieces, dated, late, suggest):
    sent_of, ids = {}, {}
    size = 0
    for s in sentences or []:
        interval = range(int(s["w0"]), int(s["w1"]) + 1)
        size += len(interval)
        if size > 200_000:
            raise ValueError
        sent_of.update(dict.fromkeys(interval, ids.setdefault(int(s["id"]), len(ids) + 1)))
    runs = timeline.runs([timeline.heard(p) for p in pieces])
    sections = [[(p.src0, p.src1, p.out0, p.out1, len(runs) == 1 and p.copy, p.word_ends) for p in run] for run in runs]
    rows, facts = [], {}
    lex, terms, lower, roots = {}, {"": 0}, {}, {}
    vocab = []
    for k, w in enumerate(words):
        raw = str(w["w"])
        a = float(w["t0"])
        row = [a, float(w["t1"]), raw.casefold(), sent_of.get(int(w.get("i", k)), 0), float(late(a))]
        if suggest and raw not in lex:
            lex[raw] = len(vocab)
            vocab.append(_query_tokens(raw, terms, lower, roots))
        row.extend((int(w.get("i", k)), lex.get(raw, 0)))
        if dated:
            if raw not in facts:
                facts[raw] = _facts(raw or B.norm(raw))
            row.extend(facts[raw])
        rows.append(row)
    return (
        [
            CARRY,
            vocab,
            [" ".join(sorted(B.CLAUSE_WORDS))],
            sections,
            dated,
            _vocabulary() if dated else [],
            rows,
            *([bool(sent_of), CT._BEFORE_TIME] if dated else []),
        ],
        rows,
        list(terms),
    )


def _edits(keys, vetoes, pieces, fps):
    changes, reviews = [], []
    for v in vetoes or []:
        name = str(v.get("insert"))
        if name not in keys:
            continue
        edit = not v.get("hide") and ("time" in v or "hold" in v)
        at = -1
        if edit and "time" in v:
            t = float(v["time"])
            at = next((p.f0 + round((t - p.src0) * fps) for p in pieces if p.src0 - 1e-6 <= t < p.src1), -1)
        changes.append(
            [keys.index(name), float(v["t"]), edit, "time" in v, at, "hold" in v, round(float(v.get("hold", 0)) * fps)]
        )
        reviews.append(v)
    return changes, reviews


def _straight(keys, rows, straight):
    if not straight:
        return []
    return [
        [i, j, side]
        for i, name in enumerate(keys)
        for j, (t, *_) in enumerate(rows)
        for side, src, direction, note in ((0, t, "in", B.INTO), (1, round(t, 6), "out", B.BACK))
        if VL.overlay_row(["broll", name, ms(src), direction], note)["id"] in straight
    ]


def _candidate(row, keys, configs, names, kept, offsets, fps, total, split, voice_lead):
    ins, index, k, j, prior, voice, f0, f1, more, topic, pad, snap, ends, stopped, q, drop, conflicts, upcoming = row
    name = keys[ins]
    ic, screen, floor, need, _ = configs[ins]
    phrase = ic["phrases"][index]
    read = float(ic["min_read_s"])
    w = kept[k]
    floor_note = f"min_on_screen_s ({screen:g} s)" if screen > ic["min_s"] else f"min_s ({ic['min_s']:g} s)"
    length = "to the end of its sentence"
    if more:
        length = f"on through {more} more sentence(s) to stay up min_read_s ({read:g} s)"
    if topic:
        length += f"; on through {topic} more sentence(s) that speak of it again"
    if pad:
        length += f"; padded to min_read_s ({read:g} s)"
    if snap:
        length += f"; on to a phrase boundary to stay up {floor_note}" if snap == 1 else f"; padded to {floor_note}"
    if ends or stopped:
        said = ", ".join(names[i] for i in upcoming)
        stop_note = f"the words move on at {kept[q].out0:.2f} s to {said}, which it does not show"
        if ends:
            length += f"; ends where {stop_note}"
    cand = {"insert": name, "phrase": phrase, "src": round(w.src, 6), "word_out": round(w.out0, 6)}
    cand |= {"f0": f0, "f1": f1, "out0": round(f0 / fps, 6), "out1": round(f1 / fps, 6)}
    cand |= {"layout": ic["layout"], "playback": ic["playback"], "overrun": ic["overrun"], "kind": ic["kind"]}
    cand |= {"transition_s": ic["transition_s"], "ease": ic["ease"], "length": length}
    if ic["read_measured_s"] > 0 and ic["read_declared"]:
        cand["length"] += (
            f"; its picture measures a read time of {ic['read_measured_s']:g} s,"
            f" the taste's min_read_s {ic['min_read_s']:g} s wins"
        )
    cand |= {"min_on_screen_s": round(floor, 3)}
    if floor > max(ic["max_s"], need) + 1e-9:
        cand["length"] += f"; max_s {ic['max_s_set']:g} s raised to {floor_note}"
    if read > 0:
        cand |= {"read_s": round(read, 3)}
        if ic["read_measured_s"] > 0 and not ic["read_declared"]:
            cand["length"] += f"; a data visual by its picture: read time {ic['read_measured_s']:g} s"
        if ic["max_s"] > ic["max_s_set"] + 1e-9:
            cand["length"] += f"; max_s {ic['max_s_set']:g} s raised to its read time"

    if voice:
        told = VL.overlay_row(["broll", name, ms(w.src), "in"], B.INTO) if split else {}
        cand["voice"] = VL.record(f0, voice_lead, kept[j].out0 + offsets[j], kept[j - 1].out1 if prior else None) | told
    cand["key"] = [name, ms(w.src)]
    cand["id"] = decision_key("broll", cand["key"])
    if split and drop != 1:
        cand["stopped"] = stopped
    if drop == 1:
        against = [names[i] for i in conflicts]
        shown = ", ".join(ic["shows"])
        reason = f"contradicts the words: they name {', '.join(against)}, the clip shows {shown}"
    elif drop == 2:
        why = "the chapter, a section break or the video ends" if f0 < total else "no clean start before the end"
        reason = f"cannot stay up {floor_note} inside its phrase: {stop_note if stopped else why}"
    elif drop == 3:
        why = stop_note if stopped else "the chapter or video ends"
        reason = f"shorter than min_read_s ({read:g} s) fully visible, too quick to read: {why}"
    else:
        reason = f"{phrase!r} spoken at {w.out0:.2f} s; runs {cand['length']}"
    cand["reason"] = reason
    return cand, drop


def _review(out, x, event, changes, reviews, total, fps):
    j, lo, hi, floor, f0, n, a, b = event
    v = reviews[j]
    if "time" in v and changes[j][4] < 0:
        out.warnings.append(
            f"{x['id']}: the start set in review (take {float(v['time']):g} s) is no longer in the edit; it keeps its own start"
        )
    if n < floor:
        out.warnings.append(
            f"{x['id']}: the length set in review ({n / fps:g} s) is under its on-screen floor "
            f"({floor / fps:g} s, including reading time); it gets the floor"
        )
        n = floor
    if hi - lo < floor:
        out.warnings.append(f"{x['id']}: no room for its on-screen floor between its neighbours; the change is left out")
        return
    if not lo <= f0 <= hi - floor:
        out.warnings.append(
            f"{x['id']}: the start set in review stops at {a / fps:g} s, "
            f"{'the span before' if f0 < lo else 'its floor before the next span or the end'}"
        )

    stop = " (stopped at the next span)" if b < a + n and hi < total else " (stopped at the end)" if b < a + n else ""
    x |= {"f0": a, "f1": b, "out0": round(a / fps, 6), "out1": round(b / fps, 6)}
    x["reason"] += f"; set in review: {(b - a) / fps:g} s from {a / fps:g} s{stop}"


def _events(events, out, cands, changes, reviews, total, fps, min_gap, per_min, kept, offsets, lead):
    for kind, i, *args in events:
        x = cands[i]
        if kind == 10:
            _review(out, x, args, changes, reviews, total, fps)
            continue
        if kind == 11:
            j, at, b = args
            x["f1"], x["out1"] = b, round(b / fps, 6)
            told = VL.overlay_row(["broll", x["insert"], ms(x["src"]), "out"], B.BACK)
            x["voice_out"] = VL.record(at, lead, kept[j].out0 + offsets[j], kept[j - 1].out1) | told
            x["reason"] += f"; stays {lead} frames into the next words"
            continue
        if kind not in (7, 9):
            y = cands[args[0]]
        if kind in (1, 2):
            why = (
                f"too quick to read: needs {x['read_s']:g} s fully visible"
                if kind == 1
                else f"would flash by: needs {x['min_on_screen_s']:g} s on screen"
            )
            reason = f"{why}, but {y['insert']!r} is spoken at {y['word_out']:.2f} s"
        elif kind in (3, 4):
            x["f1"], x["out1"] = args[1], round(args[1] / fps, 6)
            if kind == 3:
                x |= {"montage": True, "min_on_screen_s": 0.0}
                x["reason"] += f"; a montage shot: cuts straight to {y['insert']!r} at {y['word_out']:.2f} s (no floor)"
            else:
                x.setdefault("merged", []).append(y["id"])
                x["reason"] += f"; merged with {y['phrase']!r} at {y['word_out']:.2f} s"
            continue
        elif kind == 5:
            reason = f"overlaps {y['id']}"
        elif kind == 6:
            reason = f"within broll.min_gap_s ({min_gap:g} s) of {y['id']}"
        elif kind == 7:
            reason = f"over broll.max_per_min ({per_min:g} per minute)"
        elif kind == 8:
            reason = f"already shown at {y['out0']:.2f} s ({y['id']}): a clip shows once per video (repeat = true allows more)"
        elif kind == 9:
            reason = f"vetoed in review ({x['id']})"
        elif kind == 12:
            if gap := args[1]:
                x["f1"], x["out1"] = y["f0"], y["out0"]
                x["reason"] += f"; runs on {gap} frame(s) to butt-join {y['id']} (no flash of the speaker between)"
            x["join_out"] = y["id"]
            y["join_in"] = x["id"]
            continue
        else:
            raise ValueError
        out.dropped.append(x | {"reason": reason})


def _window(x, row, ic, n, kept):
    _, mode, p, stop, first, ylast, several, now, hold, speed, said_at = row
    x.pop("stopped", None)
    if x.get("voice") and x["voice"]["f"] != x["f0"]:
        del x["voice"]
    if mode == 0:
        win = {"mode": "start", "reason": "from the clip's start" if p == 0 else f"continues at clip frame {p}"}
    elif mode == 1:
        win = {"mode": "at_s", "reason": f"the insert's time hint at_s = {float(ic['at_s']):g} s"}
    elif mode == 2:
        y0, y1 = map(int, ic["years"][:2])
        said = " to ".join(repr(w) for w in dict.fromkeys(kept[i].tok for i in said_at))
        win = {"mode": "end" if now else "year", "reason": f"{said} spoken: the window ends at {ylast:g} of {y0}-{y1}"}
        if several:
            win["reason"] = f"{said} spoken: the window runs {first:g}-{ylast:g} of {y0}-{y1}"

    else:
        why = "window = end" if mode == 3 else "a cumulative animation"
        win = {"mode": "end", "reason": f"{why}: shows the clip's end, where the data is latest"}
    x["clip_f0"] = p
    if n:
        x["clip_f1"] = stop
    if speed:
        x["speed"] = float(speed)
        win["reason"] += f"; slowed to {x['speed']:.2f}x to fill the span"
    if hold:
        win["reason"] += f"; holds clip frame {stop - 1} past the window"
    win |= {"clip_f0": p, "speed": x.get("speed", 1.0)} | ({"clip_f1": stop} if n else {})
    x["window"] = win
    x["reason"] += f"; window: {win['reason']}"


def plan(
    words: list[dict],
    sentences: list[dict],
    pieces: list[Piece],
    chapters: list[dict],
    runtime: float,
    fps: float,
    inserts: dict[str, dict],
    cfg: dict | None = None,
    vetoes: list[dict] | None = None,
    clip_frames: dict[str, int] | None = None,
    reads: dict[str, float] | None = None,
    xfade: float = 0.2,
    details: dict[str, float] | None = None,
    clip_ids: dict[str, str] | None = None,
    voice_lead: int = 0,
    xfade_out: float | None = None,
    split: bool = False,
    straight: Collection[str] = (),
    late: Callable[[float], float] = VL.written,
) -> B.Plan | None:
    """One call for all phrases, review edits, narration order, split edits and clip windows."""
    if library() is None or len(words) > 100000 or len(inserts) > 1024:
        return None
    try:
        c = {**B.DEFAULTS, **{k: v for k, v in (cfg or {}).items() if v is not None}}
        keys = sorted(inserts)
        configs, meta = _settings(
            keys, inserts, reads, details, clip_frames, clip_ids, fps, xfade, xfade_out, float(c["min_on_screen_s"])
        )
        names = sorted({*B.PLACES, *(x for ic, *_ in configs for x in ic["shows"])}) if any(m[1] for m in meta) else []
        joins = sorted({edge for a, b in zip(pieces, pieces[1:]) for edge in (a.out1, b.out0)})
        gaps = [(a.f1, b.f0) for a, b in zip(pieces, pieces[1:]) if b.f0 > a.f1]
        chapters_at = sorted(float(ch["t"]) for ch in chapters or [])
        changes, reviews = _edits(keys, vetoes, pieces, fps)
        dated = any(m[-2] > m[-3] and m[11] for m in meta)
        data, rows, terms = _words(words, sentences, pieces, dated, late, runtime >= B.WINDOW_S - 1)
        overrides = _straight(keys, rows, straight) if split else []
        gap, cap = float(c["min_gap_s"]), float(c["max_per_min"])
        doc = [
            float(fps),
            float(runtime),
            float(c["join_guard_s"]),
            float(c["lead_s"]),
            float(c["merge_gap_s"]),
            gap,
            cap,
            int(voice_lead),
            split,
            joins,
            gaps,
            chapters_at,
            list(map(B.phrase_tokens, names)),
            meta,
            changes,
            overrides,
            *data,
        ]
        ask = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (KeyError, ValueError, TypeError, OverflowError, AttributeError, ZeroDivisionError):
        return None
    if (got := text("broll_plan", ask)) is None:
        return None
    matches, events, windows, suggestions, placed = json.loads(got)
    out = B.Plan()
    total = round(float(runtime) * fps)
    if total <= 0 or (not inserts and runtime < B.WINDOW_S):
        return out
    kept, offsets = {}, {}
    for idx, k, a, b in placed[1:]:
        w = words[k]
        kept[idx] = B.Kept(int(w.get("i", k)), float(w["t0"]), float(a), float(b), B.norm(w["w"]), str(w["w"]))
        offsets[idx] = rows[k][4]
    candidates = []
    for row in matches:
        x, drop = _candidate(row, keys, configs, names, kept, offsets, fps, total, split, voice_lead)
        candidates.append(x)
        if drop:
            out.dropped.append(x)
    _events(events[1:], out, candidates, changes, reviews, total, fps, gap, cap, kept, offsets, voice_lead)
    for row in windows:
        idx = row[0]
        x = candidates[idx]
        ic, _, _, _, n = configs[matches[idx][0]]
        _window(x, row, ic, n, kept)
        out.spans.append(x)
    for a, b, at, tokens in suggestions[1:]:
        idea = {
            "out0": round(float(a), 6),
            "out1": round(float(b), 6),
            "kind": "search" if tokens else "crop",
            "at": round(float(at), 6),
        }
        if tokens:
            idea["query"] = " ".join(terms[i] for i in tokens)
        out.suggestions.append(idea)
    for x in out.spans:
        out.considered.append(
            B._record(f"B-roll {x['insert']} at {x['out0']:.2f} s", {"insert": x["insert"]}, x["reason"], x["id"], x)
        )
    for x in out.dropped:
        out.considered.append(B._record(f"B-roll {x['insert']} at {x['out0']:.2f} s", None, "no B-roll: " + x["reason"], None, x))
    return out
