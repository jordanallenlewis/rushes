import shutil

from rushes import deps

from .conftest import ROOT

REG = ROOT / "components" / "registry.yaml"
TIERS = {"core", "plugin", "reference", "exclude"}
SOURCES = {"github", "github-commits", "pypi", "npm", "debian", "gitlab", "docker", "hf", "url-size", "manual", "none"}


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
        if flags & {"nc", "agpl", "no-licence", "source-available", "proprietary"}:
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


def test_the_registry_is_read_again_only_when_the_file_changes_and_nobody_changes_it_for_others(tmp_path, monkeypatch):
    f = tmp_path / "registry.yaml"
    f.write_text("components: [{id: a}]\nmodels: [{id: m}]\n")
    reads = []
    real = deps.yaml.load
    monkeypatch.setattr(deps.yaml, "load", lambda text, Loader: reads.append(1) or real(text, Loader=Loader))  # noqa: N803
    deps.load(f)[0]["id"] = deps.load_models(f)[0]["id"] = "changed"
    assert deps.load(f) == [{"id": "a"}] and deps.load_models(f) == [{"id": "m"}] and len(reads) == 1
    f.write_text("components: [{id: longer}]\n")
    assert deps.load(f) == [{"id": "longer"}] and deps.load_models(f) == [] and len(reads) == 2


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


def _row(cid, pinned, latest, *, major=False, auto=True, status="outdated"):
    return {"id": cid, "pinned": pinned, "latest": latest, "status": status, "auto_bump": auto, "major": major}


def test_bump_sets_keep_each_major_alone():
    """Routine updates travel together on deps/nightly; each major one is its own set (its own job and branch)."""
    from rushes import deps

    rows = [
        _row("a", "1.0.0", "1.0.1"),
        _row("torch", "2.9.1", "3.0.0", major=True),
        _row("b", "2.1.0", "2.2.0"),
        _row("np", "1.26.0", "2.0.0", major=True),
        _row("vend", "1.0.0", "1.1.0", auto=False),  # reported, never bumped unattended
        _row("cur", "1.0.0", "1.0.0", status="current"),
    ]
    sets = deps.bump_sets(rows)
    assert [(s["branch"], s["pins"]) for s in sets] == [
        ("deps/nightly", "a=1.0.1 b=2.2.0"),
        ("deps/major-torch", "torch=3.0.0"),
        ("deps/major-np", "np=2.0.0"),
    ]
    assert sets[0]["notes"] == "- `a`: 1.0.0 -> 1.0.1\n- `b`: 2.1.0 -> 2.2.0\n"
    assert deps.bump_sets([_row("torch", "2.9.1", "3.0.0", major=True)])[0]["branch"] == "deps/major-torch"
    assert deps.bump_sets([]) == []


def test_nightly_workflow_tests_and_publishes_each_set_alone():
    """A safe bump plus a major bump that breaks the suite: the safe set must still be tested and published. The workflow
    runs every set from deps.bump_sets as its own matrix job (fail-fast off), and each job applies, tests and publishes
    only its own set, so the failing major job cannot stop the deps/nightly job."""
    import yaml

    from rushes import deps

    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "deps-nightly.yml").read_text())
    jobs = wf["jobs"]
    assert jobs["check"]["permissions"] == {"contents": "read"}
    bump = jobs["bump"]
    assert bump["needs"] == "check" and bump["permissions"] == {"contents": "write"}
    assert bump["strategy"]["fail-fast"] is False
    assert bump["strategy"]["matrix"] == {"set": "${{ fromJSON(needs.check.outputs.sets) }}"}
    assert bump["env"]["PINS"] == "${{ matrix.set.pins }}" and bump["env"]["BRANCH"] == "${{ matrix.set.branch }}"
    runs = [s.get("run", "") for s in bump["steps"]]
    # every step that applies pins or pushes reads only this job's set
    assert all("steps.check" not in r and "SAFE" not in r and "MAJOR" not in r for r in runs)
    assert sum('publish "$BRANCH"' in r for r in runs) == 1
    sets = deps.bump_sets([_row("a", "1.0.0", "1.0.1"), _row("torch", "2.9.1", "3.0.0", major=True)])
    assert len(sets) == 2 and sets[0]["branch"] == "deps/nightly" and "torch" not in sets[0]["pins"]


