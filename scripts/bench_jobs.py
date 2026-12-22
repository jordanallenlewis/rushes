"""Score fixed editing questions or validated attempts from Rushes run reports."""

from __future__ import annotations

import argparse
import base64
import json
import tempfile
from io import BytesIO
from pathlib import Path

from PIL import Image

from rushes import disclosure, job_report, llm, roles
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
        cfg = roles.for_job(ctx.profile.section("llm"), key)
        if roles.JOBS[key].frames:
            cfg["images"] = pictures()
        candidates = (
            [("fixture-short", None), ("fixture-first", None)] if offline else [(t.why, t.provider) for t in roles.tiers(cfg)[0]]
        )
        for name, provider in candidates:
            for expected, choices in [("A", (good, bad)), ("B", (bad, good))]:
                prompt = f"{question}\nA. {choices[0]}\nB. {choices[1]}"
                version = "shortest/1" if name == "fixture-short" else "first/1"
                if provider is None:
                    pick = "B" if name == "fixture-short" and len(choices[1]) < len(choices[0]) else "A"
                else:
                    try:
                        answer = llm.ask_json_detail(
                            provider, 'Reply with JSON only, {"pick":"A"} or {"pick":"B"}.', prompt, SCHEMA, retries=0
                        )
                        pick = answer.data["pick"]
                    except llm.LLMError:
                        pick = None
                    version = provider.version or provider.cfg.get("model")
                yield {"service": name, "job": key, "outcome": "accepted" if pick == expected else "failed", "version": version}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="*", help="qa.json or draft.json from measured runs")
    parser.add_argument("--profile", help="Run the questions on the services allowed by this profile. May incur charges.")
    parser.add_argument("--output", type=Path, default=job_report.BENCHMARK)
    args = parser.parse_args()
    if args.reports:
        records = [r for path in args.reports for r in json.loads(path.read_text())["ai_jobs"]]
        source = "run reports"
    else:
        with tempfile.TemporaryDirectory() as folder:
            ctx = Ctx(Path(folder), Path(folder), load(args.profile or "talking-head"))
            write_artifact(ctx.w("sentences.json"), "sentences", [])
            with disclosure.bound(ctx):
                records = list(trials(ctx, args.profile is None))
        source = "editing questions/1" if args.profile else "offline scoring controls only, no live services"
    result = roles.benchmark(records)
    if not result["order"]:
        parser.error("No measured jobs. Enable routing and check the available services.")
    result["source"] = source
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["order"], indent=2))


if __name__ == "__main__":
    main()
