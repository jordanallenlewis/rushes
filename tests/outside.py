"""Which test files read the documents, the page or the desktop app (``OUTSIDE`` in scripts/ci/affected.py).

A pull request that changes nothing else runs only these files, so the list has to be complete.
Nobody has to remember it: tests/conftest.py watches every test on Linux and macOS, and one that opens, lists or looks up
a file in OUTSIDE fails while its file is not in READERS. A program whose reads nobody can see from here (git, node, a
shell, another Python) counts as reading everything when it is started in the repository or handed a path there. Not so
ffmpeg, ffmpeg-normalize and tesseract, which read the files in their arguments (they are looked at), a program that is only asked for its version, git
asked which commit this is or where the repository is (Rushes and a library ask once per process, so it would count for
whichever test came first), the
few that say something about the computer, one that reads its standard input (gitleaks), and Rushes itself: it also runs from an installed wheel, where there is no
repository (tests/test_affected.py holds its sources to that).

What a library reads in C (a picture opened by OpenCV), what a process of ``multiprocessing`` reads and what a program
finds through its environment or a link is not seen. For those there is a second look, at the text: ``named`` finds the
test files that build such a path from a folder. A path put together in another way (from a list, from a name that a
function is handed) is not found there.

A module of tests/ that others import runs once, for the first of them, so what it reads then, and what its text names,
counts for every test file that imports it.
"""

from __future__ import annotations

import ast
import functools
import importlib.util
import os
import re
import sys
import threading
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ci_affected", ROOT / "scripts" / "ci" / "affected.py")
affected = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(affected)

READERS = frozenset(
    {
        "tests/contracts/test_coverage.py",
        "tests/plugins/test_core_never_imports_plugin.py",
        "tests/plugins/test_matanyone2_protocol.py",
        "tests/test_affected.py",
        "tests/test_agent.py",
        "tests/test_agent_detect.py",
        "tests/test_agent_jobs.py",
        "tests/test_apt_install.py",
        "tests/test_bench.py",
        "tests/test_best_tools.py",
        "tests/test_blood_engine.py",
        "tests/test_bloodshot.py",
        "tests/test_brand.py",
        "tests/test_broll_text.py",
        "tests/test_caption_colour.py",
        "tests/test_check_change.py",
        "tests/test_closed.py",
        "tests/test_command_length.py",
        "tests/test_container_studio.py",
        "tests/test_contract.py",
        "tests/test_contributors.py",
        "tests/test_copies.py",
        "tests/test_deps.py",
        "tests/test_desktop_dmg.py",
        "tests/test_desktop_ffmpeg.py",
        "tests/test_desktop_msi.py",
        "tests/test_desktop_release.py",
        "tests/test_desktop_scripts.py",
        "tests/test_desktop_sync.py",
        "tests/test_doctor_remote.py",
        "tests/test_docs_site.py",
        "tests/test_docs_true.py",
        "tests/test_docs_tutorials.py",
        "tests/test_draft.py",
        "tests/test_edit_effects.py",
        "tests/test_encode_stall.py",
        "tests/test_engine_use.py",
        "tests/test_engines.py",
        "tests/test_ffpipe.py",
        "tests/test_filters.py",
        "tests/test_folders.py",
        "tests/test_frames_share.py",
        "tests/test_gen_roadmap.py",
        "tests/test_graphics.py",
        "tests/test_graphics_cinetic.py",
        "tests/test_graphics_cinetic_kinds.py",
        "tests/test_graphics_phrase.py",
        "tests/test_graphics_program.py",
        "tests/test_hub_api_rules.py",
        "tests/test_hub_contract.py",
        "tests/test_image_context.py",
        "tests/test_install_guide.py",
        "tests/test_lease.py",
        "tests/test_library_telemetry.py",
        "tests/test_live_plan.py",
        "tests/test_llm_cli.py",
        "tests/test_managed_graphics.py",
        "tests/test_matte.py",
        "tests/test_model_trial.py",
        "tests/test_montage.py",
        "tests/test_native_thumbnails.py",
        "tests/test_newest.py",
        "tests/test_numbers_doc.py",
        "tests/test_page_notices.py",
        "tests/test_paused.py",
        "tests/test_plugin_launcher.py",
        "tests/test_pr_review.py",
        "tests/test_procs.py",
        "tests/test_profiles.py",
        "tests/test_projects.py",
        "tests/test_release_notes.py",
        "tests/test_remote.py",
        "tests/test_render_several.py",
        "tests/test_review_pack.py",
        "tests/test_sample_defaults.py",
        "tests/test_scenes_play.py",
        "tests/test_scrub_check.py",
        "tests/test_serve_ai.py",
        "tests/test_serve_api.py",
        "tests/test_serve_csp.py",
        "tests/test_serve_gui3.py",
        "tests/test_serve_home.py",
        "tests/test_serve_left.py",
        "tests/test_serve_pickup.py",
        "tests/test_serve_storyboard.py",
        "tests/test_serve_supervised.py",
        "tests/test_setup.py",
        "tests/test_setup_movie.py",
        "tests/test_sharding.py",
        "tests/test_showcase_hub.py",
        "tests/test_start.py",
        "tests/test_starter_styles.py",
        "tests/test_step_names.py",
        "tests/test_storyboard_steer.py",
        "tests/test_studio_tools.py",
        "tests/test_telemetry.py",
        "tests/test_text_and_commands.py",
        "tests/test_thumbs_creative.py",
        "tests/test_thumbs_score.py",
        "tests/test_tooling.py",
        "tests/test_ui_mock_keys.py",
        "tests/test_style_look.py",
        "tests/test_taste_bench.py",
        "tests/test_taste_proof.py",
        "tests/test_wait_for_hub.py",
        "tests/test_wheel_ui.py",
        "tests/test_worker_answers.py",
        "tests/test_workfiles.py",
    }
)
TOP = frozenset(place.rstrip("/") for place in affected.OUTSIDE)  # each is a folder or file of the repository's root
UNTRACKED = ("ui/dist", "ui/node_modules")  # built or installed here, never part of a change
ON_THE_WAY = frozenset(place.rsplit("/", 1)[0] for place in UNTRACKED)
SEEN_THROUGH = frozenset(
    {
        "ffmpeg",
        "ffprobe",
        "ffmpeg-normalize",
        "rushes",
        "nvidia-smi",
        "fc-match",
        "fc-list",
        "tesseract",
        "ps",
        "true",
        "false",
        "sleep",
    }
    | {"uname", "ldconfig", "gcc", "cc", "ld"}  # ctypes.util.find_library asks these where a library is
    | {"sysctl", "vm_stat", "ioreg", "rocm-smi", "rocminfo", "vulkaninfo"}  # which processor and graphics card this is
)
EVERYTHING = "(a program that may read any file)"


