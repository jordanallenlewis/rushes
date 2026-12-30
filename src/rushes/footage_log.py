"""The footage log (``rushes log <folder>``, #564): one page that says what a folder of rushes holds, and find-by-words.

Each video in the folder (not its subfolders) gets its duration, a speech summary (words, speaking time, rate, key
words), its pauses, its repeated attempts (a sentence restarted by one of the next two, as the retakes stage finds
them), shake and tilt flags measured on the picture, probable recogniser mishearings, and its first and last spoken
line. The transcript is a subtitle or words file next to the clip (``<clip stem>.srt``, ``.vtt`` or ``.json``) or the
transcribe stage's recogniser, so the log needs no network. ``<folder>/_rushes/log/`` holds ``log.md`` (the page),
``log.json`` (the same as data, with every word's times: what ``find`` searches) and one cached work folder per clip.

Invariants:
- A clip's entry is reused while its file (size, modification time) and the settings that shape it stay the same. Test: tests/test_footage_log.py::test_a_second_log_reuses_unchanged_clips
- Reuse recognised words only for the exact recogniser and weights. Test: tests/test_speech_choice.py::test_reuse_checks_the_whole_package
- Find returns the clip and time range of a spoken phrase, exact words first, then the nearest wording. Test: tests/test_footage_log.py::test_find_returns_the_clip_and_time_of_a_phrase
- Shot search joins neighbouring frames that match into one range, inside the clip, and returns nothing when no frame matches. Test: tests/test_footage_log.py::test_shot_search_returns_the_range_that_shows_it
- Shot search checks the complete local checkpoint. Test: tests/test_picture_models.py::test_a_bad_helper_blocks_loading
- Shake and tilt come from the picture only: frame-to-frame jitter beyond a smooth camera path, and the angle of the dominant straight edges. Test: tests/test_footage_log.py::test_shaky_and_tilted_clips_are_flagged
"""

from __future__ import annotations

import difflib
import itertools
import json
import math
import re
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

import numpy as np

from . import sdr
from .artifacts import read_artifact
from .cache import remove_links_out
from .ffpipe import Pipe
from .media import ON_FILE_CLOCK, VIDEO_EXT, audio_streams, format_duration, probe, video_stream
from .util import log, norm_words, run

LOG_DIR = Path("_rushes") / "log"
SCHEMA = "rushes.footage_log/1"
SIDECARS = (".json", ".srt", ".vtt")  # a transcript next to a clip: <stem><ext>
PAUSE_S = 1.0  # a silence between two words at least this long is a pause
LISTED = 3  # longest pauses, attempts and mishearings listed per clip on the page
MOTION_FPS = 5.0  # frames a second read for shake
SHAKE_LIMIT = 0.6  # % of the frame width: rms frame-to-frame jitter beyond the smoothed camera path
TILT_WIDTH = 320
TILT_FRAMES = 8  # frames read for tilt, spread over the clip
TILT_LIMIT = 2.0  # degrees off level of the dominant straight edges
TILT_SEARCH = 10.0  # only edges within this many degrees of level or plumb count as the horizon or a vertical
MISHEARD_RATIO = 0.75  # spelling similarity of a once-heard word to a word heard often in the folder
MISHEARD_COMMON = 3  # ... heard at least this often


def natural_key(name: str) -> list[tuple[bool, int, str]]:
    """Name order with numbers by value (clip2 before clip10)."""
    return [(not x.isdigit(), int(x) if x.isdigit() else 0, x) for x in re.split(r"(\d+)", name.lower())]


def clips_in(folder: Path) -> list[Path]:
    """The folder's videos (not its subfolders), in name order with numbers by value."""
    got = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT and not p.name.startswith(".")]
    return sorted(got, key=lambda p: (natural_key(p.stem), p.suffix.lower()))  # take before take2


def sidecar_of(clip: Path) -> Path | None:
    from .languages import labelled_subtitle

    return next((s for ext in SIDECARS if (s := clip.with_suffix(ext)).is_file()), None) or labelled_subtitle(
        clip.with_suffix("")
    )


