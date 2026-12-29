"""scripts/pr_review.py: the deterministic PR checks, on fixture pull requests (no network)."""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
_spec = importlib.util.spec_from_file_location("pr_review", ROOT / "scripts" / "pr_review.py")
pr_review = importlib.util.module_from_spec(_spec)
sys.modules["pr_review"] = pr_review  # dataclasses look the module up while the class is built
_spec.loader.exec_module(pr_review)

SCRUB = (ROOT / "scripts" / "scrub_check.sh").read_text()
BODY = """## What and why

Status now fails with a clear message when the take folder does not exist, instead of a traceback. Closes #15.

## How I verified it

uv run pytest -q tests/test_cli.py

## Checklist

- [x] The PR title is a Conventional Commit subject
- [x] Tests
- [ ] Docs updated
"""


def pr(title="fix(cli): fail clearly when the take folder is missing", body=BODY, labels=(), user="contributor", **kw):
    return {
        "title": title,
        "body": body,
        "labels": [{"name": n} for n in labels],
        "mergeable": True,
        "mergeable_state": "clean",
        "user": {"login": user, "type": "User"},
        "head": {"sha": "a" * 40},
        **kw,
    }


def f(name, add=5, dele=1, patch=None, status="modified"):
    return {
        "filename": name,
        "status": status,
        "additions": add,
        "deletions": dele,
        "changes": add + dele,
        "patch": patch if patch is not None else "@@ -1 +1 @@\n-old\n+new line\n",
    }


def commit(msg, email="dev@users.noreply.github.com", sha="c" * 40):
    return {"sha": sha, "commit": {"message": msg, "author": {"email": email}}}


GOOD_FILES = [f("src/rushes/cli.py"), f("tests/test_cli.py"), f("changelog.d/31.fixed.md", status="added")]


def run(p=None, files=GOOD_FILES, commits=None, **kw):
    kw.setdefault("scrub_text", SCRUB)
    return pr_review.review(p or pr(), files, commits or [commit("fix(cli): fail clearly")], **kw)


def joined(items):
    return "\n".join(items)


def test_good_pr_passes_with_no_notes():
    r = run()
    assert r.ok and r.must == [] and r.suggest == []
    text = pr_review.render(r, "a" * 40, "contributor")
    assert text.startswith(pr_review.MARKER)
    assert "Nothing blocking" in text and "Must fix" not in text and "@contributor" in text


def test_the_owner_is_named_without_a_mention():
    for r in (run(), run(files=[f("src/rushes/cli.py"), f("tests/test_cli.py")])):  # one that passes, one that does not
        text = pr_review.render(r, "a" * 40, pr_review.OWNER)
        assert f"Thanks {pr_review.OWNER}!" in text and "@" + pr_review.OWNER not in text


def test_missing_tests_is_a_suggestion():
    r = run(files=[f("src/rushes/cli.py"), f("changelog.d/31.fixed.md", status="added")])
    assert r.ok
    assert "**Tests:**" in joined(r.suggest)


def test_missing_changelog_fragment_fails_unless_labelled():
    files = [f("src/rushes/cli.py"), f("tests/test_cli.py")]
    r = run(files=files)
    assert not r.ok and "**Changelog:**" in joined(r.must) and "changelog.d/" in joined(r.must)
    text = pr_review.render(r, "a" * 40, "contributor")
    assert "Must fix" in text and "`pr-review` check passes once" in text
    assert run(p=pr(labels=["no-changelog"]), files=files).ok


def test_editing_changelog_md_asks_to_move_the_line_into_a_fragment():
    files = [f("src/rushes/cli.py"), f("tests/test_cli.py"), f("CHANGELOG.md")]
    r = run(p=pr(number=27, maintainer_can_modify=True), files=files)
    assert not r.ok
    must = joined(r.must)
    assert "changelog.d/27.fixed.md" in must and "Allow edits by maintainers" in must
    assert must.count("**Changelog:**") == 1  # one note, not a second "no fragment" one
    assert run(p=pr(labels=["release"]), files=[f("CHANGELOG.md"), f("pyproject.toml")]).ok  # the release PR writes it


