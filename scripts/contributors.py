#!/usr/bin/env python3
"""Keep the README's Contributors table complete: everyone whose change was merged is in it.

    python3 scripts/contributors.py --check                 # who is missing? exit 0: nobody, 1: someone, 2: could not tell
    python3 scripts/contributors.py --write                 # add them to README.md (then open a pull request)
    python3 scripts/contributors.py --check --update-issue  # also say it in one issue, for the workflow (needs a token);
                                                            # exit 0 once the issue is right

The people are the authors of merged pull requests, plus the `Co-authored-by` people on the default branch whose address
is a GitHub noreply one. Bots, AI tools and the repository's owner are left out. Standard library only. A public
repository needs no token, but GITHUB_TOKEN (or GH_TOKEN) in the environment raises the API rate limit.

Rules (tests/test_contributors.py):
- Anything that goes wrong while reading GitHub or the README is exit 2, and nothing is written.
- A cell is never dropped. People GitHub does not list (ideas, bug reports, docs) keep their cell exactly, after the
  others; people it does list keep the kinds of contribution somebody wrote for them.
- Names come from strangers: they are cut to plain text and escaped before they reach the README.

`--from FILE` reads saved API answers instead of the network: {"pulls": [...], "commits": [...], "users": {login: {...}}}.
"""

from __future__ import annotations

import argparse
import html
import http.client
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

README = Path(__file__).resolve().parent.parent / "README.md"
API = "https://api.github.com"
ISSUE_TITLE = "Credit these contributors in the README"
ISSUE_BOT = "github-actions[bot]"
PER_ROW = 5
NAME_MAX = 40
# Accounts of AI tools that are not marked as bots on GitHub, or that sign with a noreply address.
AI_TOOLS = {
    "aider-ai", "chatgpt", "claude", "codex", "copilot", "cursor", "cursoragent", "devin-ai", "devin-ai-integration",
    "gemini-code-assist", "google-labs-jules", "openai-codex", "openhands-agent", "sweep-ai", "windsurf-bot",
}  # fmt: skip
NOT_PEOPLE = {"actions-user", "ghost", "github-actions", "web-flow"}
KINDS = {"code": "Code", "docs": "Documentation", "tests": "Tests"}  # the word shown, and its title; also their order

LOGIN = r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}"
COAUTHOR = re.compile(
    rf"^[ \t]*co-authored-by:[^<\n]*<(?:(?P<id>\d+)\+)?(?P<login>{LOGIN}(?:\[bot\])?)@users\.noreply\.github\.com>", re.I | re.M
)
SECTION = re.compile(
    r"(?P<head><!-- ALL-CONTRIBUTORS-LIST:START[^>]*-->)(?P<body>.*?)(?P<tail><!-- ALL-CONTRIBUTORS-LIST:END -->)", re.S
)
TABLE = re.compile(r"<table>.*</table>", re.S)
CELL = re.compile(r"<td\b.*?</td>", re.S)
OUR_CELL = re.compile(
    rf'<td[^>]*><a href="https://github\.com/{LOGIN}"><img [^>]*/><br /><sub><b>.*?</b></sub></a><br />(?P<kinds>.*)</td>', re.S
)
# Where a cell says whose it is, best first: the profile link, the picture, the link to their work.
CELL_LOGIN = [
    re.compile(rf'href="https://github\.com/({LOGIN})/?"'),
    re.compile(rf'src="https://github\.com/({LOGIN})\.png'),
    re.compile(rf"author(?:%3A|=)({LOGIN})"),
]


class Trouble(Exception):
    """The answer is not known: never report "complete" and never write."""


@dataclass
class Person:
    login: str
    first: tuple[str, int]  # when their first change was merged, then the pull request's number
    kinds: list[str] = field(default_factory=list)
    commit: str = ""  # for people with no pull request of their own: the commit that names them


# --- GitHub ---------------------------------------------------------------------------------------------------------


def default_repo() -> str:
    """owner/name from GITHUB_REPOSITORY (set in Actions) or the `origin` remote of the checkout."""
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    url = subprocess.run(
        ["git", "remote", "get-url", "origin"], capture_output=True, text=True, encoding="utf-8", errors="replace"
    ).stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else ""


