"""Compare finished thumbnails at feed size, including when no model is installed.

Invariants:
- Only a passing challenger that wins in both orders can replace a picture. Test: tests/test_thumbs_rounds.py::test_duel
- No two automatic offers repeat a promise or a design. Test: tests/test_thumbs_rounds.py::test_rounds
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from ..llm import TierBudget
from ..util import jsave
from . import ideas, integrity, judge, offer
from .band import BandResult, cover_crop, render_band
from .concept import word_key
from .pick import frame_flattering
from .pictures import subject_map
from .poster import detail_crop, render_poster
from .score import SCHEME, limits_from

PREVIEW = 448
ROUNDS = 3


@dataclass
class Photo:
    path: Path
    faces: list
    writing: list
    crop: list | None = None
    screen: bool = False
    source_t: float | None = None
    matte: str | None = None
    index: int = 0


def _mark(made: BandResult, faces: list) -> None:
    """Mark the most conspicuous small region that isn't a face, type or the clock."""
    w, h = made.image.size
    tile = cv2.resize(np.asarray(made.image), (160, 90), interpolation=cv2.INTER_AREA)
    where = cv2.GaussianBlur(subject_map(tile), (0, 0), 4.5)
    # Centre the ring on actual detail, never on the space between two strong edges.
    edges = cv2.Canny(tile, 55, 130)
    where[cv2.boxFilter(edges, -1, (7, 7)) < 24] = 0
    x, y, width, height = made.metrics["crop"]
    for a, b, c, d in faces:
        l, t = (a - x) / width, (b - y) / height
        where[
            max(0, int(90 * t) - 12) : int(90 * (t + d / height)) + 12,
            max(0, int(160 * l) - 12) : int(160 * (l + c / width)) + 12,
        ] = 0
    if box := made.metrics.get("text_box"):
        where[
            max(0, int(box[1] * 90 / h) - 12) : int(box[3] * 90 / h) + 12,
            max(0, int(box[0] * 160 / w) - 12) : int(box[2] * 160 / w) + 12,
        ] = 0
    where[60:, 108:] = 0
    where[:12] = where[-12:] = 0
    where[:, :12] = where[:, -12:] = 0
    cy, cx = np.unravel_index(int(where.argmax()), where.shape)
    made.gates["detail_visible"] = bool(where[cy, cx] > 1 / where.size)
    if not made.gates["detail_visible"]:
        return
    x, y, r = round(cx * w / 160), round(cy * h / 90), round(min(w, h) * 0.118)
    area = [x - r, y - r, x + r, y + r]
    ink = "#ffcf36" if np.asarray(made.image.crop(area)).mean() < 155 else "#b22514"
    ImageDraw.Draw(made.image).ellipse(area, outline=ink, width=max(2, round(w / 80)))
    made.brief["mark"] = {"box": area, "colour": ink}


def draw(
    photo: Photo,
    design: str,
    words: str,
    size: tuple[int, int],
    place: str,
    *,
    final: bool,
    style: str = "poster",
    options: dict | None = None,
) -> BandResult:
    """One cheap study or the same construction at export resolution. Never enlarge unread screen text."""
    with Image.open(photo.path) as source:
        image = source.convert("RGB")
    rgb = np.asarray(image)
    box = tuple(photo.crop) if photo.crop else cover_crop(*image.size, size, photo.faces)
    if design == "object" and not photo.screen and not photo.faces and not (options or {}).get("fixed"):
        # Stay in the already cleared view (including its burned-in text exclusions).
        x, y, w, h = box
        i, j, c, d = detail_crop(rgb[y : y + h, x : x + w], size, [])
        box = (x + i, y + j, c, d)
    parts = [] if design == "frame" else words.split()
    accents = {n for n, w in enumerate(parts) if ideas.NUMBER.search(w)}
    if design == "contrast" and parts:
        accents = {len(parts) - 1}
    opts = options or {}
    kwargs = dict(
        faces=photo.faces, box=box, text_boxes=photo.writing, position=place, ocr=final, accent=opts.get("accent") or "auto"
    )
    if style == "band":
        made = render_band(rgb, size, parts, accents, **kwargs)
    else:
        if not photo.faces and opts.get("position", "auto") == "auto" and (place == "left" or design in ("number", "contrast")):
            x, y, w, h = box
            where = subject_map(rgb[y : y + h, x : x + w])
            kwargs["position"] = "right" if where[:, :80].sum() > 0.55 else "left"
        made = render_poster(
            rgb,
            size,
            parts,
            accents,
            max_words=max(1, len(parts)),
            design=design,
            look=opts.get("look", "bold"),
            font=opts.get("font"),
            number=opts.get("number", ""),
            **kwargs,
        )
    if design == "detail":
        _mark(made, [*photo.faces, *photo.writing])
    made.gates["whole_head"] = integrity.whole_crop(made.metrics["crop"], photo.faces)
    made.brief.update(frame=str(photo.path), design=design)
    return made