def test_models_are_scanned_but_never_bumped(monkeypatch):
    """Every model weight has an update source; a change is reported, never bumped unattended (it needs a new hash)."""
    models = deps.load_models(REG)
    assert models and all((m.get("update_source") or {}).get("type") in SOURCES - {"manual", "none"} for m in models)
    (m,) = [m for m in models if m["update_source"]["type"] == "url-size"][:1]
    monkeypatch.setattr(deps, "latest", lambda src: "1")
    row = deps.check_one(deps.model_component(m))
    assert row["status"] == "outdated" and row["auto_bump"] is False
    assert deps.model_component(m)["update_source"]["id"] == m["files"][0]["url"]


def test_named_pin_is_bumpable(monkeypatch):
    c = {
        "id": "p",
        "name": "P",
        "licence_fit_for_core": "core",
        "pinned_version": "ImageHash 4.3.2",
        "update_source": {"type": "pypi", "id": "imagehash"},
    }
    monkeypatch.setattr(deps, "latest", lambda src: "4.3.3")
    assert deps.check_one(c)["auto_bump"] is True
    other = dict(c, pinned_version="rapidocr 3.10.1; tesseract 5.5.5")
    assert deps.check_one(other)["auto_bump"] is False  # two things in one pin still need a person


def test_every_model_with_an_update_source_is_pinned():
    """A model checked against the Hub (or any source but a mutable URL) names the revision it was tested at, or the
    update check reports it outdated for ever."""
    for m in deps.load_models():
        if (m.get("update_source") or {}).get("type") in ("hf", "github", "pypi"):
            assert str(m.get("pinned_version", "")).strip(), m["id"]


def test_the_nightly_installs_exactly_the_bumped_python_packages():
    comps = [
        {"id": "faster-whisper", "update_source": {"type": "pypi", "id": "faster-whisper"}},
        {"id": "mediapipe-lib", "update_source": {"type": "pypi", "id": "mediapipe"}},
        {"id": "ffmpeg", "update_source": {"type": "debian", "id": "ffmpeg"}},
    ]
    pins = "faster-whisper=1.3.0 ffmpeg=8.0 mediapipe-lib=0.11.1"
    assert deps.pypi_requirements(pins, comps) == ["faster-whisper==1.3.0", "mediapipe==0.11.1"]
    assert deps.pypi_requirements("", comps) == []


def test_nightly_install_line_prints_nothing_for_a_set_without_pypi_pins():
    """deps-nightly.yml reads the PyPI requirements line by line into `uv pip install`; a set with no PyPI pin must
    print nothing at all (print(*[]) wrote one empty line, and `uv pip install ""` failed the nightly on 12-21)."""
    import os
    import re
    import subprocess
    import sys
    from pathlib import Path

    wf = (Path(__file__).resolve().parents[1] / ".github/workflows/deps-nightly.yml").read_text()
    code = re.search(r"uv run python -c '([^']+)'", wf).group(1)
    comps = deps.load()
    not_pypi = next(c for c in comps if (c.get("update_source") or {}).get("type") != "pypi")
    pypi = next(c for c in comps if (c.get("update_source") or {}).get("type") == "pypi")
    run = lambda pins: (
        subprocess.run(
            [sys.executable, "-c", code],
            env={**os.environ, "PINS": pins},  # noqa: E731
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    assert run(f"{not_pypi['id']}=1.0") == ""
    assert run("") == ""
    out = run(f"{pypi['id']}=9.9.9 {not_pypi['id']}=1.0")
    assert out.endswith("\n") and out.count("\n") == 1 and "==9.9.9" in out


def test_every_workflow_that_runs_the_suite_installs_the_studio_server():
    """The suite starts the real studio server, which needs the `serve` extra (websockets). A `uv sync` without it before
    pytest fails three tests on every run: the component updates were red each day from 12-21 to 12-25 that way."""
    import re

    import yaml

    checked = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            runs = "\n".join(step.get("run") or "" for step in job.get("steps") or [])
            syncs = re.findall(r"^\s*uv sync\b.*$", runs, re.M)
            if not syncs or not re.search(r"\buv run\b.*\bpytest\b", runs):
                continue
            checked.append(f"{path.name}:{name}")
            for line in syncs:
                assert "--extra serve" in line, f"{path.name}, job {name}: `{line.strip()}` needs --extra serve"
    assert {"ci.yml", "deps-nightly.yml", "nightly.yml"} <= {c.split(":")[0] for c in checked}, checked
