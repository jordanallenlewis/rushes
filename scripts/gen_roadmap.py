#!/usr/bin/env python3
"""Refresh the version checklist in ROADMAP.md from GitHub milestones and issues.

    python3 scripts/gen_roadmap.py
    python3 scripts/gen_roadmap.py --stdout  # preview the complete file

Set GITHUB_TOKEN or GH_TOKEN for a higher API rate limit.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from gen_todo import IN_PROGRESS, ISSUE_TITLE, api, default_repo, priority_of

OUT = Path(__file__).resolve().parent.parent / "ROADMAP.md"
START = "<!-- roadmap:start -->"
END = "<!-- roadmap:end -->"


def fetch_pages(path: str, token: str | None) -> list[dict]:
    items = []
    page = 1
    while True:
        chunk = api(f"{path}&per_page=100&page={page}", token)
        items.extend(chunk)
        if len(chunk) < 100:
            return items
        page += 1


def version_key(milestone: dict) -> tuple:
    title = milestone["title"]
    match = re.match(r"\d+(?:\.\d+)+", title)
    version = tuple(map(int, match.group().split("."))) if match else ()
    return (not version, version, title, milestone["number"])


def issue_key(item: dict) -> tuple:
    closed = item["state"] == "closed"
    return (closed, "" if closed else priority_of(item) or "P9", item["number"])


def row(item: dict) -> str:
    closed = item["state"] == "closed"
    mark = "x" if closed else " "
    text = f"- [{mark}] [#{item['number']}]({item['html_url']}) {item['title']}"
    if not closed:
        if priority := priority_of(item):
            text += f" ({priority})"
        if any(label["name"] == IN_PROGRESS for label in item.get("labels", [])):
            text += " (in progress)"
    return text


def fetch_issues(repo: str, token: str | None, milestone: int | None) -> list[dict]:
    query = "state=open&milestone=none" if milestone is None else f"state=all&milestone={milestone}"
    items = fetch_pages(f"/repos/{repo}/issues?{query}", token)
    issues = [i for i in items if "pull_request" not in i and i["title"] != ISSUE_TITLE]
    return sorted(issues, key=issue_key)


def render(repo: str, token: str | None) -> str:
    milestones = fetch_pages(f"/repos/{repo}/milestones?state=all", token)
    lines = []
    for milestone in sorted(milestones, key=version_key):
        issues = fetch_issues(repo, token, milestone["number"])
        done = sum(i["state"] == "closed" for i in issues)
        shipped = " (shipped)" if milestone["state"] == "closed" else ""
        lines += [f"### {milestone['title']}{shipped}", "", f"{done} of {len(issues)} done", ""]
        description = (milestone.get("description") or "").replace("\r\n", "\n").strip()
        if description:
            lines += [description, ""]
        if issues:
            lines.extend(row(i) for i in issues)
            lines.append("")

    lines += ["### No milestone yet", ""]
    unassigned = fetch_issues(repo, token, None)
    lines += [row(i) for i in unassigned] or ["_Nothing open._"]
    # A title or description containing a marker must not change the next refresh's boundaries.
    return "\n".join(lines).replace(START, "&lt;!-- roadmap:start -->").replace(END, "&lt;!-- roadmap:end -->")


def split_roadmap(text: str) -> tuple[str, str]:
    before, start, rest = text.partition(START)
    _, end, after = rest.partition(END)
    if not start or not end or START in rest or END in before or END in after:
        raise ValueError(f"expected exactly one {START} followed by {END}")
    return before + start, end + after


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=default_repo(), help="owner/name (default: from the origin remote)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--stdout", action="store_true", help="print instead of writing the file")
    args = ap.parse_args(argv)
    if not args.repo:
        ap.error("no --repo and no GitHub origin remote")
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    try:
        # Avoid universal newline conversion in the hand-written sections.
        before, after = split_roadmap(args.out.read_bytes().decode("utf-8"))
        block = render(args.repo, token)
        text = f"{before}\n\n{block}\n\n{after}"
        if args.stdout:
            sys.stdout.write(text)
        else:
            args.out.write_bytes(text.encode("utf-8"))
    except (OSError, ValueError) as exc:
        print(f"gen_roadmap: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