def look(card: dict, size: tuple[int, int], limits: dict) -> dict:
    """A feed tile has room for one main subject and a duration label in its lower right corner."""
    with Image.open(card["file"]) as image:
        tile = np.asarray(image.convert("RGB").resize((168, round(168 * size[1] / size[0])), Image.Resampling.LANCZOS))
    comp = card["compositor"]
    box = comp.get("text_box")
    clock_x = 1 - judge.CLOCK[0] / tile.shape[1]
    clock_y = 1 - judge.CLOCK[1] / tile.shape[0]
    clear = comp.get("duration_clear", True)
    if box:
        clear &= box[2] <= clock_x * size[0] or box[3] <= clock_y * size[1]
    where = subject_map(tile)
    if box:
        x0, y0, x1, y1 = box
        where[
            max(0, int(y0 * 90 / size[1])) : int(y1 * 90 / size[1]), max(0, int(x0 * 160 / size[0])) : int(x1 * 160 / size[0])
        ] = 0
        where /= max(1e-6, float(where.sum()))
    # How much of the visual weight one patch holds. A blank or evenly noisy field has no focal point.
    mass = cv2.boxFilter(where, -1, (67, 39), normalize=False, borderType=cv2.BORDER_CONSTANT)
    focus = float(mass.max())
    peak_y, peak_x = np.unravel_index(int(where.argmax()), where.shape)
    clear &= not (peak_x >= clock_x * where.shape[1] and peak_y >= clock_y * where.shape[0])
    if "crop" in comp and (photo := card.get("_photo")):
        a, b, w, h = comp["crop"]
        clear &= not any((l + fw - a) / w > clock_x and (t + fh - b) / h > clock_y for l, t, fw, fh in photo.faces)
    gray = cv2.cvtColor(tile, cv2.COLOR_RGB2GRAY)
    light = min(1.0, float(gray.std()) / 46)
    gates = card["gates"]
    gates["duration_clear"] = bool(clear)
    gates["one_subject"] = focus >= 0.21 and light >= 0.25
    if card.get("_photo") and "crop" in comp:
        # Type and marks must not rescue an empty shot.
        with Image.open(card["_photo"].path) as raw:
            a, b, w, h = comp["crop"]
            plain = np.asarray(raw.crop((a, b, a + w, b + h)).convert("L").resize((168, 94)))
        # Window chrome or letterbox bars alone can give a blank slide high contrast.
        gates["picture_detail"] = float(plain[10:-10, 12:-12].std()) >= 8
    row = card.get("frame_scores") or {}
    if "shot" not in row and ("eye_open" in row or "expression" in row or card.get("cutout")):
        gates["flattering"] = frame_flattering(row)[0] and not row.get("head_cropped", False)
    if "score" not in card:
        px, contrast = comp.get("glyph_height_px_at_168"), comp.get("text_contrast")
        points = [light, min(1, focus / 0.52)]
        if card["text"]:
            gates["readable_at_168"] = bool(
                px and px >= limits["min_text_px_168"] and contrast and contrast >= limits["min_text_contrast"]
            )
            points.extend([min(1, (px or 0) / 14), min(1, (contrast or 0) / 7)])
        metrics = {"text_px_168": px, "text_contrast_168": contrast, "saliency_share": round(focus, 4)}
        card["score"] = {"scheme": SCHEME, "metrics": metrics, "total": round(sum(points) / len(points), 4), "gates": dict(gates)}
    card["score"]["metrics"].update(focus_168=round(focus, 4), light_168=round(light, 4))
    gates["feed_score"] = card["score"]["total"] >= 0.5
    card["score"]["gates"] = dict(gates)
    card["pass"] = all(gates.values())
    return card


