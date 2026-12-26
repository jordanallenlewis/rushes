"""Score fixed editing questions or validated attempts from Rushes run reports."""

from __future__ import annotations

import argparse
import base64
import json
import sys
import tempfile
import time
from collections.abc import Iterable
from io import BytesIO
from itertools import product
from pathlib import Path

from PIL import Image

from rushes import disclosure, job_report, llm, roles, skill_guides
from rushes.artifacts import write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load

# Per job a few questions, each with the right choice and a wrong one. Every question is asked twice with the choices
# swapped, so a model that always picks one place gets no question right. The right answers are plain editing sense, not
# words of the skills: a skill has to help without giving the answer away.
CASES: dict[str, list[tuple[str, str, str]]] = {
    "plan": [
        ("Group 'Plant seeds. Water soil. Now bake bread.' Where is the chapter break?", "Before baking", "Before watering"),
        ("Which chapter title helps a viewer more?", "Why the first loaf collapsed", "Part two"),
        (
            "A take on fixing a tap opens with a minute about the weather. What does the plan do?",
            "Start at the leak",
            "Keep the weather first",
        ),
        ("Two chapters are 4 seconds and 6 seconds long. What now?", "Join them", "Add a third one of 3 seconds"),
    ],
    "retakes": [
        ("Which take is complete?", "We grew peas.", "We grew, um, start again."),
        (
            "The speaker says 'The boat was, the boat was built in 1912.' What goes?",
            "The first 'the boat was'",
            "'built in 1912'",
        ),
        ("Which line is said to the camera crew?", "Is it still recording?", "The engine runs on steam."),
        ("Take 1 stops half way through the sentence. Take 2 says it whole. Which stays?", "Take 2", "Take 1"),
    ],
    "package": [
        ("Title for 'The seed sprouted after six days.'", "Six days to sprout", "A tree in an hour"),
        (
            "First line of a description for a video on patching a tube?",
            "Patch a bicycle tube with a pocket kit.",
            "Welcome back, thanks for clicking.",
        ),
        ("Which title fits a video in which the repair fails?", "Why my repair did not hold", "The perfect repair every time"),
        (
            "Which title can be read whole on a phone?",
            "The bridge that moves with the tide",
            "After many long months of careful testing in all kinds of weather here is at last what I found out about the bridge",
        ),
    ],
    "shorts": [
        ("Which clip stands alone?", "Here is how seeds grow.", "And as I was saying earlier..."),
        ("Which clip opens better?", "This nut cost us the whole race.", "So, yeah, let me just get set up here."),
        (
            "Which clip has an end?",
            "It leaked, so we changed the seal, and it held.",
            "It leaked, so we changed the seal, and then",
        ),
        (
            "Which clip needs nothing from before it?",
            "A cold oven ruins bread. Here is why.",
            "He did that again, which is why they left.",
        ),
    ],
    "ideas": [
        ("Which insert illustrates 'The root emerges first'?", "Root close-up", "Car park"),
        ("The speaker says 'I was sad that day.' What is best?", "No insert", "A shot of a random crying stranger"),
        ("The speaker names three prices to compare. What helps?", "The three prices side by side", "A slow pan over clouds"),
        ("Where does an insert of the valve belong?", "Where the valve is named", "Every ten seconds"),
    ],
    "concept": [
        ("Which short headline fits a lesson on roots?", "Roots first", "Summer skies"),
        ("How many words can a small thumbnail carry?", "About three", "About fifteen"),
        (
            "The title says 'I rebuilt this engine'. What adds something?",
            "The broken part up close",
            "The words 'I rebuilt this engine'",
        ),
        ("Where do big words not belong?", "In the bottom right corner", "In the upper half"),
    ],
    "judge": [
        ("Which frame has the highest contrast?", "Second", "First"),
        ("Which frame shows something to look at?", "Second", "First"),
        ("Which frame would be lost on a black page?", "First", "Second"),
        ("Which frame is better as a thumbnail?", "Second", "First"),
    ],
    "copilot": [
        ("What should open a quick bread tutorial?", "Show the loaf", "Repeat the credits"),
        ("The same point is made twice in a row. What now?", "Cut the weaker one", "Add music to both"),
        ("A shot is calm and the words are strong. Is a cut needed there?", "No, leave it", "Yes, always after 4 seconds"),
        ("How does the video end?", "On the finished repair", "On a long goodbye"),
    ],
    "critic": [
        ("A cue ends before it starts. What needs fixing?", "Caption timing", "Music level"),
        ("A word is cut in half at a join. What needs fixing?", "The cut", "The title"),
        ("A caption is on screen for 0.2 seconds with nine words. What is wrong?", "It is too fast to read", "It is too slow"),
        ("The music is as loud as the voice. What needs fixing?", "The music level", "The caption font"),
    ],
    "storyboard": [
        ("Which line opens the video?", "This boat was under water for eleven years.", "Hello and welcome back."),
        ("Which part earns its place?", "The seal breaks and they try again", "A second view of the same car park"),
        ("What follows 'We had one day left'?", "What they did that day", "The credits"),
        ("Which ending is stronger?", "The boat floats", "Please like and subscribe"),
    ],
    "notes": [
        ("A reviewer asks for larger subtitles. What changes?", "Caption size", "Music volume"),
        ("A reviewer says 'the song drowns him out'. What changes?", "Music lower", "Voice lower"),
        ("A reviewer says 'he says that twice'. What changes?", "One of the two is cut", "The caption colour"),
        ("A reviewer says 'the whoosh is silly'. What changes?", "That effect goes", "Every caption goes"),
    ],
    "review": [
        ("Which frame is completely black?", "First", "Second"),
        ("Which frame should a finished video not hold for long?", "First", "Second"),
        ("Which frame has a bright shape in it?", "Second", "First"),
        ("Which frame needs a note?", "First", "Second"),
    ],
}
FORMS = ("short", "full")
LEAST_GAIN = 2  # questions that must come right without a skill before it is thrown out: one alone is chance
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


