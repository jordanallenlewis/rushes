"""Offline checks for the roadmap refresh."""

from pathlib import Path
from urllib.error import URLError

import pytest


@pytest.fixture
def roadmap(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import gen_roadmap

    return gen_roadmap


def issue(number, title, state="open", labels=()):
    return {
        "number": number,
        "title": title,
        "html_url": f"https://github.com/o/r/issues/{number}",
        "state": state,
        "labels": [{"name": name} for name in labels],
    }


def test_versions_and_checklists(roadmap, monkeypatch):
    versions = ["1.0", "0.10", "0.4.1", "0.4", "0.3"]
    milestones = [
        {"number": n, "title": f"{v}: Release", "state": "closed" if v == "0.3" else "open"} for n, v in enumerate(versions, 1)
    ]
    milestones[2]["description"] = "Fix playback."
    labels = ["priority: P1", "status: in progress"]
    items = [
        issue(7, "Later", labels=["priority: P2"]),
        issue(5, "Fixed", "closed", labels),
        issue(6, "Review", labels=labels),
        issue(2, "Merged", "closed"),
        issue(4, "First", labels=["priority: P1"]),
        issue(1, "Unlabelled"),
        dict(issue(8, "Pull request"), pull_request={}),
        issue(9, "Priority queue (generated)"),
    ]

    def api(path, token):
        assert token == "test"
        assert path.endswith("&per_page=100&page=1")
        query = path.split("&per_page")[0]
        if query == "/repos/o/r/milestones?state=all":
            return milestones
        if query == "/repos/o/r/issues?state=open&milestone=none":
            return [issue(10, "Unassigned"), *items[-2:]]
        assert query.startswith("/repos/o/r/issues?state=all&milestone=")
        return items if query.endswith("=3") else []

    monkeypatch.setattr(roadmap, "api", api)
    text = roadmap.render("o/r", "test")
    assert [line for line in text.splitlines() if line.startswith("###")] == [
        "### 0.3: Release (shipped)",
        "### 0.4: Release",
        "### 0.4.1: Release",
        "### 0.10: Release",
        "### 1.0: Release",
        "### No milestone yet",
    ]
    assert "2 of 6 done\n\nFix playback.\n\n- [ ]" in text
    assert [line for line in text.splitlines() if line.startswith("- ")] == [
        "- [ ] [#4](https://github.com/o/r/issues/4) First (P1)",
        "- [ ] [#6](https://github.com/o/r/issues/6) Review (P1) (in progress)",
        "- [ ] [#7](https://github.com/o/r/issues/7) Later (P2)",
        "- [ ] [#1](https://github.com/o/r/issues/1) Unlabelled",
        "- [x] [#2](https://github.com/o/r/issues/2) Merged",
        "- [x] [#5](https://github.com/o/r/issues/5) Fixed",
        "- [ ] [#10](https://github.com/o/r/issues/10) Unassigned",
    ]


def test_pagination(roadmap, monkeypatch):
    items = [issue(n, "Work") for n in range(101)]
    pages = {f"/issues?state=all&per_page=100&page={n}": chunk for n, chunk in enumerate((items[:100], items[100:]), 1)}
    monkeypatch.setattr(roadmap, "api", lambda path, token: pages[path])
    assert roadmap.fetch_pages("/issues?state=all", None) == items


def test_preview_and_refresh_preserve_bytes(roadmap, monkeypatch, tmp_path, capsys):
    path = tmp_path / "roadmap.md"
    before = "Résumé  \r\n<!-- roadmap:start -->".encode()
    after = b"<!-- roadmap:end -->\r\nLater  "
    original = before + b"\r\nold\r\n" + after
    path.write_bytes(original)
    monkeypatch.setattr(roadmap, "api", lambda path, token: [])
    args = ["--repo", "o/r", "--out", str(path)]
    expected = before + b"\n\n### No milestone yet\n\n_Nothing open._\n\n" + after
    assert roadmap.main([*args, "--stdout"]) == 0
    assert capsys.readouterr().out.encode() == expected
    assert path.read_bytes() == original
    for _ in range(2):
        assert roadmap.main(args) == 0
        assert path.read_bytes() == expected


@pytest.mark.parametrize(
    "content", ["", "<!-- roadmap:start -->", "<!-- roadmap:end -->", "<!-- roadmap:end --><!-- roadmap:start -->"]
)
def test_bad_markers(roadmap, tmp_path, monkeypatch, capsys, content):
    path = tmp_path / "roadmap.md"
    path.write_text(content)
    monkeypatch.setattr(roadmap, "api", lambda *_: pytest.fail("unexpected network call"))
    assert roadmap.main(["--repo", "o/r", "--out", str(path)]) == 1
    assert "roadmap:start" in capsys.readouterr().err
    assert path.read_text() == content


def test_network_error_keeps_original(roadmap, tmp_path, monkeypatch, capsys):
    def fail(*args):
        raise URLError("offline")

    monkeypatch.setattr(roadmap, "api", fail)
    path = tmp_path / "roadmap.md"
    original = "<!-- roadmap:start -->old<!-- roadmap:end -->"
    path.write_text(original)
    assert roadmap.main(["--repo", "o/r", "--out", str(path)]) == 1
    assert "offline" in capsys.readouterr().err
    assert path.read_text() == original