def duel(old: dict, new: dict, title: str, cfg: dict, budget: TierBudget) -> tuple[bool, list[dict]]:
    """Anonymous A/B and B/A. A split, tie, or one missing model reading cannot dislodge an incumbent."""

    def visible(c: dict) -> dict:
        return {k: c[k] for k in ("file", "text", "pass", "score", "compositor", "frame_scores") if k in c} | {"title": title}

    a, b = visible(old), visible(new)
    visual = cfg if judge.vision(cfg) else {"thumbnails.judge.provider": "none"}
    votes = []
    for pair, challenger in (([a, b], 1), ([b, a], 0)):
        result = judge.judge(pair, visual, budget=budget)["pairs"][0]
        model = result.get("model")
        votes.append(
            {
                "won": result["winner"] == challenger and (not model or model["winner"] != "tie"),
                "method": "model" if model else "rules",
                "reason": model["reason"] if model else result["rules"]["criteria"],
            }
        )
    return new["pass"] and all(v["won"] for v in votes) and votes[0]["method"] == votes[1]["method"], votes


def _faults(card: dict) -> list[str]:
    return [name.replace("_", " ") for name, ok in card["gates"].items() if not ok]


def _photo_card(base: dict, made: BandResult, path: Path, idea: str, design: str) -> dict:
    made.image.save(path, quality=94, subsampling=0)
    card = {k: v for k, v in base.items() if k not in ("score", "staged", "concept_key")}
    for gate in ("redaction_privacy", "eyes_open"):
        if gate in base["gates"]:
            made.gates[gate] = base["gates"][gate]
    card.update(
        file=str(path),
        text=" ".join(made.brief["text"]["words"]),
        idea=idea,
        design=design,
        layout="band" if "band" in made.brief["schema"] else "poster",
        compositor=made.metrics,
        gate_results=made.metrics,
        gates=made.gates,
        cutout=None,
        face_reason=None,
        panels=[],
        needs_a_look=base["needs_a_look"],
        needs_a_look_reasons=list(base["needs_a_look_reasons"]),
    )
    if photo := base.get("_photo"):
        if photo.source_t is not None:
            card["source_t"] = photo.source_t
    if base["layout"] not in ("band", "poster"):
        card["generated"] = False
        card["plates"] = [{"kind": "presenter", "id": "presenter", "description": "A frame of the recording"}]
    return card


def _design(card: dict) -> str:
    if card.get("staged"):
        return card["layout"]
    if card["layout"] in ("subject", "plain"):
        return "scene"
    return ideas.layout(card["text"])


def _question(pool: list[dict], words: str, design: str, at: float | None) -> str:
    if words:
        return next((i["question"] for i in pool if word_key(i["words"]) == word_key(words)), words.rstrip("?") + "?")
    if at is not None:
        directions = [
            i for i in pool if not i["words"] and i["layout"] == design and i.get("shot") and i["shot"][0] <= at < i["shot"][1]
        ]
        if directions:
            return min(directions, key=lambda i: abs(i["at"] - at))["question"]
    return ideas.LAYOUTS[design]


def damaged_head(card: dict) -> bool:
    """A change to the words or light cannot repair a missing piece of a head."""
    edges = (
        "whole_head",
        "subject_not_bleeding",
        "subject_vertical_edge",
        "subject_horizontal_edge",
        "edge_halo",
        "no_cutout_halo",
        "face_not_covered",
    )
    return (card["layout"] == "subject" or bool(card.get("staged"))) and any(not card["gates"].get(name, True) for name in edges)


