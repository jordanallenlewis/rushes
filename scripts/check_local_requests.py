"""Run from the repository with a local server and an uncommitted fix.

    nice -n 10 uv run python scripts/check_local_requests.py --compare HEAD

Each pass uses a fresh synthetic project per request. Compare the exact saved
or proposed edits. Omit --compare to measure just the current source tree.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from pathlib import Path

from rushes import conversation, feedback, llm, skill_guides, thread
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load

# The four pieces are each five seconds long.
LINES = ["Welcome to the coast.", "During the ice age this bay was frozen.", "Today the tide is low.", "Thanks for watching."]
CUTS = [
    ("Keep only the ice age comparison.", [0, 2, 3]),
    ("Skip the first five seconds.", [0]),
    ("Lose the last five seconds.", [3]),
    ("I only want the middle two pieces.", [0, 3]),
    ("Start with the second piece.", [0]),
    ("End after the second piece.", [2, 3]),
    ("Leave out the bit from 5 to 10 seconds.", [1]),
    ("The third clip can go.", [2]),
    ("Just use the first ten seconds.", [2, 3]),
    ("Skip the first and last clips.", [0, 3]),
    ("Keep just the last two pieces.", [0, 1]),
    ("Lose everything after 15 seconds.", [3]),
    ("Please ditch the very first clip.", [0]),
    ("Can we start on clip three, please?", [0, 1]),
    ("Cut out the opening 5 seconds.", [0]),
    ("All I need is the last ten seconds.", [0, 1]),
    ("Drop clips 2 and 4, thanks.", [1, 3]),
    ("Get rid of the first two clips please.", [0, 1]),
    ("Keep just the bit between 5 and 15 seconds.", [0, 3]),
    ("Let's stop after the third clip.", [3]),
    ("Take the last piece out.", [3]),
    ("I want only the second clip.", [0, 2, 3]),
    ("The middle pair of clips can go.", [1, 2]),
    ("Just keep what comes after ten seconds.", [0, 1]),
    ("Could we begin with the third clip?", [0, 1]),
    ("Can I lose piece two?", [1]),
    ("Skip the opening piece, would you?", [0]),
    ("I don't need the final clip.", [3]),
]
SETTINGS = [
    ("Add captions.", "captions.mode", "running"),
    ("Turn off subtitles.", "captions.mode", "off"),
    ("No music please.", "sound.music", "none"),
    ("Disable zooms.", "moves.style", "off"),
    ("No sound effects.", "sound.sfx", "off"),
    ("Turn off chapters.", "plan.chapters", False),
    ("Only caption the key lines.", "captions.mode", "emphasis"),
    ("Use bold text for the captions.", "captions.bold", True),
    ("Fit the subtitles on a single line.", "captions.lines", 1),
    ("Allow two lines of captions.", "captions.lines", 2),
    ("Limit each caption line to 24 characters.", "captions.max_chars", 24),
    ("Show every spoken sentence as a subtitle.", "captions.mode", "running"),
    ("Leave the subtitles out entirely.", "captions.mode", "off"),
    ("Take all the camera movement out.", "moves.style", "off"),
    ("Make the camera moves energetic.", "moves.style", "energetic"),
    ("Limit zooms to two per minute.", "moves.max_per_min", 2),
    ("Use straight cuts instead of dissolves.", "transitions.style", "cut"),
    ("Keep pauses under half a second.", "cut.max_pause", 0.5),
    ("Leave a full second of lead-in.", "cut.lead_in", 1),
    ("Use a warm music bed.", "sound.music_mood", "warm"),
    ("I'd like upbeat background music.", "sound.music_mood", "upbeat"),
    ("Play music only at the beginning and end.", "sound.music_where", "bookends"),
    ("Mute the background ambience.", "sound.ambience", "none"),
    ("Switch off all graphics.", "graphics.enabled", False),
    ("Leave out the chapter cards.", "graphics.chapter_cards", False),
    ("Hold graphics for four seconds.", "graphics.hold", 4),
    ("Give me three thumbnail options.", "thumbnails.count", 3),
    ("Make two shorts from this video.", "shorts.count", 2),
    ("Blur the background.", "bokeh.enabled", True),
    ("Skip the skin smoothing.", "skin.enabled", False),
    ("I'd rather have no subtitles at all.", "captions.mode", "off"),
    ("Make my subtitles bold please.", "captions.bold", True),
    ("Two lines per subtitle, please.", "captions.lines", 2),
    ("Use a calmer backing track.", "sound.music_mood", "calm"),
    ("Could you turn the sound effects off?", "sound.sfx", "off"),
    ("Give me four thumbnails to choose from.", "thumbnails.count", 4),
    ("Put a bit of blur behind me.", "bokeh.enabled", True),
    ("I'd like one zoom a minute at most.", "moves.max_per_min", 1),
    ("Leave each graphic up for six seconds.", "graphics.hold", 6),
    ("I'd like a choice of five thumbnails.", "thumbnails.count", 5),
    ("Give me a batch of three shorts.", "shorts.count", 3),
    ("Keep each short under forty seconds.", "shorts.max_s", 40),
    ("Cap the zooming at three times per minute.", "moves.max_per_min", 3),
    ("Limit the clicks and whooshes to two per minute.", "sound.sfx_max_per_min", 2),
    ("Switch off the chapter cards, can we?", "graphics.chapter_cards", False),
]
# Mixed requests and messages that should leave the edit alone.
OTHER = [
    ("Leave out clip 3 and switch the music off.", {"cut": [2], "profile": {"sound.music": "none"}}),
    ("Lose the last piece and add subtitles please.", {"cut": [3], "profile": {"captions.mode": "running"}}),
    ("Don't lose the opening clip.", {}),
    ("Why is the last clip so short?", {}),
    ("The first ten seconds look perfect.", {}),
    ("Please keep the music the way it is.", {}),
    ("I didn't say to remove the first piece.", {}),
    ("What if we skipped the middle bit?", {}),
    ("I'm happy with the captions as they are.", {}),
    ("Don't turn off the music or cut anything.", {}),
    ("Take out the seventh clip.", {}),
    ("Leave the first two pieces alone.", {}),
    ("Cut the greeting and use a calmer backing track.", {"cut": [0], "profile": {"sound.music_mood": "calm"}}),
    ("Make my captions bold, then lose the sign-off.", {"cut": [3], "profile": {"captions.bold": True}}),
    ("Can I find out how many clips there are?", {}),
    ("I'm not sure we should lose the ending.", {}),
]


def cases(only: str | None) -> list[tuple[str, dict]]:
    groups = {
        "cuts": [(text, {"cut": ids}) for text, ids in CUTS],
        "settings": [(text, {"profile": {k: v}}) for text, k, v in SETTINGS],
        "other": OTHER,
    }
    return groups[only] if only else [case for group in groups.values() for case in group]


def outcome(expected: dict, edits: dict, proposed: dict | None = None) -> str:
    if edits:
        return "RIGHT" if edits == expected else "WRONG CHANGE"
    if proposed is not None:
        return "RIGHT" if proposed and proposed == expected else "WRONG PROPOSAL"
    return "NOTHING CHANGED" if expected else "RIGHT"


def check(root: Path, cfg: dict, only: str | None = None) -> None:
    os.environ["RUSHES_DATA"] = str(root / "data")
    os.environ["RUSHES_SETTINGS"] = str(root / "settings.toml")
    profile = load("talking-head", hardware="cpu")
    profile.values.update({"llm." + k: v for k, v in cfg.items()})
    # Start each setting away from its requested value so that a no-op always fails.
    profile.values.update(
        {"captions.bold": False, "graphics.enabled": True, "graphics.chapter_cards": True, "thumbnails.count": 1}
    )
    pieces = [
        dict(rush="main", src0=t, src1=t + 5, out0=t, out1=t + 5, f0=t * 30, f1=(t + 5) * 30, sids=[t // 5])
        for t in range(0, 20, 5)
    ]
    edl = dict(
        engine="words",
        fps=30,
        out_fps=30,
        source="sample.mp4",
        runtime=20,
        source_duration=20,
        pieces=pieces,
        cut_sentences=[],
        kept_sentences=list(range(4)),
        chapters=[],
        reject=[],
        warnings=[],
    )
    sentences = [dict(id=i, text=line, t0=i * 5, t1=i * 5 + 5) for i, line in enumerate(LINES)]
    requests = cases(only)
    counts: Counter[str] = Counter()
    calls = via_model = 0
    for n, (text, expected) in enumerate(requests):
        take = root / str(n)
        run = take / "run"
        (run / "work").mkdir(parents=True)
        write_artifact(run / "work/edl.json", "edl", edl)
        write_artifact(run / "work/sentences.json", "sentences", sentences)
        wishes = expected.get("profile", {})
        profile.values["captions.mode"] = "off" if wishes.get("captions.mode") == "running" else "running"
        profile.values["captions.lines"] = 2 if wishes.get("captions.lines") == 1 else 1
        assert all(profile.get(k) != v for k, v in wishes.items())
        ctx = Ctx(take, run, profile)
        start = time.perf_counter()
        result = conversation.turn(ctx, "change", text, 0, None, None)
        elapsed = time.perf_counter() - start
        edits = read_artifact(take / "edits.json", "edits") if (take / "edits.json").exists() else {}
        edits.pop("schema", None)
        proposed = None
        if not edits and result.get("proposal"):
            pack = read_artifact(ctx.w("draft/review.json"), "review_pack")
            proposed = feedback.apply(pack, thread._merge({}, result["proposal"], None), {})["edits"]
        verdict = outcome(expected, edits, proposed)
        counts[verdict] += 1
        record = ctx.w("ai_jobs.json")
        asked = record.is_file() and any(row["sent"] for row in json.loads(record.read_text(encoding="utf-8")))
        calls += asked
        via_model += asked and verdict == "RIGHT"
        detail = f" — {result['reply']['text']}" if not edits else ""
        if proposed is not None and verdict == "RIGHT":
            verdict += " proposed"
        elif verdict.startswith("WRONG"):
            detail += f" — got {json.dumps(edits or proposed)}, expected {json.dumps(expected)}"
        print(verdict, "model" if asked else "rules", f"{elapsed:.3f}s", text + detail, flush=True)
    successes = counts["RIGHT"]
    print(
        f"RIGHT {successes}/{len(requests)} (model {via_model}/{calls}, rules {successes - via_model}/{len(requests) - calls}) "
        + "  ".join(f"{label} {counts[label]}" for label in ("NOTHING CHANGED", "WRONG CHANGE", "WRONG PROPOSAL")),
        flush=True,
    )
    if counts["WRONG CHANGE"]:
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--compare", metavar="REV", help="also run against this local Git revision first")
    parser.add_argument("--only", choices=("cuts", "settings"), help="measure just this group")
    args = parser.parse_args()
    profile = load("talking-head", hardware="cpu")
    url, model, _ = llm.detect_local(profile.section("llm"), announce=False)
    if not url:
        raise SystemExit("No local server answered. Start one and check rushes doctor.")
    cfg = dict(provider="openai-compatible", base_url=url, model=model, routing="local", api_key_env="", seed=1)
    with tempfile.TemporaryDirectory(dir=".") as folder:
        root = Path(folder).resolve()
        if args.compare:
            print("Before", args.compare, flush=True)
            archive = subprocess.check_output(
                ["git", "archive", "--format=zip", args.compare, "src/rushes", "skills", "components/registry.yaml"]
            )
            with zipfile.ZipFile(io.BytesIO(archive)) as source:
                source.extractall(root)
            command = [sys.executable, __file__] + (["--only", args.only] if args.only else [])
            before = subprocess.run(command, env={**os.environ, "PYTHONPATH": str(root / "src")}, check=False)
            print("After", flush=True)
        print("Local context", skill_guides.context(cfg) or "unknown", flush=True)
        check(root, cfg, args.only)
        if args.compare and before.returncode:
            raise SystemExit(before.returncode)


if __name__ == "__main__":
    main()
