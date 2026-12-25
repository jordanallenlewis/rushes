"""Score fixed editing questions or validated attempts from Rushes run reports."""

from __future__ import annotations

import argparse
import base64
import json
import tempfile
import time
from io import BytesIO
from itertools import product
from pathlib import Path

from PIL import Image

from rushes import disclosure, job_report, llm, roles, skill_guides
from rushes.artifacts import write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load

# Task, correct choice, distractor. Swap the sides to catch a model that always picks A.
CASES = {
    "plan": ("Group 'Plant seeds. Water soil. Now bake bread.' Where is the chapter break?", "Before baking", "Before watering"),
    "retakes": ("Which take is complete?", "We grew peas.", "We grew, um, start again."),
    "package": ("Title for 'The seed sprouted after six days.'", "Six days to sprout", "A tree in an hour"),
    "shorts": ("Which clip stands alone?", "Here is how seeds grow.", "And as I was saying earlier..."),
    "ideas": ("Which insert illustrates 'The root emerges first'?", "Root close-up", "Car park"),
    "concept": ("Which short headline fits a lesson on roots?", "Roots first", "Summer skies"),
    "judge": ("Which frame has the highest contrast?", "Second", "First"),
    "copilot": ("What should open a quick bread tutorial?", "Show the loaf", "Repeat the credits"),
    "critic": ("A cue ends before it starts. What needs fixing?", "Caption timing", "Music level"),
    "storyboard": ("Which line opens the video?", "This boat was under water for eleven years.", "Hello and welcome back."),
    "notes": ("A reviewer asks for larger subtitles. What changes?", "Caption size", "Music volume"),
    "review": ("Which frame is completely black?", "First", "Second"),
}
SCHEMA = {"type": "object", "required": ["pick"], "properties": {"pick": {"enum": ["A", "B"]}}, "additionalProperties": False}


def pictures() -> list[str]:
    result = []
    image = Image.new("RGB", (128, 72), "black")
    for i in range(2):
        if i:
            image.paste("white", (32, 18, 96, 54))
        buf = BytesIO()
        image.save(buf, "JPEG")
        result.append(base64.b64encode(buf.getvalue()).decode("ascii"))
    return result


def trials(ctx: Ctx, offline: bool):
    """Offline controls exercise scoring without attributing a synthetic result to a vendor."""
    for key, (question, good, bad) in CASES.items():
        settings = ctx.profile.section("llm")
        # Unrouted profiles can still benchmark the local server on synthetic inputs.
        if not settings.get("routing"):
            settings = {**settings, "routing": "local", "frames": True, "pins": ["review=auto", *settings.get("pins", [])]}
        cfg = roles.for_job(settings, key)
        if roles.JOBS[key].frames:
            cfg["images"] = pictures()
        candidates = (
            [("fixture-short", None), ("fixture-first", None)] if offline else [(t.why, t.provider) for t in roles.tiers(cfg)[0]]
        )
        for name, provider in candidates:
            variants = (
                "baseline",
                "short",
                "full",
                *(f"{form}/{skill}" for form in ("short", "full") for skill in skill_guides.JOBS[key]),
            )
            for variant, (expected, choices) in product(variants, [("A", (good, bad)), ("B", (bad, good))]):
                system = 'Reply with JSON only, {"pick":"A"} or {"pick":"B"}.'
                if provider is not None:
                    # Keep the same endpoint, model and frames for each control.
                    trial = llm.Provider({k: v for k, v in provider.cfg.items() if k != "job"})
                if variant != "baseline":
                    form, _, omit = variant.partition("/")
                    system += "\n\n" + skill_guides.guidance(key, form, omit=omit)[0]
                prompt = f"{question}\nA. {choices[0]}\nB. {choices[1]}"
                version = "shortest/1" if name == "fixture-short" else "first/1"
                started = time.perf_counter()
                if provider is None:
                    pick = "B" if name == "fixture-short" and len(choices[1]) < len(choices[0]) else "A"
                else:
                    try:
                        answer = llm.ask_json_detail(trial, system, prompt, SCHEMA, retries=0)
                        pick = answer.data["pick"]
                    except llm.LLMError:
                        pick = None
                    version = trial.version or trial.cfg.get("model")
                yield {
                    "variant": variant,
                    "seconds": time.perf_counter() - started,
                    "bytes": len((system + prompt).encode()),
                    "service": name,
                    "job": key,
                    "outcome": "accepted" if pick == expected else "failed",
                    "version": version,
                }


def compare(records: list[dict], result: dict, live: bool) -> None:
    """Print paired means and retain leave-one-out evidence separately for each form."""
    if not live:
        print("Offline fixtures only. Times measure the fixture, no services were called.")
    scores = {
        v: roles.benchmark([r for r in records if r["variant"] == v])["scores"] for v in sorted({r["variant"] for r in records})
    }
    result["variants"] = scores
    for job, services in result["scores"].items():
        print(f"\nJob {job}\nservice             guidance         score   seconds   prompt bytes")
        for service in services:
            for variant in ("baseline", "short", "full"):
                rows = [r for r in records if (r["job"], r["service"], r["variant"]) == (job, service, variant)]
                row = scores[variant][job][service]
                seconds = sum(r.get("seconds", 0) for r in rows) / len(rows)
                size = sum(r.get("bytes", 0) for r in rows) / len(rows)
                label = "without skills" if variant == "baseline" else variant
                print(f"{service:<20}{label:<17}{row['valid']}/{row['calls']} {seconds:10.3f} {size:12.0f}")
    result["regressions"] = []
    for variant, jobs in scores.items():
        form, sep, name = variant.partition("/")
        if not sep:
            continue
        for job, services in jobs.items():
            gain = 0
            for service, row in services.items():
                delta = row["valid"] - scores[form][job][service]["valid"]
                gain += delta
                if delta > 0:
                    result["regressions"].append({"job": job, "service": service, "form": form, "without": name})
            if live and gain > 0:
                read = skill_guides.full_form if form == "full" else skill_guides.short_form
                result.setdefault("excluded", {}).setdefault(job, {}).setdefault(form, {})[name] = read(name)[1][form + "_sha256"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="*", help="qa.json or draft.json from measured runs")
    parser.add_argument("--profile", dest="profile", help=argparse.SUPPRESS)  # the name it had before
    parser.add_argument("--style", dest="profile", metavar="STYLE", help="Run the questions on the services allowed by this style. May incur charges.")
    parser.add_argument("--output", type=Path, default=job_report.BENCHMARK)
    args = parser.parse_args()
    if args.reports:
        records = [r for path in args.reports for r in json.loads(path.read_text(encoding="utf-8"))["ai_jobs"]]
        source = "run reports"
    else:
        with tempfile.TemporaryDirectory() as folder:
            ctx = Ctx(Path(folder), Path(folder), load(args.profile or "talking-head"))
            write_artifact(ctx.w("sentences.json"), "sentences", [])
            with disclosure.bound(ctx):
                records = list(trials(ctx, args.profile is None))
        source = "editing questions/1" if args.profile else "offline scoring controls only, no live services"
    result = roles.benchmark([r for r in records if r.get("variant", "full") == "full"])
    if not args.reports:
        compare(records, result, bool(args.profile))
    if not result["order"]:
        parser.error("No measured jobs. Enable routing and check the available services.")
    result["source"] = source
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.reports:
        print(json.dumps(result["order"], indent=2))


if __name__ == "__main__":
    main()
