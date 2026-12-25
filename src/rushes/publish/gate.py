"""What publish may ship (ADR 0007, DESIGN 10.15): only a master whose gates ran after it was rendered, and passed.

Invariants:
- What was made again after the video, or failed since, is not in it. Test: tests/test_cut_first.py::test_a_video_older_than_its_steps_is_not_published
- While a step waits for its person the video on disk is not of this edit, so it is not published. Test: tests/test_cut_first.py::test_a_video_from_before_the_question_is_not_published
"""

from __future__ import annotations

from pathlib import Path

from ..contract import RushesError
from ..util import jload


def check_publishable(outdir: Path) -> None:
    """Raise ``gate_failed`` unless out/qa.json passed AND state.json shows render then qa both done, qa after render, and
    no step waits for its person (a sign-off or the storyboard), and every step the video was made from still has the
    result it had then (``made_with`` of the render; a video of a version that did not note it has none).

    A missing qa.json is ``usage`` (the run never got that far). Render deletes qa.json when it starts and writes a
    failing one when a render gate fails, so an older passing verdict can never stand for a newer master."""
    qa_p = Path(outdir) / "out" / "qa.json"
    if not qa_p.exists():
        raise RushesError(
            "usage",
            "publish needs a passed run (out/qa.json pass); run `rushes run` first",
            fix="rushes run <take> with the same profile",
        )
    from ..pipeline import result_key  # noqa: PLC0415

    qa = jload(qa_p)
    st_p = Path(outdir) / "state.json"
    stages = jload(st_p).get("stages", {}) if st_p.exists() else {}
    r, q = stages.get("render", {}), stages.get("qa", {})
    held = next(((n, s) for n, s in stages.items() if s.get("status") == "held"), None)
    why, fix = "", "re-run `rushes run` until render and qa pass, then publish"
    if held:
        asks = held[1].get("waits_for")
        what = "the storyboard" if asks == "storyboard" else f"the sign-off of the {asks}" if asks else "an answer"
        why = f"{held[0]} waits for {what}, so the video on disk is not of the edit as it is now"
        fix = "answer it, then `rushes run` until render and qa pass, then publish"
    elif qa.get("pass") is not True:
        why = f"the master failed its QA gates {qa.get('failed') or []}"
    elif r.get("status") != "done" or q.get("status") != "done":
        why = f"render is {r.get('status', 'not run')} and qa is {q.get('status', 'not run')} (both must be done)"
    elif not isinstance(made := r.get("made_with", {}), dict):
        why = "the record of what the master was made from is damaged"
    elif changed := [n for n, key in made.items() if result_key(stages.get(n)) != key]:
        why = f"{', '.join(changed)} changed or failed after the master was rendered"
    elif str(q.get("at", "")) < str(r.get("at", "")):
        why = "qa ran before the latest render: the master on disk was never gated"
    if why:
        raise RushesError(
            "gate_failed",
            f"publish refused: {why} (out/qa.json, state.json)",
            stage="qa",
            file="out/qa.json",
            fix=fix,
        )
