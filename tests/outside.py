"""Which test files read the documents, the page or the desktop app (``OUTSIDE`` in scripts/ci/affected.py).

A pull request that changes nothing else runs only these files (RUSHES_TEST_ONLY=readers), so the list has to be complete.
Nobody has to remember it: tests/conftest.py watches every test on Linux and macOS, and one that opens, lists or looks up
a file in OUTSIDE fails while its file is not in READERS. A program whose reads nobody can see from here (git, node, a
shell, another Python) counts as reading everything when it is started in the repository or handed a path there. Not so
ffmpeg, which reads the files in its arguments (they are looked at), a program that is only asked for its version, the
few that say something about the computer, one that reads its standard input (gitleaks), and Rushes itself: it also runs from an installed wheel, where there is no
repository (tests/test_affected.py holds its sources to that).

What a library reads in C (a picture opened by OpenCV), what a process of ``multiprocessing`` reads and what a program
finds through its environment or a link is not seen. For those there is a second look, at the text: ``named`` finds the test files that build such a path from the repository's root.
"""

from __future__ import annotations

import ast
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
        "tests/test_brand.py",
        "tests/test_closed.py",
        "tests/test_command_length.py",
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
        "tests/test_hub_api_rules.py",
        "tests/test_hub_contract.py",
        "tests/test_lease.py",
        "tests/test_library_telemetry.py",
        "tests/test_live_plan.py",
        "tests/test_llm_cli.py",
        "tests/test_matte.py",
        "tests/test_montage.py",
        "tests/test_newest.py",
        "tests/test_procs.py",
        "tests/test_profiles.py",
        "tests/test_projects.py",
        "tests/test_release_notes.py",
        "tests/test_remote.py",
        "tests/test_review_pack.py",
        "tests/test_scenes_play.py",
        "tests/test_scrub_check.py",
        "tests/test_serve_ai.py",
        "tests/test_serve_api.py",
        "tests/test_serve_csp.py",
        "tests/test_serve_home.py",
        "tests/test_serve_left.py",
        "tests/test_serve_pickup.py",
        "tests/test_serve_supervised.py",
        "tests/test_setup.py",
        "tests/test_sharding.py",
        "tests/test_showcase_hub.py",
        "tests/test_starter_styles.py",
        "tests/test_step_names.py",
        "tests/test_storyboard_steer.py",
        "tests/test_telemetry.py",
        "tests/test_text_and_commands.py",
        "tests/test_thumbs_creative.py",
        "tests/test_thumbs_score.py",
        "tests/test_tooling.py",
        "tests/test_ui_mock_keys.py",
        "tests/test_wait_for_hub.py",
        "tests/test_wheel_ui.py",
    }
)
TOP = frozenset(place.rstrip("/") for place in affected.OUTSIDE)  # each is a folder or file of the repository's root
UNTRACKED = ("ui/dist", "ui/node_modules")  # built or installed here, never part of a change
SEEN_THROUGH = frozenset(
    {"ffmpeg", "ffprobe", "rushes", "nvidia-smi", "fc-match", "fc-list", "ps", "true", "false", "sleep"}
    | {"uname", "ldconfig", "gcc", "cc", "ld"}  # ctypes.util.find_library asks these where a library is
    | {"sysctl", "vm_stat", "ioreg", "rocm-smi", "rocminfo"}  # which processor and graphics card this is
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
                    self._path(path)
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
        rel = path[len(self.near) :]
        if rel.split(os.sep, 1)[0] not in TOP or rel.startswith(UNTRACKED):
            return None
        return rel

    def _path(self, path: object) -> None:
        if (rel := self.place(path)) is not None:
            self.found[self._who()].add(rel)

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
        rushes = words[1:2] == ["-m"] and "".join(words[2:3]).split(".")[0] == "rushes"
        if (
            not words
            or os.path.basename(words[0]) in SEEN_THROUGH
            or words[1:] == ["--version"]
            or (os.path.basename(words[0]) == "gitleaks" and words[1:2] == ["stdin"])
            or rushes
        ):
            for w in words[1:]:
                self._path(w.removeprefix("file:"))
            return
        where = os.path.abspath(os.fsdecode(cwd)) if isinstance(cwd, (str, bytes, os.PathLike)) else os.getcwd()
        if where.startswith(self.root) or any(self.root in w for w in words[1:]):
            self.found[self._who()].add(f"{EVERYTHING}: {os.path.basename(words[0])}")

    def undeclared(self, file: str) -> set[str]:
        """What ``file`` has read outside since the last question, unless it is a reader."""
        found = self.found.pop(file, set())
        return set() if file in READERS else found


def named(source: str) -> set[str]:
    """The places in OUTSIDE that a test file's text puts after a folder of the repository: ``ROOT / "docs" / "a.png"``,
    ``HERE.parent.joinpath("docs", "a.png")``, ``os.path.join(ROOT, "docs/a.png")``. A folder is a constant (a name in
    capitals) or a parent of the file; what a test makes has a name in small letters."""

    def text(node: ast.expr) -> str:
        if isinstance(node, ast.JoinedStr) and node.values:
            node = node.values[0]
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""

    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left, said = node.left, text(node.right)
        elif isinstance(node, ast.Call) and node.args and ast.unparse(node.func).endswith(".joinpath"):
            left, said = node.func.value, text(node.args[0])
        elif (
            isinstance(node, ast.Call) and len(node.args) > 1 and ast.unparse(node.func) in ("os.path.join", "join", "path.join")
        ):
            left, said = node.args[0], text(node.args[1])
        elif isinstance(node, ast.JoinedStr) and len(node.values) > 1 and isinstance(node.values[0], ast.FormattedValue):
            left, said = node.values[0].value, text(node.values[1]).removeprefix("/")
        else:
            continue
        folder = re.search(r"(^|[^\w])[A-Z][A-Z_]*\)*$|\bparents\[\d\]$|\.parent$", ast.unparse(left))
        if folder and said.split("/")[0] in TOP:
            found.add(said)
    return found


def complaint(file: str, found: set[str]) -> str:
    return (
        f"{file} reads outside the package and the tests: {', '.join(sorted(found)[:5])}. Add it to READERS in "
        "tests/outside.py, so that it runs when only those files change."
    )
