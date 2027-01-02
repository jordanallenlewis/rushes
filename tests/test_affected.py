"""What a pull request leaves out of CI (scripts/ci/affected.py), and that what it leaves out cannot see the change."""

import functools
import os
import re
import shutil
import subprocess
import sys
import threading

import pytest
import yaml

from . import outside
from .outside import ROOT, affected

PR = {"GITHUB_EVENT_NAME": "pull_request"}
WORKFLOWS = ROOT / ".github" / "workflows"
PARTS = ["tests", "ui", "installer", "newest"]


def steps(workflow, job):
    return yaml.safe_load((WORKFLOWS / workflow).read_text())["jobs"][job]["steps"]


# ------------------------------------------------------------------------------------------------ the decision
@pytest.mark.parametrize("part", PARTS)
@pytest.mark.parametrize(
    ("files", "env"),
    [
        (["docs/a.md"], {"GITHUB_EVENT_NAME": "push"}),  # main
        (["docs/a.md"], {"GITHUB_EVENT_NAME": "schedule"}),
        (["docs/a.md"], {"GITHUB_EVENT_NAME": "merge_group"}),
        (["docs/a.md"], {}),
        (["docs/a.md"], PR | {"FULL_CI": "true"}),
        ([], PR),  # an empty answer is no answer
        (None, PR),
        (["docs/a.md", ".github/workflows/ci.yml"], PR),
        (["scripts/ci/affected.py"], PR),
    ],
)
def test_in_doubt_and_outside_a_pull_request_everything_runs(part, files, env):
    line, _ = affected.decide(part, files, env)
    assert line == ("only=all" if part in ("tests", "newest") else "run=true")


@pytest.fixture(scope="module")
def checkout_graph():
    # These cases all inspect the same checkout. Miniature trees below are deliberately rebuilt.
    return functools.cache(affected.import_graph)


@pytest.mark.parametrize(
    ("files", "runs"),
    [
        (["docs/how-to/a.md", "README.md", "changelog.d/+x.fixed.md"], set()),
        (["ui/src/App.svelte"], {"ui"}),
        (["ui/mock/server.mjs", "docs/a.md"], {"ui"}),
        (["src/rushes/serve/app.py", "tests/test_serve_api.py"], {"tests"}),
        (["src/rushes/cli.py", "ui/src/App.svelte"], {"tests", "ui"}),
        (["desktop/core/src/lib.rs"], {"ui", "installer"}),  # the page's tests read the app's start page
        (["pyproject.toml"], {"tests", "installer", "newest"}),
        (["uv.lock"], {"tests", "installer", "newest"}),
        (["components/registry.yaml"], {"tests"}),
        (["examples/sample-take/take.mp4"], {"tests", "ui"}),
        (["tests/fixtures/cut_edges.json"], {"tests", "ui"}),
        ([".gitattributes"], {"tests", "ui", "installer"}),  # git writes every file as it says, also in a checkout without it
        ([".gitignore"], {"tests", "installer"}),  # the wheel leaves out what it names
        (["docs/assets/brand/rushes-mark-white.svg"], {"installer"}),
        (["docs/design/GLOSSARY.md"], {"ui"}),
        (["src/rushes/pipeline.py"], {"tests", "ui"}),
        (["docs/\udcff.md", "ui/日本.svg"], {"ui"}),
        (["documents.py"], {"tests"}),  # a name that only begins like a folder of OUTSIDE
        (["README.md.py"], {"tests"}),
        (["a new folder/x"], {"tests"}),  # what nobody has thought of yet
        (["src/rushes/data/docs/x.md"], {"tests"}),
    ],
)
def test_what_a_change_starts(files, runs, checkout_graph, monkeypatch):
    monkeypatch.setattr(affected, "import_graph", checkout_graph)
    got = {p for p in PARTS[1:] if affected.decide(p, files, PR)[0] in ("run=true", "only=all")}
    line, _ = affected.decide("tests", files, PR)
    if line == "only=all" or set(line.removeprefix("files=").split()) != outside.READERS:
        got.add("tests")
    assert got == runs