# --- transcript ------------------------------------------------------------------------------------------------------


def transcript(clip: Path, work: Path, prof, has_audio: bool) -> tuple[list[dict], list[dict], dict]:  # noqa: ANN001
    """``(words, sentences, info)`` of one clip: its sidecar transcript, else the transcribe stage on its sound."""
    from .stages.transcribe import join_words, read_sidecar, sentences_from_words, transcribe  # noqa: PLC0415

    gap, lang = float(prof.get("transcribe.sentence_gap", 1.6)), str(prof.get("transcribe.language", "en"))
    if (side := sidecar_of(clip)) is not None:
        words = join_words(sorted(read_sidecar(side), key=lambda w: w["t0"]))
        for i, w in enumerate(words):
            w["i"] = i
        return words, sentences_from_words(words, gap, None, lang), {"engine": "sidecar", "file": side.name, "unheard": []}
    if not has_audio:
        return [], [], {"engine": "none", "reason": "the clip has no sound", "unheard": []}
    from .pipeline import Ctx  # noqa: PLC0415

    ctx = Ctx(take=work, outdir=work, profile=prof)  # the clip's own folder: no take sidecar, no edits.json
    ctx.stage = "transcribe"
    run(["ffmpeg", "-v", "error", "-y", "-i", clip, "-map", "0:a:0", "-af", ON_FILE_CLOCK, "-ac", "1", "-ar", "48000", "-c:a", "pcm_f32le"]
        + [ctx.w("voice.wav")])  # fmt: skip
    transcribe(ctx)
    rec = read_artifact(ctx.w("transcribe.json"), "transcribe")
    words = read_artifact(ctx.w("words.json"), "words")
    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    info = {"engine": rec.get("engine"), "unheard": rec.get("unheard") or []}
    info.update({k: rec[k] for k in ("model", "revision", "digest") if k in rec})
    if rec.get("engine") == "none":
        info["reason"] = f"no speech recogniser is set up (rushes[asr] or whisper.cpp) and no {clip.stem}.srt beside it"
    return words, sents, info


# --- speech ----------------------------------------------------------------------------------------------------------


def pauses(words: list[dict], min_s: float = PAUSE_S) -> list[dict]:
    """Silences of at least ``min_s`` between consecutive words: ``{t, s}`` (start, length), longest first."""
    got = [
        {"t": round(a["t1"], 2), "s": round(b["t0"] - a["t1"], 2)} for a, b in zip(words, words[1:]) if b["t0"] - a["t1"] >= min_s
    ]
    return sorted(got, key=lambda p: -p["s"])


def attempts(sents: list[dict], prof) -> list[dict]:  # noqa: ANN001
    """Sentences restarted by one of the next two (the retakes stage's rule): ``{t, text, again}``."""
    from .stages.retakes import flag_sentences  # noqa: PLC0415

    flags = flag_sentences(
        sents,
        set(prof.get("retakes.filler_words") or []),
        prof.get("retakes.editor_phrases") or [],
        int(prof.get("retakes.min_shared_words", 3)),
    )
    out = []
    for i, s in enumerate(sents):
        if "retake" in flags.get(s["id"], []):
            later = next((n for n in sents[i + 1 :] if not {"editor", "filler"} & set(flags.get(n["id"], []))), None)
            out.append({"t": round(s["t0"], 2), "text": s["text"], "again": round(later["t0"], 2) if later else None})
    return out


def key_words(words: list[dict], n: int = 5) -> list[str]:
    """The most frequent content words (four letters or more, not a function word), first heard first on ties."""
    from .stages.captions import DANGLING  # noqa: PLC0415

    toks = [t for w in words for t in norm_words(w["w"]) if len(t) >= 4 and t not in DANGLING and not t.isdigit()]
    count = Counter(toks)
    first = {t: i for i, t in reversed(list(enumerate(toks)))}
    return sorted(count, key=lambda t: (-count[t], first[t]))[:n]


