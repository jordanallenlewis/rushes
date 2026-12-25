"""A finished run whose profile is not installed here stays readable (issue #352): status, sign-off status, the review
pack and the feedback file answer from the run folder and say once that re-running needs the profile."""

import json

import pytest

from rushes.cli import call
from rushes.pipeline import STAGE_NAMES, STATE_SCHEMA


@pytest.fixture
def take(tmp_path):
    t = tmp_path / "take"
    run = t / "_rushes" / "gone-profile"
    (run / "out").mkdir(parents=True)
    stages = {n: {"status": "done", "key": f"k-{n}", "at": "2026-01-01T00:00:00Z", "secs": 1.0} for n in STAGE_NAMES}
    values = {"review.signoff": True, "captions.max_chars": 20}  # what the run recorded of its profile
    (run / "state.json").write_text(json.dumps({"schema": STATE_SCHEMA, "stages": stages, "profile_values": values}))
    (run / "out" / "master.mp4").write_bytes(b"\0")
    (run / "work").mkdir()
    (run / "work" / "edl.json").write_text(json.dumps({"source": "take.mp4", "pieces": [], "runtime": 0}))
    return t


@pytest.mark.parametrize(
    "argv",
    [["status"], ["signoff", "status"], ["review-pack"], ["feedback", "show"]],
    ids=["status", "signoff", "review-pack", "feedback"],
)
def test_finished_run_reads_without_its_profile(take, argv):
    env, rc = call([*argv, str(take), "--profile", "gone-profile"])
    assert rc == 0 and env["ok"], env["error"]
    missing = env["data"]["profile_missing"]
    assert missing["profile"] == "gone-profile"
    assert "not installed" in missing["message"]
    assert "gone-profile.toml" in missing["fix"] and "--style-path" in missing["fix"]


def test_status_reads_the_run_folder(take):
    env, _ = call(["status", str(take), "--profile", "gone-profile"])
    assert env["data"]["stages"]["render"]["status"] == "done"


def test_signoff_reads_the_values_the_run_recorded(take):
    env, _ = call(["signoff", "status", str(take), "--profile", "gone-profile"])
    assert env["data"]["enforced"] is True  # base.toml says false; the run recorded true


def test_installed_profile_has_no_note(take):
    env, rc = call(["status", str(take), "--profile", "talking-head"])
    assert rc == 0 and "profile_missing" not in env["data"]


def test_unknown_profile_without_a_run_still_fails(tmp_path):
    t = tmp_path / "fresh"
    t.mkdir()
    env, rc = call(["status", str(t), "--profile", "gone-profile"])
    assert rc != 0 and env["error"]["kind"] == "profile_invalid"
    assert "no style named 'gone-profile'" in env["error"]["message"]  # style_word: the old name


def test_a_broken_installed_profile_is_not_hidden(take, tmp_path):
    prof = tmp_path / "profiles"
    prof.mkdir()
    (prof / "gone-profile.toml").write_text('extends = "no-such-parent"\n')
    env, rc = call(["status", str(take), "--profile", "gone-profile", "--profile-path", str(prof)])
    assert rc != 0 and env["error"]["kind"] == "profile_invalid"


@pytest.mark.parametrize("asked", ["show", "child"])
def test_a_missing_brand_file_is_named_with_what_to_do(tmp_path, asked):
    prof, t = tmp_path / "profiles", tmp_path / "fresh"
    prof.mkdir()
    t.mkdir()
    (prof / "show.toml").write_text('extends = "talking-head"\nbrand = "studio-brand.toml"\n')
    (prof / "child.toml").write_text('extends = "show"\n')
    env, rc = call(["status", str(t), "--profile", asked, "--profile-path", str(prof)])
    err = env["error"]
    assert rc != 0 and err["kind"] == "profile_invalid" and err["file"] == str(prof / "studio-brand.toml")
    assert (
        err["message"].startswith("the brand file studio-brand.toml is missing from ") and "show.toml uses it" in err["message"]
    )
    assert err["fix"] == f"Put studio-brand.toml back in {prof}, or change the brand line in {prof / 'show.toml'}."


def test_the_studio_answers_with_the_missing_brand_file(tmp_path):
    from .test_serve_api import AUTH, make_client

    prof, root = tmp_path / "profiles", tmp_path / "takes"
    (root / "fresh").mkdir(parents=True)
    (root / "fresh" / "take.mp4").write_bytes(b"")
    prof.mkdir()
    (prof / "show.toml").write_text('extends = "talking-head"\nbrand = "studio-brand.toml"\n')
    r = make_client(root, profile_paths=[str(prof)]).get("/api/takes/fresh/status?profile=show", headers=AUTH)
    assert r.status_code == 400, r.text
    assert r.json()["error"]["file"] == str(prof / "studio-brand.toml") and r.json()["error"]["fix"].startswith("Put ")
