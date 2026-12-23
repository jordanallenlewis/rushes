#!/usr/bin/env python3
"""Generate docs/TODO.md: the open issues of this repository, ordered the way work should be picked.

Order: priority (P0 first), then milestone (0.3, 0.4, ... 1.0, as in ROADMAP.md), then issue number. Issues marked
`status: in progress` are listed with a marker; do not start those. Standard library only. Public repositories need no
token; GITHUB_TOKEN (or GH_TOKEN) in the environment raises the API rate limit.

    python3 scripts/gen_todo.py                 # write docs/TODO.md
    python3 scripts/gen_todo.py --stdout        # print the live list instead
    python3 scripts/gen_todo.py --update-issue  # also refresh the "Priority queue" tracking issue (needs a token)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "docs" / "TODO.md"
ISSUE_TITLE = "Priority queue (generated)"
PRIORITIES = {
    "P0": "Broken or blocking. Fix now.",
    "P1": "Current milestone, next up. Pick these first.",
    "P2": "Planned for an upcoming milestone.",
    "P3": "Later, or nice to have.",
}
IN_PROGRESS = "status: in progress"
SUMMARY_MAX = 140


def default_repo() -> str:
    """owner/name from GITHUB_REPOSITORY (set in Actions) or the `origin` remote of the checkout."""
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    url = subprocess.run(
        ["git", "remote", "get-url", "origin"], capture_output=True, text=True, encoding="utf-8", errors="replace"
    ).stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else ""


def api(path: str, token: str | None, method: str = "GET", body: dict | None = None):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "rushes-gen-todo"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"https://api.github.com{path}", data=data, method=method, headers=headers)
    for wait in (2, 5, 10, 20, 30, None):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (fixed https host)
                return json.load(resp)
        except urllib.error.HTTPError as e:
            # GitHub's issue list answers 502 or 503 for minutes at a time; reading again is safe, writing twice is not
            if method != "GET" or e.code < 500 or wait is None:
                raise
            time.sleep(wait)


def fetch_open(repo: str, token: str | None) -> list[dict]:
    """All open issues and pull requests (the issues API returns both)."""
    out: list[dict] = []
    page = 1
    while True:
        chunk = api(f"/repos/{repo}/issues?state=open&per_page=100&page={page}", token)
        out += chunk
        if len(chunk) < 100:
            return out
        page += 1


def priority_of(item: dict) -> str | None:
    for label in item.get("labels", []):
        m = re.fullmatch(r"priority: (P[0-3])", label["name"])
        if m:
            return m.group(1)
    return None


def milestone_key(item: dict) -> tuple:
    """Milestones sort by version number in their title ("0.3: ..."); no milestone sorts last."""
    ms = item.get("milestone")
    if not ms:
        return (1, (99, 99))
    m = re.match(r"(\d+)\.(\d+)", ms["title"])
    return (0, (int(m.group(1)), int(m.group(2))) if m else (98, 98))


def sort_key(item: dict) -> tuple:
    pri = priority_of(item)
    return (pri or "P9", milestone_key(item), item["number"])


def summary(item: dict) -> str:
    """First sentence of the body, without markdown decoration, for a one-line description."""
    for line in (item.get("body") or "").splitlines():
        line = re.sub(r"^\s*(?:[-*]\s+(?:\[[ xX]\]\s+)?|#+\s*|>\s*)", "", line)
        line = re.sub(r"\*\*[^*]*\*\*\.?\s*", "", line, count=1) if line.startswith("**") else line
        line = re.sub(r"[`*]", "", line).strip()
        line = re.sub(r"<!--.*?-->", "", line).strip()
        if line:
            first = re.split(r"(?<=[.!?])\s", line, maxsplit=1)[0]
            return first if len(first) <= SUMMARY_MAX else first[: SUMMARY_MAX - 1].rstrip() + "…"
    return ""


def row(item: dict, repo: str) -> str:
    names = [x["name"] for x in item.get("labels", [])]
    tags = [n for n in names if not n.startswith(("priority:", "status:"))]
    size = [n.split(":", 1)[1].strip() for n in names if n.startswith("size:")]
    ms = (item.get("milestone") or {}).get("title", "no milestone")
    mark = "**in progress, do not start** " if IN_PROGRESS in names else ""
    parts = [f"[#{item['number']}](https://github.com/{repo}/issues/{item['number']}) {mark}{item['title']}"]
    meta = [ms] + ([f"size {size[0]}"] if size else []) + [t for t in tags if not t.startswith("size:")]
    out = f"- {parts[0]}  \n  _{'; '.join(meta)}_"
    s = summary(item)
    return out + (f"  \n  {s}" if s else "")


def render(items: list[dict], repo: str, live: bool = False) -> str:
    """The list as Markdown. ``live`` (printed now) also names the open pull requests; the committed file only links to them."""
    issues = sorted((i for i in items if "pull_request" not in i), key=sort_key)
    lines = [
        "# To do",
        "",
        "Generated by `scripts/gen_todo.py` from the open GitHub issues; do not edit by hand. The live list is always",
        f'`python3 scripts/gen_todo.py --stdout`, or the issue "{ISSUE_TITLE}". Pick the first item that is not marked',
        "in progress, comment on the issue to claim it, then follow [AGENTS.md](../AGENTS.md). Order: priority, then",
        "milestone ([ROADMAP.md](../ROADMAP.md)), then issue number.",
        "",
    ]
    for pri, meaning in PRIORITIES.items():
        group = [i for i in issues if priority_of(i) == pri]
        lines += [f"## {pri}: {meaning}", ""]
        lines += [row(i, repo) for i in group] if group else ["_Nothing open._"]
        lines.append("")
    unlabeled = [i for i in issues if priority_of(i) is None]
    if unlabeled:
        lines += ["## Not yet prioritised", ""] + [row(i, repo) for i in unlabeled] + [""]
    lines += ["## Open pull requests", ""]
    prs = sorted((i for i in items if "pull_request" in i), key=lambda i: i["number"]) if live else []
    lines += [f"- [#{p['number']}](https://github.com/{repo}/pull/{p['number']}) {p['title']}" for p in prs] or [
        f"See the [live list](https://github.com/{repo}/pulls) before starting work that could overlap."
    ]
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def update_issue(repo: str, token: str, text: str) -> int:
    """Create or update the tracking issue whose body is the list (so it is visible without cloning)."""
    body = text.split("\n", 2)[2] if text.startswith("# To do") else text
    found = [i for i in fetch_open(repo, token) if i["title"] == ISSUE_TITLE and "pull_request" not in i]
    if found:
        api(f"/repos/{repo}/issues/{found[0]['number']}", token, "PATCH", {"body": body})
        return found[0]["number"]
    return api(f"/repos/{repo}/issues", token, "POST", {"title": ISSUE_TITLE, "body": body})["number"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=default_repo(), help="owner/name (default: from the origin remote)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--stdout", action="store_true", help="print instead of writing the file")
    ap.add_argument("--update-issue", action="store_true", help=f'refresh the "{ISSUE_TITLE}" issue (needs a token)')
    args = ap.parse_args(argv)
    if not args.repo:
        ap.error("no --repo and no GitHub origin remote")
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    try:
        items = fetch_open(args.repo, token)
    except urllib.error.URLError as exc:
        print(f"gen_todo: could not read issues: {exc}", file=sys.stderr)
        return 1
    # The tracking issue is a view of the list, not work.
    text = render([i for i in items if i["title"] != ISSUE_TITLE], args.repo, live=args.stdout)
    if args.stdout:
        sys.stdout.write(text)
    else:
        args.out.write_text(text, encoding="utf-8")
    if args.update_issue:
        if not token:
            print("gen_todo: --update-issue needs GITHUB_TOKEN", file=sys.stderr)
            return 1
        update_issue(args.repo, token, text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