def review(
    cards: list[dict],
    pool: list[dict],
    title: str,
    cfg: dict,
    work: Path,
    size: tuple[int, int],
    steps: dict,
    *,
    fixed: bool,
    options: dict,
    budget: TierBudget,
    restage: Callable,
) -> tuple[list[dict], list[str]]:
    """Try a repair and a different idea. Full size and OCR only for a winning study. Record every decision."""
    options = {**options, "fixed": fixed}
    limits = limits_from(cfg.get("thumbnails", {}).get("score"))
    kept: list[dict] = []
    rounds: list[dict] = []
    rejected = []
    small = (PREVIEW, round(size[1] * PREVIEW / size[0]))

    def improve(slot: int, base: dict) -> None:
        photo = base["_photo"]
        design = _design(base)
        base["design"] = design
        at = base.get("take_t", base.get("source_t"))
        base["idea"] = (base.get("staged") or {}).get("concept", {}).get("idea") or _question(pool, base["text"], design, at)
        used = [c["text"] for c in kept]
        seen = [word_key(c) for c in used if c]
        taken = {c["design"] for c in kept}
        if base["pass"] and not base["text"] and not base.get("staged"):
            # A new crop of a wordless frame must leave room for a later shot's own headline.
            taken.update(_design(c) for c in cards[slot:] if c["text"] and c["pass"])

        def check(card: dict, canvas: tuple[int, int]) -> dict:
            look(card, canvas, limits)
            if card["text"] and not fixed and not (base["text"] or base["layout"] in ("subject", "plain")):
                card["gates"]["safe_headline"] = not photo.writing
            if not fixed:
                card["gates"]["different_layout"] = card["design"] not in taken
                key = word_key(card["text"])
                card["gates"]["different_idea"] = all(word_key(card["idea"]) != word_key(c["idea"]) for c in kept) and not any(
                    key and (key <= old or old <= key) for old in seen
                )
                card["gates"]["one_promise"] = judge.promise(card, title, pool)
                card["gates"]["few_words"] = len(card["text"].split()) <= limits["max_words"]
            with Image.open(card["file"]) as im:
                thumb = im.resize(small)
            distance = min((offer.difference(thumb, other) for other in tiles), default=1.0)
            different = offer.MOSTLY if card.get("frame_scores", {}).get("other_view") else 0.04
            card["gates"]["different_picture"] = distance > different
            card["score"]["metrics"]["difference_168"] = round(distance, 4)
            card["score"]["gates"] = dict(card["gates"])
            card["pass"] = all(card["gates"].values())
            return card

        tiles = []
        for c in kept:
            with Image.open(c["file"]) as image:
                tiles.append(image.resize(small))
        best = check(base, size)
        alternatives = ideas.choices(pool, at, [*used, base["text"]])
        style = "band" if base["layout"] == "band" else "poster"
        for n in range(1, ROUNDS + 1):
            start = time.monotonic()
            faults = _faults(best)
            if not faults:
                measurements = judge.measure(best)
                weakest = min((v, k) for k, v in measurements.items() if v is not None)[1]
                faults = [
                    {
                        "light": "low separation of light and dark",
                        "expression": "expression is the weakest feature",
                        "focal": "subject could stand out more",
                        "type": "type could read more clearly",
                    }[weakest]
                ]
            row = {
                "candidate": slot,
                "round": n,
                "faults": faults,
                "score": best["score"]["total"],
                "design": best["design"],
                "proposal": best["idea"],
                "pass": best["pass"],
            }
            rounds.append(row)
            if n == ROUNDS:
                row["action"] = "Keep" if best["pass"] else "Leave out"
                row["faults"] = _faults(best)
                break
            words = best["text"]
            design = best["design"]
            another = None
            if not fixed and alternatives and (n == 2 or not best["gates"]["different_idea"] or not best["gates"]["one_promise"]):
                another = alternatives.pop(0)
                words, design = another["words"], another["layout"]
            if design in ("scene", "before_after"):
                design = ideas.layout(words)
            if (
                not fixed
                and n == 1
                and (not best["gates"]["one_subject"] or "subject could stand out more" in faults and design == "frame")
            ):
                design = "object"
            if (
                not fixed
                and n == 2
                and ("frame" not in taken and (not best["pass"] or not another and best["design"] != "frame"))
            ):
                design = "frame"
            if not fixed and (design in taken or n == 2 and not alternatives and not words and design == best["design"]):
                design = next((d for d in ("object", "frame", "detail") if d not in taken and d != best["design"]), design)
            if not fixed and (not best["gates"]["one_promise"] or not best["gates"]["different_idea"]) and words == best["text"]:
                design = next((d for d in ("frame", "object", "detail") if d not in taken), design)
                words = ""
            if design == "frame":
                words = ""
            if not fixed and not words and design == "frame" and "frame" in taken:
                design = "object" if "object" not in taken else "detail"
            if fixed and not words:
                design = "frame"
            if fixed and style == "band" and n == 2 and not best["pass"]:
                style = "poster"
            idea = _question(pool, words, design, at)
            prior = best["compositor"].get("position", best["compositor"].get("band_position"))
            place = options.get("position", "auto")
            if place == "auto":
                place = "top" if prior != "top" or not best["gates"]["duration_clear"] else "bottom"
                if style != "band" and (n == 2 or place == "bottom"):
                    place = "side" if photo.faces else "left"
            if not words:
                place = "auto"
            if style == "band" and place not in ("top", "bottom"):
                place = "auto"
            row.update(action=f"Try {ideas.LAYOUTS[design]} at {place}", idea=idea)

            lighten = (
                n == 1
                and best["layout"] in ("subject", "plain")
                and not best["pass"]
                and all(f.startswith("readable at") for f in faults)
            )
            staged = best["layout"] in ("subject", "plain", "scene", "before_after") and (
                best["pass"] or n == 1 and best.get("staged") or lighten
            )
            if fixed and best["pass"] and not staged:
                # The series defines the crop and the ink. Leave both alone when the placement is sound.
                design = best["design"]
                words = best["text"]
                idea = best["idea"]
            if staged:
                row.update(
                    action="Tighten the crop" if n == 1 and best.get("staged") else "Adjust the light behind the subject",
                    idea=best["idea"],
                )
            if lighten:
                row["action"] = "Raise text contrast with white letters"
            # A type change on the plate needs its full resolution masks to test letter contrast.
            for final, canvas in [(True, size)] if lighten else [(False, small), (True, size)]:
                path = work / f"study-{slot}-{n}.jpg"
                if staged:
                    candidate = restage(best, best["text"], canvas, path, n)
                else:
                    made = draw(
                        photo, design, words, canvas, place, final=final and limits["ocr"] != "off", style=style, options=options
                    )
                    candidate = _photo_card(base, made, path, idea, design)
                check(candidate, canvas)
                wins, votes = duel(best, candidate, title, cfg if final else {}, budget)
                row["votes" if final else "preview"] = votes
                if not wins and not (judge.vision(cfg) and candidate["pass"]):
                    break
            row.update(accepted=wins, trial_faults=_faults(candidate), trial_score=candidate["score"]["total"])
            if wins:
                best = candidate
                if not staged:
                    best["brief"] = str(work / f"study-{slot}-{n}.json")
                    jsave(best["brief"], made.brief)
            key = f"round_{n}"
            steps[key] = steps.get(key, 0.0) + time.monotonic() - start
        if best["pass"]:
            best["_photo"] = photo
            kept.append(best)
        else:
            rejected.append(", ".join(_faults(best)))

    for slot, base in enumerate(cards, 1):
        if damaged_head(base):
            rejected.append(", ".join(_faults(base)))
        else:
            improve(slot, base)
    cards[:] = kept
    return rounds, rejected


