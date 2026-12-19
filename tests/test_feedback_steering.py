"""Steering a take from the Review screen more than once: drag, Apply, re-run, then drag again and save (#602)."""

from __future__ import annotations

import pytest

from rushes import feedback as fb
from rushes.artifacts import read_artifact, write_artifact
from rushes.contract import RushesError

from .test_feedback_edges import _pack


def _run(tmp_path):
    take = tmp_path / "take"
    run = take / "_rushes" / "talking-head"
    (run / "work" / "draft").mkdir(parents=True)
    return take, run


def _write_pack(run, p):
    write_artifact(
        run / "work" / "draft" / "review.json", "review_pack", {k: v for k, v in p.items() if k not in ("path", "summary")}
    )


def test_save_skips_an_entry_the_applied_log_holds_after_the_re_run_renamed_its_piece(tmp_path):
    take, run = _run(tmp_path)
    before = _pack()
    piece = before["cuts"][1]
    first = {"id": piece["id"], "rev": piece["rev"], "action": "change", "edges": {"src1": 6.2}}
    rec = {"entry": fb.entry_fp(first), "id": first["id"], "action": "change", "rev": piece["rev"], "section": "cuts"}
    write_artifact(run / fb.LOG_FILE, "feedback_log", {"applied": [{**rec, "changes": [], "at": "2026-12-19T00:00:00Z"}]})
    after = _pack(kept=(0, 2))  # the re-run cut sentence 3: the piece has a new id
    _write_pack(run, after)
    again = after["cuts"][1]
    back = {"id": again["id"], "rev": again["rev"], "action": "change", "edges": {"src1": 8.0}}
    doc = {"schema": "rushes.feedback/1", "decisions": [first, back], "notes": []}
    fb.save(take, run, doc, None)
    assert read_artifact(take / "feedback.json", "feedback")["decisions"] == [first, back]


def test_save_still_refuses_an_unknown_id_that_was_never_applied(tmp_path):
    take, run = _run(tmp_path)
    _write_pack(run, _pack(kept=(0, 2)))
    doc = {"schema": "rushes.feedback/1", "decisions": [{"id": "cut:0123456789", "action": "reject"}], "notes": []}
    with pytest.raises(RushesError, match="unknown decision id"):
        fb.save(take, run, doc, None)