def speech(words: list[dict], sents: list[dict]) -> dict:
    talk = sum(max(0.0, s["t1"] - s["t0"]) for s in sents)
    return {
        "words": len(words),
        "speaking_s": round(talk, 1),
        "wpm": round(len(words) / talk * 60) if talk > 0 else 0,
        "key_words": key_words(words),
    }


def mishearings(entries: list[dict]) -> None:
    """Add ``misheard`` to each entry: words the recogniser itself doubted (``unheard`` by the aligner) and words heard
    once in the whole folder that are spelled almost like a word heard often in it ("pipelime" beside "pipeline")."""
    count: Counter[str] = Counter(t for e in entries for w in e["words"] for t in norm_words(w[0]))
    common = [t for t, c in count.items() if c >= MISHEARD_COMMON and len(t) >= 4]
    for e in entries:
        got = [{"w": u["w"], "t": round(float(u["t0"]), 2), "why": "the aligner heard no such word"} for u in e["unheard"]]
        for w, t0, _t1 in e["words"]:
            for t in norm_words(w):
                if count[t] != 1 or len(t) < 4 or t.isdigit():
                    continue
                near = [
                    (r, c) for c in common if not (c.startswith(t) or t.startswith(c))
                    if (r := difflib.SequenceMatcher(None, t, c).ratio()) >= MISHEARD_RATIO
                ]  # fmt: skip
                if near:
                    best = max(near)[1]
                    got.append({"w": w, "t": t0, "why": f"heard once; '{best}' is heard {count[best]} times", "maybe": best})
        e["misheard"] = sorted(got, key=lambda m: m["t"])


# --- picture ---------------------------------------------------------------------------------------------------------


def _frames(clip: Path, size: tuple[int, int]) -> Iterator[np.ndarray]:
    """Grey frames of ``clip``, ``MOTION_FPS`` a second, ``TILT_WIDTH`` wide (its shown ``size``'s aspect, even
    height), as ``(h, w)`` float32, one at a time: an hour of footage never sits in memory."""
    w, h = TILT_WIDTH, max(2, 2 * round(TILT_WIDTH * size[1] / max(1, size[0]) / 2))
    vf = f"fps={MOTION_FPS:g},scale={w}:{h},format=gray"
    for frame in _raw_frames(clip, vf, (h, w)):
        yield frame.astype(np.float32)


def _raw_frames(clip: Path, vf: str, shape: tuple[int, ...]) -> Iterator[np.ndarray]:
    size = int(np.prod(shape))
    cmd = ["ffmpeg", "-v", "error", "-i", str(clip), "-map", "0:v:0", "-an", "-vf", vf, "-f", "rawvideo", "-"]
    dec = Pipe(cmd, stdout=True)
    assert dec.stdout is not None
    try:
        while len(buf := dec.stdout.read(size)) == size:
            yield np.frombuffer(buf, np.uint8).reshape(shape)
    except BaseException:
        dec.abort()
        raise
    code, err = dec.finish()
    if code:
        raise OSError(f"the picture could not be read: {err[-200:]}")


