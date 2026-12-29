#!/usr/bin/env python3
"""Deterministic pull-request review: the `pr-review` check and its one sticky comment.

Reads a pull request through the GitHub API only (metadata, file list with patches, commits):
it never checks out or runs the pull request's code. Findings are "must fix" (the check fails) or "suggestion" (the
check passes with a note). The same rules apply to every author, maintainers included. CONTRIBUTING.md, "What the PR
bot checks", lists them.

    GITHUB_TOKEN=... python3 scripts/pr_review.py --repo OWNER/REPO --pr 25 --dry-run   # print the comment
    GITHUB_TOKEN=... python3 scripts/pr_review.py --repo OWNER/REPO --pr 25 --post      # comment + check run

Standard library only (it runs from the base branch in a job that holds a write token, so it imports nothing the
pull request could change).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "ci"))
from check_pr_title import problems as title_problems  # noqa: E402

MARKER = "<!-- rushes-pr-review -->"
CHECK_NAME = "pr-review"
BIG_LINES, BIG_FILES = 400, 15
MAX_FILE_BYTES = 1_000_000
LOCKFILES = {"uv.lock", "ui/package-lock.json"}
MAX_LOCKFILE_BYTES = 5_000_000  # written by a tool, grows with every dependency
TEXT_EXT = frozenset(
    ".py .md .rst .txt .json .yml .yaml .toml .cfg .ini .sh .js .ts .tsx .jsx .css .html .ass .srt .vtt .ndjson".split()
)
MEDIA_EXT = {
    ".mp4",
    ".mov",
    ".mkv",
    ".webm",
    ".avi",
    ".wav",
    ".mp3",
    ".m4a",
    ".flac",
    ".aac",
    ".ogg",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".psd",
    ".zip",
    ".tar",
    ".gz",
    ".7z",
    ".bin",
    ".onnx",
    ".pt",
    ".pth",
    ".safetensors",
    ".ckpt",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".whl",
}
# Labels only a maintainer can add (contributors cannot label pull requests in this repository).
FONT_LICENCE = re.compile(r"src/rushes/data/fonts/OFL-[a-z0-9-]+\.txt")
FONT_COPYRIGHT = re.compile(r"Copyright (?:\(c\) )?(?:19|20)\d\d\b", re.IGNORECASE)
SKIP_CHANGELOG, BINARY_OK, RELEASE_LABEL, LICENCE_OK = "no-changelog", "binary-ok", "release", "licence-ok"
# A LicenseRef- expression names a custom text, and a vendor's own terms are not permissive just because they have a name.
CUSTOM_LICENCE = re.compile(r"LicenseRef-|proprietary", re.I)
LOCK_FILES = ("uv.lock", "package-lock.json", "Cargo.lock")
# Where a lock file repeats a package version: `version = "10.4.5.76"`, `"version": "10.4.5.76"`, `name-10.4.5.76-py3...whl`.
LOCK_VERSION = re.compile(r"""("?version"?\s*[=:]\s*"|/[A-Za-z0-9_.]+-)\d+(?:\.\d+)+(?=["-])""")
FRAGMENT_DIR = "changelog.d/"
FRAGMENT_DIR_OK = {"changelog.d/README.md", "changelog.d/.gitignore", "changelog.d/template.md.jinja"}
FRAGMENT_TYPES = ("added", "changed", "deprecated", "removed", "fixed", "security")  # pyproject [tool.towncrier]
FRAGMENT_RE = re.compile(r"changelog\.d/(?:\d+|\+[A-Za-z0-9][\w.-]*)\.(?:" + "|".join(FRAGMENT_TYPES) + r")\.md")
COPYLEFT = re.compile(r"\b(A?GPL|LGPL|SSPL|EUPL|MPL|CC-BY-NC|Commons Clause|BUSL|non-commercial)", re.I)

# AI attribution: tool trailers, generator lines and session links fail; human co-authors are welcome. Built from
# fragments, like scripts/scrub_check.sh, so the source does not flag itself.
AI_NAMES = r"(cl" r"aude|anthr" r"opic|copilot|chat" r"gpt|open" r"ai|gemini|cursor|devin|codex|windsurf|aider|tabnine)"
AI_PATTERNS = [
    re.compile(r"^co-authored-by:.*" + AI_NAMES, re.I | re.M),
    re.compile(r"generated (with|by) .{0,40}" + AI_NAMES, re.I),
    re.compile(r"cl" r"aude\.ai/code/|cl" r"aude-session", re.I),
    re.compile(r"\U0001f916 ?generated", re.I),
    re.compile(r"noreply@anthr" r"opic\.com", re.I),
]
BOT_ENDING = re.compile(r" in the [\w.-]+ group(?: across \d+ director(?:y|ies))?$")
PRIVATE_IP = re.compile(
    r"\b(10(\.\d{1,3}){3}|192\.168(\.\d{1,3}){2}|172\.(1[6-9]|2\d|3[01])(\.\d{1,3}){2}|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])(\.\d{1,3}){2})\b"
)
# The reserved private ranges as a whole (RFC 1918, RFC 6598) name no computer: firewall code and its docs need them.
PRIVATE_BLOCK = re.compile(r"(?<![\d.])(10\.0\.0\.0/8|172\.16\.0\.0/12|192\.168\.0\.0/16|100\.64\.0\.0/10)(?!\d)")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
# `name@3.toml` is a version of a shared style, not an address.
EMAIL_OK = re.compile(
    r"(@users\.noreply\.github\.com|@example\.(com|org|net)|@localhost|noreply@|@test\b|@\d+\.(lock\.json|toml)$)", re.I
)
HOME_PATH = re.compile(r"(/ho" r"me/[a-z_][a-z0-9_-]*/|/Users/[A-Za-z][^/\s]*/|[A-Z]:\\Users\\[^\\\s]+\\)")
KEYS = re.compile(
    r"(BEGIN [A-Z ]*PRIVATE KEY|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})"
)
SCRUB_ALLOWED_FILES = {
    "scripts/scrub_check.sh",
    "scripts/pr_review.py",
    "tests/test_pr_review.py",
    "tests/test_lint_scan.py",
    "src/rushes/stages/scan.py",
    "src/rushes/secrets.py",
}


@dataclass
class Report:
    must: list[str] = field(default_factory=list)
    suggest: list[str] = field(default_factory=list)
    good: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.must


# The owner's cell of the README's Contributors table, as scripts/contributors.py writes it: the only line there that may
# carry the handle this way. In fragments: this file must not hold the name.
OWNER = "jordanallenlewis"
OWNER_CELL = re.compile(
    rf' *<td align="center" valign="top" width="20%"><a href="https://github\.com/{OWNER}">'
    rf'<img src="https://github\.com/{OWNER}\.png\?size=100" width="100px;" alt="{OWNER}"/>'
)
OWNER_WORK = re.compile(rf'<a href="https://github\.com/{OWNER}/rushes/pulls\?q=is%3Apr\+is%3Amerged\+author%3A{OWNER}" title=')


def repo_scrub_patterns(text: str | None) -> tuple[re.Pattern | None, re.Pattern | None]:
    """The project's own scrub patterns (the P=( ... ) array in scripts/scrub_check.sh) and its allowed form."""
    if not text:
        return None, None
    m = re.search(r"^P=\($(.*?)^\)", text, re.M | re.S)
    frags = []
    for line in (m.group(1) if m else "").splitlines():
        line = line.split("#")[0].strip()
        if line.startswith("'"):
            frags.append("".join(re.findall(r"'([^']*)'", line)))
    own = re.search(r"^OWN='(.*)'$", text, re.M)
    own_re = None
    if own:
        own_re = re.compile(
            "".join(re.findall(r"'((?:[^']|'\"'\"')*)'", "'" + own.group(1) + "'"))
            .replace("'\"'\"'", "'")
            .replace("[:space:]", "\\s"),
            re.I,
        )
    return (re.compile("|".join(frags), re.I) if frags else None), own_re


