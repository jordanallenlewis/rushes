"""scripts/gen_todo.py: ordering, markers and summaries of the generated to-do list (no network)."""

import importlib.util
import io
import urllib.error
from pathlib import Path

import pytest

from .clock import sleep_here

_spec = importlib.util.spec_from_file_location("gen_todo", Path(__file__).resolve().parent.parent / "scripts" / "gen_todo.py")
gen_todo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen_todo)


def item(n, title, pri=None, ms=None, labels=(), body="", pr=False):
    names = list(labels) + ([f"priority: {pri}"] if pri else [])
    d = {"number": n, "title": title, "labels": [{"name": x} for x in names], "body": body}
    d["milestone"] = {"title": ms} if ms else None
    if pr:
        d["pull_request"] = {}
    return d


def test_order_is_priority_then_milestone_then_number():
    items = [
        item(5, "late", "P1", "0.4: Steer"),
        item(9, "first", "P1", "0.3: Finish"),
        item(2, "p0", "P0", "1.0: Launch"),
        item(7, "same", "P1", "0.3: Finish"),
        item(1, "none", "P1"),
        item(3, "unlabelled"),
    ]
    assert [i["number"] for i in sorted(items, key=gen_todo.sort_key)] == [2, 7, 9, 5, 1, 3]


def test_render_marks_in_progress_and_summarises():
    body = "**What users see.** Renders hang on macOS. More detail follows.\n\n- [ ] later"
    text = gen_todo.render(
        [
            item(11, "Hang", "P1", "0.3: Finish", ["bug", "status: in progress", "size: S"], body),
            item(12, "Docs", "P3", None),
            item(40, "A PR", pr=True),
        ],
        "o/r",
    )
    assert text.index("## P1") < text.index("#11") < text.index("## P3")
    assert "in progress, do not start" in text
    assert "size S" in text and "bug" in text
    assert "Renders hang on macOS." in text and "More detail" not in text
    assert "/pulls)" in text and "pull/40" not in text  # a live link: a snapshot goes stale within hours
    live = gen_todo.render([item(40, "A PR", pr=True)], "o/r", live=True)
    assert "pull/40) A PR" in live and "/pulls)" not in live  # printed now, so the list is current
    assert "_Nothing open._" in text  # P0 and P2 are empty


def test_summary_is_truncated():
    s = gen_todo.summary(item(1, "t", body="word " * 100))
    assert len(s) <= gen_todo.SUMMARY_MAX and s.endswith("…")


def test_a_busy_github_is_asked_again_but_a_write_is_not_repeated(monkeypatch):
    calls, waits = [], []

    def answer(req, timeout):
        calls.append(req.method)
        if len(calls) < 3:
            raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, None)
        return io.BytesIO(b"[1]")

    monkeypatch.setattr(gen_todo.urllib.request, "urlopen", answer)
    sleep_here(monkeypatch, waits.append)
    assert gen_todo.api("/x", None) == [1]
    assert (len(calls), waits) == (3, [2, 5])
    calls.clear()
    with pytest.raises(urllib.error.HTTPError):
        gen_todo.api("/x", None, method="PATCH", body={})
    assert calls == ["PATCH"]
