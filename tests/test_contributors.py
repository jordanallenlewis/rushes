"""scripts/contributors.py: everyone whose change was merged is in the README, and nobody drops out (no network)."""

import importlib.util
import io
import json
import re
import sys
import urllib.error
from pathlib import Path

import pytest
import yaml

from .clock import sleep_here

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("contributors", ROOT / "scripts" / "contributors.py")
contributors = importlib.util.module_from_spec(_spec)
sys.modules["contributors"] = contributors  # dataclasses look the module up while the class is built
_spec.loader.exec_module(contributors)

START = "<!-- ALL-CONTRIBUTORS-LIST:START - Do not remove or modify this section -->\n<!-- prettier-ignore-start -->\n"
END = "\n<!-- prettier-ignore-end -->\n<!-- ALL-CONTRIBUTORS-LIST:END -->"
WORK = '<a href="https://github.com/o/r/pulls?q=is%3Apr+is%3Amerged+author%3A{0}" title="{1}">{2}</a>'


def pull(n, login, day=None, title="fix: x", kind="User"):
    """A closed pull request; merged on ``day`` of the month, or not at all."""
    when = f"2026-01-{day:02}T00:00:00Z" if day else None
    return {"number": n, "title": title, "merged_at": when, "user": {"login": login, "type": kind}}


def commit(message, day=1, sha="c0ffee"):
    return {"sha": sha, "commit": {"message": message, "committer": {"date": f"2026-01-{day:02}T00:00:00Z"}}}


def cell(login, kinds, name=None):
    return (
        f'<td align="center" valign="top" width="20%"><a href="https://github.com/{login}"><img src="https://github.com/{login}.png'
        f'?size=100" width="100px;" alt="{login}"/><br /><sub><b>{name or login}</b></sub></a><br />{kinds}</td>'
    )


def readme(*cells):
    rows = "".join(f"      {c}\n" for c in cells)
    return f"# Before\n\n{START}<table>\n  <tbody>\n    <tr>\n{rows}    </tr>\n  </tbody>\n</table>{END}\n\nAfter\n"


@pytest.fixture
def table(tmp_path):
    """Run the script on a README and saved answers: (exit code, the README afterwards)."""
    file, saved = tmp_path / "README.md", tmp_path / "api.json"

    def go(mode, text, pulls, commits=(), users=None):
        file.write_bytes(text.encode("utf-8"))
        saved.write_text(json.dumps({"pulls": pulls, "commits": list(commits), "users": users or {}}), encoding="utf-8")
        code = contributors.main([mode, "--repo", "o/r", "--readme", str(file), "--from", str(saved)])
        return code, file.read_bytes().decode("utf-8")

    return go


def logins(text):
    return [contributors.login_of(c) for c in contributors.read_cells(text)[2]]


def test_everyone_merged_is_added_in_the_order_of_their_first_merge(table):
    pulls = [
        pull(1, "zoe", 9),
        pull(2, "ann", 5, "docs(cli): y"),
        pull(3, "zoe", 3, "test: z"),
        pull(4, "never"),
        *[pull(10 + i, f"p{i}", 10 + i) for i in range(5)],
    ]
    code, out = table("--write", readme(), pulls, users={"ann": {"login": "ann", "name": "Ann Lee"}})
    assert code == 0
    assert logins(out) == ["zoe", "ann", "p0", "p1", "p2", "p3", "p4"]
    assert [row.count("<td") for row in out.split("<tr>")[1:]] == [5, 2]
    assert cell("ann", WORK.format("ann", "Documentation", "docs"), "Ann Lee") in out
    assert WORK.format("zoe", "Code", "code") + " · " + WORK.format("zoe", "Tests", "tests") in out
    assert out.startswith("# Before\n\n" + START) and out.endswith(END + "\n\nAfter\n")


def test_a_second_run_changes_nothing(table):
    pulls = [pull(1, "zoe", 2), pull(2, "ann", 1)]
    commits = [commit("feat: x\n\nCo-authored-by: Kim <5+kim@users.noreply.github.com>")]
    users = {"zoe": {"login": "zoe", "name": "Z & <b>Z</b>"}, "kim": {"login": "kim", "name": None}}
    before = readme(cell("idea", "ideas"), cell("ann", WORK.format("ann", "Tests", "tests")))
    _, once = table("--write", before, pulls, commits, users)
    assert once != before
    assert table("--write", once, pulls, commits, users) == (0, once)


