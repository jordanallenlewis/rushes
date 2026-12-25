"""The part of a clip that is shown fits the sentence over it (#999): ``rushes.clip_time`` on a storyboard.

``settle`` runs once a storyboard is laid out, when it is known how long every picture really shows: the last years of a
map are its end only if the picture plays up to there. ``facts`` is what the page, the offers and ``rushes storyboard
edit`` know of a clip to do the same for a picture somebody adds by hand.

Invariants:
- A clip with a running date shows the years that are said, and its end over words about now. Test: tests/test_clips_in_time.py::test_the_storyboard_shows_the_year_that_is_said
- Where nothing says which part, a clip stays where it was. Test: tests/test_clips_in_time.py::test_other_clips_stay_where_they_were
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import clip_time as CT
from ..broll import insert_cfg, insert_for, insert_said, inserts_of, phrase_tokens
from ..cache import atomic_write, read_text_shared
from ..util import log

COUNTER = "years.json"  # in a file's look folder
LONGEST_S = 900.0  # nobody lays a longer clip over a sentence; its counter is not looked for
FRAME_W = 1280


def _profiles(prof: Any) -> dict:
    return (prof.get("broll.inserts") or {}) if prof is not None and prof.get("broll.enabled", True) else {}


def facts(name: str, prof: Any, seen: CT.Run | None = None, word: str = "", insert: str = "") -> dict:
    """What decides which part of a clip shows: ``run`` (``clip_time.running``), ``at_s``, ``window``, ``cumulative``, and
    ``layout`` where the profile has one; only what there is."""
    raw = insert_for(_profiles(prof), name, word, insert)
    cfg = insert_cfg(raw)
    out = {"run": CT.running(cfg["years"], name, seen), "at_s": cfg["at_s"], "cumulative": cfg["cumulative"]}
    if cfg["window"] != "auto":
        out["window"] = cfg["window"]
    if raw and raw.get("layout"):
        out["layout"] = raw["layout"]
    return {k: v for k, v in out.items() if v is not None and v is not False and v != []}  # ``at_s`` may be 0


def ways(name: str, prof: Any, seen: CT.Run | None = None) -> dict:
    """What a picture row (``serve.storyboard.Boards.pictures``) says about a file: ``fit``, its ``facts``; and where several
    inserts of the profile show it, one after the other in ``fits``: ``{insert, phrases, fit}``. Which of them holds is
    decided for every picture on its own (``fit_of``)."""
    mine = inserts_of(_profiles(prof), name)
    out: dict[str, Any] = {"fit": facts(name, prof, seen)}
    if len(mine) > 1:
        out["fits"] = [
            {"insert": k, "phrases": [phrase_tokens(p) for p in v.get("phrases") or []], "fit": facts(name, prof, seen, "", k)}
            for k, v in mine.items()
        ]
    return {k: v for k, v in out.items() if v}


def _insert_of(pic: dict, clip: dict) -> str:
    """The insert that holds for a picture, the way ``broll.insert_for`` finds it for the build; "": the first."""
    rows = {x["insert"]: {"phrases": [" ".join(p) for p in x["phrases"]]} for x in clip.get("fits") or []}
    chosen = pic.get("insert") or ""
    return chosen if chosen in rows else insert_said(rows, (pic.get("start") or {}).get("word", ""))


def fit_of(pic: dict, clip: dict) -> dict:
    """The ``facts`` for one picture of a storyboard, by its word and its insert. ``clip``: its row (``ways``)."""
    name = _insert_of(pic, clip)
    return next((x["fit"] for x in clip.get("fits") or [] if x["insert"] == name), clip.get("fit") or {})


def meant_insert(clip: dict, words: list[list], t: float) -> dict:
    """``{insert}`` for a picture somebody lays on second ``t``: of several inserts of its file the one whose words are said
    from there on; empty where that says nothing."""
    said = " ".join(str(w[0]) for w in words if w[1] >= t - 0.02)
    name = _insert_of({"start": {"word": said}}, clip)
    return {"insert": name} if name else {}


def part_of(
    clip: dict, seconds: float, shown: float, marks: list, t0: float, t1: float, inside: tuple | None = None
) -> float | None:
    """Where a clip starts (``clip_time.fit``) when it shows ``shown`` seconds over the recording's ``t0`` to ``t1``."""
    how = {k: clip[k] for k in ("at_s", "window", "cumulative") if k in clip}
    return CT.fit(seconds, shown, clip.get("run") or [], CT.heard(marks, t0, t1), inside=inside, **how)


def played(spans: list[list[float]], t: float) -> float:
    """How much of these stretches of a recording has played at its second ``t``."""
    return sum(max(0.0, min(b, t) - a) for a, b in spans)


def moment(spans: list[list[float]], s: float) -> float:
    """The second of the recording that is heard ``s`` seconds into these stretches."""
    for a, b in spans:
        if s <= b - a + 1e-6:
            return a + s
        s -= b - a
    return spans[-1][1] if spans else s