def test_fragment_names_are_checked():
    good = ["changelog.d/27.added.md", "changelog.d/+linkedin-preset.changed.md", "changelog.d/5.security.md"]
    for name in good:
        assert run(files=[f("src/rushes/cli.py"), f("tests/test_cli.py"), f(name, status="added")]).ok, name
    for name in ["changelog.d/27.feature.md", "changelog.d/linkedin.added.md", "changelog.d/27.added.txt"]:
        r = run(files=[f("src/rushes/cli.py"), f("tests/test_cli.py"), f(name, status="added")])
        assert not r.ok and "fragment name" in joined(r.must), name
    assert run(files=[f("docs/how-to/x.md"), f("changelog.d/README.md")]).ok


def test_ai_trailer_fails_in_commits_and_description():
    trailer = "Co-authored-by: " + "Cl" + "aude <noreply@anthr" + "opic.com>"
    r = run(commits=[commit("fix(cli): x\n\n" + trailer)])
    assert not r.ok and "**Attribution:**" in joined(r.must)
    r = run(p=pr(body=BODY + "\n\U0001f916 Generated with " + "Cl" + "aude Code\n"))
    assert not r.ok and "the PR description" in joined(r.must)
    r = run(p=pr(body=BODY + "\nhttps://" + "cl" + "aude.ai/code/" + "session_x\n"))
    assert not r.ok


def test_human_co_author_is_welcome():
    r = run(commits=[commit("fix(cli): x\n\nCo-authored-by: Ada Lovelace <ada@users.noreply.github.com>")])
    assert r.ok


def test_huge_diff_and_many_areas_are_suggestions():
    files = [f(f"src/rushes/m{i}.py", add=40) for i in range(12)] + [
        f("tests/test_m.py", add=50),
        f("changelog.d/31.added.md", status="added"),
        f("ui/src/App.svelte"),
        f(".github/workflows/ci.yml"),
    ]
    r = run(files=files)
    assert r.ok
    s = joined(r.suggest)
    assert "**Size:**" in s and "16 files" in s and "**Focus:**" in s


def test_lockfiles_do_not_count_towards_size():
    r = run(files=GOOD_FILES + [f("uv.lock", add=5000)])
    assert "**Size:**" not in joined(r.suggest)


def test_bad_title_and_empty_body_fail():
    r = run(p=pr(title="Update cli.py", body=""))
    m = joined(r.must)
    assert "**PR title**" in m and "**Description:**" in m


def test_unticked_checklist_and_missing_issue_link_for_features():
    body = BODY.replace("[x]", "[ ]").replace(" Closes #15.", "")
    r = run(p=pr(title="feat(cli): add a status flag", body=body))
    s = joined(r.suggest)
    assert r.ok and "**Checklist:**" in s and "**Issue link:**" in s


def test_bots_skip_the_description_rules():
    r = run(
        p=pr(title="build(deps): bump x from 1 to 2", body="", user="dependabot[bot]")
        | {"user": {"login": "dependabot[bot]", "type": "Bot"}},
        files=[f("uv.lock")],
    )
    assert r.ok


def test_the_ending_a_bot_adds_to_its_title_does_not_count():
    bot = {"user": {"login": "dependabot[bot]", "type": "Bot"}}
    bump = "chore(deps): bump peter-evans/create-pull-request from 8.1.3 to 8.1.4"
    ending = " in the actions-minor-patch group across 1 directory"
    assert run(p=pr(title=bump + ending, body="", user="dependabot[bot]") | bot, files=[f("uv.lock")]).ok
    assert run(p=pr(title=bump + ending.partition(" across")[0], body="", user="dependabot[bot]") | bot, files=[f("uv.lock")]).ok
    assert "**PR title**" in joined(run(p=pr(title=bump + ending)).must)  # a person can shorten it
    long = bump.replace("8.1.4", "8.1.4" + "x" * 40)
    assert "**PR title**" in joined(
        run(p=pr(title=long + ending, body="", user="dependabot[bot]") | bot, files=[f("uv.lock")]).must
    )