def added_lines(patch: str | None) -> list[str]:
    return [l[1:] for l in (patch or "").splitlines() if l.startswith("+") and not l.startswith("+++")]


def body_sections(body: str) -> dict[str, str]:
    body = re.sub(r"<!--.*?-->", "", body or "", flags=re.S)
    out, cur = {}, ""
    for line in body.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip().lower()
            out[cur] = ""
        else:
            out[cur] = out.get(cur, "") + line + "\n"
    return {k: v.strip() for k, v in out.items()}


def new_dependencies(files: list[dict]) -> list[tuple[str, str]]:
    """(ecosystem, name) for dependency lines a PR adds to pyproject.toml or ui/package.json."""
    old, new = set(), []
    for f in files:
        if f["filename"] == "pyproject.toml":
            for l in (f.get("patch") or "").splitlines():
                m = re.match(r'^([+-])\s*"([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*([<>=!~;].*)?",?\s*(#.*)?$', l)
                if m:
                    (old.add(("pypi", m[2].lower())) if m[1] == "-" else new.append(("pypi", m[2].lower())))
        elif f["filename"] == "ui/package.json":
            for l in (f.get("patch") or "").splitlines():
                m = re.match(r'^([+-])\s*"(@?[a-z0-9][a-z0-9._/-]*)":\s*"[~^<>=]?\d', l)
                if m:
                    (old.add(("npm", m[2])) if m[1] == "-" else new.append(("npm", m[2])))
    return [d for d in dict.fromkeys(new) if d not in old]


