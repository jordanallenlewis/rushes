"""What publish may ship (ADR 0007, DESIGN 10.15): only a master whose gates ran after it was rendered, and passed."""

from __future__ import annotations

from pathlib import Path

from ..contract import RushesError
from ..util import jload


def check_publishable(outdir: Path, short: bool = False) -> None:
    """Raise ``gate_failed`` unless out/qa.json passed AND state.json shows render then qa both done, qa after render.

    A missing qa.json is ``usage`` (the run never got that far). Render deletes qa.json when it starts and writes a
    failing one when a render gate fails, so an older passing verdict can never stand for a newer master.
    ``short``: a Short is to go, so the Shorts have to be finished as well."""
    qa_p = Path(outdir) / "out" / "qa.json"
    if not qa_p.exists():
        raise RushesError(
            "usage",
            "publish needs a passed run (out/qa.json pass); run `rushes run` first",
            fix="rushes run <take> with the same profile",
        )
    qa = jload(qa_p)
    st_p = Path(outdir) / "state.json"
    stages = jload(st_p).get("stages", {}) if st_p.exists() else {}
    r, q = stages.get("render", {}), stages.get("qa", {})
    why = ""
    if qa.get("pass") is not True:
        why = f"the master failed its QA gates {qa.get('failed') or []}"
    elif r.get("status") != "done" or q.get("status") != "done":
        why = f"render is {r.get('status', 'not run')} and qa is {q.get('status', 'not run')} (both must be done)"
    elif str(q.get("at", "")) < str(r.get("at", "")):
        why = "qa ran before the latest render: the master on disk was never gated"
    elif short and (s := stages.get("shorts", {}).get("status", "not run")) not in ("done", "skipped"):
        why = f"the Shorts were not finished (the step shorts is {s}), so what they show and whom they credit is not sure"
    if why:
        raise RushesError(
            "gate_failed",
            f"publish refused: {why} (out/qa.json, state.json)",
            stage="qa",
            file="out/qa.json",
            fix="re-run `rushes run` until render and qa pass" + (" and the Shorts are done" if short else "") + ", then publish",
        )