def edit_design(design: str, words: str, change: dict) -> str:
    """Typing over an automatic number or contrast can remove the feature its design needs."""
    if design in ("scene", "before_after"):
        return ideas.layout(words)
    if "text" in change and "layout" not in change:
        if (design == "frame" and words) or (design == "number" and not ideas.NUMBER.search(words)):
            return ideas.layout(words)
        if design == "contrast" and len(words.split()) < 2:
            return "object" if words else "frame"
    return design


def check_words(words: str, limits: dict, cleared: Callable[[str], bool]) -> None:
    if len(words.split()) > limits["max_words"]:
        raise ValueError(f"Choose up to {limits['max_words']} words.")
    if not cleared(words):
        raise ValueError("These words failed the privacy check.")


def edit_fields(
    card: dict, change: dict, pool: list[dict], limits: dict, cleared: Callable[[str], bool]
) -> tuple[str, str, float | None, str]:
    """Resolve and check the same request for the preview, save and finished picture."""
    selected = next((i for i in pool if i["question"] == change.get("idea")), None)
    if "idea" in change and not selected:
        raise ValueError("That idea is no longer in this edit.")
    words = change.get("text", selected["words"] if selected else card["text"]).strip()
    design = change.get("layout", selected["layout"] if selected else card["design"])
    design = edit_design(design, words, change)
    if design == "frame":
        words = ""
    if design == "contrast" and len(words.split()) < 2:
        raise ValueError("A contrast needs two words.")
    if design == "number" and not ideas.NUMBER.search(words):
        raise ValueError("Include a number in the words.")
    check_words(words, limits, cleared)
    at = change.get("frame", selected["at"] if selected else None)
    if selected and selected.get("shot") and "frame" not in change:
        start, end = selected["shot"]
        at = max(start + 0.2, min(at, end - 0.2)) if end - start >= 0.4 else None
    return words, design, at, selected["question"] if selected else card.get("idea", "")