def git(repo, *args):
    who = [
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.com",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "merge.directoryRenames=false",
    ]
    return subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    for name in ("src/a.py", "docs/a.md", "docs/old name ü.md"):
        (r / name).parent.mkdir(exist_ok=True)
        (r / name).write_text(name * 20)
    git(r, "add", "-A")
    git(r, "commit", "-qm", "one")
    return r


def merged(repo, change):
    """The commit GitHub makes of a pull request: its branch merged into the tip of main, which has moved on."""
    git(repo, "checkout", "-qb", "pr")
    change(repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "change")
    git(repo, "checkout", "-q", "main")
    (repo / "src/on-main.py").write_text("x")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main moved")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "pr")


def test_the_changed_files_are_the_pull_requests_own(repo):
    merged(repo, lambda r: (r / "docs/a.md").write_text("new"))
    assert affected.changed(repo) == ["docs/a.md"], "what main did meanwhile is not the pull request's"


def test_a_file_that_moves_or_goes_counts_where_it_was(repo):
    merged(repo, lambda r: (r / "src/a.py").rename(r / "docs/a.py"))
    assert sorted(affected.changed(repo)) == ["docs/a.py", "src/a.py"]
    assert affected.decide("tests", affected.changed(repo), PR)[0] == "only=all"


def test_a_name_with_spaces_and_letters_is_whole(repo):
    merged(repo, lambda r: (r / "docs/old name ü.md").unlink())
    assert affected.changed(repo) == ["docs/old name ü.md"]


def test_no_merge_commit_no_repository_no_answer(repo, tmp_path):
    assert affected.changed(repo) is None
    assert affected.changed(tmp_path) is None


def test_a_checkout_of_two_commits_is_enough(repo, tmp_path):
    """The jobs fetch the merge commit and its parents, nothing older."""
    merged(repo, lambda r: (r / "docs/a.md").write_text("new"))
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "2", repo.as_uri(), str(shallow)], check=True, capture_output=True)
    assert affected.changed(shallow) == ["docs/a.md"]


def test_the_command_writes_the_answer_and_the_reason(tmp_path):
    out, summary = tmp_path / "out", tmp_path / "summary"
    env = os.environ | {"GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_EVENT_NAME": "push"}
    script = str(ROOT / "scripts/ci/affected.py")
    subprocess.run([sys.executable, script, "ui"], env=env, check=True, capture_output=True)
    assert out.read_text() == "run=true\n" and "everything runs" in summary.read_text()
    assert subprocess.run([sys.executable, script, "uii"], env=env, capture_output=True).returncode


# ------------------------------------------------------------------------------------------- why that is safe
def test_the_studios_job_sees_only_what_it_says_it_reads():
    """The proof for `ui`: a file it does not list is not in its checkout, on any run."""
    first = steps("ci.yml", "ui")[0]["with"]
    assert first["sparse-checkout-cone-mode"] is False  # cone mode would add every file of the root
    assert first["sparse-checkout"].split() == [f"/{p}" for p in affected.UI_INPUTS]
    assert all(
        (ROOT / p).exists() for p in (*affected.UI_INPUTS, *affected.OUTSIDE, *affected.INSTALLER_INPUTS, *affected.NEWEST_INPUTS)
    )


def test_the_studio_job_gets_every_file_the_studio_names():
    """A file the checkout leaves out is only a warning in the build: its picture or film is then missing in a test."""
    named = set()
    for f in (ROOT / "ui").rglob("*"):
        rel = f.relative_to(ROOT)
        if f.suffix not in (".svelte", ".ts", ".mjs", ".css") or {"node_modules", "dist"} & set(rel.parts):
            continue
        text = f.read_text(encoding="utf-8")
        named |= {
            os.path.normpath(rel.parent / m).replace(os.sep, "/")
            for m in re.findall(r"""['"(]((?:\.\./)+[\w@./-]+)['")]""", text)
        }
        named |= {"/".join(re.findall(r"'([^']+)'", m)) for m in re.findall(r"path\.join\(REPO,([^)]*)\)", text)}
    files = {n for n in named if not n.startswith(("ui/", "..")) and (ROOT / n).is_file()}
    assert "examples/example-interview/setup.mp4" in files
    assert not [n for n in sorted(files) if not any(n == p or (p.endswith("/") and n.startswith(p)) for p in affected.UI_INPUTS)]


