"""The desktop workflows: what is signed, where the secrets are, and what is published (docs/desktop.md)."""

import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import desktop_signing as signing  # noqa: E402

WORKFLOWS = ROOT / ".github" / "workflows"
RELEASE = (WORKFLOWS / "desktop-release.yml").read_text(encoding="utf-8")
JOBS = yaml.safe_load(RELEASE)["jobs"]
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
    assert JOBS["publish"]["if"] == "github.ref_type == 'tag' && needs.plan.outputs.updates == 'true'"
    assert [j for j, job in JOBS.items() if job["permissions"].get("contents") == "write"] == ["publish"]
    # the secrets are in an environment that only tags use
    for job in ("plan", "app"):
        assert JOBS[job]["environment"] == "${{ github.ref_type == 'tag' && 'desktop-signing' || '' }}"


def test_the_app_is_built_from_the_releases_own_wheel():
    wheel = next(s for s in JOBS["wheel"]["steps"] if s.get("name") == "The release's own wheel")
    assert "gh release download" in wheel["run"] and "sha256sum --check" in wheel["run"]
    assert any("desktop_stage.py --wheel dist/" in s.get("run", "") for s in JOBS["app"]["steps"])
    ours = {i["triple"] for i in JOBS["app"]["strategy"]["matrix"]["include"]}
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
    assert "app" in JOBS["publish"]["needs"]


def test_staging_has_tomllib_on_the_linux_builder():
    ci = (WORKFLOWS / "desktop-ci.yml").read_text(encoding="utf-8")
    for workflow in (ci, RELEASE):
        assert "uv run --no-project --python 3.13 python scripts/desktop_stage.py" in workflow
