"""docs/how-to/install.md: a fault that Rushes names has its entry, and what the page says about folders is true."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from rushes import firstaid, settings, util

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "docs" / "how-to" / "install.md").read_text(encoding="utf-8")
HEADINGS = {re.sub(r"[^\w\- ]", "", h).strip().lower().replace(" ", "-") for h in re.findall(r"^#+ (.+)$", PAGE, re.M)}

# Every fault that belongs to a system or an installation, as we know it from reports, the workflows and the walk
# (scripts/ci/install_walk.py): its heading, and words that must be there.
KNOWN = {
    "rushes-command-not-found": ("ensurepath", "is not recognized"),
    "pipx-command-not-found": ("py -m pipx",),
    "pipx-cannot-trust-the-python-interpreter": ("pipx reinstall --python", "chmod -R go-w", "python.org"),
    "python-opens-the-microsoft-store": ("winget install Python.Python.3.13",),
    "python-is-too-old": ("requires a different Python", "Could not find a version", "uv tool install --python 3.13 rushes"),
    "externally-managed-environment": ("pipx",),
    "ffmpeg-not-found": ("winget install Gyan.FFmpeg", "brew install ffmpeg-full", "sudo apt install ffmpeg"),
    "ffmpeg-is-too-old": ("Debian 12", "Ubuntu 22.04"),
    "ffmpeg-cannot-draw-captions": ("libass", "ffmpeg-full"),
    "fedora-unknown-encoder-libx264": ("RPM Fusion",),
    "ffmpeg-made-no-progress-and-was-stopped": ("9.1",),
    "the-disk-is-full": ("RUSHES_MODELS", "TMPDIR", "rushes cache info", "range cache"),
    "a-slow-connection-or-one-that-breaks": ("goes on where it stopped",),
    "the-certificate-is-not-trusted": ("Install Certificates.command", "SSL_CERT_FILE"),
    "no-permission-to-use-a-folder": ("Controlled folder access", "chown"),
    "a-file-is-open-in-another-program": ("Windows",),
    "dll-load-failed": ("VCRedist",),
    "libglso1-or-libgthread-20so0-is-missing": ("libgl1",),
    "windows-or-linux-on-arm": ("MediaPipe",),
    "npm-failed-while-installing-from-git": ("RUSHES_UI_BUILD=skip",),
}


def _section(slug: str) -> str:
    for part in re.split(r"^(?=#+ )", PAGE, flags=re.M):
        head = part.splitlines()[0] if part.strip() else ""
        if re.sub(r"[^\w\- ]", "", head.lstrip("# ")).strip().lower().replace(" ", "-") == slug:
            return part
    return ""


@pytest.mark.parametrize("slug", KNOWN)
def test_every_known_fault_has_an_entry_with_a_step(slug):
    text = _section(slug)
    assert text, f"no entry {slug}"
    for words in KNOWN[slug]:
        assert words in " ".join(text.split()), f"{slug}: {words}"


def test_every_entry_is_known_here():
    """A new entry comes with its line above, so none can lose its step unnoticed."""
    trouble = PAGE[PAGE.index("## Troubleshooting") :]
    found = {re.sub(r"[^\w\- ]", "", h).strip().lower().replace(" ", "-") for h in re.findall(r"^### (.+)$", trouble, re.M)}
    assert found == {*KNOWN, "something-else"}


def test_the_links_that_rushes_prints_lead_there():
    source = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "src" / "rushes").rglob("*.py"))
    anchors = set(re.findall(r"\{INSTALL_PAGE\}#([\w-]+)", source)) | set(re.findall(r"%PAGE%#([\w-]+)", source))
    assert anchors and anchors <= HEADINGS
    assert firstaid.INSTALL_PAGE.endswith("/docs/how-to/install.md")


@pytest.mark.parametrize("system", ["linux", "darwin", "win32"])
def test_the_page_names_every_folder_to_remove(system, monkeypatch, tmp_path):
    for name in ("RUSHES_CACHE", "RUSHES_DATA", "RUSHES_SETTINGS", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(util.sys, "platform", system)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LOCAL"))
    row = next(
        x
        for x in PAGE.splitlines()
        if x.strip().startswith({"linux": "| Linux", "darwin": "| macOS", "win32": "| Windows"}[system])
        and "rushes" in x
        and ".config" in x
    )
    for folder in (util.user_cache_dir(), util.user_data_dir(), settings.path().parent):
        said = "/".join(folder.relative_to(tmp_path).parts)
        said = said.replace("LOCAL/", "%LOCALAPPDATA%/") if system == "win32" else f"~/{said}"
        assert said.replace("%LOCALAPPDATA%", "%LOCALAPPDATA%") in row.replace("\\", "/").replace("%USERPROFILE%/", ""), said
    assert sys.platform == system


def test_the_values_of_the_build_switch_are_all_there():
    hook = (ROOT / "hatch_build.py").read_text(encoding="utf-8")
    modes = re.search(r"^MODES = \((.+)\)$", hook, re.M)
    assert modes
    for mode in re.findall(r'"(\w+)"', modes[1]):
        assert re.search(rf"^\| `{mode}`", PAGE, re.M), mode


def _commands(text: str) -> list[str]:
    """Every command of Rushes on a page: whole lines of its code blocks, and between backticks."""
    blocks = re.findall(r"^[ \t]*```(?:bash|powershell)\n(.*?)^[ \t]*```", text, re.S | re.M)
    lines = [x for b in blocks for x in re.sub(r"\\\n\s*", " ", b).splitlines()]
    prose = re.sub(r"^[ \t]*```.*?^[ \t]*```", "", text, flags=re.S | re.M)
    lines += [" ".join(x.split()) for x in re.findall(r"`([^`]+)`", prose)]
    start = r"\s*(?:uv run |uvx |docker run .*?ghcr\.io/\S*/)?rushes(?::\S+)? ([^<:\s].*)"
    return [m[1].partition(" #")[0].strip() for x in lines if (m := re.match(start, x))]


@pytest.mark.parametrize("page", ["how-to/install.md", "how-to/nightly.md", "tutorials/first-video.md"])
def test_every_command_on_the_page_exists(page, capsys):
    import shlex

    from rushes.cli import build_parser

    found = _commands((ROOT / "docs" / page).read_text(encoding="utf-8"))
    assert found, page
    for command in found:
        if command in ("review", "draft", "style audio"):  # the name of the command, in a sentence
            continue
        try:
            build_parser().parse_args(shlex.split(command))
        except SystemExit as e:
            assert e.code in (0, None), f"rushes {command}\n{capsys.readouterr().err}"


def test_the_page_says_what_the_container_has():
    """The image has the studio's pages but not the part that serves them, so it is no way to get the studio."""
    extras = re.search(r'^ARG EXTRAS="(.+)"$', (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.M)
    assert extras and "serve" not in extras[1].split(",")
    assert "The studio and the parts for a graphics card are not in it" in _section("the-container")
    assert "container" not in _section("from-git-without-node")


def test_install_steps_and_doctor_verdicts():
    assert 'uvx --from "rushes[serve]" rushes serve' in _section("add-a-part-update")
    assert "Almost ready" in _section("healthy-output") and "127" in _section("healthy-output")
    assert "RUSHES_SETTINGS" in _section("uninstall")
