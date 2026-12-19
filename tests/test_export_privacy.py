"""Editable-timeline exports (out/timeline.otio, out/timeline.edl) point at the original media: they are written only
for a validated EDL, and refused while the project is restricted (a scan drop or a redaction) until sanitised media
exists."""

from __future__ import annotations

import json

import pytest

from rushes.pipeline import StageFailed
from rushes.stages import cut as cut_mod
from rushes.stages import scan as scan_mod

from .test_edges import TAKE, VOICE, _cut_ctx

EXPORTS = ("timeline.otio", "timeline.edl")


def _exports(ctx) -> list[str]:
    return [n for n in EXPORTS if ctx.o(n).exists()]


def test_an_unrestricted_validated_cut_exports(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    cut_mod.build_edl(ctx)
    assert _exports(ctx)


def test_a_rejected_edl_leaves_no_export(tmp_path, monkeypatch):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    cut_mod.build_edl(ctx)
    assert _exports(ctx)  # an earlier run's export
    monkeypatch.setattr(cut_mod, "validate", lambda *a, **k: (["forced rejection"], []))
    with pytest.raises(StageFailed):
        cut_mod.build_edl(ctx)
    assert _exports(ctx) == []


def test_a_project_with_a_redaction_refuses_export(tmp_path):
    box = {"rush": "main", "t0": 2.0, "t1": 3.0, "x": 0, "y": 0, "w": 0.5, "h": 0.5}
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0, edits={"redact": [box]})
    edl = cut_mod.build_edl(ctx)
    assert _exports(ctx) == []
    assert any("export" in w and "restricted" in w for w in edl["warnings"])


def test_a_scan_drop_removes_the_export_and_a_later_cut_refuses_it(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    cut_mod.build_edl(ctx)
    assert _exports(ctx)
    ctx.profile.values.update({"scan.enabled": True, "scan.on_hit": "cut", "scan.words": ["second"]})
    ctx.profile.values.update({"scan.secrets": False, "scan.pii": False, "scan.ocr": False})
    scan_mod.scan(ctx)
    assert _exports(ctx) == []
    cut_mod.build_edl(ctx)
    assert _exports(ctx) == []
    (tmp_path / "edits.json").write_text(json.dumps({}))
    ctx.profile.values["scan.words"] = []
    scan_mod.scan(ctx)  # nothing dropped any more: the scan rebuilds the cut, which exports again
    assert _exports(ctx)