def test_cells_written_by_hand_are_kept(table):
    idea = cell("Idea-Giver", '<a href="https://github.com/o/r/issues/7" title="Ideas">ideas</a>', "The Idea")
    homepage = '<td align="center"><a href="https://example.com"><img src="x.png" alt=""/><b>No Login</b></a> bug reports</td>'
    own_layout = '<td><a href="https://github.com/ann">Ann, who drew the logo</a></td>'
    kinds = '<a href="https://github.com/o/r/pulls?q=is%3Apr+author%3AZoe" title="Documentation">docs</a> · talks'
    pulls = [pull(1, "Zoe", 2), pull(2, "ann", 3), pull(3, "new", 1)]
    code, out = table("--write", readme(idea, homepage, own_layout, cell("Zoe", kinds, "Zoe Z")), pulls)
    assert code == 0
    for kept in (idea, homepage, own_layout):
        assert kept in out
    # still "docs" and "talks", not the "code" the title suggests; the link now shows the merged ones
    assert cell("Zoe", WORK.format("Zoe", "Documentation", "docs") + " · talks", "Zoe Z") in out
    assert logins(out) == ["new", "zoe", "ann", "idea-giver", ""]


def test_a_first_merge_adds_to_what_somebody_was_thanked_for_before(table):
    ideas = '<a href="https://github.com/o/r/issues/7" title="Ideas">ideas</a>'
    _, out = table("--write", readme(cell("ann", ideas)), [pull(1, "ann", 1)])
    assert cell("ann", f"{ideas} · {WORK.format('ann', 'Code', 'code')}") in out


def test_a_table_it_cannot_read_whole_is_not_rewritten(table):
    pulls = [pull(1, "ann", 1)]
    good = readme()
    for bad in (
        good.replace("  <tbody>", "  <tbody>\n<caption>Written by hand</caption>"),
        good.replace("LIST:END", "LIST-END"),
        good + START + END,
        good.replace("<table>", "").replace("</table>", ""),
    ):
        assert table("--write", bad, pulls) == (2, bad)
        assert table("--check", bad, pulls) == (2, bad)


def test_bots_and_ai_tools_are_left_out_and_the_owner_is_credited(table, capsys):
    pulls = [
        pull(1, "ann", 1),
        pull(2, "dependabot[bot]", 2, kind="Bot"),
        pull(3, "Copilot", 3, kind="Bot"),
        pull(4, "helper", 3, kind="Bot"),
        pull(5, "O", 4),
        {**pull(6, "gone", 5), "user": None},
    ]
    trailers = """feat: x

Co-authored-by: Claude <81847+claude@users.noreply.github.com>
Co-authored-by: Tool <noreply@example.com>
Co-authored-by: dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>
Co-authored-by: Secret Bot <9+quiet@users.noreply.github.com>
Co-authored-by: Nobody <8+nobody@users.noreply.github.com>
co-authored-by: Kim <5+kim@users.noreply.github.com>"""
    users = {"quiet": {"login": "quiet", "type": "Bot"}, "kim": {"login": "kim", "type": "User", "name": "Kim"}}
    code, out = table("--write", readme(), pulls, [commit(trailers, day=20, sha="abc123")], users)
    assert (code, logins(out)) == (0, ["ann", "o", "kim"])
    assert cell("kim", '<a href="https://github.com/o/r/commit/abc123" title="Code">code</a>', "Kim") in out
    assert "nobody" in capsys.readouterr().err


def test_check_lists_who_is_missing(table, capsys):
    pulls = [pull(1, "Ann", 1), pull(2, "zoe", 2)]
    assert table("--check", readme(cell("ann", "code")), pulls)[0] == 1
    shown = capsys.readouterr().out
    assert "  zoe\n" in shown and "Ann" not in shown
    assert table("--check", readme(cell("ann", "code"), cell("zoe", "code")), pulls)[0] == 0


@pytest.mark.parametrize(
    "name, shown",
    [
        ('<img src=x onerror="alert(1)">Eve', "Eve"),
        ("Eve</b></td></tr></table>\n\n# Hacked", "Eve # Hacked"),
        ("<!-- ALL-CONTRIBUTORS-LIST:END -->", "eve"),
        ("[Eve](https://example.com) **bold** `x`", "Eve bold x"),
        ('Eve "&quot;" & <scr<b>ipt>', "Eve &quot;&amp;quot;&quot; &amp; ipt"),
        ("a\u202eb\u200b\x00c\r\nd\u2028e", "ab c d e"),
        ("\u200d\u200d", "eve"),
        ("  ", "eve"),
        (None, "eve"),
        ("金糸雀", "金糸雀"),
        ("x" * 500, "x" * (contributors.NAME_MAX - 1) + "…"),
    ],
)
def test_a_hostile_name_is_only_text(table, name, shown):
    pulls, users = [pull(1, "eve", 1), pull(2, "zoe", 2)], {"eve": {"login": "eve", "name": name}}
    code, out = table("--write", readme(), pulls, users=users)
    assert (code, logins(out)) == (0, ["eve", "zoe"])
    assert cell("eve", WORK.format("eve", "Code", "code"), shown) in out
    assert table("--write", out, pulls, users=users) == (0, out)


