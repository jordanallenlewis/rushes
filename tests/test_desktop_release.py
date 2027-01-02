"""The desktop workflows: what is signed, where the secrets are, and what is published (docs/desktop.md)."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import desktop_signing as signing  # noqa: E402

from .test_desktop_scripts import KEY, _minisign  # noqa: E402

WORKFLOWS = ROOT / ".github" / "workflows"
RELEASE = (WORKFLOWS / "desktop-release.yml").read_text(encoding="utf-8")
JOBS = yaml.safe_load(RELEASE)["jobs"]
GITHUB_RELEASE = yaml.safe_load((WORKFLOWS / "release.yml").read_text(encoding="utf-8"))["jobs"]["github-release"]
EVERYTHING = {f"HAS_{n}": "true" for names in signing.GROUPS.values() for n in names}


def test_without_secrets_everything_is_skipped_and_nothing_is_wrong():
    absent = dict.fromkeys(EVERYTHING, "false")
    for env in ({}, absent):
        assert signing.plan(env, "") == ({"apple": False, "windows": False, "updates": False}, [])


def test_with_every_secret_everything_is_signed():
    signs, problems = signing.plan(EVERYTHING, "a public key")
    assert problems == [] and all(signs.values())


@pytest.mark.parametrize("group", signing.GROUPS)
def test_half_a_setup_is_an_error(group):
    name = signing.GROUPS[group][-1]
    signs, problems = signing.plan({**EVERYTHING, f"HAS_{name}": "false"}, "a public key")
    assert not signs[group]
    assert any(name in p for p in problems)


def test_the_two_halves_of_the_update_key_belong_together():
    assert any("pubkey" in p for p in signing.plan(EVERYTHING, "")[1])
    # a fork or a branch has the public key of this repository and no private one: it builds and does not publish
    assert signing.plan({}, "a public key") == ({"apple": False, "windows": False, "updates": False}, [])


def test_the_update_key_alone_is_a_complete_setup():
    only = {k: v for k, v in EVERYTHING.items() if "TAURI" in k}
    assert signing.plan(only, "a public key") == ({"apple": False, "windows": False, "updates": True}, [])


def test_the_workflow_and_the_docs_name_the_same_secrets():
    names = {n for group in signing.GROUPS.values() for n in group}
    assert set(re.findall(r"secrets\.(\w+)", RELEASE)) == names
    assert set(re.findall(r"HAS_(\w+):", RELEASE)) == names
    docs = (ROOT / "docs" / "desktop.md").read_text(encoding="utf-8")
    assert [n for n in sorted(names) if f"`{n}`" not in docs] == []


def test_no_other_desktop_workflow_has_a_secret():
    for name in ("desktop-ci.yml", "desktop-rollout.yml"):
        assert "secrets." not in (WORKFLOWS / name).read_text(encoding="utf-8")


def test_only_a_tag_with_the_update_key_is_published():
    for job in ("publish", "publish-mac"):  # no always() or !cancelled(): a failed need stops both
        assert (
            JOBS[job]["if"] == "github.ref_type == 'tag' && github.ref_name != 'nightly' && needs.plan.outputs.updates == 'true'"
        )
    writers = [j for j, job in JOBS.items() if job["permissions"].get("contents") == "write"]
    assert writers == ["publish", "publish-mac", "publish-nightly"]
    # the secrets are in an environment that only tags use
    for job in ("plan", "app", "mac"):
        assert JOBS[job]["environment"] == (
            "${{ github.ref_type == 'tag' && (github.ref_name == 'nightly' && 'nightly-signing' || 'desktop-signing') || '' }}"
        )


def test_a_nightly_is_all_three_systems_under_its_own_key_and_touches_no_release():
    job = JOBS["publish-nightly"]
    assert job["if"] == "github.ref_type == 'tag' && github.ref_name == 'nightly' && needs.plan.outputs.updates == 'true'"
    assert {"app", "mac"} <= set(job["needs"]) and "environment" not in job and "secrets." not in yaml.dump(job)
    upload = job["steps"][-1]["run"]
    assert upload.index("upload nightly out/*") < upload.index("upload nightly latest.json") < upload.index("delete-asset")
    assert "--latest" not in upload and "$TAG" not in upload
    steps = [s.get("name") for s in JOBS["app"]["steps"]]
    assert steps.index("The night's own version (this checkout only)") < steps.index("Engine, uv and icons into the app")
    night = yaml.safe_load((WORKFLOWS / "nightly.yml").read_text(encoding="utf-8"))["jobs"]
    assert night["desktop"]["needs"] == "release" and "--ref refs/tags/nightly" in night["desktop"]["steps"][0]["run"]
    assert "^(Rushes-.*|latest\\.json)$" in night["release"]["steps"][-1]["run"], (
        "the last good apps stay until the new ones are there"
    )


def test_the_list_of_a_night(tmp_path):
    import desktop_manifest as dm  # noqa: PLC0415

    signed = _minisign(KEY, True)
    for ours, _ in dm.PLATFORMS.values():
        for _, end, update in dm.FILES[ours.split("-")[0]]:
            (tmp_path / dm.asset(ours, end)).write_text("x")
            if update:
                (tmp_path / f"{dm.asset(ours, end)}.sig").write_text(signed)
    version = "0.5.0.dev20270102"
    with pytest.raises(dm.Refused, match="another key"):
        dm.nightly(tmp_path, version, dm.NIGHTLY_KEY.read_text(encoding="utf-8"))
    found = dm.nightly(tmp_path, version, _minisign(KEY, False))
    assert found["version"] == "0.5.0-0.dev.20270102" and found["rollout"] == {"percent": 100}
    for platform in found["platforms"].values():
        assert "/download/nightly/Rushes-0.5.0.dev20270102-" in platform["url"]
        assert (tmp_path / platform["url"].rsplit("/", 1)[1]).is_file()
    with pytest.raises(dm.Refused, match="missing"):  # a system less, and the last good night stays
        dm.nightly(tmp_path, version, _minisign(KEY, False))


def test_a_nightly_key_is_no_release_key():
    import desktop_manifest as dm  # noqa: PLC0415

    release = json.loads(dm.CONF.read_text(encoding="utf-8"))["plugins"]["updater"]["pubkey"]
    assert dm.key_id(dm.NIGHTLY_KEY.read_text(encoding="utf-8")) != dm.key_id(release)


def test_the_app_is_built_from_the_releases_own_wheel():
    wheel = next(s for s in JOBS["wheel"]["steps"] if s.get("name") == "The release's own wheel")
    assert "gh release download" in wheel["run"] and "sha256sum --check" in wheel["run"]
    assert any("desktop_stage.py --wheel dist/" in s.get("run", "") for s in JOBS["app"]["steps"])
    ours = {i["triple"] for job in ("app", "mac") for i in JOBS[job]["strategy"]["matrix"]["include"]}
    import desktop_manifest  # noqa: PLC0415

    assert ours == set(desktop_manifest.PLATFORMS), "latest.json needs a file for each platform"


def test_every_installer_is_installed_and_started_before_it_is_released():
    steps = [s.get("name") for s in JOBS["app"]["steps"]]
    assert (
        steps.index("Install it as people do")
        < steps.index("The first start shows the studio")
        < steps.index("The names people download")
    )
    start = next(s for s in JOBS["app"]["steps"] if s.get("name") == "The first start shows the studio")
    assert "scripts/desktop_smoke.py" in start["run"] and "if" not in start and "continue-on-error" not in start
    assert "app" in JOBS["publish"]["needs"] and JOBS["mac"]["steps"] == JOBS["app"]["steps"]


def test_staging_does_not_wait_for_a_mac_but_latest_does():
    systems = {job: {i["os"] for i in JOBS[job]["strategy"]["matrix"]["include"]} for job in ("app", "mac")}
    assert systems == {"app": {"ubuntu-22.04", "windows-latest"}, "mac": {"macos-15"}}
    assert JOBS["publish"]["needs"] == ["plan", "app"], "Linux and Windows are required, the Mac is not"
    assert set(JOBS["publish-mac"]["needs"]) == {"plan", "app", "mac", "publish"}
    assert JOBS["publish-mac"]["steps"] == JOBS["publish"]["steps"]
    assert "--latest=false" in GITHUB_RELEASE["steps"][-1]["run"]
    for job in ("publish", "publish-mac"):
        assert JOBS[job]["concurrency"] == GITHUB_RELEASE["concurrency"]
        promote = JOBS[job]["steps"][-1]
        assert "github.job == 'publish-mac' || inputs.without_mac" in promote["if"]
        assert "gh release edit" in promote["run"] and "--latest" in promote["run"]
    assert yaml.safe_load(RELEASE)[True]["workflow_dispatch"]["inputs"]["without_mac"]["default"] is False


MANIFEST = (
    "import json,sys\nopen('args','w').write(' '.join(sys.argv[1:]))\n"
    "open('out/latest.json','w').write(json.dumps({'rollout':{'percent':10},'platforms':{}}))\n"
)


def _publish(tmp_path, have, ours, before="", manifest=MANIFEST, *, mac=False, without_mac=False, **options):
    """Run the shell steps of `publish` against a release with the files ``have``; returns what was uploaded, in order."""
    out, bin_ = tmp_path / "out", tmp_path / "bin"
    out.mkdir()
    bin_.mkdir()
    (tmp_path / "scripts").mkdir()
    for name, text in ours.items():
        (out / name).write_text(text)
    # stand-ins: gh keeps a list of uploads, the manifest script writes down its arguments, Tauri "signs"
    assets = "".join(f"{n} sha256:{hashlib.sha256(t.encode()).hexdigest()}\n" for n, t in have.items())
    (tmp_path / "assets").write_text(assets)
    (tmp_path / "old.json").write_text(before)
    (bin_ / "gh").write_text("""#!/bin/bash