@pytest.mark.parametrize(
    ("workflow", "job", "condition"),
    [
        ("ci.yml", "ui", "outputs.run == 'true'"),
        ("windows.yml", "studio", "outputs.run == 'true'"),
    ],
)
def test_a_job_leaves_out_its_steps_only_by_that_answer(workflow, job, condition):
    names = [s.get("id") for s in steps(workflow, job)]
    at = names.index("affected")
    assert at == 1, "right after the checkout"
    for s in steps(workflow, job)[at + 1 :]:
        cond = str(s.get("if", ""))
        same = "matrix.shard == 1" in cond or cond == "failure()"  # slice 1 always runs; failure() leaves out nothing
        assert f"steps.affected.{condition}" in cond or same, s.get("name")


def test_affected_units_follow_imports_and_changed_tests(tmp_path):
    sources = {
        "src/rushes/__init__.py": "",
        "src/rushes/part.py": "",
        "src/rushes/api.py": "def call():\n    from . import part",
        "tests/helpers.py": "import rushes.api as api",
        "tests/test_spare.py": "",
        "tests/test_one.py": "from .helpers import api",
        "tests/test_two.py": "import importlib\nimportlib.import_module('rushes.part')",
        "tests/test_three.py": "from .test_one import api",
        "tests/test_unrelated.py": "",
    }
    for name, src in sources.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(src)

    def plan(*files):
        line, _ = affected.decide("tests", list(files), PR, tmp_path)
        return line.removeprefix("files=").split() if line.startswith("files=") else []

    one, two, three, other = list(sources)[-4:]
    assert plan(one) == sorted([one, three])
    assert plan("src/rushes/part.py") == sorted([one, two, three])
    assert plan("src/rushes/part.py", other) == sorted([one, two, three, other])
    for path in ("pyproject.toml", "uv.lock", "tests/conftest.py", ".github/workflows/x.yml", "gone", "src/rushes/gone.py"):
        assert not plan(one, path)
    assert affected.decide("tests", [one], PR | {"FULL_CI": "true"}, tmp_path)[0] == "only=all"
    assert affected.decide("tests", [one], {}, tmp_path)[0] == "only=all"
    assert not plan("README.md")  # the reader list is stale in this miniature tree
    (tmp_path / "tests/conftest.py").write_text("from rushes import api")
    assert not plan("src/rushes/part.py")
    (tmp_path / "tests/helpers.py").write_text("invalid syntax")
    assert not plan(one)


@pytest.mark.parametrize(("change", "slices"), [("README.md", 1), ("uv.lock", 4)])
def test_the_plan_reports_the_choice_and_sizes_the_matrix(tmp_path, monkeypatch, capsys, change, slices):
    out, summary = tmp_path / "out", tmp_path / "summary"
    monkeypatch.setattr(affected, "changed", lambda: [change])
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("FULL_CI", "false")
    monkeypatch.setattr(sys, "path", sys.path.copy())
    assert affected.main(["tests"]) == 0
    line, size = out.read_text().splitlines()
    assert line == ("files=" + " ".join(sorted(outside.READERS)) if slices == 1 else "only=all")
    assert size == f"slices={slices}"
    reason = summary.read_text().strip().removeprefix("tests: ")
    assert reason and reason in capsys.readouterr().out


@pytest.mark.parametrize("trigger", ["ci.yml", "windows.yml"])
def test_a_push_to_main_has_no_path_filter(trigger):
    on = yaml.safe_load((WORKFLOWS / trigger).read_text())[True]
    assert on["push"] == {"branches": ["main"]} and "paths" not in on["pull_request"]


@pytest.mark.parametrize(("workflow", "jobs", "part"), [("desktop-ci.yml", ["core", "msi"], "installer")])
def test_a_job_is_left_out_only_when_the_plan_says_so(workflow, jobs, part):
    doc = yaml.safe_load((WORKFLOWS / workflow).read_text())["jobs"]
    assert doc["plan"]["steps"][-1]["run"] == f"python3 scripts/ci/affected.py {part}"
    for job in jobs:  # also when the plan itself failed
        assert doc[job]["if"].startswith("${{ !cancelled() && needs.plan.outputs.") and doc[job]["if"].endswith(" != 'false' }}")


