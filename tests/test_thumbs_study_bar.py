"""The judge bar (#305, first slice): how often our judged best beats study thumbnails with a similar layout."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from rushes.thumbs.judge import STUDY_BAR, study_bar

from .test_thumbs_judge import _card

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "thumb_study_bar.py"


def _study(tmp_path, strengths, layout="subject"):
    items = []
    for index, strong in enumerate(strengths):
        weak = {} if strong else {"smile": 0.0, "level": 40, "spread": 10, "text_px": 5.0, "contrast": 2.0, "saliency": 0.2}
        items.append({**_card(tmp_path, f"study-{index}", **weak), "layout": layout, "id": f"study-{index}"})
    return items


def test_the_rate_counts_only_study_items_with_the_same_layout(tmp_path):
    ours = [{**_card(tmp_path, "ours", smile=0.5, text_px=9.0, saliency=0.4), "layout": "subject"}]
    study = _study(tmp_path, [True, False, False]) + _study(tmp_path, [True], layout="scene")
    result = study_bar(ours, study)
    assert len(result["meetings"]) == 3
    assert result["wins"] == 2 and result["rate"] == round(2 / 3, 4)
    assert result["passes"] and result["bar"] == STUDY_BAR


def test_under_the_bar_or_no_meeting_does_not_pass(tmp_path):
    ours = [{**_card(tmp_path, "ours", smile=0.1, text_px=6.0, saliency=0.25), "layout": "subject"}]
    assert not study_bar(ours, _study(tmp_path, [True, True, True]))["passes"]
    empty = study_bar(ours, _study(tmp_path, [False], layout="scene"))
    assert empty["rate"] is None and not empty["passes"]


def test_the_script_reads_runs_and_records_the_measurement(tmp_path):
    spec = importlib.util.spec_from_file_location("thumb_study_bar", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    best = {**_card(tmp_path, "ours", smile=0.5, text_px=9.0, saliency=0.4), "layout": "subject", "judged_best": True}
    other = {**_card(tmp_path, "other"), "layout": "subject", "judged_best": False}
    run = tmp_path / "thumbnails.json"
    run.write_text(json.dumps({"items": [other, best]}))
    study = tmp_path / "cards.json"
    study.write_text(json.dumps({"items": _study(tmp_path, [True, False])}))
    record = tmp_path / "bar.json"
    assert module.main([str(study), str(run), "--record", str(record)]) == 0
    measured = json.loads(record.read_text())
    assert measured["rate"] == 0.5 and [m["ours"] for m in measured["meetings"]] == ["ours.jpg", "ours.jpg"]
    assert module.main([str(study), str(run), "--bar", "0.9"]) == 1
