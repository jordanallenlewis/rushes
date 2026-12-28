"""Ordinary requests recorded on main (7915550b6). Studio checks the same About examples in start.test.ts."""

import json
from pathlib import Path

from rushes import directions, edit_log, feedback, notes, style_notes
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.serve import start

from .test_feedback import _synthetic_run
from .test_style_notes import _Model


def _answers(ctx, pack, text):
    profile = ctx.profile
    parsed = directions.parse_to_run(ctx, profile, text, at=0.2)
    note = {"t": 0.2, "text": text}
    applied = feedback.apply(pack, {"notes": [note]}, {}, base=profile.get)
    style = style_notes.propose(profile, text)
    return {
        "intent": notes.intent(text),
        "note": {k: v for k, v in applied["edits"].items() if k != "schema"},
        "direction": [c.get("profile") or c["decision"] for c in parsed["changes"]],
        "refused": bool(parsed.get("refused")),
        "style": {r["key"]: r["proposed"] for r in style["rows"]},
    }


def test_ordinary_requests(tmp_path):
    take, run, pack = _synthetic_run(tmp_path)
    ctx = Ctx(take, run, load("talking-head"))
    table = json.loads((Path(__file__).parent / "fixtures/ordinary_requests.json").read_text(encoding="utf-8"))
    for row in table:
        text = row["text"]
        assert _answers(ctx, pack, text) == row["readers"], text
        start.save(tmp_path, {"about": text, "likely": ["length", "shape"], "length": 20, "shape": "upright"})
        start.apply(tmp_path, ctx.profile)
        saved = edit_log.snapshot(tmp_path)
        assert saved["brief"] == text and saved["profile/cut.target_s"] == 20 and saved["profile/render.height"] == 1920


def test_independent_model_proposal_survives_a_caption_note(tmp_path):
    _, _, pack = _synthetic_run(tmp_path)
    cut = {"id": pack["cuts"][0]["id"], "action": "reject"}
    model = _Model({"decisions": [cut], "profile": {"cut.max_pause": 0.2}})
    texts = ["Omit the opening sentence", "Correct the spelling in the subtitles"]
    batch = {"notes": [{"t": 0.2, "text": text, "near": []} for text in texts]}
    decisions, values, warnings = feedback.propose(model, pack, batch, load("talking-head"))
    assert decisions == [{**cut, "proposed": True}] and values == {"cut.max_pause": 0.2} and not warnings
