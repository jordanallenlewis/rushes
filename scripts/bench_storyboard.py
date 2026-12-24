"""Slice 0 of the storyboard (#849): is an edit made from light words close to the edit made from the full words?

A take result is a folder with ``state.json`` and ``work/`` (ingest, words, sentences, transcribe, voice.wav). For each
one this reads light words from the recording (faster-whisper, int8, greedy, no alignment), runs the repository's own
retake and cut stages on the light words and on the full words with the same profile and no model, and reports how far
the two edits are apart. It also writes a plain text storyboard from the light words.

The reports and storyboards hold the recording's words: keep ``--out`` outside the repository.

    python scripts/bench_storyboard.py RESULT [RESULT ...] --out DIR [--model-dir DIR]
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import replace
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from rushes import broll, timeline
from rushes.artifacts import read_artifact, write_artifact
from rushes.engines.asr import HALLUCINATION_SILENCE_S
from rushes.pipeline import Ctx, StageFailed
from rushes.profiles import Profile
from rushes.stages.broll import insert_files, sample_frames
from rushes.stages.cut import build_edl
from rushes.stages.plan import rule_chapters
from rushes.stages.retakes import retakes
from rushes.stages.transcribe import VERBATIM_PROMPTS, align_ctc, join_words, sentences_from_words

EDGE_S = 0.25
AGREE = 0.95
PAIR_S = 1.0  # two cut edges closer than this are the same edge
BEAT_MIN_S, BEAT_MAX_S = 3.0, 12.0
LONG_SPEAKER_S = 20.0  # this bench's own choice: a longer stretch on the speaker asks for a shot
TRIMS = ("cut.fillers", "cut.false_starts", "cut.repeats")
POINTING = re.compile(
    r"\b(this|these|that) (\w+ )?(chart|map|graph|image|picture|building|place|one here)\b|\b(look at|you can see|show you|over there|behind me|right here)\b",
    re.I,
)


def offline(profile: Profile, **more: object) -> Profile:
    """The profile with every model and export switched off: the light read works from rules alone."""
    values = profile.values | {
        "llm.provider": "none",
        "llm.routing": {},
        "retakes.llm": False,
        "cut.selector": "off",
        "render.export_timeline": False,
    }
    return replace(profile, values=values | more)


def edit(
    work: Path,
    words: list[dict],
    profile: Profile,
    ing: dict,
    voice: Path,
    *,
    timing: str = "asr",
    sents: list[dict] | None = None,
    analysis: Path | None = None,
) -> dict:
    """The repository's retakes and cut stages on ``words`` in an empty run folder at ``work``."""
    shutil.rmtree(work, ignore_errors=True)
    ctx = Ctx(take=work / "take", outdir=work / "run", profile=profile, apply_take_profile=False)
    ctx.take.mkdir(parents=True)
    words = [dict(w, i=i) for i, w in enumerate(words)]
    if sents is None:
        sents = sentences_from_words(
            words,
            float(ctx.p("transcribe.sentence_gap", 1.6)),
            float(ing["duration"]),
            str(ctx.p("transcribe.language", "en")),
        )
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    write_artifact(
        ctx.w("transcribe.json"),
        "transcribe",
        {"engine": "faster-whisper", "words": len(words), "sentences": len(sents), "timing": timing,
         "verbatim": timing == "aligned", "vocabulary": [], "unheard": [], "language": "en"},
    )  # fmt: skip
    ctx.w("voice.wav").symlink_to(voice.resolve())
    if analysis and analysis.exists():
        shutil.copyfile(analysis, ctx.w("analysis.json"))
    retakes(ctx)
    edl, refused, forced, keep = None, [], set(), set()
    while edl is None:
        try:
            edl = build_edl(ctx, extra_cut=forced)
        except StageFailed as e:
            # A refused edit is a finding of its own. To still have two edits to compare, do what a person would: keep
            # the phrase after a clipped word, else leave that sentence (or the last one) out. All of it is reported.
            text = str(e)
            refused.append(text.splitlines()[-1].strip())
            at = re.search(r" at (\d+\.\d+)s", text)
            t = float(at.group(1)) if at else None
            after = next((x["id"] for x in sents if t is not None and x["t0"] >= t - 0.05), None)
            inside = next((x["id"] for x in reversed(sents) if t is not None and x["t0"] < t), None)
            if len(refused) > 4:
                raise
            if "No room for the release" in text and after is not None and after not in keep:
                keep.add(after)
                write_artifact(ctx.take / "edits.json", "edits", {"keep": sorted(keep)})
            elif "No room for the release" in text and inside is not None:
                forced.add(inside)
            elif "rejected by the validator" in text:
                forced.add(next(x["id"] for x in reversed(sents) if x["id"] not in forced))
            else:
                raise
    return {
        "refused": refused,
        "forced": forced,
        "ctx": ctx,
        "edl": edl,
        "words": words,
        "sents": sents,
        "pieces": edl["pieces"],
        "kept": edl["kept_sentences"],
        "flags": read_artifact(ctx.w("flags.json"), "flags"),
    }


