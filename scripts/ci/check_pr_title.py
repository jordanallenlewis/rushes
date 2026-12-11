#!/usr/bin/env python3
"""Check a PR title (or a commit subject) is a Conventional Commit: `type(scope)!: subject`.

The squash merge uses the PR title as the commit subject on main, so CI checks the title, and the optional commit-msg
hook (`.pre-commit-config.yaml`) checks commit subjects the same way. Usage:

    python3 scripts/ci/check_pr_title.py "fix(captions): keep cards clear of the chapter strip"
    python3 scripts/ci/check_pr_title.py --file .git/COMMIT_EDITMSG     # first line of a commit message
"""

import re
import sys

TYPES = ("feat", "fix", "docs", "test", "refactor", "perf", "build", "ci", "chore", "style", "revert", "deps")
MAX_LEN = 100
PATTERN = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[a-z0-9][a-z0-9 ._/,-]*)\))?(?P<bang>!)?: (?P<subject>\S.*)$")


def problems(title: str) -> list[str]:
    title = title.strip()
    m = PATTERN.match(title)
    if not m:
        return [f"not `type(scope): subject` (types: {', '.join(TYPES)}; scope optional, `!` marks a breaking change)"]
    out = []
    if m["type"] not in TYPES:
        out.append(f"unknown type `{m['type']}` (use one of: {', '.join(TYPES)})")
    subject = m["subject"]
    if subject[0].isupper() and not (len(subject) > 1 and subject[1].isupper()):  # "FFmpeg 8 ..." / "UI ..." are fine
        out.append("start the subject in lower case (imperative mood: `add`, `fix`, `keep`)")
    if subject.endswith("."):
        out.append("no trailing full stop")
    if len(title) > MAX_LEN:
        out.append(f"keep it to {MAX_LEN} characters (now {len(title)})")
    return out


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "--file":
        lines = [l for l in open(argv[2], encoding="utf-8").read().splitlines() if l and not l.startswith("#")]
        title = lines[0] if lines else ""
        if title.startswith(("Merge ", "fixup! ", "squash! ", "amend! ")):
            return 0
    elif len(argv) == 2:
        title = argv[1]
    else:
        print(__doc__, file=sys.stderr)
        return 2
    found = problems(title)
    if found:
        print(f"Title: {title!r}")
        for p in found:
            print(f"  - {p}")
        print("See CONTRIBUTING.md, 'Commits and pull requests'.")
        return 1
    print(f"ok: {title}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