def test_private_data_in_added_lines_fails():
    for line in [
        "+path = '/ho" + "me/alice/takes/a.mp4'",
        "+HOST = '192.168.1.20'",
        "+mail = 'alice@gmail.com'",
        "+token = 'ghp_" + "a" * 36 + "'",
    ]:
        r = run(files=GOOD_FILES + [f("docs/how-to/x.md", patch="@@ -0,0 +1 @@\n" + line + "\n")])
        assert not r.ok and "**Private data:**" in joined(r.must), line
    r = run(files=GOOD_FILES + [f("docs/x.md", patch="@@ -0,0 +1 @@\n+mail user@example.com, path /path/to/take\n")])
    assert r.ok


def test_a_version_in_a_lock_file_is_not_an_address():
    version = [
        '+version = "10.4.5.76"',
        '+    { url = "https://files.pythonhosted.org/packages/d6/f1/somelib-10.4.5.76-py3-none-win_amd64.whl", size = 1 },',
    ]
    r = run(files=GOOD_FILES + [f("uv.lock", patch="@@ -0,0 +1,2 @@\n" + "\n".join(version) + "\n")])
    assert r.ok, r.must
    # an address in a lock file is still an address, and a version elsewhere is not excused
    for name, line in [("uv.lock", '+registry = "http://10.4.5.76/simple"'), ("docs/x.md", version[0])]:
        r = run(files=GOOD_FILES + [f(name, patch="@@ -0,0 +1 @@\n" + line + "\n")])
        assert "a private IP address" in joined(r.must), line


def test_binary_and_media_files_fail_unless_allowed():
    files = GOOD_FILES + [
        {"filename": "examples/clip.mp4", "status": "added", "additions": 0, "deletions": 0, "changes": 0, "patch": None}
    ]
    assert "examples/clip.mp4" in joined(run(files=files).must)
    assert run(p=pr(labels=["binary-ok"]), files=files).ok
    big = GOOD_FILES + [f("docs/data.json", patch=None) | {"patch": None}]
    assert "1.5 MB" in joined(run(files=big, sizes={"docs/data.json": 1_500_000}).must)
    lock = GOOD_FILES + [f("uv.lock", add=3)]  # written by a tool: over 1 MB is normal for it
    assert run(files=lock, sizes={"uv.lock": 1_500_000}).ok
    assert "6.0 MB): no binaries, media or files over 5 MB" in joined(run(files=lock, sizes={"uv.lock": 6_000_000}).must)


def test_a_text_file_with_no_patch_is_a_truncated_diff_not_a_binary():
    """GitHub sends no patch and 0 changes for a text file past its diff limit (a very large PR)."""
    cut = {"filename": "tests/test_big.py", "status": "modified", "additions": 0, "deletions": 0, "changes": 0, "patch": None}
    assert run(files=GOOD_FILES + [cut]).ok
    blob = cut | {"filename": "assets/blob.bin"}
    assert "assets/blob.bin" in joined(run(files=GOOD_FILES + [blob]).must)


def test_a_vendors_own_licence_needs_a_maintainer():
    patch = '@@ -10,3 +10,3 @@\n dependencies = [\n+  "vendorlib>=2",\n ]\n'
    files, lic = GOOD_FILES + [f("pyproject.toml", patch=patch)], {("pypi", "vendorlib"): "LicenseRef-Vendor-Proprietary"}
    assert "`vendorlib`" in joined(run(files=files, licences=lic).must)
    r = run(p=pr(labels=["licence-ok"]), files=files, licences=lic)
    assert r.ok and "`vendorlib`" in joined(r.suggest) and "permissive licences" not in joined(r.suggest)


def test_new_dependencies_are_flagged_with_their_licence():
    patch = '@@ -10,3 +10,4 @@\n dependencies = [\n+  "somelib>=1.2",\n+  "gpllib>=2",\n ]\n'
    files = GOOD_FILES + [f("pyproject.toml", patch=patch)]
    r = run(files=files, licences={("pypi", "somelib"): "MIT", ("pypi", "gpllib"): "GPL-3.0-only"})
    assert "`somelib` (pypi, MIT)" in joined(r.suggest)
    assert "`gpllib`" in joined(r.must) and "GPL-3.0-only" in joined(r.must)