def spans(pieces: list[dict], tol: float) -> list[tuple[float, float]]:
    """The source seconds an edit shows, as merged intervals: an edge here is a place where material leaves."""
    out: list[tuple[float, float]] = []
    for a, b in sorted((float(p["src0"]), float(p["src1"])) for p in pieces):
        if out and a <= out[-1][1] + tol:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _shared(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> float:
    return sum(max(0.0, min(a1, b1) - max(a0, b0)) for a0, a1 in a for b0, b1 in b)


def _edges(full: list[float], light: list[float]) -> tuple[list[float], int]:
    """(distance of every edge pair, edges one edit has and the other has not within ``PAIR_S``)."""
    pairs = sorted((abs(x - y), i, j) for i, x in enumerate(full) for j, y in enumerate(light) if abs(x - y) <= PAIR_S)
    used_i, used_j, out = set(), set(), []
    for d, i, j in pairs:
        if i not in used_i and j not in used_j:
            used_i.add(i)
            used_j.add(j)
            out.append(d)
    return out, len(full) + len(light) - 2 * len(out)


def word_times(full: list[dict], light: list[dict]) -> dict:
    """How far apart the same words are placed (both transcripts matched as token sequences)."""
    tokens = [[broll.norm(w["w"]) for w in ws] for ws in (full, light)]
    pairs = [
        (full[m.a + k], light[m.b + k])
        for m in SequenceMatcher(None, *tokens, autojunk=False).get_matching_blocks()
        for k in range(m.size)
    ]
    out = {"same_words": len(pairs), "of_full": len(full)}
    for key in ("t0", "t1"):
        d = [abs(a[key] - b[key]) for a, b in pairs] or [0.0]
        out[f"{key}_median"] = round(float(np.median(d)), 3)
        out[f"{key}_p95"] = round(float(np.percentile(d, 95)), 3)
    return out


def compare(full: dict, light: dict, fps: float) -> dict:
    """``agree``: seconds both edits keep over seconds either keeps. Edges: cut starts and ends in source time, paired.
    ``missing`` / ``extra``: kept sentences of one edit that the other shows less than half of."""
    a, b = spans(full["pieces"], 1.5 / fps), spans(light["pieces"], 1.5 / fps)
    la, lb = sum(y - x for x, y in a), sum(y - x for x, y in b)
    both = _shared(a, b)
    dist, lone = [], 0
    for side in (0, 1):
        d, n = _edges([s[side] for s in a], [s[side] for s in b])
        dist += d
        lone += n

    def unseen(sents: list[dict], kept: list[int], own: list, other: list) -> list[dict]:
        return [
            {"id": s["id"], "t0": s["t0"], "t1": s["t1"], "text": s["text"]}
            for s in sents
            if s["id"] in set(kept)
            and _shared([(s["t0"], s["t1"])], own) >= 0.5 * (s["t1"] - s["t0"])
            and _shared([(s["t0"], s["t1"])], other) < 0.5 * (s["t1"] - s["t0"])
        ]

    return {
        "agree": round(both / (la + lb - both), 4) if la + lb else 1.0,
        "full_s": round(la, 2),
        "light_s": round(lb, 2),
        "full_only_s": round(la - both, 2),
        "light_only_s": round(lb - both, 2),
        "edges": len(dist),
        "edge_median": round(float(np.median(dist)), 3) if dist else 0.0,
        "edge_p95": round(float(np.percentile(dist, 95)), 3) if dist else 0.0,
        "edge_max": round(max(dist, default=0.0), 3),
        "edges_over": sum(d > EDGE_S for d in dist),
        "edges_unpaired": lone,
        "missing": unseen(full["sents"], full["kept"], a, b),
        "extra": unseen(light["sents"], light["kept"], b, a),
    }


def light_words(wav16: Path, spec: str, threads: int, model_dir: str | None) -> tuple[list[dict], dict]:
    """The light read's words: int8, greedy, one window after another, no alignment and no primer. ``MODEL+align``
    is the what-if beside it: the same read with the filler primer and the repository's aligner."""
    import soundfile as sf  # noqa: PLC0415
    from ctranslate2 import set_random_seed  # noqa: PLC0415
    from faster_whisper import WhisperModel  # noqa: PLC0415

    model, _, plus = spec.partition("+")
    set_random_seed(42)  # as the repository's recogniser does: the temperature fallback samples
    t = time.monotonic()
    m = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=threads, download_root=model_dir,
                     local_files_only=True)  # fmt: skip
    loaded = time.monotonic()
    audio, _ = sf.read(str(wav16), dtype="float32")
    segs, _info = m.transcribe(
        audio, language="en", beam_size=1, best_of=1, word_timestamps=True, vad_filter=False,
        condition_on_previous_text=False, hallucination_silence_threshold=HALLUCINATION_SILENCE_S,
        hotwords=VERBATIM_PROMPTS["en"] if plus == "align" else None,
    )  # fmt: skip
    words = []
    for s in segs:
        for i, w in enumerate(x for x in s.words or [] if x.word.strip()):
            word = {"w": w.word.strip(), "t0": round(float(w.start), 3), "t1": round(float(w.end), 3)}
            if words:
                word["_space"] = i == 0 or w.word[0].isspace()
            words.append(word)
    words.sort(key=lambda w: w["t0"])
    secs = {"load_s": round(loaded - t, 1), "words_s": round(time.monotonic() - loaded, 1)}
    words = join_words(words)
    if plus == "align":
        t = time.monotonic()
        words = align_ctc(None, wav16, words)  # the context is only used when the sound file is missing
        secs["align_s"] = round(time.monotonic() - t, 1)
    return words, secs


