"""Camera sign evidence in take time. Only the recogniser's words may be respelled."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

import numpy as np
from PIL import Image

from .media import fps_of, probe, video_stream
from .phrases import is_function
from .screen_samples import PROXY_FILTER, clock, decode_frames
from .util import jload, jsave

MAX_READS = 36
WINDOW = 25.0
CAMERA_HEIGHT = 0.74


def engine() -> Callable:
    from rapidocr import RapidOCR  # noqa: PLC0415

    return RapidOCR(
        params={
            "Global.log_level": "error",
            "EngineConfig.onnxruntime.intra_op_num_threads": 2,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        }
    )


class ReaderBroke(RuntimeError):
    """RapidOCR itself stopped with an error; the cause is chained."""


def lettering(image: Image.Image, read: Callable) -> dict[str, float]:
    """Exclude the caption band before detection. Measure the short edge even on a tilted sign."""
    w, h = image.size
    try:
        result = read(image.crop((0, 0, w, int(h * CAMERA_HEIGHT))))
    except Exception as e:  # noqa: BLE001 - whatever its runtime raises
        raise ReaderBroke(str(e)) from e
    found = {}
    if result.boxes is not None:
        for text, score, box in zip(result.txts, result.scores, result.boxes, strict=True):
            if score < 0.95 or not re.fullmatch("[A-Z][a-zA-Z]{2,19}", text):
                continue
            if min(math.dist(box[i], box[i - 1]) for i in range(4)) >= h * 0.065:
                found[text] = round(float(score), 4)
    return found


def _sharp(samples: list[tuple[float, Path]]) -> list[tuple[float, Path]]:
    """Transcription and analysis run concurrently. Find cuts on our sparse proxies with the same detector."""
    from .stages.analyze import cut_samples, frame_diffs  # noqa: PLC0415

    small, sharpness = [], []
    for _, path in samples:
        with Image.open(path) as image:
            gray = image.convert("L").crop((0, 0, image.width, int(image.height * CAMERA_HEIGHT)))
            small.append(np.asarray(gray.resize((64, 36))))
            a = np.asarray(gray, dtype=np.float32)
            sharpness.append(float(np.diff(a, n=2, axis=1).var() + np.diff(a, n=2, axis=0).var()))
    starts = [0, *cut_samples(frame_diffs(small)), len(samples)]
    picks = []
    for start, end in zip(starts, starts[1:]):
        # Two or three reads per short scene, keep sampling through a long continuous shot.
        step = min(3, max(1, (end - start) // 2))
        for i in range(start, end, step):
            picks.append(max(range(i, min(end, i + step)), key=sharpness.__getitem__))
    return [samples[i] for i in sorted(sorted(picks, key=sharpness.__getitem__, reverse=True)[:MAX_READS])]


def scan(path: Path, duration: float, offset: float) -> dict:
    """One decode pass. Count distinct presentation times, never repeated seeks to one frame."""
    try:
        read = engine()
    except Exception as e:  # noqa: BLE001 - whatever its runtime raises
        raise ReaderBroke(str(e)) from e
    fps = fps_of(video_stream(probe(path)) or {})
    timing = clock(str(path))
    step = max(1.0, duration / (3 * MAX_READS))
    seeks = {i * step for i in range(min(3 * MAX_READS, math.ceil(duration / step)))}
    hits = defaultdict(list)
    with TemporaryDirectory() as tmp:
        frames = decode_frames(str(path), {"sign": (seeks, PROXY_FILTER)}, Path(tmp), timing)["sign"]
        samples = _sharp(sorted(set(frames.values())))
        for pts, file in samples:
            t = pts - timing[0] / 1e6
            with Image.open(file) as image:
                for name, score in lettering(image, read).items():
                    hits[name].append({"t": round(t - offset, 4), "frame": round(t * fps), "score": score})
    return {"reads": len(samples), "names": {k: v for k, v in hits.items() if len(v) >= 2}}


def evidence(path: Path, duration: float, offset: float, version: str, cache: Path, digest: str) -> dict:
    key = [1, version, digest, duration, offset]
    if cache.exists():
        try:
            saved = jload(cache)
        except ValueError:
            saved = {}
        if saved.get("key") == key:
            return saved
    saved = {"key": key, **scan(path, duration, offset)}
    jsave(cache, saved)
    return saved


def _sound(word: str) -> str:
    """A narrow English comparison. Keep vowel positions and distinguish back from front vowels."""
    s = word.lower().replace("ph", "f").replace("th", "t").replace("ck", "k")
    s = re.sub(r"(?<=[a-z])es$", "e", s)
    s = re.sub(r"[iy]$", "e", s)
    s = re.sub(r"[ae]+", "e", s)
    return re.sub(r"(.)\1+", r"\1", s)


def _case(name: str) -> str:
    if name.isupper() and len(name) > 3 and re.search("[AEIOUY]", name):
        return name.capitalize()
    return name


class Mention(NamedTuple):
    word: dict
    match: re.Match[str]
    independent: bool  # name or uncertain speech, even without the following word “sign”


def mentions(words: list[dict], listed: list[str]) -> dict[str, list[Mention]]:
    """Skip the whole picture pass unless at least one sound has corroborating mentions."""
    groups = defaultdict(list)
    for i, word in enumerate(words):
        match = re.fullmatch(r"\W*([a-zA-Z]{3,})(['’][sS])?\W*", word["w"])
        if not match or word.get("unheard") or word.get("edited") or is_function(match[1]):
            continue
        opens = i == 0 or re.search(r"[.?!]\W*$", words[i - 1]["w"])
        proper = match[1][0].isupper() and (not opens or bool(match[2]) or match[1].isupper())
        probability = word.get("_probability", word.get("confidence"))
        uncertain = probability is not None and probability < 0.65
        sign = (
            i + 1 < len(words)
            and match.end() == match.end(2 if match[2] else 1)
            and re.fullmatch(r"sign\W*", words[i + 1]["w"], re.I)
            and words[i + 1]["t0"] - word["t1"] < 0.5
        )
        if proper or uncertain or sign:
            groups[_sound(match[1])].append(Mention(word, match, proper or uncertain))
    for term in listed:
        for part in term.split():
            groups.pop(_sound(part), None)
    return {sound: group for sound, group in groups.items() if len(group) >= 2 and any(m.independent for m in group)}


def correct(groups: dict[str, list[Mention]], names: dict) -> list[dict]:
    """Apply one unambiguous spelling to every eligible mention in range, preserving suffix and punctuation."""
    candidates = defaultdict(set)
    for name, hits in names.items():
        if len({h["frame"] for h in hits}) >= 2:
            candidates[_sound(name)].add(name)
    changes = []
    for sound, mentions in groups.items():
        options = candidates[sound]
        if len(options) != 1:
            continue
        name = next(iter(options))
        group = [m for m in mentions if any(abs(m.word["t0"] - h["t"]) <= WINDOW for h in names[name])]
        if len(group) < 2 or not any(m.independent for m in group):
            continue
        for word, match, _ in group:
            before = word["w"]
            after = before[: match.start(1)] + _case(name) + before[match.end(1) :]
            if before != after:
                word["w"] = after
                changes.append({"t": word["t0"], "before": before, "after": after})
    return changes