def area(path: str) -> str | None:
    if path.startswith("src/"):
        return "the package (src/)"
    if path.startswith("ui/"):
        return "the web UI (ui/)"
    if path.startswith(".github/"):
        return "CI and repository settings (.github/)"
    if path in ("pyproject.toml", "uv.lock", "Dockerfile", ".dockerignore", "hatch_build.py") or path.startswith("components/"):
        return "packaging and components"
    if path.startswith("scripts/"):
        return "scripts/"
    return None


def review(
    pr: dict,
    files: list[dict],
    commits: list[dict],
    *,
    behind_by: int = 0,
    licences: dict | None = None,
    scrub_text: str | None = None,
    sizes: dict | None = None,
) -> Report:
    r = Report()
    labels = {l["name"] for l in pr.get("labels") or []}
    is_bot = (pr.get("user") or {}).get("type") == "Bot"
    names = [f["filename"] for f in files]
    src = [f for f in files if f["filename"].startswith("src/") and f["status"] != "removed"]
    src_py = [f for f in src if f["filename"].endswith(".py")]
    tests = [n for n in names if n.startswith("tests/") or n.startswith("ui/tests/") or re.search(r"\.(test|spec)\.[jt]s$", n)]

    # title
    # Dependabot ends its titles by itself with the group and the folder, and writes them anew with every rebase
    title = pr.get("title") or ""
    tp = title_problems(BOT_ENDING.sub("", title) if is_bot else title)
    if tp:
        r.must.append(
            "**PR title** is not a Conventional Commit subject (`type(scope): subject`); the squash merge uses it "
            "as the commit message on main. "
            + "; ".join(tp)
            + ". Example: `fix(captions): keep cards clear of the chapter strip`."
        )
    else:
        r.good.append("title is a Conventional Commit")

    # body, template, issue link
    if not is_bot:
        sec = body_sections(pr.get("body") or "")
        prose = re.sub(
            r"^\s*- \[[ xX]\].*$", "", "\n".join(v for k, v in sec.items() if "checklist" not in k), flags=re.M
        ).strip()
        what = sec.get("what and why", prose)
        if len(re.sub(r"\s+", " ", what)) < 30:
            r.must.append(
                '**Description:** say what the change does and why (the "What and why" section of the template); '
                "a sentence or two is enough."
            )
        else:
            r.good.append("description says what and why")
        changed = sum(f.get("additions", 0) + f.get("deletions", 0) for f in files if f["filename"] not in LOCKFILES)
        linked = re.search(r"(#\d+|/issues/\d+|/discussions/\d+)", pr.get("body") or "")
        if not linked and (changed > 100 or (pr.get("title") or "").startswith("feat")):
            r.suggest.append(
                "**Issue link:** for a feature or a larger change, link the issue or discussion where it was agreed "
                "(`Closes #123`). Big changes start with an issue, see CONTRIBUTING."
            )
        boxes = re.findall(r"^\s*- \[([ xX])\]", pr.get("body") or "", re.M)
        if not boxes:
            r.suggest.append("**Checklist:** the template's checklist is missing; paste it back and tick what you did.")
        elif not any(b.lower() == "x" for b in boxes):
            r.suggest.append("**Checklist:** none of the template's boxes is ticked; tick what you checked (`- [x]`).")
        else:
            r.good.append("checklist filled in")

    # size and focus
    changed = sum(f.get("additions", 0) + f.get("deletions", 0) for f in files if f["filename"] not in LOCKFILES)
    if changed > BIG_LINES or len(files) > BIG_FILES:
        r.suggest.append(
            f"**Size:** {changed} changed lines in {len(files)} files (lockfiles not counted). Over {BIG_LINES} "
            f"lines or {BIG_FILES} files is hard to review well; if it holds more than one change, split it "
            "into PRs that each do one thing."
        )
    areas = sorted({a for a in map(area, names) if a})
    if len(areas) >= 3:
        r.suggest.append(
            "**Focus:** this touches " + ", ".join(areas) + ". One change per PR: if these are separate changes, split them."
        )

    # tests, changelog, docs
    if src_py and not tests:
        r.suggest.append(
            "**Tests:** code under src/ changed but no test did. A behaviour change needs a test that fails "
            "without it (CI also checks that changed lines are covered)."
        )
    elif src_py:
        r.good.append("tests updated with the code")
    frag_files = [
        f
        for f in files
        if f["filename"].startswith(FRAGMENT_DIR) and f["status"] != "removed" and f["filename"] not in FRAGMENT_DIR_OK
    ]
    fragments = [f["filename"] for f in frag_files if FRAGMENT_RE.fullmatch(f["filename"])]
    bad = [f["filename"] for f in frag_files if not FRAGMENT_RE.fullmatch(f["filename"])]
    if bad:
        r.must.append(
            "**Changelog fragment name:** " + ", ".join(f"`{n}`" for n in bad) + " should be "
            f"`{FRAGMENT_DIR}<PR number>.<type>.md` (or `{FRAGMENT_DIR}+<short-slug>.<type>.md`), type one of "
            + ", ".join(FRAGMENT_TYPES)
            + "."
        )
    if "CHANGELOG.md" in names and RELEASE_LABEL not in labels:
        offer = (
            ' A maintainer can do this for you: "Allow edits by maintainers" is on.' if pr.get("maintainer_can_modify") else ""
        )
        r.must.append(
            f"**Changelog:** CHANGELOG.md is now written at release time from `{FRAGMENT_DIR}`, so PRs no longer "
            "edit it (that is what made every open PR conflict). Move your line into its own file, "
            f"`{FRAGMENT_DIR}<PR number>.<type>.md` (for example `{FRAGMENT_DIR}{pr.get('number') or 123}.fixed.md`, "
            "one line saying what a user notices), and drop the CHANGELOG.md change." + offer
        )
    if src and not is_bot:
        if fragments:
            r.good.append("changelog fragment " + ", ".join(f"`{n}`" for n in fragments))
        elif SKIP_CHANGELOG in labels:
            r.good.append(f"no changelog entry needed (label `{SKIP_CHANGELOG}`)")
        elif "CHANGELOG.md" not in names:
            r.must.append(
                f"**Changelog:** src/ changed but there is no changelog fragment. Add "
                f"`{FRAGMENT_DIR}<PR number>.<type>.md` (type: " + ", ".join(FRAGMENT_TYPES) + ") with one "
                "line saying what a user notices. If nothing user-visible changed, a maintainer adds the "
                f"`{SKIP_CHANGELOG}` label instead."
            )
    docs_changed = any(n.startswith("docs/") or n == "README.md" for n in names)
    cli_flag = any(
        f["filename"] in ("src/rushes/cli.py", "src/rushes/worker.py")
        and any("add_argument(" in l or "add_parser(" in l for l in added_lines(f.get("patch")))
        for f in files
    )
    schema = any(n in ("src/rushes/schema.py", "src/rushes/data/schema/profile.schema.json") for n in names)
    if cli_flag and not docs_changed:
        r.suggest.append(
            "**Docs:** a CLI option or command was added; update docs/reference/cli.md (and the README if it is a common one)."
        )
    if schema and "docs/profile-reference.md" not in names:
        r.suggest.append(
            "**Docs:** the profile schema changed; regenerate the reference with "
            "`uv run rushes profile schema --markdown > docs/profile-reference.md` (CONTRIBUTING)."
        )

    # dependencies
    ok_deps, reviewed = [], []
    for eco, name in new_dependencies(files):
        lic = (licences or {}).get((eco, name)) or "unknown"
        if (COPYLEFT.search(lic) or CUSTOM_LICENCE.search(lic) or lic == "unknown") and LICENCE_OK in labels:
            reviewed.append(f"`{name}` ({eco}, {lic})")
        elif COPYLEFT.search(lic) or CUSTOM_LICENCE.search(lic) or lic == "unknown":
            r.must.append(
                f"**New dependency** `{name}` ({eco}) has licence **{lic}**. Core dependencies must be permissive "
                "(MIT, BSD, Apache-2.0, ISC); copyleft or unclear licences only as opt-in plugins flagged in "
                f"components/registry.yaml. A maintainer decides and adds the `{LICENCE_OK}` label."
            )
        else:
            ok_deps.append(f"`{name}` ({eco}, {lic})")
    if reviewed:
        r.suggest.append(
            f"**Not permissive, allowed by a maintainer** (label `{LICENCE_OK}`): "
            + ", ".join(reviewed)
            + ". Optional only, never part of what Rushes ships, and flagged in components/registry.yaml."
        )
    if ok_deps:
        r.suggest.append(
            "**New dependencies** " + ", ".join(ok_deps) + ": permissive licences; a maintainer will check each one is needed."
        )

    # binaries, large files, media
    for f in files:
        if f["status"] == "removed":
            continue
        n = f["filename"]
        size = (sizes or {}).get(n)
        limit = MAX_LOCKFILE_BYTES if n in LOCKFILES else MAX_FILE_BYTES
        # GitHub sends no patch (and counts 0 changes) for a text file whose diff is past its size limit, as in a very large
        # PR; that is a truncated diff, not a binary, so only a file of a non-text type with no patch counts as binary
        no_patch = f.get("patch") is None and f.get("changes", 0) == 0 and Path(n).suffix.lower() not in TEXT_EXT
        if Path(n).suffix.lower() in MEDIA_EXT or no_patch or (size or 0) > limit:
            if BINARY_OK in labels:
                continue
            why = f"{size / 1e6:.1f} MB" if size and size > limit else "binary or media"
            r.must.append(
                f"**File** `{n}` ({why}): no binaries, media or files over {limit / 1e6:g} MB in git. Link or describe it instead; "
                f"a maintainer can allow a reviewed CC0 asset with the `{BINARY_OK}` label."
            )

    # scrub: what the PR adds must not carry private data
    repo_pat, own = repo_scrub_patterns(scrub_text)
    hits = []
    for f in files:
        n = f["filename"]
        if n in SCRUB_ALLOWED_FILES:
            continue
        for line in added_lines(f.get("patch")):
            if n == "README.md" and OWNER_CELL.match(line):  # same exact form scrub_check allows
                line = OWNER_WORK.sub("<owner's work>", OWNER_CELL.sub("<owner's picture>", line, count=1))
            text = own.sub("<repo>", line) if own else line
            if n == ".github/CODEOWNERS":
                text = re.sub(r"@[A-Za-z0-9-]+", "@owner", text)
            text = re.sub(
                r"https://github\.com/sponsors/[A-Za-z0-9-]+(?![A-Za-z0-9_-])", "https://github.com/sponsors/owner", text
            )  # the Sponsors URL (same exact form scrub_check allows)
            if n == ".github/FUNDING.yml":  # the Sponsor button names the owner's handle (same exact form scrub_check allows)
                text = re.sub(r"^(github: \[)[A-Za-z0-9-]+(\])$", r"\1owner\2", text)
            if n.rsplit("/", 1)[-1] in LOCK_FILES:
                text = LOCK_VERSION.sub(r"\1<version>", text)
            if FONT_LICENCE.fullmatch(n) and FONT_COPYRIGHT.match(text):  # the licence requires its author's notice word for word
                text = EMAIL.sub("<author>", text)
            kinds = []
            if HOME_PATH.search(text):
                kinds.append("a personal path")
            if PRIVATE_IP.search(PRIVATE_BLOCK.sub("<private range>", text)):
                kinds.append("a private IP address")
            if any(not EMAIL_OK.search(e) for e in EMAIL.findall(text)):
                kinds.append("an email address")
            if KEYS.search(text):
                kinds.append("something that looks like a key or token")
            if repo_pat and repo_pat.search(text) and not kinds:
                kinds.append("a private name, host or tracking parameter")
            if kinds:
                hits.append(f"`{n}`: {', '.join(kinds)}")
    if hits:
        shown = sorted(set(hits))
        r.must.append(
            "**Private data:** the added lines contain "
            + "; ".join(shown[:6])
            + (" (and more)" if len(shown) > 6 else "")
            + ". Remove it (use placeholders like `/path/to/take` or `user@example.com`); `scripts/scrub_check.sh` shows the lines."
        )
    else:
        r.good.append("no private data in the added lines")

    # AI attribution (human co-authors are welcome)
    ai = []
    for c in commits:
        msg = (c.get("commit") or {}).get("message") or ""
        author = ((c.get("commit") or {}).get("author") or {}).get("email") or ""
        if any(p.search(msg) or p.search(author) for p in AI_PATTERNS):
            ai.append(f"commit {c.get('sha', '')[:7]}")
    if any(p.search(pr.get("body") or "") or p.search(pr.get("title") or "") for p in AI_PATTERNS):
        ai.append("the PR description")
    if ai:
        r.must.append(
            "**Attribution:** " + ", ".join(ai) + " carries an AI tool trailer, generator line or session link. "
            "Remove it (rewrite the commit message, edit the description); you are the author of what you "
            "submit. Human `Co-authored-by:` lines are welcome."
        )

    # branch state and commits
    if pr.get("mergeable") is False or pr.get("mergeable_state") == "dirty":
        r.must.append("**Conflicts** with main: rebase on main (`git fetch upstream && git rebase upstream/main`) and push.")
    elif behind_by > 0:
        r.suggest.append(f"**Behind main** by {behind_by} commit(s). Fine for a squash merge; rebase if CI results look stale.")
    wip = [
        c.get("sha", "")[:7]
        for c in commits
        if re.match(r"(wip\b|fixup!|squash!|amend!)", ((c.get("commit") or {}).get("message") or "").lower())
    ]
    if wip:
        r.suggest.append(
            "**Commits** " + ", ".join(wip) + " are WIP/fixup commits. The PR is squash-merged with its title, so "
            "this is only a note."
        )
    return r