def settle(beats: list[dict], look: dict, prof: Any) -> None:
    """Every clip laid over a part, from the second that fits what is said, for as long as it really shows."""
    from .bind import _shown  # noqa: PLC0415
    from .edits import resolve, taken_out, words_of  # noqa: PLC0415 - it reads this package's ``board``

    if not any(_shown(b) for b in beats):
        return
    rows = {r["name"]: r for r in [*look.get("library", []), *look["files"]]}
    doc = {"title": "", "beats": beats, "left_out": []}
    said = words_of(doc, {n: r.get("words") or [] for n, r in rows.items()})
    parts = {r["id"]: r for r in resolve(doc, said, {})["parts"]}
    seen = look.get("counter") or (lambda name: None)
    for b in beats:
        row, shown = parts[b["id"]], _shown(b)
        for k, s in enumerate(shown):
            clip, word = rows.get(s["file"]), (s.get("start") or {}).get("word", "")
            if s["kind"] != "clip" or clip is None or not clip.get("duration"):
                continue
            raw = insert_for(_profiles(prof), s["file"], word, s.get("insert", ""))
            if raw and raw.get("min_s"):
                _earlier(
                    s,
                    float(raw["min_s"]),
                    row,
                    [w for w in said[b["id"]]["words"] if not taken_out(w[1], w[2], b["heard"]["trims"])],
                    shown[k - 1] if k else None,
                )
            at = played(row["spans"], s["start"]["t"]) if s.get("start") else 0.0
            after = [played(row["spans"], x["start"]["t"]) for x in shown[k + 1 : k + 2] if x.get("start")]
            secs = min([float(s.get("hold") or row["s"]), row["s"] - at, clip["duration"], *(x - at for x in after)])
            if secs < 0.5:
                continue
            cuts = [c for c in clip.get("shots") or [] if c["t0"] <= s["from"] < c["t1"]]
            inside = (cuts[0]["t0"], cuts[0]["t1"]) if raw is None and cuts and len(clip["shots"]) > 1 else None
            here = facts(s["file"], prof, None if raw and raw.get("years") else seen(s["file"]), word, s.get("insert", ""))
            inside = None if here.get("run") else inside  # its years run through all of it
            t0, t1 = moment(row["spans"], at), moment(row["spans"], at + secs)
            start = part_of(here, clip["duration"], secs, said[b["id"]].get("times") or [], t0, t1, inside)
            if start is not None:
                s["from"], s["hold"] = start, round(secs, 2)


def _earlier(s: dict, least: float, row: dict, words: list[list], before: dict | None) -> None:
    """A clip the profile wants up for ``least`` seconds comes in on an earlier word where its part ends too soon after its
    own word."""
    if not s.get("start") or row["s"] - played(row["spans"], s["start"]["t"]) >= least:
        return
    floor = 0.0
    if before is not None:
        floor = played(row["spans"], before["start"]["t"]) + 0.5 if before.get("start") else 0.5
    fits = [w for w in words if floor <= (at := played(row["spans"], w[1])) and row["s"] - at >= least and w[1] < s["start"]["t"]]
    if not fits:  # the part is shorter than that: all of it
        fits = [w for w in words if floor <= played(row["spans"], w[1]) and w[1] < s["start"]["t"]][:1]
    if fits:
        s["start"] = {"word": fits[-1][0].strip(".,;:!?"), "t": fits[-1][1]}
        s["hold"] = max(float(s.get("hold") or 0.0), least)


# ------------------------------------------------------------------------------------------------ the year on screen
def _reader() -> Callable[[Any], list[str]] | None:
    """What reads the text in a picture on this computer, or None."""
    from ..screen import ocr_boxes, tesseract_available  # noqa: PLC0415
    from ..stages.scan import _ocr_engine  # noqa: PLC0415

    if (engine := _ocr_engine()) is not None:
        import numpy as np  # noqa: PLC0415

        return lambda im: list(getattr(engine(np.asarray(im)[:, :, ::-1]), "txts", None) or [])
    if tesseract_available():
        return lambda im: [b["text"] for b in ocr_boxes(im)[0]]
    return None


def kept_counter(folder: Path) -> CT.Run | None:
    """The year counter found in a clip before; None: nobody looked yet."""
    try:
        return json.loads(read_text_shared(Path(folder) / COUNTER))["run"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def counter(path: Path, folder: Path, seconds: float) -> CT.Run:
    """The years a clip's own counter runs through (``clip_time.counter``), looked for once and kept beside its light copy.
    Without anything here that reads text it stays unknown, and is tried again another time."""
    if (old := kept_counter(folder)) is not None:
        return old
    if not 1.0 <= seconds <= LONGEST_S or (read := _reader()) is None:
        return []
    import io  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    frames: list[tuple[float, list[str]]] = []
    for n, k in enumerate((CT.READS - 1, CT.READS // 2, *(k for k in range(CT.READS - 1) if k != CT.READS // 2))):
        share = 0.02 + 0.96 * k / (CT.READS - 1)
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{share * seconds:.3f}", "-i", str(path), "-frames:v", "1"]
        cmd += ["-vf", f"scale={FRAME_W}:-2", "-f", "image2pipe", "-c:v", "png", "-"]
        got = subprocess.run(cmd, capture_output=True, check=False)
        if got.returncode == 0 and got.stdout:
            frames.append((share, read(Image.open(io.BytesIO(got.stdout)).convert("RGB"))))
        if n == 1 and frames and not any(CT.years_in(texts) for _, texts in frames):
            break  # no year in the middle nor at the end: no counter, and nothing more to read
    if not frames:
        return []  # it could not be read now: that says nothing about the clip
    run = CT.counter(sorted(frames, key=lambda f: f[0]))
    Path(folder).mkdir(parents=True, exist_ok=True)
    with atomic_write(Path(folder) / COUNTER) as tmp:
        tmp.write_text(json.dumps({"run": run}), encoding="utf-8")
    if run:
        log(f"storyboard: {Path(path).name} runs from {run[0][1]} to {run[-1][1]}")
    return run
