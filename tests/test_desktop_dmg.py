"""The Mac disk image (scripts/desktop_dmg.py) and what the app, the docs and the workflow say about it."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import desktop_dmg as dmg  # noqa: E402

SVG = dmg.BACKGROUND.read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "desktop-release.yml").read_text(encoding="utf-8")
JOBS = yaml.safe_load(WORKFLOW)["jobs"]


def _light(colour: str) -> float:
    parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _cards() -> list[tuple[int, int, int, int, str]]:
    found = re.findall(r'<rect x="(\d+)" y="(\d+)" width="(\d+)" height="(\d+)" rx="\d+" fill="(#\w{6})"', SVG)
    return [(int(x), int(y), int(w), int(h), fill) for x, y, w, h, fill in found]


def test_each_icon_stands_in_the_middle_of_its_card_with_its_name_inside():
    cards = _cards()
    assert len(cards) == 2
    for (x, y, w, h, _), (cx, cy) in zip(cards, dmg.PLACES.values(), strict=True):
        assert x + w / 2 == cx
        assert y < cy - dmg.ICON / 2 and cy + dmg.ICON / 2 + 2.5 * dmg.TEXT < y + h


def test_the_names_can_be_read():
    """Finder writes them in black, in its light and in its dark appearance (seen on macOS 26)."""
    for *_, fill in _cards():
        assert (_light(fill) + 0.05) / 0.05 >= 7, fill


def test_only_the_last_arrow_is_gold():
    colours = re.findall(r'(?:fill|stroke)="(#\w{6})"', SVG)
    grey = [c for c in colours if max(v := [int(c[i : i + 2], 16) for i in (1, 3, 5)]) - min(v) <= 12]
    assert sorted(set(colours) - set(grey)) == ["#ffc300"]
    assert colours.count("#ffc300") == 1
    assert re.findall(r'<path [^>]*stroke="(#\w{6})"', SVG)[-1] == "#ffc300"


def test_the_picture_covers_the_window():
    width, height = map(int, re.search(r'<svg [^>]*width="(\d+)" height="(\d+)"', SVG).groups())
    assert width == dmg.WINDOW[0] and height > dmg.WINDOW[1]
    lowest = max(int(y) for y in re.findall(r'<text x="\d+" y="(\d+)"', SVG))
    assert lowest < dmg.WINDOW[1] - 40, "a taller title bar would hide the last line"


@pytest.mark.parametrize(
    ("answer", "damaged"),
    [
        ("Rushes.app: rejected", False),
        ("Rushes.app: rejected\nsource=no usable signature", False),
        ("Rushes.app: a sealed resource is missing or invalid", True),
        ("Rushes.app: code has no resources but signature indicates they must be present", True),
        ("Rushes.app: rejected (invalid signature)", True),
    ],
)
def test_unknown_is_not_damaged(answer, damaged):
    assert dmg.broken(answer) is damaged


def test_both_sizes_of_the_picture_are_read():
    info = "Directory at 0x1\n  Image Width: 1320 Image Length: 920\nDirectory at 0x2\n  Image Width: 660 Image Length: 460\n"
    assert dmg.tiff_sizes(info) == [660, 1320]


def test_a_window_that_differs_is_named(tmp_path):
    (tmp_path / dmg.APP).mkdir()
    assert dmg.layout_problems(tmp_path) == [f"not there: {sorted(dmg.HIDDEN | {dmg.LINK})}"]


def test_the_release_builds_checks_and_only_then_uses_the_disk_image():
    names = [s.get("name") for s in JOBS["app"]["steps"]]
    order = [
        "Build, sign and notarize",
        "The disk image people open (macOS)",
        "Sign and notarize the disk image (macOS)",
        "The window, the link and the signature are in the disk image (macOS)",
        "Install it as people do",
    ]
    assert [n for n in names if n in order] == order
    steps = {s.get("name"): s for s in JOBS["app"]["steps"]}
    assert "env" not in steps[order[1]] and "--require-hashes" in steps[order[1]]["run"]
    assert steps[order[3]]["if"] == "runner.os == 'macOS'", "checked with and without a certificate"
    # Tauri's own image would come out without its window
    conf = json.loads((ROOT / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    assert "dmg" not in conf["bundle"]["targets"]
    assert "dmg" not in [i["bundles"] for i in JOBS["app"]["strategy"]["matrix"]["include"]]


def test_the_pictures_of_the_window_never_hold_back_a_release():
    assert JOBS["window"]["if"] == "github.ref_type != 'tag'"
    assert "window" not in JOBS["publish"]["needs"]


def test_every_tool_of_the_disk_image_has_its_hash():
    text = (ROOT / "desktop" / "dmg" / "requirements.txt").read_text(encoding="utf-8")
    tools = re.split(r"\n(?=\w)", re.sub(r"(?m)^\s*#.*\n", "", text))
    assert len(tools) >= 4 and all("==" in t and "--hash=sha256:" in t for t in tools)


def test_the_app_and_the_window_name_the_same_page():
    boot = (ROOT / "desktop" / "src-tauri" / "src" / "boot.rs").read_text(encoding="utf-8")
    assert "https://rushes.cloud/install/mac" in boot and "rushes.cloud/install/mac" in SVG


def test_a_dialog_that_blocks_does_not_stop_the_recording(monkeypatch):
    def blocked(*cmd, **options):
        raise subprocess.TimeoutExpired(cmd, 90)

    monkeypatch.setattr(dmg, "run", blocked)
    assert dmg.script("click", check=False) == "no answer"
    with pytest.raises(subprocess.TimeoutExpired):
        dmg.script("click")
