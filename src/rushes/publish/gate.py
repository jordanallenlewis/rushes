"""What publish may ship (ADR 0007, DESIGN 10.15): only a master whose gates ran after it was rendered, and passed."""

from __future__ import annotations

from pathlib import Path

from ..contract import RushesError
from ..util import jload


def check_publishable(outdir: Path, video=None, command: str = "", short: bool = False) -> None:
    """Raise ``gate_failed`` unless out/qa.json passed AND state.json shows render then qa both done, qa after render.

    A missing qa.json is ``usage`` (the run never got that far). Render deletes qa.json when it starts and writes a
    failing one when a render gate fails, so an older passing verdict can never stand for a newer master.

    ``video``: the run (`pipeline.Ctx`) whose finished video goes up with its title, description, chapters, captions and thumbnails. They must be
    made from the edit the video was made from (``in_step.outdated``); ``command`` is the `rushes run` of this project.
    ``short``: a Short is to go, which brings its own words: then the Shorts have to be finished and belong to that video
    (``shorts_in_step.outdated``)."""
    qa_p = Path(outdir) / "out" / "qa.json"
    if not qa_p.exists():
        raise RushesError(
            "usage",
            "publish needs a passed run (out/qa.json pass); run `rushes run` first",
            fix="rushes run <take> with the same profile",
        )
    st_p = Path(outdir) / "state.json"
    try:
        about = qa_p
        qa = jload(qa_p)
        failed = [str(x) for x in qa.get("failed") or []]
        about = st_p
        stages = jload(st_p).get("stages", {}) if st_p.exists() else {}
        r, q = ({k: (stages.get(n) or {}).get(k) for k in ("status", "at")} for n in ("render", "qa"))
    except (ValueError, AttributeError, TypeError, RecursionError):
        from .in_step import typed  # noqa: PLC0415

        again, delete = command or "`rushes run`", f"delete {typed([str(about)])}"
        raise RushesError(
            "gate_failed",
            f"publish refused: {about.name} is damaged, so nothing says that the video passed its check. To put it right: {delete}, then {again}",
            stage="qa",
            file=str(about.relative_to(outdir).as_posix()),
            fix=f"{delete}, then {again}",
        ) from None
    why = ""
    if qa.get("pass") is not True:
        why = f"the master failed its QA gates {failed}"
    elif r["status"] != "done" or q["status"] != "done":
        why = f"render is {r['status'] or 'not run'} and qa is {q['status'] or 'not run'} (both must be done)"
    elif str(q["at"] or "") < str(r["at"] or ""):
        why = "qa ran before the latest render: the master on disk was never gated"
    elif short and video is None and (s := stages.get("shorts", {}).get("status", "not run")) not in ("done", "skipped"):
        why = f"the Shorts were not finished (the step shorts is {s}), so what they show and whom they credit is not sure"
    if not why and video is not None and short:
        from .shorts_in_step import check  # noqa: PLC0415

        check(video, command)
    elif not why and video is not None:
        from .in_step import outdated  # noqa: PLC0415

        if old := outdated(video, command):
            raise RushesError(
                "gate_failed",
                f"publish refused: {old['why']}. To bring them up to date: {old['fix']}",  # a terminal shows the message only
                stage="package",
                file="out/meta.json",
                fix=old["fix"],
            )
    if why:
        raise RushesError(
            "gate_failed",
            f"publish refused: {why} (out/qa.json, state.json)",
            stage="qa",
            file="out/qa.json",
            fix="re-run `rushes run` until render and qa pass" + (" and the Shorts are done" if short else "") + ", then publish",
        )