class GitHub:
    def __init__(self, repo: str, token: str | None):
        self.repo, self.token = repo, token

    def call(self, url: str, method: str = "GET", body: dict | None = None, missing_ok: bool = False):
        """(answer, address of the next page or None). A page that does not exist is None with ``missing_ok``."""
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "rushes-contributors"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        for wait in (2, 5, 10, None):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (fixed https host)
                    after = re.search(rf'<({re.escape(API)}/[^>]+)>;\s*rel="next"', resp.headers.get("Link") or "")
                    return json.load(resp), after.group(1) if after else None
            except urllib.error.HTTPError as e:
                if e.code == 404 and missing_ok:
                    return None, None
                # reading again is safe, writing twice is not
                if method != "GET" or e.code < 500 or wait is None:
                    hint = "" if self.token or e.code not in (403, 429) else " (rate limit? set GITHUB_TOKEN)"
                    raise Trouble(f"GitHub answered {e.code} for {url}{hint}") from e
            except (OSError, http.client.HTTPException, ValueError) as e:
                if method != "GET" or wait is None:
                    raise Trouble(f"could not read {url}: {e}") from e
            time.sleep(wait)
        raise AssertionError("unreachable")

    def pages(self, path: str) -> list[dict]:
        out: list[dict] = []
        url: str | None = f"{API}/repos/{self.repo}/{path}"
        while url:
            chunk, url = self.call(url)
            if not isinstance(chunk, list):
                raise Trouble(f"GitHub did not answer with a list for {path}")
            out += chunk
        return out

    def pulls(self) -> list[dict]:
        return self.pages("pulls?state=closed&sort=created&direction=asc&per_page=100")

    def commits(self) -> list[dict]:
        return self.pages("commits?per_page=100")

    def user(self, login: str, number: str | None = None) -> dict | None:
        """The account; None when there is none. The number still finds somebody who changed their login."""
        path = f"user/{number}" if number else f"users/{login.replace('[bot]', '%5Bbot%5D')}"
        return self.call(f"{API}/{path}", missing_ok=True)[0]


class Saved:
    """The same answers from a file."""

    def __init__(self, path: Path):
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
            self.users = {k.lower(): v for k, v in self.data.get("users", {}).items()}
        except (OSError, ValueError, AttributeError) as e:
            raise Trouble(f"could not read {path}: {e}") from e

    def _list(self, key: str) -> list[dict]:
        if not isinstance(self.data.get(key), list):
            raise Trouble(f'the saved answers have no list "{key}"')
        return self.data[key]

    def pulls(self) -> list[dict]:
        return self._list("pulls")

    def commits(self) -> list[dict]:
        return self._list("commits")

    def user(self, login: str, number: str | None = None) -> dict | None:
        return self.users.get(login.lower())


# --- who ------------------------------------------------------------------------------------------------------------


def is_person(login: str, kind: str | None, owner: str) -> bool:
    low = login.lower()
    return not (kind == "Bot" or low.endswith("[bot]") or low in AI_TOOLS | NOT_PEOPLE | {owner.lower()})


def kind_of(title: str) -> str:
    """What a pull request was, from its Conventional Commit title."""
    m = re.match(r"\s*(docs|test)\b", title or "", re.I)
    return {"docs": "docs", "test": "tests"}[m.group(1).lower()] if m else "code"


def people(source, owner: str) -> list[Person]:
    """Everybody to credit, in the order of their first merged change."""
    found: dict[str, Person] = {}
    merged = [p for p in source.pulls() if p.get("merged_at")]
    if not merged:
        raise Trouble("GitHub lists no merged pull request at all; that cannot be right")
    for pull in sorted(merged, key=lambda p: (p["merged_at"], p["number"])):
        user = pull.get("user") or {"login": "ghost"}  # the account was deleted
        login = user["login"]
        if not is_person(login, user.get("type"), owner):
            continue
        if not re.fullmatch(LOGIN, login):
            raise Trouble(f"pull request {pull['number']} has an author whose login is not one: {login!r}")
        person = found.setdefault(login.lower(), Person(login, (pull["merged_at"], pull["number"])))
        if (kind := kind_of(pull.get("title", ""))) not in person.kinds:
            person.kinds.append(kind)

    named: dict[str, tuple[str, str | None, str, str]] = {}  # login: login, number, when, commit
    for commit in source.commits():
        when, sha = commit["commit"]["committer"]["date"], commit["sha"]
        for m in COAUTHOR.finditer(commit["commit"]["message"]):
            key = m["login"].lower()
            if key not in named or when < named[key][2]:
                named[key] = (m["login"], m["id"], when, sha)
    for key, (login, number, when, sha) in named.items():
        if key in found or not is_person(login, None, owner):
            continue
        user = source.user(login, number)
        if user is None:
            print(f"contributors: no GitHub account for the co-author {login}; left out", file=sys.stderr)
            continue
        login = user["login"]
        if re.fullmatch(LOGIN, login) and is_person(login, user.get("type"), owner):
            person = found.setdefault(login.lower(), Person(login, (when, 0), ["code"], sha))
            if person.commit and when < person.first[0]:  # named under two logins: the earlier commit counts
                person.first, person.commit = (when, 0), sha
    return sorted(found.values(), key=lambda p: (p.first, p.login.lower()))