def render(r: Report, head_sha: str, author: str) -> str:
    out = [MARKER, "### Automated PR checks", ""]
    who = author if author.lower() == OWNER else f"@{author}"  # an @ would notify the owner about every PR of their own
    if r.ok:
        out.append(f"Thanks {who}! Nothing blocking from the automated checks. A maintainer reviews the change itself.")
    else:
        out.append(f"Thanks {who}! A few things to fix before review; the `{CHECK_NAME}` check passes once they are done.")
    if r.must:
        out += ["", "**Must fix**", ""] + [f"- {m}" for m in r.must]
    if r.suggest:
        out += ["", "**Suggestions** (they do not block the check)", ""] + [f"- {s}" for s in r.suggest]
    if r.good:
        out += ["", "**Looks good:** " + "; ".join(r.good) + "."]
    out += [
        "",
        f"<sub>Checked at {head_sha[:7]}. This comment updates itself on every push and edit. "
        'Deterministic rules only, listed in CONTRIBUTING.md ("What the PR bot checks").</sub>',
    ]
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------------------------------- GitHub API
class GitHub:
    def __init__(self, repo: str, token: str):
        self.repo, self.token = repo, token

    def call(self, method: str, path: str, body: dict | None = None, accept: str = "application/vnd.github+json"):
        url = path if path.startswith("https://") else f"https://api.github.com/repos/{self.repo}{path}"
        req = urllib.request.Request(
            url,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": accept,
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "rushes-pr-review",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            if "raw" in accept:
                return raw.decode("utf-8", "replace")
            return json.loads(raw) if raw else None

    def pages(self, path: str, limit: int = 10) -> list:
        out = []
        for page in range(1, limit + 1):
            sep = "&" if "?" in path else "?"
            got = self.call("GET", f"{path}{sep}per_page=100&page={page}")
            out += got
            if len(got) < 100:
                break
        return out

    def raw_file(self, path: str, ref: str) -> str | None:
        try:
            return self.call("GET", f"/contents/{urllib.parse.quote(path)}?ref={ref}", accept="application/vnd.github.raw+json")
        except urllib.error.HTTPError:
            return None

    def size(self, path: str, ref: str) -> int | None:
        try:
            return self.call("GET", f"/contents/{urllib.parse.quote(path)}?ref={ref}").get("size")
        except (urllib.error.HTTPError, AttributeError):
            return None


def licence(eco: str, name: str) -> str:
    url = (
        f"https://pypi.org/pypi/{name}/json"
        if eco == "pypi"
        else f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@')}/latest"
    )
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "rushes-pr-review"}), timeout=20) as resp:
            data = json.load(resp)
    except Exception:
        return "unknown"
    if eco == "npm":
        lic = data.get("license")
        return lic if isinstance(lic, str) and lic else "unknown"
    info = data.get("info") or {}
    lic = info.get("license_expression") or ""
    if not lic:
        cls = [c.split(" :: ")[-1] for c in info.get("classifiers") or [] if c.startswith("License ::")]
        first = (info.get("license") or "").strip().splitlines()
        lic = ", ".join(cls) or (first[0][:60] if first else "")
    return lic or "unknown"