def redraw(
    card: dict,
    change: dict,
    pool: list[dict],
    size: tuple[int, int],
    score: dict,
    options: dict,
    work: Path,
    frame: Callable[[float], Photo | None],
    cleared: Callable[[str], bool],
    restage: Callable,
) -> dict:
    """A person's choice replaces this slot alone. Apply the same safety and readability checks before publishing."""
    limits = limits_from(score)
    words, design, at, idea = edit_fields(card, change, pool, limits, cleared)
    if (card.get("staged") or card["layout"] in ("subject", "plain") and words) and set(change) == {"text"}:
        trial = restage(card, words, size, work / f"edit-{card['slot']}.jpg", 0)
        trial["gates"].pop("one_promise", None)  # the automatic verdict applied to the old words
        if look(trial, size, limits)["pass"]:
            return trial
        if not trial["gates"].get("subject_contrast", True):
            raise ValueError("The subject blends into the background.")
        raise ValueError("Check " + ", ".join(_faults(trial)) + ".")
    if at is not None:
        photo = frame(at)
        if not photo:
            raise ValueError("Pick a clear frame inside a kept shot, away from cuts and private moments.")
        card = {
            **card,
            "_photo": photo,
            "frame_scores": {"manual": True},
            "generated": False,
            "take_t": at,
            "plates": [{"kind": "presenter", "id": "presenter", "description": "Chosen frame"}],
        }
        card.pop("subject_source", None)
    return draw_edit(card, design, words, idea, size, options, limits, work)


def draw_edit(
    card: dict, design: str, words: str, idea: str, size: tuple[int, int], options: dict, limits: dict, work: Path
) -> dict:
    """Try the existing layout and check the finished picture before accepting the change."""
    style = card["layout"]
    places = ("auto", "top", "bottom") if style == "band" else ("auto", "top", "side")
    for place in dict.fromkeys([options.get("position", "auto"), *places]):
        made = draw(card["_photo"], design, words, size, place, final=limits["ocr"] != "off", style=style, options=options)
        path = work / f"edit-{card['slot']}.jpg"
        trial = _photo_card(card, made, path, idea, design)
        if look(trial, size, limits)["pass"]:
            trial["brief"] = str(path.with_suffix(".json"))
            jsave(path.with_suffix(".json"), made.brief)
            return trial
    raise ValueError("Check " + ", ".join(_faults(trial)) + ".")
