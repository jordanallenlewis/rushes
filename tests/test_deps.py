import shutil

from rushes import deps

from .conftest import ROOT

REG = ROOT / "components" / "registry.yaml"
TIERS = {"core", "plugin", "reference", "exclude"}
SOURCES = {"github", "github-commits", "pypi", "npm", "debian", "gitlab", "docker", "hf", "manual", "none"}


def test_registry_shape():
    comps = deps.load(REG)
    ids = [c["id"] for c in comps]
    assert len(ids) == len(set(ids)), "duplicate ids"
    assert len(comps) >= 80
    for c in comps:
        for k in ("id", "stage", "name", "licence", "licence_fit_for_core", "pinned_version", "update_source"):
            assert k in c, f"{c.get('id')} lacks {k}"
        assert c["licence_fit_for_core"] in TIERS
        assert c["update_source"]["type"] in SOURCES


def test_nc_and_gpl_are_never_core():
    for c in deps.load(REG):
        flags = set(c.get("licence_flags") or [])
        if flags & {"nc", "agpl", "no-licence", "source-available"}:
            assert (
                c["licence_fit_for_core"] != "core" or "subprocess" in c["licence"].lower() or c["id"] in {"hyperframes-skills"}
            ), c["id"]


def test_version_compare():
    assert deps.vkey("31.12.0") > deps.vkey("31.9.9")
    assert deps.version_of("7.1.6 (Debian 13 7:7.1.6-0+deb13u1)") == "7.1.6"
    assert deps.version_of("v1.9.6") == "1.9.6"


def test_bump_preserves_comments(tmp_path):
    p = tmp_path / "registry.yaml"
    shutil.copy(REG, p)
    cid = deps.load(p)[1]["id"]
    before = p.read_text()
    old, new = deps.bump(cid, "99.0.0", p)
    after = p.read_text()
    assert new == "99.0.0" and str(deps.load(p)[1]["pinned_version"]) == "99.0.0"
    assert before.count("#") == after.count("#")


def test_docs_generated():
    """docs/components/ is generated from the registry: every page matches and nothing extra is committed."""
    pages = deps.docs_markdown(deps.load(REG))
    assert "README.md" in pages and len(pages) > 10
    docs = ROOT / "docs" / "components"
    fix = "run: rushes deps docs"
    committed = {p.name for p in docs.iterdir() if p.is_file()}
    assert not (missing := sorted(set(pages) - committed)), f"pages not committed: {missing}; {fix}"
    assert not (extra := sorted(committed - set(pages))), (
        f"committed pages with no generated counterpart: {extra}; delete them, then {fix}"
    )
    stale = sorted(name for name, md in pages.items() if (docs / name).read_text() != md)
    assert not stale, f"stale pages in docs/components: {stale}; {fix}"


def _reg(p, tag: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"# {tag}\ncomponents: []\n")
    return p


def test_registry_path_prefers_the_installed_package(tmp_path, monkeypatch):
    # an installed wheel: <site-packages>/rushes/data/registry.yaml, no checkout around it
    pkg = tmp_path / "site-packages" / "rushes"
    packaged = _reg(pkg / "data" / "registry.yaml", "packaged")
    elsewhere = tmp_path / "somewhere"
    _reg(elsewhere / "components" / "registry.yaml", "cwd")  # an unrelated folder must not shadow the package
    monkeypatch.chdir(elsewhere)
    assert deps.registry_path(pkg_dir=pkg) == packaged


def test_registry_path_falls_back_to_the_source_checkout(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    pkg = checkout / "src" / "rushes"
    pkg.mkdir(parents=True)
    source = _reg(checkout / "components" / "registry.yaml", "source")
    monkeypatch.chdir(tmp_path)
    assert deps.registry_path(pkg_dir=pkg) == source


def test_registry_path_last_resort_is_the_working_folder_then_a_clear_error(tmp_path, monkeypatch):
    pkg = tmp_path / "a" / "b" / "rushes"
    pkg.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    try:
        deps.registry_path(pkg_dir=pkg)
    except FileNotFoundError as e:
        assert "registry.yaml" in str(e)
    else:
        raise AssertionError("expected FileNotFoundError")
    cwd = _reg(tmp_path / "components" / "registry.yaml", "cwd")
    assert deps.registry_path(pkg_dir=pkg) == cwd


def test_vendored_components_are_never_auto_bumped(monkeypatch):
    """A vendored copy's pin is the revision in the repo; the nightly job must not move it without the files."""
    from rushes import deps

    vendored = [c for c in deps.load() if str(c.get("install", "")).startswith("vendored")]
    assert len(vendored) >= 4
    for c in vendored:
        assert c.get("auto_bump") is False, c["id"]
    (c,) = [c for c in vendored if c["id"] == "auto-editor-official-skills"]
    monkeypatch.setattr(deps, "latest", lambda src: "0123456789abcdef")
    row = deps.check_one(c)
    assert row["status"] == "outdated" and row["auto_bump"] is False  # still reported, never bumped unattended
    free = dict(c, auto_bump=None)
    assert deps.check_one(free)["auto_bump"] is True  # the opt-out is what stops it, not the pin's shape


def test_major_bumps_are_told_apart():
    """A major update gets its own pull request; the routine ones travel together."""
    from rushes import deps

    assert deps.is_major("2.9.1", "3.0.0")  # new major
    assert deps.is_major("0.4.2", "0.5.0")  # 0.x: a minor release may break
    assert deps.is_major("2.9.1", "2.16.0")  # a long minor jump
    assert not deps.is_major("2.28.0", "2.30.0")
    assert not deps.is_major("1.46.6", "1.46.7")
    assert not deps.is_major("0.1.1489", "0.1.1495")
    assert not deps.is_major("v11.3.3", "11.3.4")
    assert not deps.is_major("0123abc", "4567def")  # commits track a branch head


def test_check_marks_major_rows(monkeypatch):
    from rushes import deps

    c = {
        "id": "x",
        "name": "X",
        "licence_fit_for_core": "core",
        "pinned_version": "2.9.1",
        "update_source": {"type": "pypi", "id": "x"},
    }
    monkeypatch.setattr(deps, "latest", lambda src: "2.16.0")
    row = deps.check_one(c)
    assert row["status"] == "outdated" and row["auto_bump"] and row["major"]
    monkeypatch.setattr(deps, "latest", lambda src: "2.9.2")
    assert deps.check_one(c)["major"] is False
    monkeypatch.setattr(deps, "latest", lambda src: "2.9.1")
    assert deps.check_one(c)["major"] is False