def test_the_newest_releases_keep_every_test_ci_leaves_out():
    """The real speech tests run nowhere else before a merge: they ask for RUSHES_ASR_SMOKE, which only this job sets."""
    job = yaml.safe_load((WORKFLOWS / "fresh-install.yml").read_text())["jobs"]["fresh"]
    assert "if" not in job and "needs" not in job
    named = {s.get("name", "").split(",")[0]: s for s in job["steps"]}
    run = named["Tests"]
    assert run["env"]["RUSHES_ASR_SMOKE"] == "1"
    assert "'rest' && '(e2e or smoke or slow) and not budget' || 'not budget'" in run["env"]["MARKERS"]
    assert named["Time and CPU budgets (alone"]["run"] == "uv run pytest -q -m budget"
    for f in (ROOT / "tests").rglob("test_*.py"):
        text = f.read_text(encoding="utf-8")
        for gate in re.finditer(r"@pytest\.mark\.skipif\((?:(?!\ndef ).)*?RUSHES_ASR_SMOKE", text, re.S):
            marks = text[: gate.start()].rsplit("\n\n\n", 1)[1]
            assert re.search(r"mark\.(slow|e2e|smoke|budget)", marks), f"{f.name}: a speech test the rest leaves out"


def test_every_reader_is_a_test_file_that_is_there():
    assert outside.READERS and not [f for f in outside.READERS if not (ROOT / f).is_file()]


def test_relative_paths_and_folder_names_containing_url_count_as_readers():
    for path in ('"docs/a.png"', '"./docs/a.png"', r'r"docs\a.png"', 'urls_root / "docs/a.png"', 'url / "docs/a.png"'):
        assert outside.named(f"cv2.imread({path})") == {"docs/a.png"}
    assert outside.named('cv2.imread("docs2/a.png"); cv2.imread(tmp_path / "docs/a.png")') == set()


def test_no_other_test_file_names_a_place_outside():
    """The second look, for what the watch cannot see."""
    files = sorted(f.relative_to(ROOT).as_posix() for f in (ROOT / "tests").rglob("test_*.py"))
    got = {f: outside.named_with_helpers(f) for f in files if f not in outside.READERS}
    assert not {f: places for f, places in got.items() if places}, (
        "add them to READERS in tests/outside.py; a folder the test makes itself: begin its name with tmp"
    )
    assert outside.named_with_helpers("tests/conftest.py") == set(), "every test file gets what it reads"
    assert outside.named('cv2.imread(str(ROOT / "docs" / "a.png"))') == {"docs"}
    assert outside.named('x = Path(__file__).resolve().parents[1] / f"ui/{name}"') == {"ui/"}
    for told in (
        'R / "docs/a.png"',
        'HERE.parent / "docs/a.png"',
        'ROOT.joinpath("docs/a.png", x)',
        'os.path.join(str(ROOT), "docs/a.png")',
        'f"{REPO_ROOT}/docs/a.png"',
        'root / "docs/a.png"',
        'f"{root}/docs/a.png"',
        'repo() / "docs/a.png"',
        'self.root / "docs/a.png"',
        'HERE / "../docs/a.png"',
        'Path(ROOT, "docs/a.png")',
        'str(root) + "/docs/a.png"',
        'HERE / ".." / "docs/a.png"',
        'Path(root).resolve() / "docs/a.png"',
    ):
        assert outside.named(f"cv2.imread(str({told}))") == {"docs/a.png"}, told
    assert outside.named('(tmp_path / "ui").mkdir(); ROOT / "src" / "ui"; Path(ROOT / "src") / "ui"') == set()
    made = 'def test_a(tmp_path):\n    r = tmp_path / "x"\n    s = Path(r)\n    (s / "docs").mkdir(); f"{base_url}/docs/a"\n'
    assert outside.named(made) == set(), "a test's own folder"
    assert outside.named('get(server + "/ui/x"); get(self.url + "/docs/a"); f"{server.url()}/ui/"') == set(), "an address"
    assert outside.named(made + 'def load(s):\n    return s / "docs"\n') == {"docs"}, "a name that can also be another folder"


