"""The Windows installer (desktop/src-tauri/windows): what the WiX files say, filled in as the Tauri CLI fills them in.

WiX itself runs on Windows only (.github/workflows/desktop-ci.yml builds, installs, updates, repairs and removes the
MSI there). These tests hold what a wrong edit would break without a build failing: the order of versions, nothing for
all users, nothing of the person's removed.
"""

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import app_version  # noqa: E402

APP = ROOT / "desktop" / "src-tauri"
WIX = "{http://schemas.microsoft.com/wix/2006/wi}"
CONF = json.loads((APP / "tauri.conf.json").read_text(encoding="utf-8"))


def names(version: str) -> dict:
    """What tauri-bundler 2.11 hands to the template (src/bundle/windows/msi/mod.rs)."""
    resource = '<Directory Id="I2" Name="engine"><Component Id="I1" Guid="12c6c674-3005-4f8f-9c1b-84cdc15fc04f" Win64="$(var.Win64)" KeyPath="yes"><File Id="PathFile_I1" Source="resources/engine.json" Name="engine.json" /></Component></Directory>'
    return {
        "product_name": CONF["productName"],
        "manufacturer": CONF["bundle"]["publisher"],
        "homepage": CONF["bundle"]["homepage"],
        "bundle_id": CONF["identifier"],
        "version": version,
        "upgrade_code": CONF["bundle"]["windows"]["wix"]["upgradeCode"],
        "path_component_guid": "82f5eb19-4113-41f4-9e33-4ec45e713fb3",
        "main_binary_name": "rushes-desktop",
        "main_binary_path": "rushes-desktop.exe",
        "icon_path": "icon.ico",
        "webview2_bootstrapper_path": "MicrosoftEdgeWebview2Setup.exe",
        "webview_installer_args": "/silent",
        "deep_link_protocols": CONF["plugins"]["deep-link"]["desktop"]["schemes"],
        "binaries": [{"id": "rushes_uv.exe", "guid": "94fe9f27-58d8-4d43-9d9e-0f7b5a7c8a01", "path": "rushes-uv.exe"}],
        "resources": resource,
        "resource_file_ids": ["I1"],
    }


def render(text: str, data: dict) -> str:
    """The part of Handlebars that main.wxs uses. A name that Tauri does not know is an error here."""

    def each(m: re.Match) -> str:
        return "".join(render(m[3], data | {m[2]: item}) for item in data[m[1]])

    text = re.sub(r"\{\{#each (\w+) as \|(\w+)\| ~\}\}\s*(.*?)\{\{/each~\}\}\s*", each, text, flags=re.S)

    def value(m: re.Match) -> str:
        found = data
        for part in m[2].split("."):
            found = found[part]
        return ("\\" if m[1] else "") + str(found)

    return re.sub(r"(\\\\)?\{\{([\w.]+)\}\}", value, text)


@pytest.fixture(scope="module")
def package() -> ET.Element:
    text = (APP / "windows" / "main.wxs").read_text(encoding="utf-8")
    text = render(text, names(CONF["bundle"]["windows"]["wix"]["version"]))
    assert "{{" not in text
    return ET.fromstring(re.sub(r"<\?(?!xml).*?\?>", "", text))


def test_versions_install_in_the_order_people_expect():
    order = "0.3.1 0.4.0a1 0.4.0b1 0.4.0b2 0.4.0b10 0.4.0rc1 0.4.0 0.4.0.1 0.4.0.2 0.4.1a1 0.4.1b1 0.4.1 0.4.10 0.5.0b1 0.5.0 1.0.0".split()
    numbers = [tuple(int(n) for n in app_version.msi_version(v).split(".")) for v in order]
    assert numbers == sorted(set(numbers))
    assert all(a <= 255 and b <= 255 and c <= 65535 for a, b, c in numbers), "Windows Installer's own limits"
    assert app_version.msi_version("0.4.0b1") == "0.4.301"
    assert app_version.msi_version("0.4.0") == "0.4.999"