def _shift(a: np.ndarray, b: np.ndarray, win: np.ndarray) -> tuple[float, float]:
    """The translation of ``b`` against ``a`` (pixels) by phase correlation."""
    fa, fb = np.fft.rfft2((a - a.mean()) * win), np.fft.rfft2((b - b.mean()) * win)
    r = fa * np.conj(fb)
    c = np.fft.irfft2(r / (np.abs(r) + 1e-9), s=a.shape)
    y, x = np.unravel_index(int(np.argmax(c)), c.shape)
    h, w = a.shape
    return float(x - w if x > w // 2 else x), float(y - h if y > h // 2 else y)


def shake(steps: np.ndarray, width: int) -> float:
    """Frame-to-frame jitter in % of the frame ``width``: the rms of each step's motion (``(n, 2)`` pixels) minus the
    median of the steps around it, so a steady pan or a still camera reads 0 and a handheld wobble does not."""
    if len(steps) < 3:
        return 0.0
    pad = np.pad(steps, ((2, 2), (0, 0)), mode="edge")
    smooth = np.median(np.stack([pad[k : k + len(steps)] for k in range(5)]), axis=0)
    return round(float(np.sqrt(np.mean(np.sum((steps - smooth) ** 2, axis=1)))) / width * 100.0, 2)


def tilt(frames: Sequence[np.ndarray]) -> float | None:
    """Degrees off level of the frames' dominant straight edges (the horizon, door frames, shelves), or None when no
    edge near level or plumb stands out. The edge direction is the structure tensor's (gradient products averaged
    over 9 x 9 pixels, so a stepped, rasterised edge reads at its true angle), folded onto [-45, 45) degrees and
    weighted by how strong and how straight the edge is; the peak of its histogram within ``TILT_SEARCH`` degrees."""
    from scipy.ndimage import uniform_filter  # noqa: PLC0415

    hist = np.zeros(int(2 * TILT_SEARCH / 0.25))
    for f in frames:
        gy, gx = np.gradient(f)
        jxx, jyy, jxy = (uniform_filter(g, 9)[6:-6, 6:-6] for g in (gx * gx, gy * gy, gx * gy))
        ang = 0.5 * np.degrees(np.arctan2(2 * jxy, jxx - jyy))  # the gradient's direction, mod 180
        fold = (ang + 45.0) % 90.0 - 45.0
        energy = jxx + jyy
        coherence = np.sqrt((jxx - jyy) ** 2 + 4 * jxy**2) / (energy + 1e-9)
        weight = energy * coherence**2
        sel = (weight > np.percentile(weight, 80)) & (np.abs(fold) < TILT_SEARCH)
        h, _ = np.histogram(fold[sel], bins=len(hist), range=(-TILT_SEARCH, TILT_SEARCH), weights=weight[sel])
        hist += h
    if hist.sum() <= 0:
        return None
    smooth = np.convolve(hist, np.ones(5) / 5, mode="same")
    k = int(np.argmax(smooth))
    if smooth[k] < 3 * np.median(smooth):  # no edge direction stands out (foliage, a face close up)
        return None
    return round(-TILT_SEARCH + (k + 0.5) * 2 * TILT_SEARCH / len(hist), 1)


def picture(clip: Path, pr: dict) -> dict:
    """``{shake, tilt, flags}`` of a clip's picture (``pr``: its ffprobe result)."""
    from .stages.ingest import _shown_size  # noqa: PLC0415

    count = max(1, round(format_duration(pr, clip) * MOTION_FPS))
    wanted = set(np.linspace(0, count - 1, min(TILT_FRAMES, count)).round().astype(int).tolist())
    steps: list[tuple[float, float]] = []
    spread: list[np.ndarray] = []  # the few frames tilt reads
    before = win = None
    try:
        for k, f in enumerate(_frames(clip, _shown_size(video_stream(pr) or {}))):
            if k in wanted:
                spread.append(f)
            small = f[: f.shape[0] // 2 * 2].reshape(f.shape[0] // 2, 2, -1, 2).mean((1, 3))
            if before is None:
                win = np.outer(np.hanning(small.shape[0]), np.hanning(small.shape[1])).astype(np.float32)
            else:
                steps.append(_shift(before, small, win))
            before = small
    except (OSError, ValueError) as e:
        return {"shake": None, "tilt": None, "flags": [], "error": str(e)[:200]}
    if before is None:
        return {"shake": None, "tilt": None, "flags": []}
    sh, ti = shake(np.array(steps, np.float64).reshape(-1, 2), before.shape[1]), tilt(spread or [before])
    flags = (["shaky"] if sh >= SHAKE_LIMIT else []) + (["tilted"] if ti is not None and abs(ti) >= TILT_LIMIT else [])
    return {"shake": sh, "tilt": ti, "flags": flags}


# --- the log ---------------------------------------------------------------------------------------------------------


def _settings(prof, work: Path, side: Path | None) -> dict:  # noqa: ANN001
    """The profile values that shape an entry: a change makes every clip's entry be measured again."""
    from .pipeline import Ctx  # noqa: PLC0415
    from .stages import transcribe  # noqa: PLC0415

    settings = prof.subset(["retakes", "lint.proper", "transcribe.sentence_gap", "transcribe.language"])
    if not side:
        ctx = Ctx(take=work, outdir=work, profile=prof, stage="transcribe")
        values = ctx.profile.subset(["transcribe", "asr", *transcribe.TRIM_KEYS, *transcribe.NAME_KEYS])
        settings.update(transcribe._key_values(ctx, values))
    return settings | {"schema": SCHEMA}


def entry(clip: Path, root: Path, prof) -> dict:  # noqa: ANN001
    """One clip's log entry, reused from its work folder while the file and the settings are the same."""
    work = root / "clips" / clip.name
    work.mkdir(parents=True, exist_ok=True)
    st = clip.stat()
    side = sidecar_of(clip)
    stamp = {
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "sidecar": [side.name, side.stat().st_mtime_ns] if side else None,
        "settings": json.loads(json.dumps(_settings(prof, work, side), default=str)),
    }
    cached = work / "entry.json"
    if cached.is_file():
        try:
            old = json.loads(cached.read_text(encoding="utf-8"))
            if old.get("stamp") == stamp:
                return old["entry"]
        except (ValueError, KeyError):
            pass
    pr = probe(clip)
    dur = format_duration(pr, clip)
    words, sents, info = transcript(clip, work, prof, bool(audio_streams(pr)))
    e = {
        "file": clip.name,
        "duration": round(dur, 2),
        "transcript": {k: v for k, v in info.items() if k != "unheard"},
        "speech": speech(words, sents),
        "pauses": pauses(words),
        "attempts": attempts(sents, prof),
        "picture": picture(clip, pr),
        "first_line": sents[0]["text"] if sents else "",
        "last_line": sents[-1]["text"] if len(sents) > 1 else "",
        "words": [[w["w"], round(float(w["t0"]), 2), round(float(w["t1"]), 2)] for w in words],
        "unheard": info["unheard"],
    }
    _write(cached, json.dumps({"stamp": stamp, "entry": e}, ensure_ascii=False))
    return e


def build(folder: Path, prof) -> dict:  # noqa: ANN001
    """Log every clip of ``folder`` into ``<folder>/_rushes/log/`` (log.md and log.json) and return the document."""
    from . import model_decision  # noqa: PLC0415

    prof = model_decision.apply(prof, paired=True)
    clips = clips_in(folder)
    root = folder / LOG_DIR
    remove_links_out(root.parent)
    entries = []
    for k, clip in enumerate(clips, 1):
        log(f"log: {k}/{len(clips)} {clip.name}")
        entries.append(entry(clip, root, prof))
    mishearings(entries)
    doc = {"schema": SCHEMA, "folder": folder.name, "clips": entries}
    _write(root / "log.json", json.dumps(doc, ensure_ascii=False))
    _write(root / "log.md", page(doc))
    return doc


def _write(path: Path, text: str) -> None:
    from .cache import atomic_write  # noqa: PLC0415

    with atomic_write(path) as tmp:
        tmp.write_text(text, encoding="utf-8")


def _mmss(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def page(doc: dict) -> str:
    """The log as one Markdown page: a table of every clip, then a short section per clip."""
    rows = [
        f"# Footage log: {doc['folder']}",
        "",
        f"{len(doc['clips'])} clips, {_mmss(sum(e['duration'] for e in doc['clips']))} in all.",
        "",
        "| Clip | Length | Words | Pauses | Attempts | Picture | First line |",
        "|---|---|---|---|---|---|---|",
    ]
    for e in doc["clips"]:
        flags = ", ".join(e["picture"]["flags"]) or "ok"
        first = e["first_line"].replace("|", "/")[:60]
        rows.append(
            f"| {e['file']} | {_mmss(e['duration'])} | {e['speech']['words']} | {len(e['pauses'])} | {len(e['attempts'])}"
            f" | {flags} | {first} |"
        )
    for e in doc["clips"]:
        s, p = e["speech"], e["picture"]
        rows += ["", f"## {e['file']}", ""]
        rows.append(f"- Length {_mmss(e['duration'])}; transcript: {e['transcript'].get('engine')}.")
        if s["words"]:
            rows.append(
                f"- Speech: {s['words']} words in {s['speaking_s']:g} s ({s['wpm']} a minute); key words: "
                + (", ".join(s["key_words"]) or "none")
                + "."
            )
            rows.append(f'- First line: "{e["first_line"]}"')
            if e["last_line"]:
                rows.append(f'- Last line: "{e["last_line"]}"')
        else:
            rows.append("- No speech found" + (f" ({e['transcript']['reason']})." if e["transcript"].get("reason") else "."))
        if e["pauses"]:
            rows.append(
                f"- Pauses of {PAUSE_S:g} s or more: {len(e['pauses'])}; longest "
                + ", ".join(f"{q['s']:g} s at {_mmss(q['t'])}" for q in e["pauses"][:LISTED])
                + "."
            )
        for a in e["attempts"][:LISTED]:
            again = f", said again at {_mmss(a['again'])}" if a["again"] is not None else ""
            rows.append(f'- Repeated attempt at {_mmss(a["t"])}: "{a["text"]}"{again}.')
        if len(e["attempts"]) > LISTED:
            rows.append(f"- ... and {len(e['attempts']) - LISTED} more repeated attempts.")
        for m in e.get("misheard", [])[:LISTED]:
            rows.append(f"- Probably misheard at {_mmss(m['t'])}: '{m['w']}' ({m['why']}).")
        tilt_s = f"; tilt {p['tilt']:+g} degrees" if p.get("tilt") is not None else ""
        if p.get("shake") is not None:
            rows.append(
                f"- Picture: shake {p['shake']:g} % of the width{tilt_s}"
                + (f" ({', '.join(p['flags'])})" if p["flags"] else "")
                + "."
            )
    return "\n".join(rows) + "\n"


# --- find ------------------------------------------------------------------------------------------------------------


def load(folder: Path) -> dict:
    from .contract import RushesError  # noqa: PLC0415

    p = folder / LOG_DIR / "log.json"
    if not p.is_file():
        raise RushesError("usage", f"no footage log yet: {p} is missing", fix=f"rushes log {folder}", file=str(p))
    return json.loads(p.read_text(encoding="utf-8"))


def find(doc: dict, phrase: str, limit: int = 10, min_score: float = 0.6) -> list[dict]:
    """Where ``phrase`` is spoken: ``{file, t0, t1, text, score}``, best first. Score 1 is the exact words (case and
    punctuation aside); otherwise the share of the phrase's words found in order in a same-length run of words,
    each word matching when spelled nearly alike (a recogniser's "colour" for "color")."""
    want = norm_words(phrase)
    if not want:
        return []
    hits = []
    for e in doc["clips"]:
        toks = [(t, i) for i, (w, _t0, _t1) in enumerate(e["words"]) for t in norm_words(w)]
        said = [t for t, _ in toks]
        for k in range(len(said) - len(want) + 1):
            run_ = said[k : k + len(want)]
            if run_ == want:
                score = 1.0
            else:
                same = sum(a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8 for a, b in zip(run_, want))
                score = same / len(want)
            if score >= min_score:
                a, b = toks[k][1], toks[k + len(want) - 1][1]
                text = " ".join(w for w, _t0, _t1 in e["words"][a : b + 1])
                hits.append(
                    {"file": e["file"], "t0": e["words"][a][1], "t1": e["words"][b][2], "text": text, "score": round(score, 2)}
                )
    hits.sort(key=lambda h: (-h["score"], natural_key(h["file"]), h["t0"]))
    return hits[:limit]


def _shot_scorer(description: str) -> Callable[[list[np.ndarray]], list[float]]:
    """Scores (0..1) of RGB frames against ``description``, from an installed SigLIP 2 checkpoint only. The model and the
    description's side of it are computed once per search."""
    from . import picture_models  # noqa: PLC0415
    from .contract import RushesError  # noqa: PLC0415

    mid = picture_models.SIGLIP
    pin = picture_models.entry(mid)
    fix = f"install rushes[generate-local] and run hf download {pin['name']} --revision {pin['pinned_version']}"
    try:
        with picture_models.verified(mid) as path:
            import os

            os.environ["USE_HUB_KERNELS"] = "NO"
            import torch  # noqa: PLC0415
            from transformers import AutoModel, AutoProcessor  # noqa: PLC0415

            processor = AutoProcessor.from_pretrained(path, local_files_only=True, trust_remote_code=False)
            model = AutoModel.from_pretrained(path, local_files_only=True, use_safetensors=True, trust_remote_code=False).eval()
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        raise RushesError("engine_unavailable", f"cannot load SigLIP 2: {exc}", fix=fix) from exc

    def unit(features):  # noqa: ANN001, ANN202 - a tensor, or (transformers 5) the output that holds it
        v = getattr(features, "pooler_output", features)
        return v / v.norm(dim=-1, keepdim=True)

    with torch.inference_mode():  # SigLIP 2 was trained on lower-case text padded to 64 tokens
        text = processor(text=[description.lower()], padding="max_length", max_length=64, truncation=True, return_tensors="pt")
        wanted = unit(model.get_text_features(**text))

    def score(frames: list[np.ndarray]) -> list[float]:
        with torch.inference_mode():
            seen = unit(model.get_image_features(**processor(images=frames, return_tensors="pt")))
            return (seen @ wanted.T * model.logit_scale.exp() + model.logit_bias).sigmoid()[:, 0].tolist()

    return score


SHOT_STEP_S = 2  # one frame scored per this many seconds
SHOT_BATCH = 16
SHOT_MIN_SCORE = 0.01  # real footage: frames that show the description 0.01-0.5, frames that do not below 0.002


def find_shot(folder: Path, description: str, limit: int = 10, min_score: float = SHOT_MIN_SCORE) -> list[dict]:
    """The ranges that show ``description``, best first, without the spoken-word index: one frame every `SHOT_STEP_S`
    seconds is scored, and neighbours that score at least half as much as the best one next to them are one range."""
    score = _shot_scorer(description)
    hits: list[dict] = []
    for clip in clips_in(folder):
        vf = f"fps=1/{SHOT_STEP_S}:start_time=0:round=up,scale=224:224{sdr.then(clip)},format=rgb24"
        duration = format_duration(probe(clip), clip)
        scores: list[float] = []
        frames = _raw_frames(clip, vf, (224, 224, 3))
        while batch := list(itertools.islice(frames, SHOT_BATCH)):
            scores += score(batch)
        scores = scores[: math.ceil(duration / SHOT_STEP_S)]
        free = set(range(len(scores)))
        for best in sorted(free, key=lambda i: -scores[i]):
            if best not in free or scores[best] < min_score:
                continue
            a = b = best
            while a - 1 in free and scores[a - 1] >= max(min_score, scores[best] / 2):
                a -= 1
            while b + 1 in free and scores[b + 1] >= max(min_score, scores[best] / 2):
                b += 1
            free -= set(range(a, b + 1))
            t1 = round(min((b + 1) * SHOT_STEP_S, duration), 3)
            hits.append(
                {"file": clip.name, "t0": a * SHOT_STEP_S, "t1": t1, "text": description, "score": round(scores[best], 3)}
            )
    hits.sort(key=lambda h: (-h["score"], natural_key(h["file"]), h["t0"]))
    return hits[:limit]