def answered(rows: Iterable[dict], silent: set[tuple[str, str]]) -> list[dict]:
    """The rows of the jobs a service answered to the end."""
    return [r for r in list(rows) if (r["job"], r["service"]) not in silent]


def trials(ctx: Ctx, offline: bool, jobs: tuple[str, ...] = (), forms: tuple[str, ...] = FORMS, silent: set | None = None):
    """Offline controls exercise scoring without attributing a synthetic result to a vendor."""
    silent = set() if silent is None else silent
    for key, questions in CASES.items():
        if jobs and key not in jobs:
            continue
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
                *forms,
                *(f"{form}/{skill}" for form in forms for skill in skill_guides.JOBS[key]),
            )
            # question by question last: the guidance stays the same from call to call, and a local server keeps it
            for variant, (number, (question, good, bad)), expected in product(variants, enumerate(questions), "AB"):
                choices = (good, bad) if expected == "A" else (bad, good)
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
                    except llm.LLMError as e:
                        if "failed validation" not in str(e):  # no answer says nothing about the skills
                            print(f"{key}: {name} did not answer, so it has no score for this job ({e})", file=sys.stderr)
                            silent.add((key, name))
                            break
                        pick = None
                    version = trial.version or trial.cfg.get("model")
                yield {
                    "variant": variant,
                    "seconds": time.perf_counter() - started,
                    "bytes": len((system + prompt).encode()),
                    "service": name,
                    "job": key,
                    "case": number,
                    "outcome": "accepted" if pick == expected else "failed",
                    "version": version,
                }


def won(records: list[dict], variant: str, job: str, service: str) -> int:
    """Questions answered right in both places."""
    questions: dict = {}
    for r in records:
        if (r["variant"], r["job"], r["service"]) == (variant, job, service):
            questions.setdefault(r["case"], []).append(r["outcome"] == "accepted")
    return sum(all(answers) for answers in questions.values())