def test_a_nightly_is_between_the_release_before_it_and_what_it_leads_to():
    def number(v):
        return tuple(int(n) for n in app_version.msi_version(v).split("."))

    for day in ("20270102", "20270103", "20271231"):
        assert number("0.4.64") < number(f"0.5.0.dev{day}") < number("0.5.0a1")
        assert number("0.5.0rc1") <= number(f"0.5.0rc2.dev{day}") < number("0.5.0rc2")


@pytest.mark.parametrize("version", ["0.4.0b300", "0.4.0b0", "0.4.65", "256.0.0", "0.4", "0.4.0-beta.1"])
def test_a_version_without_a_number_is_refused(version):
    with pytest.raises(ValueError):
        app_version.msi_version(version)


def test_it_installs_for_one_person_without_an_administrator(package):
    values = {p.get("Id"): p.get("Value") for p in package.iter(f"{WIX}Property")}
    assert (values["ALLUSERS"], values["MSIINSTALLPERUSER"]) == ("2", "1")
    assert package.find(f".//{WIX}Package").get("InstallPrivileges") is None
    writes = [e.get("Root") for tag in ("RegistryKey", "RegistryValue") for e in package.iter(WIX + tag) if e.get("Root")]
    assert set(writes) == {"HKCU", "HKMU"}
    # an action that runs as the system would need an administrator
    assert [a.get("Id") for a in package.iter(f"{WIX}CustomAction") if a.get("Impersonate") == "no"] == []


def test_it_removes_only_what_it_and_the_setup_program_wrote(package):
    """The engine keeps its models in a folder below the setup program's (%LOCALAPPDATA%\\rushes, which is Rushes)."""
    removed = {(e.get("Directory") or "SETUPBEFORE", e.get("Name"), e.get("On")) for e in package.iter(f"{WIX}RemoveFile")}
    assert removed == {
        ("SETUPBEFORE", "rushes-desktop.exe", "install"),
        ("SETUPBEFORE", "rushes-uv.exe", "install"),
        ("SETUPBEFORE", "uninstall.exe", "install"),
        ("SetupBeforeEngine", "*", "install"),
    }
    assert not list(package.iter("{http://schemas.microsoft.com/wix/UtilExtension}RemoveFolderEx"))


def test_a_failure_never_touches_the_version_before(package):
    """Without an administrator Windows Installer cannot bring a removed version back: it goes when the new one is there."""
    sequence = package.find(f".//{WIX}InstallExecuteSequence")
    assert sequence.find(f"{WIX}RemoveExistingProducts").get("After") == "InstallFinalize"
    assert package.find(f".//{WIX}MajorUpgrade") is None


def test_a_file_of_two_versions_is_one_component_in_both(package):
    """Else removing the old version last would remove the new one's files."""
    import desktop_stage  # noqa: PLC0415

    text = (APP / "windows" / "main.wxs").read_text(encoding="utf-8")
    assert "bin.guid" not in text and "{{resources}}" not in text, "Tauri makes new ones in every build"
    engine = ET.fromstring(desktop_stage.engine_wxs(["rushes-1.whl", "engine.json"]))
    assert [c.get("Guid") for c in engine.iter(f"{WIX}Component")] == ["*", "*"]
    assert [f.get("Source") for f in engine.iter(f"{WIX}File")] == [
        rf"$(sys.SOURCEFILEDIR)..\resources\engine\{name}" for name in ("engine.json", "rushes-1.whl")
    ]
    assert "setup/engine.wxs" in CONF["bundle"]["windows"]["wix"]["fragmentPaths"]
    assert package.find(f".//{WIX}ComponentGroupRef").get("Id") == "Engine"


def test_the_command_line_can_set_what_the_docs_name(package):
    docs = (ROOT / "docs" / "desktop.md").read_text(encoding="utf-8")
    secure = {p.get("Id") for p in package.iter(f"{WIX}Property") if p.get("Secure") == "yes"}
    named = set(re.findall(r"`(RUSHES_\w+|INSTALLDIR)=", docs))
    assert named == {"RUSHES_DESKTOP", "RUSHES_GO_BACK", "RUSHES_REMOVE_DATA", "INSTALLDIR"}
    assert named | {"AUTOLAUNCHAPP", "LAUNCHAPPARGS"} <= secure


