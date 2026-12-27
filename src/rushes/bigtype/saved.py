"""What later steps read of the large words: ``work/type.json``, without the step that wrote it. So a change to that
step or to the camera planner does not make captions, cards and the final render anew where large type is off.

Invariants:
- Test: tests/test_moves_consumers.py::test_stages_after_the_moves_do_not_key_on_the_planner
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..artifacts import read_artifact

if TYPE_CHECKING:
    from ..pipeline import Ctx


def is_on(profile: Any) -> bool:
    return str((profile.get("graphics.type") or {}).get("where", "off")) != "off"


def load(ctx: Ctx, *, captions: bool = False) -> dict | None:
    """work/type.json when it shows something in this profile, else None."""
    f = ctx.w("type.json")
    if not is_on(ctx.profile) or "spokentype" in (ctx.profile.get("stages.skip") or []) or not f.exists():
        return None
    doc = read_artifact(f, "type")
    return doc if doc.get("groups") or captions and any(s.get("caption") for s in doc["skipped"]) else None