def gather(gh: GitHub, number: int) -> tuple[dict, dict]:
    pr = gh.call("GET", f"/pulls/{number}")
    files = gh.pages(f"/pulls/{number}/files", limit=30)
    commits = gh.pages(f"/pulls/{number}/commits", limit=3)
    head = pr["head"]["sha"]
    try:
        cmp = gh.call("GET", f"/compare/{pr['base']['ref']}...{head}")
        behind = cmp.get("behind_by", 0)
    except urllib.error.HTTPError:
        behind = 0
    kw = {
        "behind_by": behind,
        "licences": {d: licence(*d) for d in new_dependencies(files)},
        "scrub_text": (HERE / "scrub_check.sh").read_text(encoding="utf-8") if (HERE / "scrub_check.sh").exists() else None,
        "sizes": {
            f["filename"]: gh.size(f["filename"], head) for f in files if f["status"] != "removed" and f.get("patch") is None
        },
    }
    return {"pr": pr, "files": files, "commits": commits}, kw


def post(gh: GitHub, number: int, pr: dict, r: Report, text: str) -> str:
    comments = gh.pages(f"/issues/{number}/comments", limit=10)
    mine = [
        c for c in comments if MARKER in (c.get("body") or "") and (c.get("user") or {}).get("login") == "github-actions[bot]"
    ]
    if mine:
        url = mine[0]["html_url"]
        if mine[0]["body"] != text:
            gh.call("PATCH", f"/issues/comments/{mine[0]['id']}", {"body": text})
    else:
        url = gh.call("POST", f"/issues/{number}/comments", {"body": text})["html_url"]
    summary = f"{len(r.must)} must fix, {len(r.suggest)} suggestion(s). Details in the PR comment: {url}"
    gh.call(
        "POST",
        "/check-runs",
        {
            "name": CHECK_NAME,
            "head_sha": pr["head"]["sha"],
            "status": "completed",
            "conclusion": "success" if r.ok else "failure",
            "output": {
                "title": "No blocking findings" if r.ok else f"{len(r.must)} thing(s) to fix",
                "summary": summary,
                "text": text.replace(MARKER, "")[:60000],
            },
        },
    )
    return url


