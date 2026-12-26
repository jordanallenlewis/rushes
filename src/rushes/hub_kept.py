"""What this computer remembers of shared styles for the person: the ones they saved, and the ones they tried.

It is private: a file beside the settings, sent to nobody. A saved style is its card as it was last seen, so the list is
there without the internet. Another hub has its own part.

Invariants:
- Saving asks nobody and sends nothing. Test: tests/test_serve_hub.py::test_saved_styles_are_here_without_the_site
- A damaged file is an empty list, never an error. Test: tests/test_hub_client.py::test_a_damaged_list_of_saved_styles_is_empty
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import hub, settings
from .contract import RushesError

MOST = 500  # saved styles, and tried ones


def _file() -> Path:
    return settings.path().with_name("hub-kept.json")


def _part(doc: Any, what: str) -> dict[str, dict[str, Any]]:
    """``saved`` or ``tried`` of the hub that is asked now, and only what has the shape of it."""
    here = doc.get(hub.address()) if isinstance(doc, dict) else None
    rows = here.get(what) if isinstance(here, dict) else None
    return {k: v for k, v in rows.items() if hub.good_id(k) and isinstance(v, dict)} if isinstance(rows, dict) else {}


def _read() -> Any:
    from .lan import _read_json  # noqa: PLC0415

    return _read_json(_file())


def _note(what: str, ref: str, row: dict[str, Any] | None) -> None:
    """Write one row, or take it out. The last one written is the last one in the file."""
    try:
        _write(what, ref, row)
    except OSError as e:
        raise RushesError("usage", f"it could not be written down here ({e.strerror})", fix=f"look at {_file().name}") from None


def _write(what: str, ref: str, row: dict[str, Any] | None) -> None:
    from .lan import _write_private, locked, read_doc  # noqa: PLC0415

    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    with locked(f):
        doc = read_doc(f)
        here = doc.get(hub.address())
        rows = {k: v for k, v in _part(doc, what).items() if k != ref}
        if row is not None:
            if len(rows) >= MOST:
                if what == "saved":
                    raise RushesError("usage", f"you have saved {MOST} styles already", fix="take one out first")
                rows.pop(next(iter(rows)))
            rows[ref] = row
        doc[hub.address()] = (here if isinstance(here, dict) else {}) | {what: rows}
        _write_private(f, (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode())


def saved() -> list[dict[str, Any]]:
    """The cards, the last one saved first. Cleaned again, since anybody can write a file: a card stands under its name."""
    rows = _part(_read(), "saved").items()
    return [c for ref, v in reversed(list(rows)) if (c := hub.kept_card(v.get("card"))) and c["id"] == ref]


def save(card: dict[str, Any]) -> None:
    _note("saved", card["id"], {"card": card})


def unsave(ref: str) -> None:
    _note("saved", ref, None)


def tried(ref: str) -> int:
    """The version of a style that was tried here, 0 for none."""
    v = _part(_read(), "tried").get(ref, {}).get("version")
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def note_tried(ref: str, version: int) -> None:
    _note("tried", ref, {"version": version})