# --- the network ----------------------------------------------------------------------------------------------------


class Answer(io.BytesIO):
    def __init__(self, data, link=""):
        super().__init__(json.dumps(data).encode())
        self.headers = {"Link": link}


@pytest.fixture
def github(monkeypatch, tmp_path):
    """Serve ``answers`` by address (a value, a function, or an exception to raise): (answers, requests, run)."""
    answers, requests = {}, []

    def urlopen(req, timeout):
        path = req.full_url.removeprefix(contributors.API)
        requests.append((req.method, path, json.loads(req.data) if req.data else None, req.get_header("Authorization")))
        found = answers[path] if req.method == "GET" else {"number": 77}
        if isinstance(found, Exception):
            raise found
        return found() if callable(found) else Answer(found)

    monkeypatch.setattr(contributors.urllib.request, "urlopen", urlopen)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    sleep_here(monkeypatch, lambda s: None)
    file = tmp_path / "README.md"

    def run(text, *mode):
        file.write_bytes(text.encode("utf-8"))
        return contributors.main([*mode, "--repo", "o/r", "--readme", str(file)]), file.read_bytes().decode("utf-8")

    return answers, requests, run


PULLS = "/repos/o/r/pulls?state=closed&sort=created&direction=asc&per_page=100"
COMMITS = "/repos/o/r/commits?per_page=100"
ISSUES = "/repos/o/r/issues?state=open&sort=created&direction=asc&per_page=100"


def http_error(code):
    return urllib.error.HTTPError("https://api.github.com/x", code, "no", {}, None)


def test_every_page_is_read(github):
    answers, requests, run = github

    def paged(path, first, second):
        links = f'<{contributors.API}{path}&page=2>; rel="next", <{contributors.API}/last>; rel="last"'
        answers[path] = lambda: Answer(first, links)
        answers[path + "&page=2"] = second

    paged(PULLS, [pull(1, "ann", 1)], [pull(2, "zoe", 2)])
    paged(COMMITS, [commit("x")], [commit("y\n\nCo-authored-by: Kim <kim@users.noreply.github.com>", 3)])
    for login in ("ann", "zoe", "kim"):
        answers[f"/users/{login}"] = {"login": login, "name": login.title(), "type": "User"}
    code, out = run(readme(), "--write")
    assert (code, logins(out)) == (0, ["ann", "zoe", "kim"])
    assert "<b>Zoe</b>" in out
    assert {auth for *_, auth in requests} == {"Bearer t0ken"}


def test_a_co_author_who_changed_their_login_is_found_by_number(github):
    answers, _, run = github
    answers[PULLS] = [pull(1, "ann", 1)]
    answers[COMMITS] = [commit("x\n\nCo-authored-by: Kim <5+old-kim@users.noreply.github.com>")]
    answers["/user/5"] = {"login": "new-kim", "type": "User"}
    assert run(readme(cell("ann", "code"), cell("new-kim", "code")), "--check")[0] == 0


@pytest.mark.parametrize(
    "path, failure",
    [
        (PULLS, urllib.error.URLError("no network")),
        (PULLS, http_error(403)),
        (PULLS, http_error(404)),
        (PULLS, http_error(502)),
        (PULLS, TimeoutError("slow")),
        (PULLS, {"message": "API rate limit exceeded"}),
        (PULLS, []),
        (PULLS, [{"merged_at": "2026-01-01T00:00:00Z"}]),
        (COMMITS, http_error(500)),
        ("/users/ann", http_error(429)),
    ],
)
def test_an_api_failure_is_a_failure_and_the_table_stays(github, capsys, path, failure):
    answers, _, run = github
    answers.update({PULLS: [pull(1, "ann", 1)], COMMITS: [], "/users/ann": {"login": "ann", "name": "Ann"}})
    answers[path] = failure
    before = readme(cell("zoe", "code"))
    assert run(before, "--write") == (2, before)
    if path != "/users/ann":  # --check needs no names
        assert run(before, "--check") == (2, before)
    assert capsys.readouterr().err.startswith("contributors: ")