def test_what_a_helper_module_names_counts_for_every_file_that_imports_it(small_repo, monkeypatch):
    texts = {
        "pictures.py": 'root = Path(__file__).parents[1]\ndef plate():\n    return cv2.imread(str(root / "docs" / "a.png"))\n',
        "between.py": "from . import pictures\n",
        "sub/__init__.py": "",
        "sub/test_far.py": "from ..between import pictures\n",
        "test_near.py": "from tests.pictures import plate\ndef test_own():\n    ROOT / 'ui'\n",
        "test_late.py": "def test_x():\n    importlib.import_module('tests.pictures')\n",
        "test_of_test.py": "from .test_near import plate\n",
        "test_none.py": "import json\n",
    }
    (small_repo / "tests/sub").mkdir()
    for name, text in texts.items():
        (small_repo / "tests" / name).write_text(text)
    monkeypatch.setattr(outside, "ROOT", small_repo)
    caches = (outside.imports, outside._imports_itself)
    for c in caches:
        c.cache_clear()
    try:
        got = {f: outside.named_with_helpers(f"tests/{f}") for f in texts if "test_" in f}
    finally:
        for c in caches:
            c.cache_clear()
    docs = {"docs"}
    assert got == {
        "sub/test_far.py": docs,
        "test_near.py": docs | {"ui"},
        "test_late.py": docs,
        "test_of_test.py": docs,  # the tests of another file are not run here
        "test_none.py": set(),
    }


def test_rushes_itself_names_no_folder_outside_the_package():
    """A program `python -m rushes` counts as reading nothing outside (tests/outside.py), because it could be an installed
    wheel. Its own code finds the checkout only through its parents: every place that does is known here."""
    known = {
        "newest.py": "docs/newest.toml of a checkout",
        "examples.py": "examples/",
        "serve/local_models.py": "uv.lock: is this a checkout that installs its own parts",
        "serve/main.py": "ui/dist, built here",
        "serve/spec.py": "examples/",
        "deps.py": "components/registry.yaml",
        "skills_install.py": "skills/",
    }
    src = ROOT / "src" / "rushes"
    found = set()
    for f in src.rglob("*.py"):
        rel = f.relative_to(src).as_posix()
        up = len(f.relative_to(src).parts)  # parents[up - 1] is the package, parents[up + 1] the checkout
        if any(
            int(n) > up for n in re.findall(r"parents\[(\d)\]", f.read_text(encoding="utf-8"))
        ) or "pkg.parents[1]" in f.read_text(encoding="utf-8"):
            found.add(rel)
    assert found == set(known)


# ------------------------------------------------------------------------------------------------ the watch
@pytest.fixture
def watch(tmp_path, monkeypatch):
    """A watch of its own over a made-up repository; the session's own watch does not see it."""
    for name in ("docs", "src", "ui/dist"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "docs/a.md").write_text("x")
    (tmp_path / "src/a.py").write_text("x")
    monkeypatch.chdir(tmp_path)
    w = outside.Watch(tmp_path)
    w.at = "tests/test_x.py"
    return w


