"""The rule "Always in sync" of docs/desktop.md: the desktop app shows the studio of the engine from its own commit.

These read the app's sources, so they need no Rust. What the app does with a wrong engine is tested in desktop/core.
"""

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import app_version  # noqa: E402

from rushes.profiles import name_problem  # noqa: E402
from rushes.serve import app as serve_app  # noqa: E402
from rushes.serve import spec  # noqa: E402

DESKTOP = ROOT / "desktop"
TAURI = DESKTOP / "src-tauri"
CONF = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))


def rust(path: str) -> str:
    """A Rust file without its comments and its tests."""
    text = (DESKTOP / path).read_text(encoding="utf-8").split("#[cfg(test)]")[0]
    return re.sub(r"(?m)(^|\s)//.*$", "", text)


def test_there_is_one_version_number():
    assert app_version.differing() == []
    # the app takes its version from the workspace: none of its own in Cargo or Tauri
    assert "version" not in CONF
    for crate in ("core", "src-tauri"):
        package = tomllib.loads((DESKTOP / crate / "Cargo.toml").read_text(encoding="utf-8"))["package"]
        assert package["version"] == {"workspace": True}


def test_the_app_has_no_studio_of_its_own():
    assert CONF["build"] == {"frontendDist": "../shell"}, "the app's own page is the start page and nothing else"
    assert {p.name for p in (DESKTOP / "shell").iterdir()} == {"index.html", "boot.css", "boot.js"}
    assert CONF["app"]["windows"] == [], "the window is made in window.rs, at the start page"
    # the one resource is the engine: no second web build beside it
    assert CONF["bundle"]["resources"] == {"resources/engine/*": "engine/"}
    for path in [*DESKTOP.glob("core/**/*.rs"), *TAURI.glob("src/*.rs"), *TAURI.glob("*.json"), DESKTOP / "package.json"]:
        text = path.read_text(encoding="utf-8")
        assert "ui/dist" not in text and "data/ui" not in text, f"{path.name} points at a studio build"


def test_the_engine_is_never_given_another_studio():
    serve = re.search(r"pub fn serve\(.*?\n    \}", rust("core/src/engine.rs"), re.S).group()
    assert "--ui" not in serve and "--supervised" in serve
    never = re.search(r"NEVER_INHERITED[^=]*=\s*&?\[(.*?)\]", rust("core/src/environment.rs"), re.S).group(1)
    assert "RUSHES_UI_DIR" in never


def test_the_engine_comes_from_the_wheel_of_the_same_version():
    import desktop_stage  # noqa: PLC0415

    version = app_version.python_version(app_version.read_cargo((DESKTOP / "Cargo.toml").read_text(encoding="utf-8")))
    assert desktop_stage.app_version() == version
    assert version == tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def test_the_app_and_the_engine_of_one_commit_accept_each_other():
    compat = rust("core/src/compat.rs")
    api = int(re.search(r"const API: u32 = (\d+);", compat).group(1))
    low, high = map(int, re.search(r"SUPPORTED_API: RangeInclusive<u32> = (\d+)\.\.=(\d+);", compat).groups())
    assert spec.API_MIN <= api <= spec.API, "the engine refuses this app: rushes serve --supervised"
    assert low <= spec.API <= high, "the app refuses this engine: compat::check"
    assert high == spec.API, "the app must know the newest API, the one it is released with"


def test_the_studio_gets_no_access_to_the_app():
    names = CONF["app"]["security"]["capabilities"]
    files = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (TAURI / "capabilities").glob("*.json")}
    assert set(files) == set(names) == {"boot"}
    assert "remote" not in files["boot"], "a remote entry would give the studio's page access to the computer"
    assert files["boot"]["permissions"] == ["allow-boot-state", "allow-boot-action"]


def test_the_start_page_has_the_studios_colours():
    # ui/src/lib/tokens.ts computes the palette (OKLCH), so the values themselves are compared where it runs:
    # ui/tests/unit/desktop-start-page.test.ts. Here: the page keeps every colour in its three blocks (the system's dark
    # and light, and the studio's Light chosen on a dark system), and that check exists.
    css = (DESKTOP / "shell" / "boot.css").read_text(encoding="utf-8")
    blocks = re.findall(r":root[^{]* \{([^}]*)\}", css)
    assert len(blocks) == 3
    names = [dict(re.findall(r"--(\w+): (#[0-9a-f]{6});", block)).keys() for block in blocks]
    assert len(names[0]) == 10
    assert names[0] == names[1] == names[2]
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css.split("* { box-sizing")[1]), "a colour outside the palette"
    check = (ROOT / "ui" / "tests" / "unit" / "desktop-start-page.test.ts").read_text(encoding="utf-8")
    assert "desktop/shell/boot.css" in check and "THEMES" in check


def test_the_app_opens_the_files_the_engine_takes():
    media = re.search(r"MEDIA: \[&str; \d+\] = \[(.*?)\];", rust("core/src/footage.rs"), re.S).group(1)
    assert {f".{e}" for e in re.findall(r'"(\w+)"', media)} == serve_app.VIDEO_EXT | serve_app.AUDIO_EXT


def test_a_link_can_name_every_profile_the_list_shows():
    """One rule in two languages: the app is tested with the same names (links.rs)."""
    from tests.test_profile_names import BAD, GOOD  # noqa: PLC0415

    names = json.loads((DESKTOP / "core/src/profile-names.json").read_text(encoding="utf-8"))
    assert set(GOOD) <= set(names["good"]) and set(BAD) <= set(names["bad"])
    assert [n for n in names["good"] if name_problem(n)] == [] and [n for n in names["bad"] if not name_problem(n)] == []
    assert 'include_str!("profile-names.json")' in (DESKTOP / "core/src/links.rs").read_text(encoding="utf-8")
