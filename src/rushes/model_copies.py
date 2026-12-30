"""Preview and remove exactly one verified Rushes copy. Personal folders and Hub snapshots are read-only."""

from __future__ import annotations

from pathlib import Path

from . import model_choices, models, readiness, speech_model
from .cache import RunLock
from .contract import RushesError


def _busy() -> None:
    raise RushesError("locked", "Rushes may be using these files.", fix="Wait for the work to finish and try again.")


def _entry(m: model_choices.Model) -> dict:
    if m.job == "speech":
        from .versions import selected  # noqa: PLC0415

        if updated := selected("speech/" + m.model, listing=True):
            return {**updated[1], "_installed": str(updated[0])}
        return speech_model.entry(m.model)
    return models._entry(m.model, None)


def _files(entry: dict) -> list[Path]:
    from .engines.matte_birefnet import managed_conversions  # noqa: PLC0415

    if "_installed" in entry or models.status(entry) != "fetched":
        return []
    targets = models._files(entry)
    # The other registry name owns the same physical file. Neither tool may delete it independently.
    if entry["id"] in {"face-landmarker", "mediapipe-face-landmarker"}:
        return []
    paths = targets + [models._stamp(p) for p in targets] + managed_conversions(entry["id"])
    return paths if all(models._safe(p) and p.is_file() for p in paths) else []


def previews(installed: dict[str, str]) -> list[dict]:
    items = model_choices.catalogue()
    copies = []
    for mid in sorted(installed):
        uses = [m for m in items if m.model == mid and installed[mid] == m.revision]
        if not uses:
            continue
        m = uses[0]
        paths = _files(_entry(m))
        jobs = [model_choices.JOBS[x.job] for x in uses]
        if mid == "yunet":
            jobs.append("Check lip sync")
        if mid == "mediapipe-selfie-multiclass":
            jobs.append("Find skin and hands")
        copies.append(dict(model=mid, name=m.name, revision=m.revision, jobs=jobs, space=sum(p.stat().st_size for p in paths)))
    return copies


def remove(mid: str, revision: str, space: int) -> None:
    """All checks run again under the install locks. Deletion never changes a preference."""
    choice = next((m for m in model_choices.catalogue() if m.model == mid and m.revision == revision), None)
    if not choice or type(space) is not int or space <= 0:
        raise ValueError("Review the files again.")
    entry = _entry(choice)
    if any(mid in ids or entry["id"] in ids for ids in list(readiness._GOING.values())):
        _busy()
    with RunLock(models.models_dir()), models._one_at_a_time(entry["id"], _busy):
        paths = _files(entry)
        if not paths or space != sum(p.stat().st_size for p in paths):
            raise RushesError("usage", "These files have changed or are shared.", fix="Check the installed models again.")
        for p in reversed(paths):
            p.unlink()