def group_beats(sents: list[dict], chapter_starts: set[int], inserts: list[dict]) -> list[dict]:
    """Kept sentences (output time, the pause before each) -> beats of 3 to 12 s, with the rule that began each."""

    def shown(s: dict) -> tuple:
        return tuple(x["insert"] for x in inserts if x["out0"] < s["out1"] - 0.2 and x["out1"] > s["out0"] + 0.2)

    beats: list[dict] = []
    for s in sents:
        why = None
        if not beats:
            why = "opens the video"
        else:
            cur = beats[-1]["sents"]
            length = cur[-1]["out1"] - cur[0]["out0"]
            if s["id"] in chapter_starts:
                why = "new chapter"
            elif length >= BEAT_MIN_S and s["out1"] - cur[0]["out0"] > BEAT_MAX_S:
                why = "keeps the beat under 12 s"
            elif length >= BEAT_MIN_S and s["pause"] > 1.0:
                why = f"follows a {s['pause']:.1f} s gap in the recording"
            elif length >= BEAT_MIN_S and shown(s) != shown(cur[-1]):
                why = "the picture changes"
        if why:
            beats.append({"sents": [s], "why": why})
        else:
            beats[-1]["sents"].append(s)
    return beats


def place_inserts(run: dict, chapters: list[dict]) -> tuple[dict, list[dict], list[dict]]:
    """``rushes.broll.plan`` on this edit, set up as the broll stage does -> (clip files, spans, left out)."""
    ctx, edl = run["ctx"], run["edl"]
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    found = {k: v for k, v in insert_files(ctx, ing).items() if not v.get("generated") and Path(v["file"]).is_file()}
    cfg_in = ctx.p("broll.inserts") or {}
    usable = {k: v for k, v in cfg_in.items() if k in found}
    if not ctx.p("broll.enabled", True) or not usable:
        return found, [], []
    fps = float(edl["out_fps"])
    dense = {k: broll.detail(sample_frames(found[k]["file"], float(found[k]["duration"]))) for k in usable}
    keys = ("max_per_min", "min_gap_s", "lead_s", "merge_gap_s", "join_guard_s", "min_on_screen_s")
    plan = broll.plan(
        run["words"], run["sents"], timeline.from_dicts(edl["pieces"], fps), chapters, float(edl["runtime"]), fps,
        usable, {k: ctx.p(f"broll.{k}") for k in keys}, None,
        {k: round(float(found[k]["duration"]) * fps) for k in usable},
        {k: broll.read_time(d) for k, d in dense.items()},
        float(ctx.p("broll.transition_s", 0.2) or 0.0), details=dense,
        clip_ids={k: str(Path(found[k]["file"]).resolve()) for k in usable},
    )  # fmt: skip
    return found, plan.spans, plan.dropped