if [[ "$1" == api ]]; then
  if [[ -f promoted ]]; then cat promoted; else echo "$CURRENT"; fi
  exit
fi
case "$2" in
  view)
    if [[ "${@: -1}" != isDraft,* ]]; then cat assets; exit; fi
    (cut -d' ' -f1 assets; cat uploads) | jq -Rn --arg missing "$MISSING" '
      {isDraft:false, isPrerelease:false, assets:[inputs | select(. != $missing) | {name:.,state:"uploaded",size:1}]}';;
  upload) echo "${4##*/}" >> uploads; echo "upload ${4##*/}" >> events;;
  download) cp old.json "${@: -1}";;
  edit) echo "$3 ${@: -1}" >> events; echo "$3" > promoted;;
  *) exit 9;;
esac
""")
    (bin_ / "sleep").write_text("#!/bin/bash\nexit 0\n")
    (bin_ / "curl").write_text("""#!/bin/bash
url="${@: -1}"
[[ "$url" == "https://github.com/a/b/releases/download/$TAG/"* ]] || exit 1
echo "probe ${url##*/}" >> events
[[ "${url##*/}" != "$UNREACHABLE" ]] && echo 200
""")
    (bin_ / "node").write_text('#!/bin/bash\necho c2ln > "${@: -1}.sig"\n')
    for tool in bin_.iterdir():
        tool.chmod(0o755)
    (tmp_path / "scripts" / "desktop_manifest.py").write_text(manifest)
    shutil.copy(ROOT / "scripts" / "app_version.py", tmp_path / "scripts")
    env = {
        "PATH": f"{bin_}:{os.environ['PATH']}",
        "TAG": "v1.2.3",
        "CURRENT": "v1.2.2",
        "GITHUB_JOB": "publish-mac" if mac else "publish",
        "WITHOUT_MAC": str(without_mac).lower(),
        **options,
        "PERCENT": "10",
        "GITHUB_REPOSITORY": "a/b",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    steps = [s for s in JOBS["publish"]["steps"] if s.get("id") == "before" or "steps.before" in s.get("if", "")]
    for step in steps:
        if "github.job" in step.get("if", "") and not (mac or without_mac):
            continue
        if "if" in step and "go=true" not in (tmp_path / "output").read_text():
            continue
        if "run" in step:
            subprocess.run(["bash", "-c", step["run"]], cwd=tmp_path, env=env, check=True)
    uploads = tmp_path / "uploads"
    return uploads.read_text().split() if uploads.exists() else []


WINDOWS_LINUX = {"Rushes-linux-x86_64.AppImage": "l", "Rushes-linux-x86_64.deb": "d", "Rushes-windows-x64.msi": "w"}
bash = pytest.mark.skipif(sys.platform != "linux", reason="the steps run on Linux")


@bash
@pytest.mark.parametrize(
    "previous,later,restore",
    [
        ("v1.2.2", "v1.2.3", "v1.2.2"),
        ("v1.2.2", "v1.2.10", None),
        ("v1.2.2", "v1.2.10\nv1.2.3", "v1.2.10"),
        ("v1.2.3", "v1.2.3", None),
        ("v1.2.10", "v1.2.10", None),
    ],
)
def test_only_an_unexpected_switch_to_our_tag_is_repaired(tmp_path, previous, later, restore):
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/rushes.whl").touch()
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    (tmp_path / "CHANGELOG.md").write_text("## [1.2.3] - x\n\nNew.\n")
    (tmp_path / "latest").write_text(f"{previous}\n{previous}\n{later}\n")
    (tmp_path / "commands").touch()
    # A delayed flip happens after the first check. Simulate an existing tag on reruns.
    fake = """sleep() { :; }