def compare(records: list[dict], result: dict, live: bool) -> None:
    """Each job with and without its skills, then without one skill at a time, separately for each form."""
    if not live:
        print("Offline fixtures only. Times measure the fixture, no services were called.")
    result["variants"] = {
        v: roles.benchmark([r for r in records if r["variant"] == v])["scores"] for v in sorted({r["variant"] for r in records})
    }
    forms = [f for f in FORMS if any(r["variant"] == f for r in records)]
    asked = sorted({(r["job"], r["service"]) for r in records}, key=lambda pair: list(CASES).index(pair[0]))
    result["with_and_without"], result["regressions"] = [], []
    for job in dict.fromkeys(job for job, _ in asked):
        services = [s for j, s in asked if j == job]
        print(f"\nJob {job}\nservice             guidance         score   seconds   prompt bytes")
        for service in services:
            row = {"job": job, "service": service, "questions": len(CASES[job])}
            for variant in ("baseline", *forms):
                rows = [r for r in records if (r["job"], r["service"], r["variant"]) == (job, service, variant)]
                right = row["without" if variant == "baseline" else variant] = won(records, variant, job, service)
                seconds = sum(r.get("seconds", 0) for r in rows) / max(1, len(rows))
                size = sum(r.get("bytes", 0) for r in rows) / max(1, len(rows))
                label = "without skills" if variant == "baseline" else variant
                print(f"{service:<20}{label:<17}{right}/{row['questions']} {seconds:10.3f} {size:12.0f}")
            result["with_and_without"].append(row)
            for form in forms:
                if live and row["without"] - row[form] >= LEAST_GAIN:
                    result["regressions"].append(
                        {
                            "job": job,
                            "service": service,
                            "form": form,
                            "without": "all skills",
                            "questions": row["without"] - row[form],
                        }
                    )
                    print(f"{service}: this job does better with no skills at all ({form}). Look at its skills: a job keeps one.")
        for form in forms:
            for name in skill_guides.JOBS[job]:
                left_out = f"{form}/{name}"
                gains = {s: won(records, left_out, job, s) - won(records, form, job, s) for s in services}
                result["regressions"] += [
                    {"job": job, "service": s, "form": form, "without": name, "questions": g} for s, g in gains.items() if g > 0
                ]
                if live and sum(gains.values()) >= LEAST_GAIN:
                    read = skill_guides.full_form if form == "full" else skill_guides.short_form
                    versions = result.setdefault("excluded", {}).setdefault(job, {}).setdefault(form, {})
                    versions[name] = read(name)[1][form + "_sha256"]
                    print(f"{name} ({form}) makes this job worse: {sum(gains.values())} more questions right without it")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="*", help="qa.json or draft.json from measured runs")
    parser.add_argument("--profile", help="Run the questions on the services allowed by this profile. May incur charges.")
    parser.add_argument("--jobs", nargs="+", choices=list(CASES), default=[], help="only these jobs")
    parser.add_argument("--forms", nargs="+", choices=FORMS, default=list(FORMS), help="only this form of the skills")
    parser.add_argument("--output", type=Path, default=job_report.BENCHMARK)
    args = parser.parse_args()
    if (args.jobs or len(args.forms) < len(FORMS)) and args.profile and args.output == job_report.BENCHMARK:
        parser.error("--jobs and --forms measure a part, and this file holds all jobs: name another one with --output")
    if args.reports:
        records = [r for path in args.reports for r in json.loads(path.read_text(encoding="utf-8"))["ai_jobs"]]
        source = "run reports"
    else:
        with tempfile.TemporaryDirectory() as folder:
            ctx = Ctx(Path(folder), Path(folder), load(args.profile or "talking-head"))
            write_artifact(ctx.w("sentences.json"), "sentences", [])
            with disclosure.bound(ctx):
                silent: set[tuple[str, str]] = set()
                records = answered(trials(ctx, args.profile is None, tuple(args.jobs), tuple(args.forms), silent), silent)
        source = "editing questions/2" if args.profile else "offline scoring controls only, no live services"
    result = roles.benchmark([r for r in records if r.get("variant", args.forms[-1]) == args.forms[-1]])
    if not args.reports:
        compare(records, result, bool(args.profile))
    if not result["order"]:
        parser.error("No measured jobs. Enable routing and check the available services.")
    if args.reports or not args.profile:
        try:
            previous = json.loads(args.output.read_text(encoding="utf-8"))
        except FileNotFoundError:
            previous = {}
        except (OSError, ValueError):
            previous = None
        if not isinstance(previous, dict) or not isinstance(previous.get("excluded", {}), dict):
            parser.error("Rushes could not read the saved skill choices, so it left the file unchanged.")
        if "excluded" in previous:
            result["excluded"] = previous["excluded"]
    result["source"] = source
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.reports:
        print(json.dumps(result["order"], indent=2))


if __name__ == "__main__":
    main()
