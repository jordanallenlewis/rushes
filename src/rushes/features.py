"""The run's "features used" summary (out/features.json): which tools fired and how often, read from the run's own
artifacts, never from the profile, so it says what the video really got.

``collect(outdir)`` reads the work/ and out/ artifacts and returns the summary (``rushes.features/1``); it is
deterministic (same artifacts, same summary) and never fails on a missing or unreadable artifact (that feature counts
as unused). ``missing(summary, expected)`` checks a profile's ``qa.expect_features`` against it: a name is a section
(``"broll"``, ``"music"``) or a dotted path into it (``"moves.push-in"``, ``"graphics.lower-third"``,
``"picture.bokeh"``); it counts as used when its value is a positive count, true, a non-empty name, or a section with
any used entry. The qa stage checks the features made before it (a warn-only ``expect_features`` gate and a notice
event per missing feature); the pipeline writes the full summary, including the stages after qa (thumbnails, shorts,
titles), at the end of every completed run, cached runs included.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .artifacts import write_artifact
from .cache import read_text_shared

SCHEMA = "rushes.features/1"
KEY = "qa.expect_features"
# sections made by stages that run after qa: qa cannot see them (ADR 0020), the run end checks them
AFTER_QA_FILES = {"thumbnails": "out/thumbnails.json", "shorts": "out/shorts.json", "titles": "work/titles.json"}
AFTER_QA = frozenset(AFTER_QA_FILES)
SECTIONS = (
    *("moves", "dissolves", "broll", "cards", "graphics", "chapter_strip", "layout", "camoverlay", "music", "ambience"),
    *("sfx", "captions", "picture", "intro", "outro", "chapters", "thumbnails", "shorts", "titles"),
)


def _load(outdir: Path, rel: str, name: str) -> Any:
    """The artifact at ``outdir/rel`` as stored, or None when it is missing, unreadable or another artifact (that
    feature counts as unused). Not schema-validated: the summary reads a few fields and must never fail a run."""
    p = Path(outdir) / rel
    try:
        doc = json.loads(read_text_shared(p))
    except (OSError, ValueError):
        return None
    sid = doc.get("schema") if isinstance(doc, dict) else None
    if sid is not None and not str(sid).startswith(f"rushes.{name}/"):
        return None
    return doc


def _d(x: Any) -> dict:
    return x if isinstance(x, dict) else {}


def _l(x: Any) -> list:
    return x if isinstance(x, list) else []


def _counts(items: list, key: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for it in items:
        k = _d(it).get(key)
        if isinstance(k, str) and k:
            out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items()))


def _ran(doc: Any) -> bool:
    """A picture-layer stage (matte, skin, bokeh) processed at least one piece."""
    d = _d(doc)
    return not d.get("reason") and bool(d.get("pieces"))


def _music(audio: dict) -> dict:
    """The music bed: the soundscape's chosen track per section, or the profile's own file (audio.music)."""
    picks = [d for d in _l(_d(audio.get("sound")).get("decisions")) if _d(d).get("kind") == "music" and d.get("chosen")]
    if picks:
        body = next((d for d in picks if d.get("section") == "body"), picks[0])
        return {"bed": str(body["chosen"]), "where": [str(d.get("section") or "body") for d in picks]}
    own = _d(_d(audio.get("stages")).get("music"))
    if own.get("file"):
        return {"bed": Path(str(own["file"])).name, "where": ["all"]}
    return {"bed": None, "where": []}


def _ambience(audio: dict) -> str | None:
    for d in _l(_d(audio.get("sound")).get("decisions")):
        if _d(d).get("kind") == "ambience" and d.get("chosen"):
            return str(d["chosen"])
    return None


def _bookends(master: dict, edl: dict) -> tuple[bool, bool]:
    """Whether an intro and an outro clip were joined (master.json frame bookkeeping, less the held lead-in and tail)."""
    fps = float(edl.get("out_fps") or edl.get("fps") or 0)
    pad = round(float(edl.get("lead_pad_s") or 0) * fps)
    intro_n = int(master.get("intro_frames") or 0)
    after_hook = int(master.get("timeline_intro_frames") or 0)
    intro = bool(edl.get("intro")) or after_hook > 0 or intro_n > pad
    outro_n = int(master.get("bumper_frames") or 0) - int(master.get("tail_pad_frames") or 0) - intro_n - after_hook
    return intro, outro_n > 0


def collect(outdir: Path, *, after_qa: bool = True) -> dict:
    """The features summary of the run folder ``outdir`` (``rushes.features/1``, without the ``expect`` block).
    ``after_qa=False`` (the qa stage) leaves the sections made after qa at 0 and never reads their files."""
    w = lambda n: _d(_load(outdir, f"work/{n}.json", n))  # noqa: E731
    moves, broll, graphics, cards, layout = w("moves"), w("broll"), w("graphics"), w("cards"), w("layout")
    cam, audio, sfx, captions, picture, edl = w("camoverlay"), w("audio"), w("sfx"), w("captions"), w("picture"), w("edl")
    master = _d(_load(outdir, "out/master.json", "master"))
    strip = _d(_load(outdir, "work/overlays/chapterstrip.json", "overlays"))
    spans = _l(broll.get("spans"))
    cues = _l(captions.get("cues"))
    timeline = [s for s in _l(layout.get("timeline")) if _d(s).get("layout") == "screen"]
    pre = [str(f) for f in _l(picture.get("pre"))]
    intro, outro = _bookends(master, edl)
    cap_mode = str(captions.get("mode") or ("running" if cues else "off"))
    choices = [r for r in _l(graphics.get("plugins")) if isinstance(r, dict)]
    if choices and after_qa:
        checked = _l(_d(_d(_load(outdir, "out/qa.json", "qa")).get("info")).get("plugin_choices"))
        if len(checked) == len(choices) and all(
            all(_d(result).get(k) == v for k, v in choice.items()) for result, choice in zip(checked, choices)
        ):
            choices = checked
    return {
        "schema": SCHEMA,
        "moves": _counts(_l(moves.get("moves")), "kind"),
        "dissolves": len(_l(moves.get("dissolves"))) + len(_l(cam.get("dissolves"))),
        "broll": {
            "inserts": len(spans),
            "footage": sum(1 for s in spans if _d(s).get("kind", "footage") == "footage"),
            "data": sum(1 for s in spans if _d(s).get("kind") == "data"),
        },
        "cards": len(_l(cards.get("cards"))),
        "graphics": _counts(_l(graphics.get("cues")), "kind"),
        **({"plugin_choices": choices} if choices else {}),
        "chapter_strip": len(_l(strip.get("overlays"))),
        "layout": {"screen": len(timeline), "appearances": len(_l(layout.get("appearances")))},
        "camoverlay": len(_l(cam.get("overlays"))),
        "music": _music(audio),
        "ambience": _ambience(audio),
        "sfx": len(_l(sfx.get("events"))),
        "captions": {
            "mode": cap_mode,
            "cues": len(cues),
            "emphasis": sum(1 for c in cues if "accent_i" in _d(c) or _d(c).get("accents")),
            "burned": bool(master.get("captions_burned")),
        },
        "picture": {
            "matte": _ran(w("matte")),
            "skin": _ran(w("skin")),
            "bokeh": _ran(w("bokeh")),
            "grade": any(f.startswith(("lut3d=", "eq=")) for f in pre),
            "denoise": any(f.startswith("hqdn3d=") for f in pre),
            "pip": picture.get("layout") == "pip",
        },
        "intro": intro,
        "outro": outro,
        "chapters": len(_l(edl.get("chapters"))),
        **{k: _items(outdir, rel, k) if after_qa else 0 for k, rel in AFTER_QA_FILES.items()},
    }


def _items(outdir: Path, rel: str, name: str) -> int:
    return len(_l(_d(_load(outdir, rel, name)).get("items")))


def _used(v: Any) -> bool:
    if isinstance(v, dict):
        return any(_used(x) for x in v.values())
    if isinstance(v, list):
        return any(_used(x) for x in v)
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v > 0
    return bool(v)


def expected(value: Any) -> list[str]:
    """``qa.expect_features`` as a clean list of names (order kept, duplicates and blanks dropped)."""
    return list(dict.fromkeys(str(v).strip() for v in _l(value) if str(v).strip()))


def missing(summary: dict, names: list[str], *, sections: frozenset[str] | None = None) -> list[str]:
    """The names in ``names`` the run did not use. ``sections``: only check names under these top-level sections."""
    out = []
    for name in names:
        head, *rest = name.split(".")
        if sections is not None and head not in sections:
            continue
        v: Any = summary.get(head)
        for part in rest:
            v = v.get(part) if isinstance(v, dict) else None
        if not _used(v):
            out.append(name)
    return out


def message(name: str) -> str:
    """The warning for one expected feature the run did not use."""
    head = name.split(".")[0]
    if head not in SECTIONS:
        return f"expected feature {name!r} is not a known feature ({KEY}; known: {', '.join(SECTIONS)})"
    return f"expected feature {name!r} was not used in this run ({KEY}); see out/features.json for what was"


def fix(name: str) -> str:
    return f"turn on what makes {name!r} in the profile, or remove {name!r} from {KEY}"


def write(outdir: Path, names: list[str], tools: list[dict] | None = None) -> dict:
    """Collect, check ``names`` (every section) and write out/features.json; return the document written. ``tools``:
    which tool did each job (``rushes.toolreport``)."""
    doc = collect(outdir)
    if tools is not None:
        doc["tools"] = tools
    if names:
        doc["expect"] = {"key": KEY, "expected": list(names), "missing": missing(doc, names)}
    write_artifact(Path(outdir) / "out" / "features.json", "features", doc)
    return doc