# --- the table ------------------------------------------------------------------------------------------------------


def clean_name(name: str | None, login: str) -> str:
    """A display name as plain text for HTML: one line, no markup, not endless, escaped. The login if nothing is left."""
    text = "".join(" " if c.isspace() or unicodedata.category(c) == "Cc" else c for c in name or "")
    # invisible characters can turn the text around them; the two joiners are part of real names
    text = "".join(c for c in text if c in "\u200c\u200d" or unicodedata.category(c) not in ("Cf", "Cn", "Co", "Cs"))
    text = re.sub(r"<[^>]*>", "", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = " ".join(re.sub(r"[<>\[\]`*_~|\\]", "", text).split())
    if len(text) > NAME_MAX:
        text = text[: NAME_MAX - 1].rstrip() + "…"
    if not any(unicodedata.category(c)[0] in "LNS" for c in text):
        text = login
    return html.escape(text)


def work_link(person: Person, repo: str) -> str:
    if person.commit:
        return f"https://github.com/{repo}/commit/{person.commit}"
    return f"https://github.com/{repo}/pulls?q=is%3Apr+is%3Amerged+author%3A{person.login}"


def cell_for(person: Person, repo: str, name: str, old: str | None) -> str:
    """Their cell. Kinds already in ``old`` stay; ours are added when it does not link to their work yet."""
    ours = OUR_CELL.fullmatch(old) if old else None
    if old and not ours:
        return old  # somebody laid this one out by hand
    link = work_link(person, repo)
    kinds = ours["kinds"].strip() if ours else ""
    if not person.commit:  # older cells link to all their pull requests; link to the merged ones
        kinds = re.sub(rf'(/pulls\?q=is%3Apr)(\+author%3A{person.login}")', r"\1+is%3Amerged\2", kinds, flags=re.I)
    if link.lower() not in kinds.lower():
        new = [k for k in KINDS if k in person.kinds and f'title="{KINDS[k]}"' not in kinds]
        kinds = " · ".join([kinds] * bool(kinds) + [f'<a href="{link}" title="{KINDS[k]}">{k}</a>' for k in new])
    who = person.login
    return (
        f'<td align="center" valign="top" width="20%"><a href="https://github.com/{who}">'
        f'<img src="https://github.com/{who}.png?size=100" width="100px;" alt="{who}"/><br /><sub><b>{name}</b></sub></a><br />{kinds}</td>'
    )


def login_of(cell: str) -> str:
    for pattern in CELL_LOGIN:
        if m := pattern.search(cell):
            return m.group(1).lower()
    return ""


def read_cells(text: str) -> tuple[re.Match, str, list[str]]:
    """(the marked section, its table, the cells). Trouble when rewriting it could lose something."""
    sections = list(SECTION.finditer(text))
    if len(sections) != 1 or text.count("ALL-CONTRIBUTORS-LIST:") != 2:
        raise Trouble("the README needs exactly one pair of ALL-CONTRIBUTORS-LIST markers")
    table = TABLE.search(sections[0]["body"])
    if not table:
        raise Trouble("there is no <table> between the ALL-CONTRIBUTORS-LIST markers")
    cells = CELL.findall(table.group())
    rest = re.sub(r"</?(?:table|tbody|tr)>", "", CELL.sub("", table.group())).strip()
    if rest:
        raise Trouble(f"the Contributors table holds something that is not a cell: {rest[:80]!r}")
    return sections[0], table.group(), cells


def missing(text: str, credited: list[Person]) -> list[Person]:
    there = {login_of(c) for c in read_cells(text)[2]}
    return [p for p in credited if p.login.lower() not in there]


def rewrite(text: str, credited: list[Person], source, repo: str) -> str:
    section, table, cells = read_cells(text)
    by_login: dict[str, str] = {}
    by_hand = []
    wanted = {p.login.lower() for p in credited}
    for cell in cells:
        login = login_of(cell)
        if login in wanted and login not in by_login:
            by_login[login] = cell
        else:
            by_hand.append(cell)
    new = []
    for person in credited:
        old = by_login.get(person.login.lower())
        account = source.user(person.login)
        if account is None and old:  # nothing known about the name: keep the one that is there
            shown = re.search(r"<b>(.*?)</b>", old, re.S)
            name = shown.group(1) if shown else html.escape(person.login)
        else:
            name = clean_name((account or {}).get("name"), person.login)
        new.append(cell_for(person, repo, name, old))
    new += by_hand
    rows = [new[i : i + PER_ROW] for i in range(0, len(new), PER_ROW)]
    lines = ["<table>", "  <tbody>"]
    for row in rows:
        lines += ["    <tr>", *(f"      {cell}" for cell in row), "    </tr>"]
    lines += ["  </tbody>", "</table>"]
    body = section["body"].replace(table, "\n".join(lines))
    out = text[: section.start("body")] + body + text[section.end("body") :]
    if {login_of(c) for c in cells} - {login_of(c) for c in read_cells(out)[2]} or len(new) < len(cells):
        raise Trouble("the new table would lose somebody; nothing written")
    return out


# --- the issue ------------------------------------------------------------------------------------------------------


def issue_body(absent: list[Person]) -> str:
    # links, not @names: a mention would notify them about our own to-do
    who = "\n".join(f"- [{p.login}](https://github.com/{p.login})" for p in absent)
    return (
        f"Their work is merged, but the README's Contributors table does not show them yet:\n\n{who}\n\n"
        "Run `python3 scripts/contributors.py --write` in a checkout of `main` and open a pull request with the change. "
        "No release goes out before that. This issue closes by itself once everyone is in the table."
    )


def update_issue(github: GitHub, absent: list[Person]) -> str:
    """One open issue while somebody is missing, none when nobody is. Only issues this repository wrote are touched."""
    ours = {ISSUE_BOT, github.repo.split("/")[0].lower()}
    found = [
        i
        for i in github.pages("issues?state=open&sort=created&direction=asc&per_page=100")
        if i["title"] == ISSUE_TITLE and "pull_request" not in i and (i.get("user") or {}).get("login", "").lower() in ours
    ]
    base = f"{API}/repos/{github.repo}/issues"
    if absent and not found:
        return f"opened issue #{github.call(base, 'POST', {'title': ISSUE_TITLE, 'body': issue_body(absent)})[0]['number']}"
    if absent:
        if found[0].get("body") != issue_body(absent):
            github.call(f"{base}/{found[0]['number']}", "PATCH", {"body": issue_body(absent)})
        found, done = found[1:], f"issue #{found[0]['number']} is up to date"
    else:
        done = "no issue needed"
    for issue in found:
        github.call(f"{base}/{issue['number']}", "PATCH", {"state": "closed", "state_reason": "completed"})
        done += f"; closed issue #{issue['number']}"
    return done


def run(args: argparse.Namespace) -> int:
    source = Saved(args.saved) if args.saved else GitHub(args.repo, os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    if args.update_issue and not (isinstance(source, GitHub) and source.token):
        raise Trouble("--update-issue needs GITHUB_TOKEN, and not --from")
    text = args.readme.read_bytes().decode("utf-8")
    credited = people(source, args.repo.split("/")[0])
    absent = missing(text, credited)
    if args.write:
        out = rewrite(text, credited, source, args.repo)
        if out != text:
            args.readme.write_bytes(out.encode("utf-8"))
        added = f"added {', '.join(p.login for p in absent)}" if absent else "nobody was missing"
        print(f"contributors: {added}; {args.readme.name} {'updated' if out != text else 'unchanged'}")
        return 0
    if absent:
        print("contributors: merged work, but not in the README's Contributors table:")
        print("\n".join(f"  {p.login}" for p in absent))
        print("add them: python3 scripts/contributors.py --write")
    else:
        print(f"contributors: all {len(credited)} people with merged work are in the README")
    if args.update_issue:
        print(f"contributors: {update_issue(source, absent)}")
        return 0
    return 1 if absent else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="list who is missing; exit 1 when someone is")
    mode.add_argument("--write", action="store_true", help="bring the table up to date")
    ap.add_argument("--update-issue", action="store_true", help=f'with --check: open, update or close "{ISSUE_TITLE}"')
    ap.add_argument("--from", dest="saved", type=Path, metavar="FILE", help="saved API answers instead of the network")
    ap.add_argument("--readme", type=Path, default=README)
    ap.add_argument("--repo", default=default_repo(), help="owner/name (default: from the origin remote)")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        ap.error("no --repo and no GitHub origin remote")
    if args.update_issue and not args.check:
        ap.error("--update-issue goes with --check")
    try:
        return run(args)
    except Trouble as e:
        print(f"contributors: {e}", file=sys.stderr)
    except Exception as e:  # an answer of an unexpected shape; Python's own exit code 1 would read as "someone is missing"
        print(f"contributors: unexpected {type(e).__name__}: {e}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
