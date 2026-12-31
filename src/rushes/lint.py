"""Deterministic lint for every public string: titles, descriptions, tags, captions, thumbnail text.

Hard findings fail the stage; soft findings are reported. Rules are generic; a creator adds their own word lists in
their profile ([lint] banned / soft, [scan] words) instead of code.
"""

from __future__ import annotations

import re
from typing import Iterable

PLATFORM_LIMITS = {"title": 100, "description": 5000, "tags_chars": 500}
MAX_CPS = 17.0  # reading speed of a card, characters per second. Captions keep pace with speech (captions.max_cps)
MIN_FLASH_S = 0.25  # no caption cue is shown shorter than this (s), even one flagged short: shorter is a flash


def lint_text(
    text: str, banned: Iterable[str] = (), soft: Iterable[str] = ()
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    hard, sft = [], []
    for p in banned:
        for m in re.finditer(p, text, re.I):
            hard.append(("banned", m.group(0)))
    for p in soft:
        for m in re.finditer(p, text, re.I):
            sft.append(("soft", m.group(0)))
    return hard, sft


def youtube_metadata(title: str, description: str, tags: list[str], limits: dict | None = None) -> list[str]:
    """YouTube field rules: title 1..100 chars, description <= 5000, tags <= 500 chars total, no < or > anywhere."""
    lim = {**PLATFORM_LIMITS, **(limits or {})}
    errs = []
    if not title.strip():
        errs.append("title is empty")
    if len(title) > lim["title"]:
        errs.append(f"title is {len(title)} chars (max {lim['title']})")
    if len(description) > lim["description"]:
        errs.append(f"description is {len(description)} chars (max {lim['description']})")
    tag_chars = sum(len(t) + (2 if " " in t else 0) for t in tags) + max(0, len(tags) - 1)
    if tag_chars > lim["tags_chars"]:
        errs.append(f"tags use {tag_chars} chars (max {lim['tags_chars']})")
    for name, s in (("title", title), ("description", description), ("tags", " ".join(tags))):
        if "<" in s or ">" in s:
            errs.append(f"{name} contains < or > (YouTube rejects them)")
    return errs


def chapters(chs: list[dict], total: float, min_count: int = 3, min_len: float = 10.0) -> list[str]:
    """YouTube chapter rules: first at 0:00, at least `min_count`, each at least `min_len` seconds long."""
    errs = []
    if not chs:
        return errs
    if chs[0]["t"] != 0:
        errs.append("first chapter must start at 0:00")
    if len(chs) < min_count:
        errs.append(f"{len(chs)} chapters (need at least {min_count})")
    ends = [c["t"] for c in chs[1:]] + [total]
    for c, e in zip(chs, ends):
        if e - c["t"] < min_len:
            errs.append(f"chapter '{c['title']}' is {e - c['t']:.1f}s (min {min_len}s)")
    return errs


def chapters_that_fit(rows: list[dict], total: float, min_count: int, min_len: float) -> tuple[list[dict], list[str]]:
    """The chapters ``{t, title}`` a video of ``total`` seconds can have, or none and why. One that continues the topic
    before it, or that lies too close to the last one or to the end, is part of the chapter before it."""
    out: list[dict] = []
    for c in rows:
        if not out or (c["title"].casefold() != out[-1]["title"].casefold() and c["t"] - out[-1]["t"] >= min_len):
            out.append(c)
    if len(out) > 1 and total - out[-1]["t"] < min_len:
        out.pop()
    t0 = out[0]["t"] if out else 0.0  # the rules count from the first chapter (timeline.master_chapters publishes 0:00)
    problems = chapters([{**c, "t": round(c["t"] - t0, 2)} for c in out], total - t0, min_count, min_len)
    return ([], problems) if problems else (out, [])


def captions(
    cues: list[tuple[float, float, str]], max_chars: int, max_cps: float, lines: int = 1, check_cps: bool = True
) -> list[str]:
    """Caption lint: line length, lines per cue, reading speed (characters per second; ``check_cps=False`` when the
    reading rules already time the cues and ``caption_timing`` checks them)."""
    errs = []
    for t0, t1, text in cues:
        ls = text.split("\n")
        if len(ls) > lines:
            errs.append(f"{t0:.2f}s: {len(ls)} lines (max {lines})")
        for ln in ls:
            if len(ln) > max_chars + 4:
                errs.append(f"{t0:.2f}s: line of {len(ln)} chars (max {max_chars}): {ln!r}")
        dur = max(t1 - t0, 1e-3)
        cps = len(text.replace("\n", " ")) / dur
        if check_cps and cps > max_cps * 1.5 and dur > 0.3:
            errs.append(f"{t0:.2f}s: {cps:.0f} chars/s (max {max_cps})")
    return errs


CARD_TEXT = ("eyebrow", "title", "subtitle", "label", "url", "source_caption")  # the card parameters a viewer reads


def card_reading(cues: list[dict], max_cps: float, margin_s: float, frame_s: float = 1 / 30) -> list[dict]:
    """The cards (``graphics.json`` ``cues``) on screen for less than their text takes to read: all the ``CARD_TEXT`` on
    the card at ``max_cps`` characters per second, plus ``margin_s`` to find it. Within a frame is long enough."""
    short = []
    for c in cues:
        params = c.get("params") or {}
        chars = len(" ".join(str(params[k]).strip() for k in CARD_TEXT if str(params.get(k) or "").strip()))
        seconds, need = float(c["out1"]) - float(c["out0"]), chars / max_cps + margin_s
        if chars and seconds < need - frame_s:
            short.append(
                {
                    **{"id": c.get("id"), "kind": c.get("kind"), "t0": round(float(c["out0"]), 3), "chars": chars},
                    **{"seconds": round(seconds, 3), "need_s": round(need, 3)},
                }
            )
    return short


def _stranded(text: str) -> bool:
    """One word that does not end a sentence (no . ? ! after it): a fragment of a phrase shown on its own."""
    ws = text.split()
    return len(ws) == 1 and not re.search(r"[.?!][\"')\]]*$", ws[0])


def caption_timing(
    cues: list[dict],
    min_s: float,
    max_s: float,
    max_cps: float,
    gap_s: float,
    max_late: float | None = None,
    runtime: float | None = None,
    frame_s: float = 1 / 30,
    min_flash_s: float = MIN_FLASH_S,
) -> list[str]:
    """Reading-standard timing of caption cues (``captions.json`` ``cues``: ``t0``, ``t1``, ``text``, ``word_t0``,
    ``flags``): each cue lasts ``min_s``..``max_s`` (shorter only when the captions stage flagged it ``short``: it gave
    way to the next cue or the end), starts at least ``gap_s`` after the previous one ends, reads at most ``max_cps``
    characters per second unless flagged ``fast`` (the speech itself outruns the limit), starts at most ``max_late``
    (plus a frame) after its first word, and lies before ``runtime``. No cue lasts under ``min_flash_s``, flagged or not,
    except one spanning the whole of an edit shorter than that. A single word that does not end a sentence never shows
    under ``min_s``, flagged ``short`` or not: a stranded fragment ("We" before the rest of its phrase) reads as a
    flicker."""
    errs, tol = [], 1.5e-3  # cue times are stored to the millisecond
    # an edit shorter than a flash shows its one cue for the whole edit: that cue is not a flash
    whole = lambda a, b: runtime is not None and a <= tol and b >= runtime - frame_s - tol  # noqa: E731
    prev_end = None
    for c in sorted(cues, key=lambda c: float(c["t0"])):
        t0, t1 = float(c["t0"]), float(c["t1"])
        flags = c.get("flags") or []
        dur = t1 - t0
        if dur < min_s - tol and "short" not in flags:
            errs.append(f"{t0:.2f}s: cue lasts {dur:.2f}s (min {min_s}s)")
        elif dur < min_s - tol and "clusters" not in c and _stranded(str(c["text"])):
            errs.append(f"{t0:.2f}s: a lone word {str(c['text']).strip()!r} shows for {dur:.2f}s: a stranded fragment")
        if dur <= 0:
            errs.append(f"{t0:.2f}s: cue has no duration")
        elif dur < min_flash_s - tol and not whole(t0, t1):
            errs.append(f"{t0:.2f}s: cue flashes for {dur:.2f}s (min {min_flash_s}s, even when short)")
        if dur > max_s + tol:
            errs.append(f"{t0:.2f}s: cue lasts {dur:.2f}s (max {max_s}s)")
        if prev_end is not None and t0 - prev_end < gap_s - tol:
            errs.append(f"{t0:.2f}s: gap of {t0 - prev_end:.3f}s after the previous cue (min {gap_s:.3f}s)")
        cps = c.get("clusters", len(str(c["text"]).replace("\n", " "))) / max(dur, 1e-3)
        if cps > max_cps * 1.002 + 1e-6 and "fast" not in flags:  # stored ms-rounded times vs frame-exact flags
            errs.append(f"{t0:.2f}s: {cps:.1f} chars/s (max {max_cps})")
        if max_late is not None and c.get("word_t0") is not None:
            late = t0 - float(c["word_t0"])
            if late > max_late + frame_s + tol:
                errs.append(f"{t0:.2f}s: starts {late:.2f}s late after its first word (max {max_late}s)")
        if runtime is not None and (t0 >= runtime - tol or t1 > runtime + tol):
            errs.append(f"{t0:.2f}s: cue {t0:.2f}-{t1:.2f}s is not inside the runtime ({runtime:.2f}s): never burned in")
        prev_end = t1
    return errs