def test_docs_reminders_for_cli_and_schema():
    files = [
        f("src/rushes/cli.py", patch="@@ -1 +1,2 @@\n+    p.add_argument('--fast')\n"),
        f("tests/test_cli.py"),
        f("changelog.d/31.added.md", status="added"),
        f("src/rushes/schema.py"),
    ]
    s = joined(run(files=files).suggest)
    assert "docs/reference/cli.md" in s and "docs/profile-reference.md" in s


def test_conflicts_fail_and_behind_is_a_note():
    p = pr()
    p["mergeable"], p["mergeable_state"] = False, "dirty"
    assert "**Conflicts**" in joined(run(p=p).must)
    assert "**Behind main** by 3" in joined(run(behind_by=3).suggest)


def test_wip_commits_are_only_a_note():
    r = run(commits=[commit("fix(cli): a"), commit("WIP stuff", sha="d" * 40)])
    assert r.ok and "dddddd" in joined(r.suggest)


@pytest.mark.parametrize("title", ["fix(cli): x", "docs: y"])
def test_comment_footer_names_the_commit(title):
    text = pr_review.render(run(p=pr(title=title)), "abcdef1234" + "0" * 30, "someone")
    assert "Checked at abcdef1" in text and "What the PR bot checks" in text


class _FakeGitHub:
    def __init__(self, pulls):
        self.pulls = pulls

    def pages(self, path, limit=10):
        assert path.startswith("/pulls?state=open")
        return self.pulls


def test_pr_for_head_finds_the_one_open_pr_with_that_head_fork_or_not():
    a, b = "a" * 40, "b" * 40
    gh = _FakeGitHub([{"number": 7, "head": {"sha": a}}, {"number": 9, "head": {"sha": b}}])
    assert pr_review.pr_for_head(gh, b) == 9
    assert pr_review.pr_for_head(gh, "c" * 40) is None
    assert pr_review.pr_for_head(_FakeGitHub([{"number": 1, "head": {"sha": a}}, {"number": 2, "head": {"sha": a}}]), a) is None
    with pytest.raises(SystemExit):
        pr_review.pr_for_head(gh, "main; rm -rf /")


def test_owner_name_and_tracked_site_links_pass_but_untracked_fail():
    site = "https://jor" + "danallenlewis.com/"
    utm = "?ut" + "m_source=%s&ut" + "m_medium=%s&ut" + "m_campaign=rushes"
    ok = [
        "+By Jor" + "dan Allen Lewis.",
        "+[site](" + site + utm % ("github", "readme") + ")",
        "+[space](" + site + utm % ("hf", "space") + ")",
    ]
    bad = ["+[site](" + site + ")", "+[site](" + site + "?ut" + "m_source=x)"]
    pages = "jor" + "danallenlewis.github.io/"
    ok += ["+[web](https://" + pages + "rushes/docs/)", "+[web](https://" + pages + "rushes)"]
    bad += ["+[x](https://" + pages + "other/)", "+[x](https://" + pages + "rushes-evil/)"]
    for line in ok:
        r = run(files=GOOD_FILES + [f("docs/x.md", patch="@@ -0,0 +1 @@\n" + line + "\n")])
        assert "**Private data:**" not in joined(r.must), line
    for line in bad:
        r = run(files=GOOD_FILES + [f("docs/x.md", patch="@@ -0,0 +1 @@\n" + line + "\n")])
        assert "**Private data:**" in joined(r.must), line


def test_funding_yml_owner_handle_passes_but_elsewhere_fails():
    handle = "jor" + "danallenlewis"
    ok = run(files=GOOD_FILES + [f(".github/FUNDING.yml", status="added", patch="@@ -0,0 +1 @@\n+github: [" + handle + "]\n")])
    assert "**Private data:**" not in joined(ok.must)
    extra = run(
        files=GOOD_FILES
        + [f(".github/FUNDING.yml", status="added", patch="@@ -0,0 +1 @@\n+custom: https://" + handle + ".example\n")]
    )
    assert "**Private data:**" in joined(extra.must)


