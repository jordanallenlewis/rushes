"""The versioned JSON envelope, error kinds, exit codes and `rushes contract`."""

import argparse
import json

import pytest

from rushes.cli import build_parser, main
from rushes.contract import ERROR_KINDS, EXIT, RushesError, contract, envelope

from .conftest import has_ffmpeg


def test_envelope_shape():
    env = envelope("run", True, {"stages": {}})
    assert env["rushes_json"] == 1 and env["command"] == "run" and env["ok"] is True
    assert env["error"] is None and env["warnings"] == []


def test_unknown_error_kind_rejected():
    with pytest.raises(ValueError):
        RushesError("oops", "x")


def test_exit_codes_and_kinds():
    assert len(ERROR_KINDS) == 12 and {"bad_input", "interrupted"} <= ERROR_KINDS
    assert EXIT["ok"] == 0 and EXIT["usage"] == 2 and EXIT["outdated"] == 3 and EXIT["interrupted"] == 130
    assert EXIT["missing_tool"] == 127 and EXIT["locked"] == 5 and EXIT["publish_refused"] == 4
    assert all(k in EXIT for k in ERROR_KINDS)


def test_error_envelope_fields():
    e = RushesError("gate_failed", "bad", fix="do x", stage="qa", file="out/qa.json")
    env = envelope("run", False, {}, e)
    assert env["error"] == {"kind": "gate_failed", "message": "bad", "stage": "qa", "file": "out/qa.json", "fix": "do x"}


def test_cli_profile_invalid_exit_2(tmp_path, capsys):
    rc = main(["profile", "validate", "talking-head", "--set", "cut.nonsense_key=1", "--json"])
    assert rc == 2
    env = json.loads(capsys.readouterr().out)
    assert env["ok"] is False and env["error"]["kind"] == "profile_invalid"


def test_cli_reference_doc_in_sync(capsys, monkeypatch):
    """docs/reference/cli.md is generated from the contract (commands, tiers, flags, error kinds, exit codes)."""
    monkeypatch.delenv("RUSHES_HUB_URL")  # the page has what a new install shows, with shared styles (no request is made)
    from pathlib import Path

    from rushes.contract import contract_markdown

    md = contract_markdown(build_parser())
    assert "| `run` | stable |" in md and "| `missing_tool` | 127 |" in md and "--confirm-public" in md
    doc = Path(__file__).resolve().parent.parent / "docs" / "reference" / "cli.md"
    assert doc.read_text() == md, "run: rushes contract --markdown > docs/reference/cli.md"
    assert main(["contract", "--markdown"]) == 0
    assert capsys.readouterr().out == md


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_run_json_failed_stage_has_fix(sample_run, capfd):
    rc = main(
        ["run", str(sample_run.take), "--hardware", "cpu", "--out", str(sample_run.out), "--to", "scan",
         "--set", "render.width=640", "--set", "render.height=360", "--set", 'scan.words=["Welcome"]', "--json"]
    )  # fmt: skip
    assert rc == 1
    env = json.loads(capfd.readouterr().out)
    assert env["ok"] is False and env["error"]["stage"] == "scan" and env["error"]["fix"]


def test_contract_lists_every_subcommand():
    c = contract(build_parser())
    assert c["rushes_json"] == 1 and c["version"]
    sub = next(a for a in build_parser()._actions if a.choices and hasattr(a, "_name_parser_map"))
    for name, p in sub.choices.items():
        assert name in c["commands"], name
        flags = {s for a in p._actions if a.help != argparse.SUPPRESS for s in a.option_strings}
        hidden = {s for a in p._actions if a.help == argparse.SUPPRESS for s in a.option_strings}
        assert flags <= set(c["commands"][name]["flags"]), name
        # Private installer hand-offs and pending taste actions stay out of the public CLI.
        assert not hidden & set(c["commands"][name]["flags"]), name
        if name == "updates":
            assert hidden == {"--expected", "--revision"}
        elif name == "tools":
            assert hidden == {"--setup-runtime"}
        else:
            assert not hidden or name in {"profile", "taste"}, name
    assert "contract" in c["commands"]