def pr_for_head(gh: GitHub, sha: str) -> int | None:
    """The open pull request whose head is commit `sha` (a fork's PR included), or None."""
    if not re.fullmatch(r"[0-9a-f]{40}", sha or ""):
        raise SystemExit(f"not a commit sha: {sha!r}")
    found = [p["number"] for p in gh.pages("/pulls?state=open", limit=5) if p["head"]["sha"] == sha]
    return found[0] if len(found) == 1 else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--pr", type=int)
    which.add_argument("--head-sha", help="review the one open PR whose head is this commit")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="print the comment, change nothing")
    mode.add_argument("--post", action="store_true", help="create or update the sticky comment and the check run")
    a = ap.parse_args(argv)
    gh = GitHub(a.repo, os.environ["GITHUB_TOKEN"])
    if a.head_sha:
        a.pr = pr_for_head(gh, a.head_sha)
        if a.pr is None:
            print(f"no single open pull request has head {a.head_sha}; nothing to review")
            return 0
    data, kw = gather(gh, a.pr)
    r = review(data["pr"], data["files"], data["commits"], **kw)
    text = render(r, data["pr"]["head"]["sha"], data["pr"]["user"]["login"])
    if a.dry_run:
        print(text)
        print(f"result: {'pass' if r.ok else 'FAIL'}")
        return 0
    url = post(gh, a.pr, data["pr"], r, text)
    print(f"{'pass' if r.ok else 'fail'}: {url}")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        Path(summary).open("a", encoding="utf-8").write(text.replace(MARKER, ""))
    return 0  # the check run carries the verdict; this job itself only fails on an error


if __name__ == "__main__":
    sys.exit(main())