@pytest.mark.skipif(os.name == "nt", reason="the watch runs on Linux and macOS")
@pytest.mark.parametrize(
    ("event", "args", "seen"),
    [
        ("open", ("{root}/docs/a.md", "r", 0), "docs/a.md"),
        ("open", ("{root}/src/../docs/a.md", "r", 0), "docs/a.md"),
        ("open", ("{root}//docs/a.md", "r", 0), "docs/a.md"),
        ("open", ("{root}/src/a.py", "r", 0), None),
        ("subprocess.Popen", ("gitleaks", ["gitleaks", "stdin", "--no-banner"], "{root}", None), None),
        ("subprocess.Popen", ("ffmpeg", ["ffmpeg", "-i", "file:{root}/docs/a.mp4"], "{root}", None), "docs/a.mp4"),
        ("open", ("{root}/ui/dist/index.html", "r", 0), None),
        ("open", (3, "r", 0), None),
        ("os.scandir", ("{root}/docs",), "docs"),
        ("os.listdir", ("{root}",), None),  # names only; Python's import lists it whenever the folder has changed
        ("os.scandir", ("{root}/src",), None),
        ("subprocess.Popen", ("git", ["git", "ls-files"], "{root}", None), "(a program that may read any file): git"),
        ("subprocess.Popen", ("node", ["node", "{root}/x.mjs"], "/tmp", None), "(a program that may read any file): node"),
        ("subprocess.Popen", ("sh", "sh -c true", "{root}/src", None), "(a program that may read any file): sh -c true"),
        ("subprocess.Popen", ("git", ["git", "status"], "/tmp", None), None),
        ("subprocess.Popen", ("ffmpeg", ["ffmpeg", "-i", "{root}/docs/a.mp4"], "{root}", None), "docs/a.mp4"),
        ("subprocess.Popen", ("ffmpeg", ["ffmpeg", "-i", "/tmp/a.mp4"], "{root}", None), None),
        ("subprocess.Popen", ("tesseract", ["tesseract", "/tmp/a.png", "stdout"], "{root}", None), None),
        ("subprocess.Popen", ("tesseract", ["tesseract", "{root}/docs/a.png", "stdout"], "{root}", None), "docs/a.png"),
        ("subprocess.Popen", ("python", ["python", "-m", "rushes", "run"], "{root}", None), None),
        ("subprocess.Popen", ("python", ["python", "-m", "rushes.devices", "sample"], "{root}", None), None),
        ("subprocess.Popen", ("python", ["python", "-P", "-m", "rushes", "run"], "{root}", None), None),
        (
            "subprocess.Popen",
            ("python", ["python", "-m", "rushesque"], "{root}", None),
            "(a program that may read any file): python",
        ),
        ("os.system", ("cat docs/a.md",), "(a program that may read any file): sh"),
        ("os.exec", ("/bin/cat", ["cat", "{root}/docs/a.md"], None), "(a program that may read any file): cat"),
        ("subprocess.Popen", ("node", ["node", "--version"], "{root}", None), None),
        ("subprocess.Popen", ("git", ["git", "-C", "{root}", "rev-parse", "HEAD"], None, None), None),
        ("subprocess.Popen", ("nice", ["nice", "-n", "10", "ffmpeg", "-i", "{root}/ui/a.mp4"], None, None), "ui/a.mp4"),
        (
            "subprocess.Popen",
            ("nice", ["nice", "-n", "10", "git", "grep"], "{root}", None),
            "(a program that may read any file): git",
        ),
        ("subprocess.Popen", ("python", ["python", "-c", "x"], "{root}", None), "(a program that may read any file): python"),
    ],
)
def test_what_counts_as_reading_outside(watch, event, args, seen):
    fill = lambda x: x.format(root=watch.root) if isinstance(x, str) else [fill(y) for y in x] if isinstance(x, list) else x  # noqa: E731
    watch._event(event, tuple(fill(a) for a in args))
    assert watch.undeclared("tests/test_x.py") == ({seen} if seen else set())
    assert watch.undeclared("tests/test_x.py") == set(), "each is told once"


def test_the_watch_and_the_planner_mean_the_same_places(watch):
    assert all("/" not in place.rstrip("/") for place in affected.OUTSIDE), "the watch looks at the first part of a path"
    for path in ("docs/a/b.md", "README.md", "ui/src/x.ts", "docsx/a", "README.md.py", "src/docs/a.md", "tests/ui/x"):
        assert (watch.place(f"{watch.root}/{path}") is not None) == affected.within(path, affected.OUTSIDE), path


def test_a_thread_left_behind_counts_for_the_file_that_started_it(watch):
    """Else a server of one test, still running, would make another file's test fail now and then."""
    go, done = threading.Event(), threading.Event()

    def late():
        go.wait(10)
        watch._path(f"{watch.root}/docs/a.md")
        done.set()

    watch.begin("tests/test_first.py")
    threading.Thread(target=late, daemon=True).start()
    watch.begin("tests/test_second.py")
    go.set()
    assert done.wait(10)
    assert watch.undeclared("tests/test_second.py") == set() and watch.undeclared("tests/test_first.py") == {"docs/a.md"}


def test_the_way_to_the_built_page_is_no_reading(watch):
    """Where the page was built, serving it looks up every folder on the way there. Listing `ui` is still reading."""
    for path in ("ui", "ui/dist", "ui/dist/index.html"):
        watch._look(f"{watch.root}/{path}")
    assert watch.undeclared("tests/test_x.py") == set()
    watch._look(f"{watch.root}/ui/src")
    watch._look(f"{watch.root}/docs")
    watch._event("os.listdir", (f"{watch.root}/ui",))
    assert watch.undeclared("tests/test_x.py") == {"ui", "ui/src", "docs"}