def test_the_windows_and_the_package_know_the_same_names(package):
    code = (ROOT / "desktop" / "setup" / "src" / "msi.rs").read_text(encoding="utf-8")
    actions = {a.get("DllEntry") for a in package.iter(f"{WIX}CustomAction")} - {None}
    assert all(f"fn {name}(" in code for name in actions | {"InitializeEmbeddedUI", "EmbeddedUIHandler", "ShutdownEmbeddedUI"})
    known = {p.get("Id") for p in package.iter(f"{WIX}Property")} | {"RUSHES_VERSION"}
    assert set(re.findall(r'"(RUSHES_\w+)"', code)) <= known
    progress = (ROOT / "desktop" / "setup" / "src" / "progress.rs").read_text(encoding="utf-8")
    assert all(f'"{name}" =>' in progress for name in ("CloseRushes", "GetWebView2"))


def test_every_file_the_windows_need_is_in_the_repository_or_staged():
    setup = ET.fromstring(re.sub(r"<\?(?!xml).*?\?>", "", (APP / "windows" / "setup.wxs").read_text(encoding="utf-8")))
    files = {e.get("SourceFile") for e in setup.iter() if e.get("SourceFile")}
    staged = {r"..\setup\rushes_setup.dll", r"..\icons\icon.ico"}
    for file in files:
        name = file.removeprefix("$(sys.SOURCEFILEDIR)")
        assert name in staged or (APP / "windows" / name.replace("\\", "/")).resolve().is_file(), name


def test_the_pictures_show_every_window():
    import desktop_msi  # noqa: PLC0415

    example = (ROOT / "desktop" / "setup" / "examples" / "windows.rs").read_text(encoding="utf-8")
    assert set(re.findall(r'^        "(\w+)" =>', example, flags=re.M)) == set(desktop_msi.PAGES)
    ids = (ROOT / "desktop" / "setup" / "src" / "window.rs").read_text(encoding="utf-8").split("enum Id {")[1].split("}")[0]
    names = [n.split("=")[0].strip().upper() for n in ids.split(",") if n.strip()]
    for name in ("MAIN", "OTHER", "SIDE", "CHECK", "TITLE", "TEXT"):
        assert getattr(desktop_msi, name) == 101 + names.index(name)


def test_a_picture_is_a_png():
    import desktop_msi  # noqa: PLC0415

    data = desktop_msi.png(2, 1, bytes([1, 2, 3, 0, 4, 5, 6, 0]))
    size = data.index(b"IDAT") - 4
    import zlib  # noqa: PLC0415

    length = int.from_bytes(data[size : size + 4], "big")
    assert zlib.decompress(data[size + 8 : size + 8 + length]) == bytes([0, 3, 2, 1, 6, 5, 4])


@pytest.mark.parametrize(("version", "after"), [("0.4.0b1", "0.4.1b1"), ("0.4.9rc9", "0.4.10b1"), ("0.4.0", "0.4.1b1")])
def test_the_next_version_for_the_check_is_a_newer_one(version, after):
    import desktop_msi  # noqa: PLC0415

    assert desktop_msi.following(version) == after
    old, new = ([int(n) for n in app_version.msi_version(v).split(".")] for v in (version, after))
    assert new > old


def test_a_failed_step_shows_why_from_the_installers_log(tmp_path):
    import desktop_msi  # noqa: PLC0415

    log = tmp_path / "msi-01.log"
    lines = [
        "Rushes: still held: D:\\Programs\\Rushes\\rushes-uv.exe",
        *["a step"] * 90,
        "Property(S): Date = today",
        "the last line",
    ]
    log.write_text("\n".join(lines), encoding="utf-16")
    said = desktop_msi.end_of_log(log)
    assert "still held" in said and said.endswith("the last line")
    assert "Property(" not in said and len(said.splitlines()) == 41
    assert "no log" in desktop_msi.end_of_log(tmp_path / "none.log")