class Watch:
    """What each test file reads outside, from Python's own reports (``sys.addaudithook``) and from ``os.stat``."""

    def __init__(self, root: Path) -> None:
        self.root = str(root)
        self.near = self.root + os.sep
        self.at: str | None = None  # the test file whose code runs now
        self.last: str | None = None  # the one before
        self.found: dict[str, set[str]] = defaultdict(set)
        self.imported: dict[str, set[str]] = defaultdict(set)  # what a module of tests/ read while it was imported
        self.told: set[tuple[str, str]] = set()

    def begin(self, file: str) -> None:
        """A test of ``file`` starts. A thread that an earlier test left behind goes on counting for that one's file."""
        for t in threading.enumerate():
            if t is not threading.main_thread():
                t.__dict__.setdefault("_of_test_file", self.last)
        self.at = self.last = file

    def _who(self) -> str:
        return threading.current_thread().__dict__.get("_of_test_file") or self.at or ""

    def start(self) -> None:
        sys.addaudithook(self._event)
        for name in ("stat", "lstat", "access"):  # pathlib and os.path look files up through these; no audit event says so
            real = getattr(os, name)

            def look(path, *args, _real=real, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
                if self.at is not None:
                    self._look(path)
                return _real(path, *args, **kwargs)

            for known in (os.supports_dir_fd, os.supports_fd, os.supports_follow_symlinks, os.supports_effective_ids):
                if real in known:
                    known.add(look)
            setattr(os, name, look)

    def place(self, path: object) -> str | None:
        """``path`` from the root when it is in OUTSIDE."""
        if not isinstance(path, str):  # every file a test touches comes by here: the common cases go first
            if not isinstance(path, (bytes, os.PathLike)):
                return None
            path = os.fsdecode(path)
        if not path.startswith(os.sep) or "/." in path or "//" in path:
            path = os.path.abspath(path)
        if not path.startswith(self.near):
            return None
        rel = path[len(self.near) :].replace(os.sep, "/")
        if rel.split("/", 1)[0] not in TOP or rel.startswith(UNTRACKED):
            return None
        return rel

    def _saw(self, what: str) -> None:
        self.found[self._who()].add(what)
        frame = sys._getframe(1)
        while frame is not None:
            name = frame.f_code.co_filename
            if frame.f_code.co_name == "<module>" and name.startswith(os.path.join(self.near, "tests", "")):
                self.imported[name[len(self.near) :]].add(what)
                return
            frame = frame.f_back

    def _path(self, path: object) -> None:
        if (rel := self.place(path)) is not None:
            self._saw(rel)

    def _look(self, path: object) -> None:
        """``path`` is only looked up: on the way to the built page that is no reading of the folder it stands in."""
        if (rel := self.place(path)) is not None and rel not in ON_THE_WAY:
            self._saw(rel)

    def _event(self, event: str, args: tuple) -> None:
        if self.at is None:
            return
        if event == "open":
            self._path(args[0])
        elif event in ("os.listdir", "os.scandir"):  # not the root's own list: Python's import makes it when it likes
            self._path(args[0])
        elif event == "subprocess.Popen":
            self._program(args[1], args[2])
        elif event == "os.system":
            self._program(["sh", os.fsdecode(args[0])], None)
        elif event in ("os.exec", "os.posix_spawn"):
            self._program(args[1], None)

    def _program(self, argv: object, cwd: object) -> None:
        words = [argv] if isinstance(argv, (str, bytes, os.PathLike)) else list(argv or ())
        words = [os.fsdecode(w) for w in words if isinstance(w, (str, bytes, os.PathLike))]
        if len(words) > 3 and words[:2] == ["nice", "-n"]:
            words = words[3:]
        if words[1:3] == ["-P", "-m"]:  # as Rushes starts itself
            words = [words[0], *words[2:]]
        rushes = words[1:2] == ["-m"] and "".join(words[2:3]).split(".")[0] == "rushes"
        rushes = rushes or words[1:3] == ["-I", "-S"] and words[3:4] == [os.path.join(self.root, "src", "rushes", "paused.py")]
        if (
            not words
            or os.path.basename(words[0]) in SEEN_THROUGH
            or words[1:] == ["--version"]
            or (os.path.basename(words[0]) == "git" and words[1:2] == ["-C"] and words[3:] == ["rev-parse", "HEAD"])
            or (os.path.basename(words[0]) == "git" and words[1:] == ["rev-parse", "--show-toplevel"])
            or (os.path.basename(words[0]) == "gitleaks" and words[1:2] == ["stdin"])
            or rushes
        ):
            for w in words[1:]:
                self._path(w.removeprefix("file:"))
            return
        where = os.path.abspath(os.fsdecode(cwd)) if isinstance(cwd, (str, bytes, os.PathLike)) else os.getcwd()
        if where.startswith(self.root) or any(self.root in w for w in words[1:]):
            self._saw(f"{EVERYTHING}: {os.path.basename(words[0])}")

    def undeclared(self, file: str) -> set[str]:
        """What ``file`` has read outside since the last question, unless it is a reader."""
        found = self.found.pop(file, set())
        if file in READERS:
            return set()
        if self.imported:
            for module in {file, *imports(file)} & self.imported.keys():
                found |= {what for what in self.imported[module] if (file, what) not in self.told}
        self.told |= {(file, what) for what in found}
        return found


@functools.lru_cache(maxsize=4)  # a file is looked at twice in a row; all of them would fill the memory
def _parsed(source: str) -> ast.Module:
    return ast.parse(source)


@functools.cache
def _imports_itself(file: str) -> tuple[str, ...]:
    """The modules of tests/ that the text of ``file`` imports, wherever in it."""
    package = Path(file).parent.parts
    found: dict[str, None] = {}
    for node in ast.walk(_parsed((ROOT / file).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names = [tuple(a.name.split(".")) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else ()
            base += tuple((node.module or "").split(".")) if node.module else ()
            names = [base, *((*base, a.name) for a in node.names)]
        elif isinstance(node, ast.Call) and _called(node).endswith("import_module") and node.args:
            names = [tuple(_text(node.args[0]).split("."))]
        else:
            continue
        for name in names:
            if name[:1] == ("tests",):
                path = "/".join(name)
                found |= {f: None for f in (f"{path}.py", f"{path}/__init__.py") if (ROOT / f).is_file()}
    return tuple(found)


@functools.cache
def imports(file: str) -> frozenset[str]:
    """The modules of tests/ that ``file`` imports, and those that they import."""
    seen, todo = {file}, [file]
    while todo:
        new = [f for f in _imports_itself(todo.pop()) if f not in seen]
        seen.update(new)
        todo += new
    return frozenset(seen - {file})


def _called(node: ast.Call) -> str:
    """What is called, without the object: ``os.path.join`` -> ``path.join``, ``a.b().joinpath`` -> ``.joinpath``."""
    if isinstance(node.func, ast.Attribute):
        of = node.func.value
        return f"{of.attr if isinstance(of, ast.Attribute) else of.id if isinstance(of, ast.Name) else ''}.{node.func.attr}"
    return node.func.id if isinstance(node.func, ast.Name) else ""


def _text(node: ast.expr) -> str:
    if isinstance(node, ast.JoinedStr) and node.values:
        node = node.values[0]
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _first(node: ast.AST) -> str:
    """The name an expression begins with: ``tmp_path`` in ``str(tmp_path / "a").strip()``."""
    while not isinstance(node, ast.Name):
        if isinstance(node, ast.BinOp):
            node = node.left
        elif isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
        elif isinstance(node, ast.Call):
            node = node.args[0] if isinstance(node.func, ast.Name) and node.args else node.func
        else:
            return ""
    return node.id


def _own_folders(tree: ast.AST) -> set[str]:
    """The names that stand for what a test makes, in one function of a file: set from ``tmp_path`` and nothing else."""
    values = defaultdict(list)  # name -> what it is set to; "" for a parameter, a loop and the like: it can be anything
    plain = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            values[node.targets[0].id].append(_first(node.value))
            plain.add(node.targets[0])
    for node in ast.walk(tree):
        if isinstance(node, ast.arg):
            values[node.arg].append("")
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node not in plain:
            values[node.id].append("")
    own: set[str] = set()
    while more := {n for n, v in values.items() if n not in own and all(x.startswith("tmp") or x in own for x in v)}:
        own |= more
    return own


def _is_folder(node: ast.expr, own: set[str]) -> bool:
    """``node`` can be the repository's root: any name, attribute or call, but not a folder below one (``ROOT / "src"``)
    and not one of the test's ``own``."""
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, ast.Div) and _text(node.right) == ".." and _is_folder(node.left, own)
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("resolve", "absolute", "as_posix"):
            return _is_folder(node.func.value, own)
        if node.args and _called(node) in ("str", "Path", "pathlib.Path", "os.fspath", "path.abspath"):
            return _is_folder(node.args[0], own)
    first = _first(node)
    return (
        isinstance(node, (ast.Name, ast.Attribute, ast.Subscript, ast.Call))
        and bool(first)
        and not first.startswith("tmp")
        and first not in own
    )


@functools.cache
def named(source: str, imported: bool = False) -> frozenset[str]:
    """The places in OUTSIDE named relative to the current folder or after a folder: ``ROOT / "docs" / "a.png"``,
    ``HERE.parent.joinpath("docs", "a.png")``, ``os.path.join(root, "docs/a.png")``. The folder can have any name; only
    what a test makes itself (``tmp_path`` and what is set from it) does not count. ``imported``: without the tests of
    the file, which do not run where it is only imported."""
    parts = _parsed(source).body
    if imported:
        parts = [n for n in parts if not getattr(n, "name", "").startswith(("test_", "Test"))]
    found = set()
    joined = set()
    for part, node in ((p, n) for p in parts for n in ast.walk(p)):
        if isinstance(node, ast.Expr):
            joined.add(node.value)  # a docstring
        if isinstance(node, ast.JoinedStr):
            joined.update(node.values)  # only the start can be a relative path
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            joined.add(node.right)
            left, said = node.left, _text(node.right)
        elif isinstance(node, ast.Call) and node.args and _called(node).endswith(".joinpath"):
            joined.update(node.args)
            left, said = node.func.value, _text(node.args[0])
        elif isinstance(node, ast.Call) and len(node.args) > 1 and _called(node) in ("join", "path.join", "Path", "pathlib.Path"):
            joined.update(node.args[1:])
            left, said = node.args[0], _text(node.args[1])
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and _text(node.right).startswith("/"):
            if not (isinstance(node.left, ast.Call) and _called(node.left) in ("str", "os.fspath")):
                continue  # an address, not a folder
            left, said = node.left, _text(node.right).removeprefix("/")
        elif isinstance(node, ast.JoinedStr) and len(node.values) > 1 and isinstance(node.values[0], ast.FormattedValue):
            left, said = node.values[0].value, _text(node.values[1]).removeprefix("/")
            if re.search(r"(?:^|[._])url(?:\(\))?$", ast.unparse(left), re.I):
                continue  # f"{base_url}/docs/a" is an address
        elif isinstance(node, ast.Constant | ast.JoinedStr) and node not in joined:
            said = _text(node).replace("\\", "/").removeprefix("./")
            if "/" in said and said.split("/", 1)[0] in TOP and not said.startswith(UNTRACKED):
                found.add(said)
            continue
        else:
            continue
        said = re.sub(r"^(\.\.?/)+", "", said)
        if said.split("/")[0] in TOP and _is_folder(left, _own_folders(part)):
            found.add(said)
    return frozenset(found)


def named_with_helpers(file: str) -> frozenset[str]:
    """What the text of ``file`` names, and that of the modules of tests/ it imports."""
    found = named((ROOT / file).read_text(encoding="utf-8"))
    return found.union(*(named((ROOT / f).read_text(encoding="utf-8"), imported=True) for f in imports(file)))


def complaint(file: str, found: set[str]) -> str:
    return (
        f"{file} reads outside the package and the tests: {', '.join(sorted(found)[:5])}. Add it to READERS in "
        "tests/outside.py, so that it runs when only those files change."
    )