def test_a_reader_may(watch):
    watch.at = file = sorted(outside.READERS)[0]
    watch._path(f"{watch.root}/docs/a.md")
    assert watch.undeclared(file) == set()


PLANTED = """
from pathlib import Path
ROOT = Path({root!r})
{module}

def test_it():
    {body}
"""


@pytest.fixture
def small_repo(tmp_path):
    """A repository with this suite's conftest, one document and one planted test: never a file in the real tests/."""
    for name in ("conftest.py", "outside.py", "sharding.py", "programs.py", "access_recorder.py", "__init__.py", "times.json"):
        (tmp_path / "tests").mkdir(exist_ok=True)
        shutil.copy(ROOT / "tests" / name, tmp_path / "tests" / name)
    (tmp_path / "scripts/ci").mkdir(parents=True)
    shutil.copy(ROOT / "scripts/ci/affected.py", tmp_path / "scripts/ci")
    (tmp_path / "docs").mkdir()
    for name in ("README.md", "docs/profiles.md", "pyproject.toml"):
        (tmp_path / name).write_text("[tool.pytest.ini_options]\n" if name.endswith("toml") else "x")
    return tmp_path


@pytest.mark.skipif(os.name == "nt", reason="the watch runs on Linux and macOS")
@pytest.mark.parametrize(
    ("module", "body", "caught"),
    [
        ("", "(ROOT / 'README.md').read_text()", True),
        ("", "assert (ROOT / 'docs' / 'gone.md').exists() is False", True),  # only looked up
        ("import os", "assert not os.access(ROOT / 'docs/gone.md', os.R_OK)", True),
        ("", "try:\n        open(ROOT / 'docs/profiles.md')\n    except Exception:\n        pass", True),
        ("import pytest\nTEXT = (ROOT / 'README.md').read_text()", "pass", True),  # read while the tests are collected
        ("", "(ROOT / 'pyproject.toml').read_text()", False),
    ],
)
def test_a_test_that_reads_outside_and_is_not_listed_fails(small_repo, module, body, caught):
    """The planted fault, through tests/conftest.py."""
    f = small_repo / "tests" / "test_planted.py"
    f.write_text(PLANTED.format(root=str(small_repo), module=module, body=body))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "RUSHES_TEST_"))}
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_planted.py"]
    r = subprocess.run(cmd, cwd=small_repo, env=env, capture_output=True, encoding="utf-8")
    assert bool(r.returncode) == caught, r.stdout[-2000:] + r.stderr[-2000:]
    assert ("Add it to READERS in tests/outside.py" in r.stdout) == caught, r.stdout[-2000:]


@pytest.mark.skipif(os.name == "nt", reason="the watch runs on Linux and macOS")
def test_a_helper_that_reads_while_it_is_imported_counts_for_every_file_that_imports_it(small_repo):
    """Python runs the module once, for the first of them: the second passed, was not listed and was then left out."""
    tests = small_repo / "tests"
    (tests / "words.py").write_text(
        "import pathlib\nTEXT = pathlib.Path(__file__).parents[1].joinpath(*['README.md']).read_text()\n"
    )
    (tests / "between.py").write_text("from .words import TEXT\n")
    (tests / "test_a.py").write_text("from .between import TEXT\ndef test_a():\n    assert TEXT\n")
    (tests / "test_b.py").write_text("from .words import TEXT\ndef test_b():\n    assert TEXT\n")
    (tests / "test_c.py").write_text("def test_c():\n    from .between import TEXT\n    assert TEXT\ndef test_d():\n    pass\n")
    (tests / "test_d.py").write_text("def test_d():\n    pass\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "RUSHES_TEST_"))}
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--continue-on-collection-errors", "tests"]
    r = subprocess.run(cmd, cwd=small_repo, env=env, capture_output=True, encoding="utf-8")
    told = set(re.findall(r"(tests/test_\w+\.py) reads outside", r.stdout))
    assert told == {"tests/test_a.py", "tests/test_b.py", "tests/test_c.py"}, r.stdout[-3000:]
    assert "tests/test_d.py" not in told and r.stdout.count("test_c.py reads outside") <= 2, "told once"