def _clock(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def storyboard(run: dict, title: str) -> str:
    """The light edit as text a person can rate: heard, seen, join, why."""
    ctx, edl = run["ctx"], run["edl"]
    fps = float(edl["out_fps"])
    cut = set(edl["cut_sentences"])
    chapters = rule_chapters(run["sents"], cut, float(ctx.p("plan.chapter_every", 120.0)))
    kept = broll.kept_words(run["words"], timeline.from_dicts(edl["pieces"], fps))
    sents, last = [], None
    for s in run["sents"]:
        ws = [k for k in kept if s["w0"] <= k.i <= s["w1"]]
        if not ws:
            continue
        pause = 0.0 if last is None else run["words"][ws[0].i]["t0"] - run["words"][last]["t1"]
        sents.append({"id": s["id"], "out0": ws[0].out0, "out1": ws[-1].out1, "pause": pause,
                      "text": " ".join(k.raw for k in ws)})  # fmt: skip
        last = ws[-1].i
    chs = [{"t": next((s["out0"] for s in sents if s["id"] == c["id"]), 0.0), **c} for c in chapters]
    found, inserts, dropped = place_inserts(run, chs)
    beats = group_beats(sents, {c["id"] for c in chs[1:]}, inserts)
    titles = {c["id"]: c["title"] for c in chs[1:]}
    asks = []
    for n, b in enumerate(beats):
        t0, t1 = b["sents"][0]["out0"], b["sents"][-1]["out1"]
        b["t0"], b["t1"] = t0, t1
        b["ins"] = [x for x in inserts if t0 - 0.2 <= x["out0"] < t1 - 0.2 or x["out0"] < t0 - 0.2 < x["out1"] - 0.4]
        text = " ".join(s["text"] for s in b["sents"])
        if not b["ins"] and (m := POINTING.search(text)):
            asks.append((0, n, f'you say "{m.group(0)}" and nothing shows it'))
        elif not b["ins"] and t1 - t0 > LONG_SPEAKER_S:
            asks.append((1, n, f"{t1 - t0:.0f} s on the speaker with no change of picture"))
    missing = {n: say for _rank, n, say in sorted(asks)[:3]}
    total = float(edl["runtime"])
    lines = [title, "", f"{len(beats)} beats, {_clock(total)} of video. Made from the quick transcript by rules only.",
             "The quick transcript can mishear words. Fillers are still in: the full run removes them.", ""]  # fmt: skip
    if cold := edl.get("cold_open"):
        lines += [f'Opens with a line taken from later: "{cold.get("text", "")}"', ""]
    for n, b in enumerate(beats):
        why = b["why"]
        if why == "new chapter":
            why += f' ("{titles.get(b["sents"][0]["id"], "")}")'
        seen = []
        for x in b["ins"]:
            name = Path(found[x["insert"]]["file"]).name
            late = " (running on from the beat before)" if x["out0"] < b["t0"] - 0.2 else ""
            seen.append(f'{name} from {_clock(x["out0"])} to {_clock(x["out1"])}, because you say "{x["phrase"]}"{late}')
        covered = [x for x in b["ins"] if x["out0"] <= b["t0"] + 0.3 and x["out1"] >= b["t1"] - 0.3]
        picture = "; then ".join(seen) + ("" if covered else "; otherwise you") if seen else "you, talking"
        if n in missing:
            picture += f"\n           MISSING SHOT: {missing[n]}"
        join = "-"
        if n + 1 < len(beats):
            nxt = beats[n + 1]
            gap = nxt["sents"][0]["pause"]
            join = "cut" + (f" ({gap:.1f} s of the recording removed or paused)" if gap > 1.0 else "")
            if nxt["ins"] and abs(nxt["ins"][0]["out0"] - nxt["t0"]) < 1.0:
                join = "dissolve into the clip"
        lines += [
            f"Beat {n + 1}   {_clock(b['t0'])} - {_clock(b['t1'])}  ({b['t1'] - b['t0']:.0f} s)",
            f"  Heard: {' '.join(s['text'] for s in b['sents'])}",
            f"  Seen:  {picture}",
            f"  Join:  {join}",
            f"  Why:   {why}",
            "",
        ]
    out = [s for s in run["sents"] if s["id"] in cut]
    lines += ["LEFT OUT" if out else "LEFT OUT: nothing"]
    for s in out:
        reason = ", ".join(run["flags"].get(str(s["id"]), [])) or (
            "the cut refused this edit with it in" if s["id"] in run["forced"] else "cut off at the recording's edge or unusable"
        )
        lines.append(f'  [{reason}] "{s["text"]}"')
    used = {Path(found[x["insert"]]["file"]).name for x in inserts}
    unused = sorted({Path(v["file"]).name for v in found.values()} - used)
    lines += ["", "NOT USED YET: " + (", ".join(unused) if unused else "no other material")]
    for d in dropped:
        lines.append(f"  {d.get('insert', '?')}: {d.get('reason', '')}")
    return "\n".join(lines) + "\n"


def _row(label: str, r: dict) -> str:
    return (
        f"{label:34} agree {r['agree']:6.1%}  edges median {r['edge_median']:.3f} p95 {r['edge_p95']:.3f} "
        f"max {r['edge_max']:.3f} ({r['edges_over']}/{r['edges']} over, {r['edges_unpaired']} only in one)  "
        f"sentences -{len(r['missing'])} +{len(r['extra'])}"
    )


def bench(result: Path, out: Path, models: list[str], threads: int, model_dir: str | None) -> dict:
    state = json.loads((result / "state.json").read_text(encoding="utf-8"))
    work = result / "work"
    ing = read_artifact(work / "ingest.json", "ingest")
    record = read_artifact(work / "transcribe.json", "transcribe")
    profile = offline(Profile(state["profile"], Path(f"{state['profile']}.toml"), state["profile_values"]))
    untrimmed = offline(profile, **{k: "keep" for k in TRIMS})
    full_words = read_artifact(work / "words.json", "words")
    full_sents = read_artifact(work / "sentences.json", "sentences")
    fps = float(ing["fps"])
    analysis = work / "analysis.json"
    report: dict = {"profile": state["profile"], "duration_s": ing["duration"], "full_model": record.get("model"),
                    "full_timing": record.get("timing"), "models": {}}  # fmt: skip
    with tempfile.TemporaryDirectory(dir=out, prefix=".run-") as tmp:
        tmp = Path(tmp)
        t = time.monotonic()
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", ing["main"], "-map", "0:a:0", "-ac", "1", "-ar", "16000",
                        "-c:a", "pcm_s16le", str(tmp / "light16.wav")], check=True)  # fmt: skip
        report["extract_s"] = round(time.monotonic() - t, 1)
        kw = {"ing": ing, "voice": work / "voice.wav", "analysis": analysis}
        same = {"timing": record.get("timing", "asr"), "sents": full_sents}
        full = edit(tmp / "full", full_words, profile, **kw, **same)
        full_u = edit(tmp / "full-untrimmed", full_words, untrimmed, **kw, **same)
        report["full_refused"] = full["refused"]
        if (stored := work / "edl.json").exists():
            old = read_artifact(stored, "edl")
            report["stored_vs_recomputed"] = compare(
                {"pieces": old["pieces"], "sents": full_sents, "kept": old["kept_sentences"]}, full, fps
            )
        for model in models:
            words, secs = light_words(tmp / "light16.wav", model, threads, model_dir)
            t = time.monotonic()
            timing = "aligned" if model.endswith("+align") else "asr"
            light = edit(tmp / model, words, profile, timing=timing, **kw)
            secs["cut_s"] = round(time.monotonic() - t, 1)
            light_u = edit(tmp / f"{model}-untrimmed", words, untrimmed, timing=timing, **kw)
            report["models"][model] = {
                "refused": light["refused"],
                "words": len(words),
                "word_times": word_times(full_words, words),
                "seconds": secs,
                "same_profile": compare(full, light, fps),
                "no_word_trims": compare(full_u, light_u, fps),
            }
            (out / f"{out.name}-{model}-words.json").write_text(json.dumps(words), encoding="utf-8")
            (out / f"storyboard-{model}.txt").write_text(storyboard(light, f"Storyboard: {out.name} ({model})"), encoding="utf-8")
    (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("results", nargs="+", type=Path, help="take result folders, optionally NAME=FOLDER")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--models", nargs="+", default=["small.en", "base.en", "small.en+align"])
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--model-dir")
    args = ap.parse_args()
    for item in args.results:
        name, _, folder = str(item).rpartition("=")
        folder = Path(folder)
        out = args.out / (name or folder.name)
        out.mkdir(parents=True, exist_ok=True)
        r = bench(folder, out, args.models, args.threads, args.model_dir)
        print(f"\n== {out.name}: {r['duration_s']:.0f} s, profile {r['profile']}, full {r['full_model']} "
              f"({r['full_timing']}), sound extracted in {r['extract_s']} s")  # fmt: skip
        if r["full_refused"]:
            print(f"the cut refused the full words first: {r['full_refused']}")
        for model, m in r["models"].items():
            if m["refused"]:
                print(f"the cut refused the {model} words first: {m['refused']}")
        if s := r.get("stored_vs_recomputed"):
            print(_row("stored edit vs recomputed", s))
        for model, m in r["models"].items():
            print(f"{model} words {m['words']}, {m['word_times']}")
            print(_row(f"{model} {m['seconds']}", m["same_profile"]))
            print(_row(f"{model} without word trims", m["no_word_trims"]))


if __name__ == "__main__":
    main()
