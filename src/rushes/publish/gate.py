"""What publish may ship (ADR 0007, DESIGN 10.15): only a master whose gates ran after it was rendered, and passed.

Invariants:
- What was made again after the video, or failed since, is not in it. Test: tests/test_cut_first.py::test_a_video_older_than_its_steps_is_not_published
- A video from before a change that waits for its person is not published. Test: tests/test_cut_first.py::test_a_video_from_before_the_question_is_not_published
- A video made around a step of another edit is not published. Test: tests/test_cut_first.py::test_a_video_made_around_steps_that_do_not_fit_is_not_published
- The check counts for the video it looked at, whenever that was put in place. Test: tests/test_cut_first.py::test_the_video_of_an_edit_that_came_back_stays_checked
- A damaged record is a refusal in words. Test: tests/test_cut_first.py::test_a_damaged_record_is_said_in_words
- Nothing else that waits, failed or was signed holds it back. Test: tests/test_cut_first.py::test_only_what_the_video_was_made_from_holds_it_back
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..contract import RushesError
from ..util import jload


def _record(p: Path) -> dict[str, Any] | None:
    """A record of the run; None when nobody can read it, or it has not the shape of one."""
    try:
        doc = jload(p)
    except (OSError, ValueError, RecursionError):
        return None
    stages = doc.get("stages", {}) if isinstance(doc, dict) else None
    row = lambda r: isinstance(r, dict) and isinstance(r.get("before") or {}, dict)  # noqa: E731
    return doc if isinstance(stages, dict) and all(map(row, stages.values())) else None


def _looked_at(qa: dict[str, Any], render: dict[str, Any]) -> bool:
    """Whether the check looked at the video of this ``render``: at what a render of this key wrote (its ``inputs``). An
    earlier video that is brought back is put in place later than its check was made, and is still the one it was. Where
    the record does not say it, the times do."""
    inputs = qa.get("inputs")
    read = [str(fp).partition(":render:")[2] for fp in inputs.values()] if isinstance(inputs, dict) else []
    if any(read):
        return {k for k in read if k} == {str(render.get("key"))}
    return str(qa.get("at", "")) >= str(render.get("at", ""))


def check_publishable(outdir: Path) -> None:
    """Raise ``gate_failed`` unless out/qa.json passed AND state.json shows render and qa both done, qa of this very
    render (``_looked_at``), and every step the video was made from still has the result it had then (``made_with`` of the
    render, None for a step that did not fit the edit then; a video of a version that did not note it has none). A step that waits for its person (a sign-off or the storyboard) counts by what it had
    made, as long as that still stands (``pipeline.standing_record``); steps after the video do not count at all.

    A missing qa.json is ``usage`` (the run never got that far). Render deletes qa.json when it starts and writes a
    failing one when a render gate fails, so an older passing verdict can never stand for a newer master."""
    qa_p = Path(outdir) / "out" / "qa.json"
    if not qa_p.exists():
        raise RushesError(
            "usage",
            "publish needs a passed run (out/qa.json pass); run `rushes run` first",
            fix="rushes run <take> with the same profile",
        )
    from ..pipeline import changed_since, finished_record, result_key, standing_record  # noqa: PLC0415

    qa, st_p = _record(qa_p), Path(outdir) / "state.json"
    state = _record(st_p) if st_p.exists() else {}
    if qa is None or state is None:
        name = "out/qa.json" if qa is None else "state.json"
        raise RushesError(
            "gate_failed",
            f"publish refused: {name} is damaged, so nobody can say that this video was checked",
            stage="qa",
            file=name,
            fix="run `rushes run` until render and qa pass (it makes the record anew), then publish",
        )
    stages = state.get("stages", {})
    r, q = standing_record(stages.get("render")), finished_record(stages.get("qa")) or stages.get("qa", {})
    noted = isinstance(r.get("made_with", {}), dict)
    changed = changed_since(stages, r) if noted else []
    held = next((n for n in ("render", *changed) if standing_record(stages.get(n)).get("status") == "held"), None)
    why, fix = "", "re-run `rushes run` until render and qa pass, then publish"
    if held:
        asks = stages[held].get("waits_for")
        what = "the storyboard" if asks == "storyboard" else f"the sign-off of the {asks}" if asks else "an answer"
        why = f"the edit changed after the master was rendered, and {held} waits to be made again: the run stopped for {what}"
        fix = "answer it if you did not yet, then `rushes run` until render and qa pass, then publish"
    elif qa.get("pass") is not True:
        why = f"the master failed its QA gates {qa.get('failed') or []}"
    elif r.get("status") != "done" or q.get("status") != "done":
        why = f"render is {r.get('status', 'not run')} and qa is {q.get('status', 'not run')} (both must be done)"
    elif not noted:
        why = "the record of what the master was made from is damaged"
    elif old := [n for n in changed if r["made_with"][n] is None and result_key(standing_record(stages.get(n)))]:
        why = f"the master was made with older results of {', '.join(old)}"
        fix = "run `rushes run` without --from or --only until render and qa pass, then publish"
    elif changed:
        why = f"{', '.join(changed)} changed or failed after the master was rendered"
    elif state.get("unsure"):
        why = "the edit changed after the master was rendered, and not every step before it was looked at again"
    elif not _looked_at(q, r):
        why = "qa ran before the latest render: the master on disk was never gated"
    if why:
        raise RushesError(
            "gate_failed",
            f"publish refused: {why} (out/qa.json, state.json)",
            stage="qa",
            file="out/qa.json",
            fix=fix,
        )