def test_a_busy_github_is_asked_again(github):
    answers, requests, run = github
    turns = iter([http_error(502), None])

    def pulls():
        if busy := next(turns):
            raise busy
        return Answer([pull(1, "ann", 1)])

    answers.update({PULLS: pulls, COMMITS: []})
    assert run(readme(cell("ann", "code")), "--check")[0] == 0
    assert [path for _, path, *_ in requests] == [PULLS, PULLS, COMMITS]


def test_one_issue_is_opened_updated_and_closed(github):
    answers, requests, run = github

    def writes(text):
        requests.clear()
        assert run(text, "--check", "--update-issue") == (0, text)
        return [(method, path, body) for method, path, body, _ in requests if method != "GET"]

    def issue(n, who="github-actions[bot]", body="old", **more):
        return {"number": n, "title": contributors.ISSUE_TITLE, "body": body, "user": {"login": who}, **more}

    answers.update({PULLS: [pull(1, "ann", 1)], COMMITS: [], ISSUES: [issue(3, "stranger"), issue(4, pull_request={})]})
    body = contributors.issue_body([contributors.Person("ann", ("", 1))])
    assert "[ann](https://github.com/ann)" in body and "@" not in body  # a mention would notify them
    absent, there = readme(), readme(cell("ann", "code"))
    assert writes(absent) == [("POST", "/repos/o/r/issues", {"title": contributors.ISSUE_TITLE, "body": body})]
    assert writes(there) == []
    closed = {"state": "closed", "state_reason": "completed"}
    answers[ISSUES] = [issue(5), issue(6)]
    assert writes(absent) == [("PATCH", "/repos/o/r/issues/5", {"body": body}), ("PATCH", "/repos/o/r/issues/6", closed)]
    answers[ISSUES] = [issue(5, body=body)]
    assert writes(absent) == []
    assert writes(there) == [("PATCH", "/repos/o/r/issues/5", closed)]
    answers[PULLS] = http_error(403)
    requests.clear()
    assert run(there, "--check", "--update-issue")[0] == 2
    assert {method for method, *_ in requests} == {"GET"}  # not known: the issue is left alone


# --- this repository ------------------------------------------------------------------------------------------------


def test_our_own_table_can_be_rewritten_without_losing_anybody():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    there = logins(text)
    assert len(there) >= 10 and "" not in there and len(set(there)) == len(there)
    assert contributors.rewrite(text, [], None, "o/r") == text


def test_our_own_cells_are_what_the_script_writes(tmp_path):
    """The people with merged pull requests come first, and writing them again changes nothing."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    saved = tmp_path / "api.json"
    saved.write_text('{"pulls": [], "commits": [], "users": {}}', encoding="utf-8")
    link = r'href="https://github\.com/([^/"]+/[^/"]+)/pulls\?q=is%3Apr\+is%3Amerged\+author%3A([^"]+)"'
    merged = [m for c in contributors.read_cells(text)[2] if (m := re.search(link, c))]
    assert len(merged) >= 10
    credited = [contributors.Person(m[2], ("", n), ["code"]) for n, m in enumerate(merged)]
    assert contributors.missing(text, credited) == []
    assert contributors.rewrite(text, credited, contributors.Saved(saved), merged[0][1]) == text


def workflow(name):
    return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))


def test_the_workflow_checks_main_and_can_write_nothing_but_issues():
    wf = workflow("contributors.yml")
    assert wf[True]["push"] == {"branches": ["main"]} and wf[True]["schedule"] and "workflow_dispatch" in wf[True]
    assert wf["permissions"] == {}
    (job,) = wf["jobs"].values()
    assert job["permissions"] == {"contents": "read", "pull-requests": "read", "issues": "write"}
    assert any("contributors.py --check --update-issue" in s.get("run", "") for s in job["steps"])


def test_nothing_is_released_while_somebody_is_missing():
    jobs = workflow("release.yml")["jobs"]
    (step,) = [s for s in jobs["verify"]["steps"] if "contributors.py" in s.get("run", "")]
    assert step["run"] == "python3 scripts/contributors.py --check" and "continue-on-error" not in step
    assert jobs["verify"]["permissions"]["pull-requests"] == "read"

    def waits_for_verify(name):
        needs = jobs[name].get("needs", [])
        return name == "verify" or any(waits_for_verify(n) for n in ([needs] if isinstance(needs, str) else needs))

    assert all(waits_for_verify(name) for name in jobs)
    assert not re.search(r"always\(\)|!cancelled\(\)", str(jobs))
