"""Apply says where the re-run starts (#454): the earliest stage the applied edits touch, for a reject or a restore as
much as for a change, so the studio and the CLI re-run and the picture changes."""

from __future__ import annotations

import json

import pytest

from rushes import feedback as fb
from rushes.artifacts import _schema

from .test_feedback import _cli, _doc, _synthetic_run


@pytest.mark.parametrize(
    ("changes", "stage"),
    [
        ([{"path": "graphics", "op": "set", "value": {"kind": "link-card", "t": 2.0, "hide": True}}], "graphics"),
        ([{"path": "keep", "op": "add", "value": [3]}, {"path": "cut", "op": "remove", "value": [3]}], "cut"),
        ([{"path": "broll", "op": "set", "value": {}}], "broll"),
        ([{"path": "captions", "op": "set", "value": {}}, {"path": "moves", "op": "set", "value": {}}], "moves"),
        ([{"path": "chapters", "op": "remove", "value": {"id": 1}}], "plan"),
        ([{"path": "profile.sound.music", "op": "set", "value": "none"}], "audio"),
        ([{"path": "profile.sound.sfx_mute", "op": "set", "value": ["sfx:1"]}], "sfx"),
        ([{"path": "profile.captions.position", "op": "set", "value": 0.2}, {"path": "keep_trims", "op": "add"}], "cut"),
        ([], None),
    ],
)
def test_rerun_from_is_the_earliest_stage_the_changes_touch(changes, stage):
    assert fb.rerun_from(changes) == stage


def test_every_edits_section_has_a_stage():
    from rushes.pipeline import STAGE_NAMES

    sections = set(_schema("edits")["properties"]) - {"schema", "profile"}
    assert sections <= set(fb.EDIT_STAGE)
    assert set(fb.EDIT_STAGE.values()) <= set(STAGE_NAMES)


@pytest.mark.parametrize("kind", ["graphics", "cuts", "removed"])
def test_apply_after_a_reject_or_restore_names_the_rerun(tmp_path, capsys, kind):
    take, run, p = _synthetic_run(tmp_path)
    if not p[kind]:
        pytest.skip(f"the fixed take has no {kind}")
    e = p[kind][0]
    (take / "feedback.json").write_text(json.dumps(_doc({"id": e["id"], "action": "reject", "rev": e["rev"]})))
    rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run))
    d = env["data"]
    want = {"graphics": "graphics", "cuts": "cut", "removed": "cut"}[kind]
    assert rc == 0 and d["edits_changed"] and d["rerun_from"] == want
    # no --from: it only narrows the stages, so an earlier stage an earlier Apply left out of date would be skipped;
    # without it the cache re-runs every stage that is out of date
    assert d["next"].startswith("rushes run ") and "--from" not in d["next"]
    rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run))  # nothing new: no re-run
    assert env["data"]["rerun_from"] is None and env["data"]["next"] is None