def test_the_owners_contributor_cell_passes_in_the_readme_only():
    handle = "jor" + "danallenlewis"
    cell = (
        f'<td align="center" valign="top" width="20%"><a href="https://github.com/{handle}"><img src="https://github.com/{handle}.png?size=100" width="100px;" alt="{handle}"/>'
        f'</a><a href="https://github.com/{handle}/rushes/pulls?q=is%3Apr+is%3Amerged+author%3A{handle}" title="Code">code</a></td>'
    )
    for name, line, private in (
        ("README.md", cell, False),
        ("docs/people.md", cell, True),
        ("README.md", cell + " " + handle, True),
        ("README.md", f'<a href="https://github.com/{handle}">x</a>', True),
        ("README.md", f"?q=is%3Apr+is%3Amerged+author%3A{handle}2", True),
        ("README.md", f'<a href="https://example.com/?q=is%3Apr+is%3Amerged+author%3A{handle}" title="Code">x</a>', True),
        ("README.md", cell[cell.index("<img") :], True),
        ("README.md", cell.replace(f"{handle}/rushes/pulls", "someone/else/pulls"), True),
    ):
        got = run(files=GOOD_FILES + [f(name, patch="@@ -0,0 +1 @@\n+" + line + "\n")])
        assert ("**Private data:**" in joined(got.must)) is private, (name, line)


def test_sponsors_url_owner_handle_passes_but_other_use_fails():
    handle = "jor" + "danallenlewis"
    ok = run(
        files=GOOD_FILES + [f("README.md", patch="@@ -0,0 +1 @@\n+[Sponsors](https://github.com/sponsors/" + handle + ")\n")]
    )
    assert "**Private data:**" not in joined(ok.must)
    for line in (
        "[me](https://example.com/" + handle + ")",
        "see https://github.com/" + handle + "/private-repo",
        handle + " wrote this",
    ):
        bad = run(files=GOOD_FILES + [f("README.md", patch="@@ -0,0 +1 @@\n+" + line + "\n")])
        assert "**Private data:**" in joined(bad.must), line


def test_a_whole_private_range_names_no_computer():
    """Firewall code names the reserved ranges; an address inside one, or a smaller range, is still refused."""

    def says(line):
        r = run(files=GOOD_FILES + [f("docs/x.md", patch="@@ -0,0 +1 @@\n+" + line + "\n")])
        return "a private IP address" in joined(r.must)

    ten, home = "10.0" + ".0.0", "192.168" + ".0.0"
    assert not says(f"BLOCKS = ('{ten}/8', '172.16" + f".0.0/12', '{home}/16', '100.64" + ".0.0/10')")
    for line in (f"{home}/24", ten, f"{ten}/8 and 10.1" + ".2.3", f"{home}/160"):
        assert says(line), line


def test_a_version_of_a_shared_style_is_no_email_address():
    def says(line):
        r = run(files=GOOD_FILES + [f("docs/x.md", patch="@@ -0,0 +1 @@\n+" + line + "\n")])
        return "an email address" in joined(r.must)

    assert not says("quick-cuts@4.toml and mine@1.lock.json")
    for line in ("someone@4.toml.org", "someone@mail.toml.org", "someone@12.dev"):
        assert says(line), line


def test_the_author_line_of_a_font_licence_keeps_its_address():
    def says(line, name="src/rushes/data/fonts/OFL-some-font.txt"):
        r = run(files=GOOD_FILES + [f(name, patch="@@ -0,0 +1 @@\n+" + line + "\n")])
        return "an email address" in joined(r.must)

    notice = "Copyright (c) 2010-2012, A Foundry (someone@" + 'foundry.dev www.foundry.dev), with Reserved Font Name "Some"'
    assert not says(notice)
    assert says("Write to someone@" + "foundry.dev")  # another line of the same file
    for name in ("docs/x.md", "src/rushes/data/fonts/README.md", "docs/OFL-some-font.txt"):
        assert says(notice, name), name