def test_contract_command_json(capsys):
    assert main(["contract", "--json"]) == 0
    env = json.loads(capsys.readouterr().out)
    assert env["command"] == "contract" and "run" in env["data"]["commands"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_logs_go_to_stderr_only(sample_run, capfd, monkeypatch):
    monkeypatch.setattr("rushes.util.QUIET", False)
    rc = main(["run", str(sample_run.take), "--hardware", "cpu", "--out", str(sample_run.out), "--to", "ingest", "--json"])
    cap = capfd.readouterr()
    assert rc == 0
    assert json.loads(cap.out)["command"] == "run"
    assert "ingest" in cap.err


def test_usage_errors_are_enveloped_under_json(capsys):
    for argv in (["run", "--bogus", "--json"], ["--json"], ["profile", "nope", "--json"]):
        rc = main(argv)
        env = json.loads(capsys.readouterr().out)
        assert rc == 2 and env["ok"] is False and env["error"]["kind"] == "usage" and env["error"]["fix"], argv


def test_usage_errors_human_mode_unchanged(capsys):
    with pytest.raises(SystemExit) as e:
        main(["run", "--bogus"])
    assert e.value.code == 2 and "error: " in capsys.readouterr().err


def test_unexpected_exception_is_internal(monkeypatch, capsys):
    def boom(args):
        raise RuntimeError("kaput")

    monkeypatch.setattr("rushes.cli.cmd_stages", boom)
    rc = main(["stages", "--json"])
    cap = capsys.readouterr()
    env = json.loads(cap.out)
    assert rc == 1 and env["error"]["kind"] == "internal" and "kaput" in env["error"]["message"] and "Traceback" in cap.err


def test_publish_refused_is_exit_4_json(sample_take, tmp_path, monkeypatch, capsys):
    from rushes.publish.youtube import PublishError

    out = tmp_path / "o" / "out"
    out.mkdir(parents=True)
    (out / "qa.json").write_text('{"pass": true}')
    (out / "meta.json").write_text('{"snippet": {}}')
    order = ("cut", "package", "render", "qa")  # qa after render, and the text after the cut
    done = {n: {"status": "done", "at": f"2026-01-01T00:00:0{k}Z"} for k, n in enumerate(order)}
    (out.parent / "state.json").write_text(json.dumps({"schema": "rushes.state/2", "stages": done}))

    def refuse(*a, **k):
        raise PublishError("no")

    monkeypatch.setattr("rushes.publish.youtube.build_body", refuse)
    rc = main(["publish", str(sample_take), "--out", str(tmp_path / "o"), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 4 and env["error"]["kind"] == "publish_refused"


def test_doctor_without_ffmpeg_is_127(monkeypatch, capsys):
    from rushes import hardware

    real = hardware.detect

    def no_ffmpeg(*a, **k):
        caps = real(*a, **k)
        caps["tools"] = dict(caps["tools"], ffmpeg=False)
        return caps

    monkeypatch.setattr("rushes.hardware.detect", no_ffmpeg)
    rc = main(["doctor", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 127 and env["error"]["kind"] == "missing_tool"


def test_doctor_sync_json_wraps_the_probe(monkeypatch, capsys, tmp_path):
    video = tmp_path / "cam.mp4"
    video.touch()
    result = {
        "windows": [{"corr": 0.4}] * 4,
        "used": 4,
        "lag_ms": 200,
        "spread_frames": 1,
        "confidence": "high",
        "low_confidence": False,
    }
    monkeypatch.setattr("rushes.cli._sync_video", lambda _target, _role: (video, "cam"))
    monkeypatch.setattr("rushes.sync_probe.measure", lambda *_a, **_k: dict(result))
    monkeypatch.setattr("rushes.media.probe", lambda _path: {"streams": [{"codec_type": "video"}]})
    monkeypatch.setattr("rushes.media.video_stream", lambda doc: doc["streams"][0])
    monkeypatch.setattr("rushes.media.fps_of", lambda _stream: 30.0)
    assert main(["doctor", "sync", str(video), "--rush", "cam", "--json"]) == 0
    env = json.loads(capsys.readouterr().out)
    assert env["command"] == "doctor sync" and env["data"]["role"] == "cam"
    assert env["data"]["suggested_video_delay_ms"] == 333


def test_deps_outdated_is_exit_3_with_warnings(monkeypatch, capsys):
    rows = [{"id": "x", "status": "outdated", "pinned": "1", "latest": "2"}]
    monkeypatch.setattr("rushes.deps.check", lambda *a, **k: rows)
    rc = main(["deps", "check", "--fail-outdated", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 3 and env["ok"] is True and env["warnings"] == ["outdated: x"]


# ---------------------------------------------------------------------------------------------------- run status / exits


def _stub_stage(monkeypatch, name, fn):
    from rushes.pipeline import load_stages

    monkeypatch.setattr(load_stages()[name], "fn", fn)


def test_run_json_ignores_failures_of_earlier_runs(tmp_path, monkeypatch, capsys):
    """A stage that failed in an earlier run and is not part of this one never turns an ok run into an error."""
    take = tmp_path / "take"
    take.mkdir()
    out = tmp_path / "o"
    out.mkdir()
    old = {"render": {"status": "failed", "kind": "gate_failed", "error": "old failure", "at": "2026-01-01T00:00:00Z"}}
    (out / "state.json").write_text(json.dumps({"schema": "rushes.state/2", "stages": old, "history": [], "notes": []}))
    _stub_stage(monkeypatch, "ingest", lambda ctx: None)
    rc = main(["run", str(take), "--hardware", "cpu", "--out", str(out), "--only", "ingest", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 0 and env["ok"] is True and env["error"] is None and "error" not in env["data"]


def test_run_reports_the_stage_that_failed_in_this_run(tmp_path, monkeypatch, capsys):
    take = tmp_path / "take"
    take.mkdir()
    out = tmp_path / "o"
    out.mkdir()
    old = {"analyze": {"status": "failed", "kind": "internal", "error": "old", "at": "2026-01-01T00:00:00Z"}}
    (out / "state.json").write_text(json.dumps({"schema": "rushes.state/2", "stages": old, "history": [], "notes": []}))

    def boom(ctx):
        raise RushesError("usage", "bad edits.json", fix="fix it")

    _stub_stage(monkeypatch, "ingest", boom)
    rc = main(["run", str(take), "--hardware", "cpu", "--out", str(out), "--only", "ingest", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == EXIT["usage"] and env["error"]["stage"] == "ingest" and env["error"]["kind"] == "usage"


@pytest.mark.parametrize("as_json", [True, False])
def test_run_exit_code_follows_error_kind_in_both_modes(tmp_path, monkeypatch, capsys, as_json):
    take = tmp_path / "take"
    take.mkdir()

    def boom(ctx):
        raise RushesError("missing_tool", "ffmpeg not found", fix="install ffmpeg")

    _stub_stage(monkeypatch, "ingest", boom)
    argv = ["run", str(take), "--hardware", "cpu", "--out", str(tmp_path / "o"), "--only", "ingest"]
    rc = main(argv + (["--json"] if as_json else []))
    cap = capsys.readouterr()
    assert rc == EXIT["missing_tool"] == 127
    if as_json:
        assert json.loads(cap.out)["error"]["kind"] == "missing_tool"
    else:
        assert "ffmpeg not found" in cap.err and "install ffmpeg" in cap.err


def test_engine_error_reaching_main_uses_its_envelope_kind(monkeypatch, capsys):
    from rushes.engines.ports import EngineError

    def boom(args):
        raise EngineError("unavailable", "no cuda")

    monkeypatch.setattr("rushes.cli.cmd_stages", boom)
    assert main(["stages"]) == EXIT["engine_unavailable"]
    assert RushesError("usage", "x").envelope_kind == "usage"
    assert EngineError("oom", "x").envelope_kind == "stage_failed"


def test_ctrl_c_under_json_emits_interrupted_envelope(tmp_path, monkeypatch, capsys):
    take = tmp_path / "take"
    take.mkdir()

    def stop(ctx):
        raise KeyboardInterrupt

    _stub_stage(monkeypatch, "ingest", stop)
    out = tmp_path / "o"
    rc = main(["run", str(take), "--hardware", "cpu", "--out", str(out), "--only", "ingest", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == EXIT["interrupted"] == 130
    assert env["ok"] is False and env["error"]["kind"] == "interrupted" and env["command"] == "run"
    st = json.loads((out / "state.json").read_text())["stages"]["ingest"]
    assert st["status"] == "failed" and st["kind"] == "interrupted"  # not left "running"


def test_contract_lists_draft():
    c = contract(build_parser())["commands"]
    assert c["draft"]["tier"] == "beta" and c["draft"]["positionals"] == ["take"]
    assert {"--json", "--height", "--out", "--force", "--profile"} <= set(c["draft"]["flags"])
    assert {"--tier", "--height"} <= set(c["run"]["flags"])  # additive flags on the stable run command


def test_stage_fingerprints_leave_out_the_cli():
    """A stage key holds the code of its module and what it imports: never the CLI (and through it the draft tier), so
    editing a command's flags, diagnostics or compute sizing re-keys no stage."""
    from rushes.cache import fingerprint_modules
    from rushes.pipeline import load_stages

    stages = load_stages()
    for stage in stages:
        mods = fingerprint_modules(f"rushes.stages.{stage}")
        assert "rushes.cli" not in mods and "rushes.draft" not in mods, stage
        assert not {"rushes.compute", "rushes.utilization", "rushes.lease", "rushes.toolreport", "rushes.paused"} & set(mods), (
            stage
        )
    for stage in ("analyze", "matte", "skin", "bokeh"):
        assert not {"hardware.threads", "hardware.reserve_cores"} & set(stages[stage].reads)
    # 24 at v0.3 R1 (58 with the CLI edge); 31 with the scheduler/take store; 33 with secrets; 37 with lip-sync probe;
    # 38 with the features summary every run writes; the generation layer (rushes#259) keys its own assets, so a
    # stage that may generate (ingest's B-roll, audio's bed) never carries it; 39 with the mediapipe availability gate
    # (engines.face really calls mediapipe_runtime before importing the optional extra); 40 with engines.asr_model, the
    # leaf that names the ASR model so hardware.stage_plan and the run agree (engines.asr itself reaches transcribe: kept out);
    # 41 with job_report, the leaf that writes the AI attempts into every run's report (the routing, rushes.roles, stays out)
    # 42 with sdr, the leaf that holds the conversion of HDR and 10-bit recordings (what ingest writes depends on its table)
    # 43 with rushes.which, which finds programs for Windows on Python 3.11
    # 45 with audio.wav and its package, which write voice.wav: a take longer than a plain WAV file can hold
    # 46 with rushes.sources, the saved list of recordings: their order and microphone decide what ingest writes
    names = [m.lower() for m in fingerprint_modules("rushes.stages.ingest")]
    assert "rushes.sdr" in names and len(names) <= 46
    assert not {"rushes.tools", "rushes.update_catalogue", "rushes.plugin_catalogue"} & set(names)
    assert {"rushes.plugin_catalogue", "rushes.plugin_render"} <= set(fingerprint_modules("rushes.stages.graphics"))
    # Setting up, updating and choosing is no part of an edit: an update of Rushes must not make old edits again.
    # 76 with picture.best_edge, which draws the cutout's outline (the matte engine is reached through tools).
    # 77 with rushes.native, which picks Python or Blood for the matte's clean-up. Reading the footage never carries it.
    assert "rushes.native" not in names
    assert len(fingerprint_modules("rushes.stages.cards")) <= 77
    chosen = {"rushes.first_setup", "rushes.model_choices", "rushes.plugin_install", "rushes.versions"}
    assert not [s for s in stages if chosen & set(fingerprint_modules(f"rushes.stages.{s}"))]
    assert len(names) == len(set(names))  # one file under two spellings, where the file system ignores letter case
    assert not {"rushes.roles", "rushes.draft_review", "rushes.relocate"} & set(fingerprint_modules("rushes.stages.ingest"))
    for stage in ("ingest", "audio"):
        assert not [m for m in fingerprint_modules(f"rushes.stages.{stage}") if m.startswith("rushes.generate")], stage


@pytest.mark.parametrize(
    "stage,asset", [("audio", "tool/deepfilternet3"), ("analyze", "model/yunet"), ("transcribe", "speech/small")]
)
def test_stage_key_tracks_installed_assets(ctx_factory, monkeypatch, stage, asset):
    """Changing the selected bytes changes the stage key even when the installer code is unchanged."""
    from dataclasses import replace

    from rushes import versions
    from rushes.pipeline import cache_key, load_stages

    ctx = ctx_factory()
    step = replace(load_stages()[stage], inputs=[], tool=None, engine=None, key_values=None)
    current = {asset: {"current": "a" * 64}}
    monkeypatch.setattr(versions, "active", lambda: current)
    before = cache_key(ctx, step)
    current[asset]["current"] = "b" * 64
    assert cache_key(ctx, step) != before


def test_compute_only_profile_changes_keep_every_stage_key_identical(tmp_path):
    from dataclasses import replace

    from rushes.pipeline import Ctx, cache_key, load_stages
    from rushes.profiles import NON_OUTPUT_KEYS, Profile, load

    base = load("talking-head")
    changed = dict(base.values)
    for key in NON_OUTPUT_KEYS:
        value = changed[key]
        changed[key] = (not value) if isinstance(value, bool) else f"not {value}" if isinstance(value, str) else value + 1
    other = Profile("changed-compute", tmp_path / "changed.toml", changed)
    take = tmp_path / "take"
    take.mkdir()
    a = Ctx(take, tmp_path / "a", base, apply_take_profile=False)
    b = Ctx(take, tmp_path / "b", other, apply_take_profile=False)
    for stage in load_stages().values():
        key_stage = replace(stage, inputs=[], tool=None, engine=None, key_values=None)
        assert cache_key(a, key_stage) == cache_key(b, key_stage), stage.name


def test_failed_checks_reach_run_events_status_and_qa(tmp_path, monkeypatch, capsys):
    from rushes.events import validate
    from rushes.stages import qa

    def gates(r):
        r.gates.update(no_black=False, screen_readable=False, no_freeze=False)
        r.warn_only.add("no_freeze")
        r.info.update(black_runs=[[23, 25]], screen={"text_height_share": 0.009, "minimum_text_height_share": 0.012})
        r._arts["work/edl.json"] = {"fps": 30}

    monkeypatch.setattr(qa, "GATE_FAMILIES", [gates])
    monkeypatch.setattr(qa, "probe", lambda path: {"format": {"duration": 40}})
    monkeypatch.setattr(qa, "_engines", lambda r: {})
    monkeypatch.setattr(qa, "contact_sheet", lambda *a: None)
    take = tmp_path / "take"
    take.mkdir()
    run = take / "_rushes" / "talking-head"
    args = ["run", str(take), "--only", "qa", "--set", "qa.warn_only=[]"]
    assert main([*args, "--json"]) == 1
    env = json.loads(capsys.readouterr().out)
    assert env["error"]["kind"] == "gate_failed", env
    checks = env["data"]["failed_checks"]
    assert [c["id"] for c in checks] == ["no_black", "screen_readable"]
    assert checks[1]["value"] == 0.009 and checks[1]["limit"] == 0.012
    events = [json.loads(line) for line in (run / "work/events.ndjson").read_text().splitlines()]
    error = next(e for e in events if e["type"] == "error")
    validate(error)
    assert error["failed_checks"] == checks
    assert main(["qa", str(take), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["failed_checks"] == checks
    assert main(args) == 1
    stderr = capsys.readouterr().err
    assert all(c["sentence"] in stderr for c in checks)

    def changed(*extra):
        assert main(["status", str(take), "--json", *extra]) == 0
        return json.loads(capsys.readouterr().out)["data"]["qa_inputs_changed"]

    assert not changed()
    assert changed("--set", "cut.max_pause=1.234")
    (take / "feedback.json").write_text("{}")
    assert changed()
    (take / "feedback.json").unlink()
    assert not changed()
    (take / "take.mp4").touch()
    assert changed()
    (take / "take.mp4").unlink()
    (take / "edits.json").write_text(json.dumps({"profile": {"cut.max_pause": 0.9}}))
    assert changed()
    (take / "edits.json").unlink()
    monkeypatch.setattr("rushes.__version__", "next")
    assert changed()