gh() {
  if [[ "$1" == api ]]; then
    if [[ -s latest ]]; then head -1 latest; sed -i '1d' latest; else echo "$PREVIOUS"; fi
  elif [[ "$2" == view ]]; then [[ "$PREVIOUS" != v1.2.2 ]]
  else echo "$*" >> commands; fi
}
"""
    env = os.environ | {"TAG": "v1.2.3", "GITHUB_REPOSITORY": "a/b", "PREVIOUS": previous}
    subprocess.run(["bash", "-ec", fake + GITHUB_RELEASE["steps"][-1]["run"]], cwd=tmp_path, env=env, check=True)
    calls = (tmp_path / "commands").read_text().splitlines()
    if previous == "v1.2.3":
        assert not calls
        return
    action = "create" if previous == "v1.2.2" else "edit"
    assert calls[0].startswith(f"release {action} v1.2.3 ") and "--latest=false" in calls[0]
    edits = [line for line in calls if line.endswith(" --latest")]
    assert edits == ([f"release edit {restore} --repo a/b --latest"] if restore else [])


@bash
def test_without_the_mac_the_checksums_and_installers_wait_on_the_tag(tmp_path):
    done = _publish(tmp_path, {"rushes-1.2.3.tar.gz": "x"}, WINDOWS_LINUX)
    assert "latest.json" not in done and set(WINDOWS_LINUX) < set(done)
    sums = (tmp_path / "out" / "SHA256SUMS-desktop.txt").read_text().splitlines()
    assert [line.split()[1] for line in sums] == sorted(WINDOWS_LINUX)
    assert "--latest" not in (tmp_path / "events").read_text()


@bash
@pytest.mark.parametrize("failure", ["Rushes-windows-x64.msi", "SHA256SUMS-desktop.txt.minisig", "latest.json"])
def test_a_dead_download_blocks_latest_even_in_the_manual_release(tmp_path, failure):
    with pytest.raises(subprocess.CalledProcessError):
        _publish(tmp_path, WINDOWS_LINUX, WINDOWS_LINUX, without_mac=True, UNREACHABLE=failure)
    events = (tmp_path / "events").read_text()
    assert f"probe {failure}" in events and "--latest" not in events
    assert ("upload latest.json" in events) == (failure == "latest.json")


@bash
@pytest.mark.parametrize("tag", ["v1.2.10-alpha.1", "v1.2.10-beta.1", "v1.2.10-rc.1", "v1.2.3", "v1.2.10"])
def test_manual_exception_only_promotes_a_newer_final(tmp_path, tag):
    _publish(tmp_path, {}, WINDOWS_LINUX, without_mac=True, TAG=tag, CURRENT="v1.2.9")
    events = (tmp_path / "events").read_text()
    assert ("--latest" in events) == (tag == "v1.2.10")
    assert "--before" not in (tmp_path / "args").read_text()


@bash
def test_a_missing_release_asset_blocks_latest_even_if_the_url_works(tmp_path):
    with pytest.raises(subprocess.CalledProcessError):
        _publish(tmp_path, {}, WINDOWS_LINUX, without_mac=True, MISSING="Rushes-linux-x86_64.deb")
    assert "--latest" not in (tmp_path / "events").read_text()


@bash
def test_a_rerun_of_the_current_release_leaves_downloads_in_place(tmp_path):
    have = WINDOWS_LINUX | {"latest.json": "{}"}
    assert _publish(tmp_path, have, WINDOWS_LINUX, without_mac=True, CURRENT="v1.2.3") == []


@bash
def test_the_final_job_cannot_silently_omit_the_mac(tmp_path):
    with pytest.raises(subprocess.CalledProcessError):
        _publish(tmp_path, {}, WINDOWS_LINUX, mac=True)
    assert not (tmp_path / "uploads").exists()


@bash
def test_the_mac_later_adds_its_file_and_leaves_the_others(tmp_path):
    there = {**WINDOWS_LINUX, "SHA256SUMS-desktop.txt": "old", "latest.json": "{}"}
    mac = {"Rushes-macos-arm64.dmg": "m", "Rushes-macos-arm64.app.tar.gz": "t"}
    done = _publish(tmp_path, there, WINDOWS_LINUX | mac, "{}", mac=True)
    assert done == [
        "Rushes-macos-arm64.app.tar.gz",
        "Rushes-macos-arm64.dmg",
        "SHA256SUMS-desktop.txt",
        "SHA256SUMS-desktop.txt.minisig",
        "latest.json",
    ]
    assert "Rushes-macos-arm64.dmg" in (tmp_path / "out" / "SHA256SUMS-desktop.txt").read_text()
    assert "--before before.json" in (tmp_path / "args").read_text()


@bash
def test_a_run_without_the_mac_leaves_a_release_that_has_it_alone(tmp_path):
    assert _publish(tmp_path, {**WINDOWS_LINUX, "Rushes-macos-arm64.dmg": "m"}, WINDOWS_LINUX) == []
    assert "nothing changed" in (tmp_path / "summary").read_text()


def test_staging_has_tomllib_on_the_linux_builder():
    ci = (WORKFLOWS / "desktop-ci.yml").read_text(encoding="utf-8")
    for workflow in (ci, RELEASE):
        assert "uv run --no-project --python 3.13 python scripts/desktop_stage.py" in workflow


def _again(results: dict[str, str]) -> set[str]:
    """What GitHub starts for "re-run failed jobs": those that failed or were cancelled, and every job that needs them."""
    todo = {job for job, result in results.items() if result in ("failure", "cancelled")}
    while more := {j for j, job in JOBS.items() if j not in todo and todo & set(_needs(job))}:
        todo |= more
    return todo


def _needs(job: dict) -> list[str]:
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else needs


def test_another_try_for_the_mac_starts_nothing_that_is_out_already():
    first = dict.fromkeys(("plan", "wheel", "app", "publish"), "success") | {"mac": "cancelled"}
    assert _again(first) == {
        "mac",
        "window",
        "publish-mac",
        "publish-nightly",
        "nightly-issue",
        "again",
    }  # those of another kind of run are skipped
    assert "pypi" not in yaml.dump(JOBS).lower()


def test_a_run_without_a_machine_asks_for_another_try():
    job = JOBS["again"]
    assert job["if"].startswith("always() && contains(needs.*.result, 'cancelled') && ")
    assert "github.ref_type == 'tag' || github.ref == 'refs/heads/main'" in job["if"]
    assert set(job["needs"]) == set(JOBS) - {"plan", "wheel", "again"}, "the last job of the run"
    assert job["permissions"] == {"actions": "write"} and "environment" not in job
    text = (ROOT / ".github" / "workflows" / "no-runner-retry.yml").read_text(encoding="utf-8")
    inputs = yaml.safe_load(text)[True]["workflow_dispatch"]["inputs"]
    assert set(re.findall(r"-f (\w+)=", job["steps"][0]["run"])) == set(inputs)


@bash
@pytest.mark.parametrize("share", [0, 50, 100])
def test_the_second_publishing_job_adds_the_mac_and_nothing_else(tmp_path, share):
    """The steps as they are, with the real manifest script, on a release that has Linux and Windows since the first try."""
    assert JOBS["publish-mac"]["steps"] == JOBS["publish"]["steps"]
    signed = _minisign(KEY, True)
    first = WINDOWS_LINUX | {f"Rushes-{n}.sig": signed for n in ("linux-x86_64.AppImage", "windows-x64.msi")}
    mac = {"Rushes-macos-arm64.dmg": "m", "Rushes-macos-arm64.app.tar.gz": "t", "Rushes-macos-arm64.app.tar.gz.sig": signed}
    conf = tmp_path / "desktop" / "src-tauri" / "tauri.conf.json"
    conf.parent.mkdir(parents=True)
    conf.write_text(json.dumps({"plugins": {"updater": {"pubkey": _minisign(KEY, False)}}}))
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n\n## [1.2.3] - x\n\nNew.\n")
    before = json.dumps({"version": "1.2.3", "rollout": {"percent": share}, "platforms": {}})
    there = {**first, "SHA256SUMS-desktop.txt": "old", "latest.json": before}
    script = (ROOT / "scripts" / "desktop_manifest.py").read_text(encoding="utf-8")
    done = _publish(tmp_path, there, first | mac, before, script, mac=True)
    assert set(done) == set(mac) | {"SHA256SUMS-desktop.txt", "SHA256SUMS-desktop.txt.minisig", "latest.json"}
    now = json.loads((tmp_path / "latest.json").read_text())
    assert now["rollout"] == {"percent": share} and len(now["platforms"]) == 3
    events = (tmp_path / "events").read_text().splitlines()
    assert events[-3:] == ["upload latest.json", "probe latest.json", "v1.2.3 --latest"]
    assert {e.split()[1] for e in events[:-3] if e.startswith("probe ")} == set(first) | set(mac) | {
        "SHA256SUMS-desktop.txt",
        "SHA256SUMS-desktop.txt.minisig",
    }
