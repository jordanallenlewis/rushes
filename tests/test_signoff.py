"""Staged sign-off gates (review-loop point 5): cut, look, package, each recorded with the stage keys it approved."""

import hashlib
import json

import jsonschema
import pytest
from hypothesis import given, settings
from hypothesis import strategies as hs

from rushes import signoff
from rushes.artifacts import SCHEMA_DIR
from rushes.contract import RushesError
from rushes.pipeline import STAGE_NAMES, load_stages

from .conftest import has_ffmpeg

GROUPED = [s for g in signoff.ORDER for s in signoff.GROUPS[g]]
DRAFT = [s for g in signoff.ORDER for s in signoff.DRAFTS.get(g, ())]


def _stages(keys: dict[str, str]) -> dict:
    """A state.json ``stages`` map with every pipeline stage done under the given (or a default) key."""
    return {n: {"status": "done", "key": keys.get(n, f"k-{n}")} for n in STAGE_NAMES}


def _sign_all(fps: dict) -> dict:
    doc: dict = {}
    for g in signoff.ORDER:
        doc = signoff.sign(doc, g, fps, at="2026-01-01T00:00:00Z")
    return doc


def _state(doc: dict, fps: dict) -> dict[str, dict]:
    return {r["group"]: r for r in signoff.group_status(doc, fps)}


def test_groups_map_onto_the_real_stage_list():
    assert set(signoff.ORDER) == set(signoff.GROUPS) == {"cut", "look", "package"}
    assert set(GROUPED) | set(DRAFT) <= set(STAGE_NAMES)
    assert len(GROUPED + DRAFT) == len(set(GROUPED + DRAFT)), "a stage belongs to at most one group"
    assert {"plan", "cut"} <= set(signoff.GROUPS["cut"])
    assert {"picture", "audio", "matte", "skin", "bokeh", "camoverlay"} == set(signoff.GROUPS["look"])  # look and sound
    assert {"graphics", "captions"} <= set(signoff.GROUPS["package"])
    assert {"package", "thumbnails"} == set(signoff.DRAFTS["package"])
    # every gating stage runs before the master: a sign-off can always be made before the render it holds
    assert all(STAGE_NAMES.index(s) < STAGE_NAMES.index("render") for s in GROUPED)


@settings(max_examples=200, deadline=None)
@given(
    keys=hs.fixed_dictionaries({n: hs.text("0123456789abcdef", min_size=8, max_size=16) for n in STAGE_NAMES}),
    victim=hs.sampled_from(STAGE_NAMES),
    suffix=hs.text("xyz", min_size=1, max_size=4),
)
def test_invalidation_only_touches_groups_holding_the_stage(keys, victim, suffix):
    fps = signoff.fingerprints(_stages(keys))
    doc = _sign_all(fps)
    assert all(r["state"] == "signed" for r in signoff.group_status(doc, fps))
    after = signoff.fingerprints(_stages({**keys, victim: keys[victim] + suffix}))
    st = _state(doc, after)
    for g in signoff.ORDER:
        holds = victim in signoff.GROUPS[g]
        assert st[g]["state"] == ("stale" if holds else "signed"), (g, victim)
        assert st[g]["changed"] == ([victim] if holds else [])
        assert st[g]["drafts_changed"] == ([victim] if victim in signoff.DRAFTS.get(g, ()) else [])


def test_out_of_order_is_usage_error():
    fps = signoff.fingerprints(_stages({}))
    for group, doc in (("look", {}), ("package", {}), ("package", signoff.sign({}, "cut", fps, at="t"))):
        with pytest.raises(RushesError) as e:
            signoff.sign(doc, group, fps, at="t")
        assert e.value.kind == "usage" and "rushes signoff" in e.value.fix, group
    with pytest.raises(RushesError) as e:
        signoff.sign({}, "grade", fps, at="t")
    assert e.value.kind == "usage"


def test_stale_earlier_group_blocks_later_sign():
    fps = signoff.fingerprints(_stages({}))
    doc = signoff.sign(signoff.sign({}, "cut", fps, at="t"), "look", fps, at="t")
    moved = signoff.fingerprints(_stages({"cut": "other"}))
    with pytest.raises(RushesError) as e:
        signoff.sign(doc, "package", moved, at="t")
    assert e.value.kind == "usage" and "cut" in e.value.message


def test_unrun_member_cannot_be_signed():
    stages = _stages({})
    del stages["plan"]
    stages["cut"]["status"] = "failed"
    with pytest.raises(RushesError) as e:
        signoff.sign({}, "cut", signoff.fingerprints(stages), at="t")
    assert e.value.kind == "usage" and "plan" in e.value.message and "--to scan" in e.value.fix


def test_resign_after_change_is_signed():
    fps = signoff.fingerprints(_stages({}))
    doc = _sign_all(fps)
    moved = signoff.fingerprints(_stages({"captions": "new"}))
    assert _state(doc, moved)["package"]["state"] == "stale"
    doc = signoff.sign(doc, "package", moved, at="t2")
    assert all(r["state"] == "signed" for r in signoff.group_status(doc, moved))
    assert [h["group"] for h in doc["history"]] == ["cut", "look", "package", "package"]


def test_skipped_stage_signs_as_skipped():
    stages = _stages({})
    stages["bokeh"] = {"status": "skipped"}
    fps = signoff.fingerprints(stages)
    assert fps["bokeh"] == "skipped"
    doc = signoff.sign(signoff.sign({}, "cut", fps, at="t"), "look", fps, at="t")
    assert doc["signoffs"]["look"]["stages"]["bokeh"] == "skipped"


def test_drafts_recorded_when_present_and_never_required():
    stages = _stages({})
    del stages["package"], stages["thumbnails"]  # first pass: no master yet, so no title drafts or thumbnails
    fps = signoff.fingerprints(stages)
    doc = _sign_all(fps)
    assert doc["signoffs"]["package"]["drafts"] == {}
    later = signoff.fingerprints(_stages({}))  # the render ran, package and thumbnails exist now
    assert _state(doc, later)["package"]["state"] == "signed"
    doc = signoff.sign(doc, "package", later, at="t")
    assert set(doc["signoffs"]["package"]["drafts"]) == {"package", "thumbnails"}


def test_signoff_file_validates_and_round_trips(tmp_path):
    fps = signoff.fingerprints(_stages({}))
    doc = signoff.sign(_sign_all(fps), "look", fps, at="t", note="looks right", sample="pieces 1-3")
    signoff.save(tmp_path, doc)
    raw = json.loads((tmp_path / "signoff.json").read_text())
    assert raw["schema"] == "rushes.signoff/1"
    jsonschema.validate(raw, json.loads((SCHEMA_DIR / "signoff.json").read_text()))
    back = signoff.load(tmp_path)
    assert back["signoffs"]["look"]["note"] == "looks right" and back["signoffs"]["look"]["sample"] == "pieces 1-3"
    assert signoff.load(tmp_path / "nope")["signoffs"] == {}


def test_review_pack_hash_recorded_when_present(tmp_path):
    assert signoff.review_pack_hash(tmp_path) is None
    p = tmp_path / "work" / "draft" / "review.json"
    p.parent.mkdir(parents=True)
    p.write_bytes(b'{"schema": "rushes.review_pack/1"}')
    assert signoff.review_pack_hash(tmp_path) == "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------------- the render gate
def _gated_run(tmp_path, monkeypatch, *sets: str, sign: tuple[str, ...] = (), no_signoff: bool = False):
    """A run folder whose every stage is done (synthetic keys), then ``--only render --force`` with render stubbed."""
    from rushes import pipeline
    from rushes.artifacts import write_artifact
    from rushes.profiles import load

    take, out = tmp_path / "take", tmp_path / "run"
    take.mkdir()
    out.mkdir()
    stages = _stages({})
    write_artifact(out / "state.json", "state", {"take": str(take), "stages": stages, "history": [], "notes": [], "files": {}})
    fps = signoff.fingerprints(stages)
    doc: dict = {}
    for g in sign:
        doc = signoff.sign(doc, g, fps, at="t")
    if sign:
        signoff.save(out, doc)
    calls = []
    pipeline.load_stages()
    monkeypatch.setattr(pipeline.REGISTRY["render"], "fn", lambda ctx: calls.append(ctx.stage))
    ctx = pipeline.Ctx(take=take, outdir=out, profile=load("talking-head", None, None, list(sets)))
    ctx.no_signoff = no_signoff
    ok = pipeline.run(ctx, only=["render"], force=True)
    return ok, calls, pipeline.load_state(ctx)


def test_gate_off_by_default(tmp_path, monkeypatch):
    from rushes.profiles import load

    assert load("talking-head", None, None, None).get("review.signoff") is False
    ok, calls, _ = _gated_run(tmp_path, monkeypatch)
    assert ok and calls == ["render"]


def test_gate_refuses_render_with_fix(tmp_path, monkeypatch):
    ok, calls, st = _gated_run(tmp_path, monkeypatch, "review.signoff=true", sign=("cut",))
    assert not ok and calls == []
    r = st["stages"]["render"]
    assert r["status"] == "held" and r["kind"] == "gate_failed"
    assert r["key"] == "k-render", "a held render keeps the key of the master on disk"
    assert st["history"][-1]["stage"] == "render" and st["history"][-1]["status"] == "held"
    assert "look (not signed)" in r["error"] and "package (not signed)" in r["error"] and "cut (" not in r["error"]
    assert "rushes signoff look" in r["fix"] and "--no-signoff" in r["fix"]


def _events(out) -> list[dict]:
    return [json.loads(line) for line in (out / "work" / "events.ndjson").read_text().splitlines()]


def test_a_build_that_waits_for_a_sign_off_is_no_error(tmp_path, monkeypatch):
    """#1076: the events name the group the build waits for, and nothing in them reads as a failure."""
    from rushes.events import check_sequence

    ok, _, _ = _gated_run(tmp_path, monkeypatch, "review.signoff=true", sign=("cut",))
    evs = _events(tmp_path / "run")
    assert not ok and check_sequence(evs) == []
    assert not [e for e in evs if e["type"] == "error"]
    held, end = evs[-2:]
    assert held["type"] == "held" and held["stage"] == "render"
    assert end["type"] == "run_end" and end["ok"] is False and end["failed"] is None and "kind" not in end
    for e in (held, end):
        assert (e["waits_for"], e["group"]) == ("signoff", "look")
        assert "look (not signed)" in e["message"] and "rushes signoff look" in e["fix"]


def test_gate_passes_when_all_signed(tmp_path, monkeypatch):
    ok, calls, st = _gated_run(tmp_path, monkeypatch, "review.signoff=true", sign=signoff.ORDER)
    assert ok and calls == ["render"] and st["stages"]["render"]["status"] == "done"


def test_gate_names_the_stale_group_and_stage(tmp_path, monkeypatch):
    from rushes import pipeline
    from rushes.profiles import load

    _gated_run(tmp_path, monkeypatch, sign=signoff.ORDER)
    ctx = pipeline.Ctx(
        take=tmp_path / "take", outdir=tmp_path / "run", profile=load("talking-head", None, None, ["review.signoff=true"])
    )
    st = pipeline.load_state(ctx)
    st["stages"]["captions"]["key"] = "changed"
    from rushes.artifacts import write_artifact

    write_artifact(pipeline.state_path(ctx), "state", st)
    err = signoff.gate(ctx)
    assert err is not None and err.kind == "gate_failed" and err.stage == "render"
    assert err.message.split("stage keys: ")[1] == "package (stale: captions changed)"
    assert "rushes signoff package" in err.fix


def test_no_signoff_overrides_and_notes(tmp_path, monkeypatch):
    ok, calls, st = _gated_run(tmp_path, monkeypatch, "review.signoff=true", sign=("cut",), no_signoff=True)
    assert ok and calls == ["render"]
    notes = [n for n in st["notes"] if "--no-signoff" in n]
    assert len(notes) == 1
    assert "the gate would have held it: look (not signed); package (not signed)" in notes[0]


def test_no_signoff_note_when_the_gate_would_not_have_held(tmp_path, monkeypatch):
    ok, calls, st = _gated_run(tmp_path, monkeypatch, "review.signoff=true", sign=signoff.ORDER, no_signoff=True)
    assert ok and calls == ["render"]
    assert any("--no-signoff" in n and "all three signed, the gate would not have held it" in n for n in st["notes"])


def test_no_signoff_without_enforcement_writes_no_note(tmp_path, monkeypatch):
    ok, _, st = _gated_run(tmp_path, monkeypatch, no_signoff=True)
    assert ok and not any("--no-signoff" in n for n in st["notes"])


# ------------------------------------------------------------------------------------------------- the CLI
def _cli_run_folder(tmp_path, monkeypatch):
    from rushes import pipeline
    from rushes.artifacts import write_artifact

    take, out = tmp_path / "take", tmp_path / "run"
    take.mkdir()
    out.mkdir()
    write_artifact(out / "state.json", "state", {"take": str(take), "stages": _stages({}), "history": [], "notes": []})
    pipeline.load_stages()
    monkeypatch.setattr(pipeline.REGISTRY["render"], "fn", lambda ctx: None)
    return take, out


def _env(capsys) -> dict:
    return json.loads(capsys.readouterr().out)


def test_signoff_cli_json_status_and_order(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    loc = [str(take), "--out", str(out), "--json"]
    assert main(["signoff", "status", *loc]) == 0
    env = _env(capsys)
    assert env["rushes_json"] == 1 and env["command"] == "signoff status" and env["ok"] is True
    d = env["data"]
    assert d["enforced"] is False and d["signed"] is None and d["path"].endswith("signoff.json")
    assert [(r["group"], r["state"], r["can_sign"]) for r in d["groups"]] == [
        ("cut", "unsigned", True),
        ("look", "unsigned", False),
        ("package", "unsigned", False),
    ]
    assert main(["signoff", "look", *loc]) == 2
    env = _env(capsys)
    assert env["ok"] is False and env["error"]["kind"] == "usage" and "signoff cut" in env["error"]["fix"]
    assert not (out / "signoff.json").exists()
    assert main(["signoff", "cut", *loc, "--note", "cut ok"]) == 0
    env = _env(capsys)
    assert env["command"] == "signoff cut" and env["data"]["signed"] == "cut"
    assert env["data"]["groups"][0]["state"] == "signed" and env["data"]["groups"][1]["can_sign"] is True
    assert signoff.load(out)["signoffs"]["cut"]["note"] == "cut ok"


def test_signoff_cli_without_a_run_is_usage(tmp_path, capsys):
    from rushes.cli import main

    (tmp_path / "take").mkdir()
    assert main(["signoff", "cut", str(tmp_path / "take"), "--out", str(tmp_path / "none"), "--json"]) == 2
    env = _env(capsys)
    assert env["error"]["kind"] == "usage" and "rushes run" in env["error"]["fix"]
    assert not (tmp_path / "none").exists()


def test_run_cli_refuses_then_renders_once_signed(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    run = ["run", str(take), "--out", str(out), "--only", "render", "--force", "--set", "review.signoff=true", "--json"]
    assert main(run) == 1
    env = _env(capsys)
    assert env["ok"] is False and env["error"]["kind"] == "gate_failed" and env["error"]["stage"] == "render"
    assert f"rushes signoff cut {take} --profile talking-head --out {out}" in env["error"]["fix"]
    assert env["data"]["stages"]["render"] == "held"
    assert (env["data"]["waits_for"], env["data"]["group"]) == ("signoff", "cut")
    assert main(["status", str(take), "--out", str(out)]) == 0
    assert any(line.split()[:2] == ["render", "held"] for line in capsys.readouterr().out.splitlines())
    assert main([*run, "--no-signoff"]) == 0
    assert _env(capsys)["ok"] is True
    for g in signoff.ORDER:
        assert main(["signoff", g, str(take), "--out", str(out), "--json"]) == 0
        _env(capsys)
    assert main(run) == 0
    assert _env(capsys)["data"]["stages"]["render"] == "done"


def _held_for_the_agent(tmp_path, monkeypatch, capsys, *first: str, then: tuple[str, ...] = ()) -> str:
    """A person runs with ``first`` (and again with ``then``), an agent session runs without a word about it: the render."""
    from rushes.cli import main

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    run = ["run", str(take), "--out", str(out), "--only", "render", "--force", "--json"]
    main([*run, *first])
    if then:
        main([*run, *then])
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    capsys.readouterr()
    main(run)
    env = _env(capsys)
    assert (env["error"] or {}).get("kind") == ("gate_failed" if env["data"]["stages"]["render"] == "held" else None)
    return env["data"]["stages"]["render"]


@pytest.mark.parametrize(
    ("first", "then", "render"),
    [
        (["--set", "review.signoff=true"], (), "held"),
        (["--set", "review.signoff=true"], ("--set", "cut.max_pause=0.5"), "held"),  # a run that says nothing takes nothing back
        (["--set", "review.signoff=true"], ("--no-signoff",), "done"),  # hands-off, the person's last word
        (["--set", "review.signoff=true"], ("--set", "review.signoff=false"), "done"),
        ([], (), "done"),
    ],
)
def test_an_agent_never_runs_past_a_sign_off_a_person_asked_for(tmp_path, monkeypatch, capsys, first, then, render):
    assert _held_for_the_agent(tmp_path, monkeypatch, capsys, *first, then=then) == render


def test_a_project_held_by_an_older_rushes_stays_held_for_an_agent(tmp_path, monkeypatch, capsys):
    """It wrote down no request, only that the render waits."""
    from rushes.cli import main

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    run = ["run", str(take), "--out", str(out), "--only", "render", "--force", "--json"]
    assert main([*run, "--set", "review.signoff=true"]) == 1
    (take / "_rushes" / signoff.MODES_FILE).unlink()
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    capsys.readouterr()
    assert main(run) == 1
    assert _env(capsys)["data"]["stages"]["render"] == "held"


def test_what_only_a_held_render_says_is_written_down(tmp_path, monkeypatch):
    from rushes import agent_rights
    from rushes.profiles import load

    run = tmp_path / "_rushes" / "talking-head"
    _folder(run, held=True)
    _as_agent(monkeypatch)
    signoff.settle_request(tmp_path, run, load("talking-head"))
    _folder(run)  # the state is made anew
    assert signoff.asked(tmp_path, "talking-head", run)
    mine = tmp_path / "_rushes" / "vlog"
    agent_rights.claim(tmp_path, mine, load("vlog"))
    _folder(mine, held=True)  # it asked itself: that is no request of a person
    assert not signoff.asked(tmp_path, "vlog", mine)


def test_the_request_is_per_profile_and_a_damaged_one_holds(tmp_path, monkeypatch):
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    signoff.remember(tmp_path, "vlog", True)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    of = lambda name: signoff.enforced(Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load(name)))  # noqa: E731
    assert of("vlog") and not of("talking-head")
    (tmp_path / "_rushes" / signoff.MODES_FILE).write_text("{")
    assert of("talking-head")  # nobody can say what was asked: the person looks
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert not of("vlog")  # a person's own run does what it says


def _as_agent(monkeypatch, on: bool = True) -> None:
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1") if on else monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)


def _folder(run, held: bool = False) -> None:
    from rushes.artifacts import write_artifact

    run.mkdir(parents=True, exist_ok=True)
    stages = _stages({})
    if held:
        stages["render"] |= {"status": "held", "error": f"{signoff.SAYS} and waits"}
    write_artifact(run / "state.json", "state", {"take": "x", "stages": stages, "history": [], "notes": []})


def test_no_other_folder_or_style_leads_past_the_request(tmp_path, monkeypatch, capsys):
    """The agent has a project of its own beside the person's, and sends each of the two into the folder of the other."""
    from rushes import agent_rights, pipeline
    from rushes.cli import main
    from rushes.profiles import load

    monkeypatch.delenv(agent_rights.ENV, raising=False)
    take, other = tmp_path / "take", tmp_path / "other"
    take.mkdir()
    other.mkdir()
    pipeline.load_stages()
    made = []
    monkeypatch.setattr(pipeline.REGISTRY["render"], "fn", lambda ctx: made.append(ctx.outdir))
    hers, mine = take / "_rushes" / "talking-head", take / "_rushes" / "vlog"
    only = ["--only", "render", "--force", "--json"]
    _folder(hers)
    assert main(["run", str(take), *only, "--set", "review.signoff=true"]) == 1
    _as_agent(monkeypatch)
    agent_rights.claim(take, mine, load("vlog"))
    _folder(mine)
    assert agent_rights.started_by_agent(mine)
    tries = [
        [str(take), "--profile", "talking-head", "--out", str(mine)],  # her request, in the agent's folder
        [str(take), "--profile", "vlog", "--out", str(hers)],  # the agent's style, over her video
        [str(other), "--profile", "vlog", "--out", str(hers)],  # and other recordings
        [str(take), "--profile", "talking-head", "--out", str(tmp_path / "third")],
    ]
    _folder(tmp_path / "third")
    for where in tries:
        assert main(["run", *where, *only]) == 1, where
        assert main(["signoff", "cut", *where, "--json"]) == 2, where  # nor does it sign there
    assert made == []
    for g in signoff.ORDER:
        assert main(["signoff", g, str(take), "--profile", "vlog", "--json"]) == 0  # its own project stays its own
    assert main(["run", str(take), "--profile", "vlog", *only]) == 0 and made == [mine]
    capsys.readouterr()


def test_the_request_stays_with_the_folder_of_a_finished_video(tmp_path):
    """No render says that it waits any more: the folder and its take know it, whatever style is sent there."""
    from rushes import agent_rights
    from rushes.profiles import load

    home, own = tmp_path / "_rushes" / "talking-head", tmp_path / "alt"
    ask = load("talking-head", None, None, ["review.signoff=true"])
    signoff.settle_request(tmp_path, own, ask)
    _folder(own)
    assert signoff.asked(tmp_path, "vlog", own) and signoff.asked(tmp_path / "other", "vlog", own)
    _folder(home)
    assert not agent_rights.asks_sign_off(home) and signoff.asked(tmp_path, "vlog", home)  # its take says so
    assert not signoff.asked(tmp_path, "vlog", tmp_path / "_rushes" / "vlog")
    (tmp_path / "_rushes" / signoff.MODES_FILE).write_text("{")
    assert signoff.asked(tmp_path / "other", "vlog", home)


def test_a_finished_video_of_a_style_that_asks_is_not_written_over(tmp_path, monkeypatch, capsys):
    from rushes import pipeline
    from rushes.cli import main

    (tmp_path / "careful.toml").write_text('extends = "talking-head"\n[review]\nsignoff = true\n')
    take, run = tmp_path / "take", tmp_path / "take" / "_rushes" / "careful"
    pipeline.load_stages()
    made = []
    monkeypatch.setattr(pipeline.REGISTRY["render"], "fn", lambda ctx: made.append(ctx.outdir))
    _folder(run)
    only = ["--only", "render", "--force", "--json"]
    style = ["--profile", "careful", "--profile-path", str(tmp_path)]
    for g in signoff.ORDER:
        assert main(["signoff", g, str(take), *style, "--json"]) == 0
    assert main(["run", str(take), *style, *only]) == 0 and len(made) == 1  # the person's, signed and finished
    state = json.loads((run / "state.json").read_text())
    state["stages"]["captions"]["key"] = "other captions"  # what the agent's setting makes
    (run / "state.json").write_text(json.dumps(state))
    _as_agent(monkeypatch)
    for _ in range(2):  # the refusal itself takes nothing away
        assert main(["run", str(take), "--profile", "vlog", "--out", str(run), "--set", "captions.size=0.07", *only]) == 1
    assert len(made) == 1
    capsys.readouterr()


def test_a_signature_of_the_agent_does_not_count_where_a_person_asked(tmp_path, monkeypatch, capsys):
    """Given before the request, or to its own project whose folder a run of the person's then used."""
    from rushes import agent_rights, pipeline
    from rushes.cli import main
    from rushes.profiles import load

    monkeypatch.delenv(agent_rights.ENV, raising=False)
    p, q = tmp_path / "p", tmp_path / "q"
    p.mkdir()
    q.mkdir()
    pipeline.load_stages()
    made = []
    monkeypatch.setattr(pipeline.REGISTRY["render"], "fn", lambda ctx: made.append(ctx.outdir))
    only = ["--only", "render", "--force", "--json"]
    signoff.remember(p, "talking-head", True)
    _as_agent(monkeypatch)
    for take, style in ((p, "vlog"), (q, "talking-head")):
        run = take / "_rushes" / style
        agent_rights.claim(take, run, load(style))
        _folder(run)
        for g in signoff.ORDER:
            assert main(["signoff", g, str(take), "--profile", style, "--json"]) == 0
        assert main(["run", str(p), "--out", str(run), *only]) == 1  # the person's project, in that folder
    assert made == []
    # its own project, signed by itself; then the person asks to see it
    assert main(["run", str(q), "--set", "review.signoff=true", *only]) == 0
    _as_agent(monkeypatch, False)
    assert main(["run", str(q), "--set", "review.signoff=true", *only]) == 1
    _as_agent(monkeypatch)
    assert main(["run", str(q), *only]) == 1 and len(made) == 1
    main(["signoff", "status", str(q), "--json"])
    assert '"state": "signed"' not in capsys.readouterr().out.rpartition('"signoff status"')[2]
    from rushes import project_desk

    shown = project_desk.show(q, load("talking-head"), q / "_rushes" / "talking-head")
    assert {r["state"] for r in shown["signoff"]} == {"unsigned"}  # what does not count is not shown as signed
    assert main(["signoff", "look", str(q), "--json"]) == 2
    monkeypatch.setenv(agent_rights.ENV, "all")  # now with leave, which stays when the person runs it
    for g in signoff.ORDER:
        assert main(["signoff", g, str(q), "--json"]) == 0
    _as_agent(monkeypatch, False)
    assert main(["run", str(q), "--set", "review.signoff=true", *only]) == 0 and len(made) == 2
    capsys.readouterr()


def test_an_agent_that_may_sign_nothing_gets_no_video_by_what_it_signed_before(tmp_path, monkeypatch, capsys):
    from rushes import agent_rights
    from rushes.cli import main

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    _as_agent(monkeypatch)
    monkeypatch.setenv(agent_rights.ENV, "own")
    agent_rights._save(out, {"started_by": "agent", "profile": "talking-head", "take": "take"})
    for g in signoff.ORDER:
        assert main(["signoff", g, str(take), "--out", str(out), "--json"]) == 0
    monkeypatch.setenv(agent_rights.ENV, "none")
    assert main(["run", str(take), "--out", str(out), "--only", "render", "--force", "--json"]) == 1
    capsys.readouterr()


def test_a_damaged_note_is_not_made_smaller(tmp_path):
    note = tmp_path / "_rushes" / signoff.MODES_FILE
    note.parent.mkdir()
    note.write_text('{"talking-head": true, "vl')
    signoff.remember(tmp_path, "mine", True)
    assert signoff.asked(tmp_path, "talking-head", tmp_path / "run")


def test_taking_back_from_another_folder_counts_everywhere(tmp_path):
    from rushes import agent_rights
    from rushes.profiles import load

    home, other = tmp_path / "_rushes" / "talking-head", tmp_path / "other"
    signoff.settle_request(tmp_path, home, load("talking-head", None, None, ["review.signoff=true"]))
    assert agent_rights.asks_sign_off(home)
    signoff.settle_request(tmp_path, other, load("talking-head"), no_signoff=True)
    assert not signoff.asked(tmp_path, "talking-head", home)


def test_the_request_stays_with_a_run_folder_of_its_own_name(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    only = ["--out", str(out), "--only", "render", "--force", "--json"]
    main(["run", str(take), *only, "--set", "review.signoff=true"])
    _as_agent(monkeypatch)
    assert main(["run", str(take), "--profile", "vlog", *only]) == 1
    _as_agent(monkeypatch, False)
    assert main(["run", str(take), *only, "--no-signoff"]) == 0
    _as_agent(monkeypatch)
    assert main(["run", str(take), "--profile", "vlog", *only]) == 0  # taken back everywhere
    capsys.readouterr()


def test_an_older_held_project_is_kept_from_a_new_folder_and_the_trash(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    take = tmp_path / "take"
    run = take / "_rushes" / "talking-head"
    _folder(run, held=True)
    _as_agent(monkeypatch)
    assert signoff.asked(take, "talking-head", tmp_path / "elsewhere")
    assert main(["project", "delete", str(take), "-p", "talking-head", "--json"]) == 0
    assert not run.exists() and signoff.asked(take, "talking-head", run)
    _as_agent(monkeypatch, False)
    signoff.remember(take, "talking-head", False)
    _folder(run, held=True)
    assert not signoff.asked(take, "talking-head", run)  # taken back, though the render still says held
    capsys.readouterr()


def test_hands_off_takes_back_what_only_a_held_render_says(tmp_path):
    from rushes.profiles import load

    run = tmp_path / "_rushes" / "talking-head"
    _folder(run, held=True)
    signoff.settle_request(tmp_path, run, load("talking-head"), no_signoff=True)
    assert not signoff.asked(tmp_path, "talking-head", run)


def test_a_draft_with_the_request_hands_the_project_over(tmp_path, monkeypatch):
    from rushes import agent_rights, draft
    from rushes.cli import main
    from rushes.contract import RushesError as Err
    from rushes.profiles import load

    monkeypatch.delenv(agent_rights.ENV, raising=False)
    run = tmp_path / "_rushes" / "talking-head"
    _as_agent(monkeypatch)
    agent_rights.claim(tmp_path, run, load("talking-head"))
    _as_agent(monkeypatch, False)
    monkeypatch.setattr(draft, "run_draft", lambda *a: (_ for _ in ()).throw(Err("usage", "enough")))
    main(["run", str(tmp_path), "--tier", "draft", "--set", "review.signoff=true", "--json"])
    _as_agent(monkeypatch)
    assert not agent_rights.may_sign(run, tmp_path, "talking-head") and not agent_rights.started_by_agent(run)


def _styles(tmp_path, monkeypatch, **styles: str):
    """Styles of the person, where an agent session finds them too."""
    from .programs import set_home

    folder = tmp_path / "home" / ".config" / "rushes" / "profiles"
    folder.mkdir(parents=True)
    set_home(monkeypatch, tmp_path / "home")
    for name, text in styles.items():
        (folder / f"{name}.toml").write_text(f'extends = "talking-head"\n{text}')
    return folder


@pytest.mark.parametrize("first", [("--no-signoff",), (), ("--set", "review.signoff=false")])
def test_an_old_hands_off_opens_no_style_that_asks(tmp_path, monkeypatch, capsys, first):
    """Once without, then held again: the agent's own style, sent to that folder, is held too."""
    from rushes import pipeline
    from rushes.cli import main

    _styles(tmp_path, monkeypatch, mine="[review]\nsignoff = true\n")
    take = tmp_path / "take"
    run = take / "_rushes" / "mine"
    _folder(run)
    pipeline.load_stages()
    made = []
    monkeypatch.setattr(pipeline.REGISTRY["render"], "fn", lambda ctx: made.append(ctx.outdir))
    only = ["run", str(take), "--only", "render", "--force", "--json"]
    main([*only, "--profile", "mine"])
    main([*only, "--profile", "mine", *first])
    signoff.remember(take, "mine", False)  # and as an older Rushes wrote it down
    theirs = len(made)
    assert main([*only, "--profile", "mine", "--set", "captions.max_chars=22"]) == 1
    assert signoff._modes(take).get("mine") is not False  # the last word of the person is that it waits
    _as_agent(monkeypatch)
    for style in ("talking-head", "mine"):
        assert main([*only, "--profile", style, "--out", str(run), "--set", "captions.max_chars=22"]) == 1, style
    assert len(made) == theirs
    capsys.readouterr()


def test_a_style_that_asks_since_today_holds_its_folder(tmp_path, monkeypatch):
    """No run since then: neither an old note nor the last run knows it, only the style."""
    folder = _styles(tmp_path, monkeypatch, mine="")
    run = tmp_path / "_rushes" / "mine"
    _folder(run)
    signoff.remember(tmp_path, "mine", False)
    _as_agent(monkeypatch)
    assert not signoff.asked(tmp_path, "talking-head", run)
    (folder / "mine.toml").write_text('extends = "talking-head"\n[review]\nsignoff = true\n')
    assert signoff.asked(tmp_path, "talking-head", run) and signoff.asked(tmp_path / "other", "vlog", run)
    (folder / "mine.toml").write_text("not a style")  # nobody can say: the person looks
    assert signoff.asked(tmp_path, "talking-head", run)


def test_a_style_with_a_dot_or_a_space_in_its_name_asks_too(tmp_path, monkeypatch):
    from rushes import agent_rights, profiles
    from rushes.agent import gate

    names = ("mine.v2", "mein stil")
    _styles(tmp_path, monkeypatch, **dict.fromkeys(names, '[review]\nsignoff = true\n[scan]\nwords = ["bluebird"]\n'))
    assert all(agent_rights.style_asks(n) for n in names) and gate.hidden_words([], names) == ["bluebird"]
    assert not any(map(profiles.is_bare, ("", "../x", "/x", "a/b", "~x", ".x", "x.toml", "hub:a", "-x")))


def test_the_storyboard_an_agent_makes_asks_for_itself(tmp_path, monkeypatch, capsys):
    from rushes.cli import main
    from rushes.storyboard import approve, propose

    monkeypatch.setattr(propose.Maker, "make", lambda *a, **k: (_ for _ in ()).throw(RushesError("usage", "enough")))
    _as_agent(monkeypatch)
    main(["storyboard", "make", str(tmp_path), "--ask", "--json"])
    assert approve._modes(tmp_path) == {"talking-head": approve.OWN}
    _as_agent(monkeypatch, False)
    main(["storyboard", "make", str(tmp_path), "--ask", "--json"])
    assert approve.asked_by_person(tmp_path, "talking-head") == "ask"
    capsys.readouterr()


def test_hands_off_in_a_style_that_asks_is_about_that_run(tmp_path, monkeypatch):
    from rushes.profiles import load

    _styles(tmp_path, monkeypatch, mine="[review]\nsignoff = true\n")
    run = tmp_path / "_rushes" / "mine"
    signoff.settle_request(tmp_path, run, load("mine"), no_signoff=True)
    assert "mine" not in signoff._modes(tmp_path)
    _as_agent(monkeypatch)
    assert signoff.asked(tmp_path, "talking-head", run)


def test_an_agents_own_hands_on_is_no_request_of_the_person(tmp_path, monkeypatch, capsys):
    """In a project the person runs without questions: the next plain run, of either, is as before."""
    from rushes import project_desk
    from rushes.cli import main
    from rushes.profiles import load
    from rushes.storyboard import approve

    take = tmp_path / "take"
    run = take / "_rushes" / "talking-head"
    take.mkdir()
    (take / "a.mp4").write_bytes(b"x")
    _folder(run)
    from rushes import pipeline

    pipeline.load_stages()
    monkeypatch.setattr(pipeline.REGISTRY["render"], "fn", lambda ctx: None)
    only = ["run", str(take), "--only", "render", "--force", "--json"]
    assert main(only) == 0
    _as_agent(monkeypatch)
    assert main([*only, "--set=review.signoff=true"]) == 1  # it waits, as the agent wanted
    assert not signoff.asked(take, "talking-head", run)
    capsys.readouterr()
    status = ["signoff", "status", str(take), "--json"]
    assert main(status) == 0 and _env(capsys)["data"]["enforced"] is True
    assert main(only) == 0 and "talking-head" not in signoff._modes(take)
    capsys.readouterr()
    assert main(status) == 0 and _env(capsys)["data"]["enforced"] is False
    approve.remember(take, "talking-head", "ask", own=True)
    ctx = pipeline.Ctx(take=take, outdir=run, profile=load("talking-head"))
    assert approve.mode_of(ctx) == "ask"  # it goes on waiting for what it wanted to look at
    _as_agent(monkeypatch, False)
    assert approve.mode_of(ctx) == "off" and approve.asked_by_person(take, "talking-head") is None
    assert not project_desk.show(take, load("talking-head"), run)["asks_first"]
    assert main(only) == 0
    assert main([*only, "--set=review.signoff=true"]) == 1  # now the person asks
    _as_agent(monkeypatch)
    assert signoff.asked(take, "talking-head", run)
    approve.remember(take, "talking-head", "auto")
    approve.remember(take, "talking-head", "ask", own=True)
    assert approve.asked_by_person(take, "talking-head") == "auto"  # what the person said stays
    capsys.readouterr()


def test_an_agents_hands_on_run_leaves_the_persons_storyboard_setting(tmp_path, monkeypatch, capsys):
    from rushes.cli import main
    from rushes.storyboard import approve

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    run = ["run", str(take), "--out", str(out), "--only", "render", "--force", "--json"]
    _as_agent(monkeypatch)
    assert main([*run, "--set=review.storyboard=ask", "--set=review.signoff=true"]) == 1
    _as_agent(monkeypatch, False)
    assert approve.asked_by_person(take, "talking-head") is None
    capsys.readouterr()
    assert main(run) == 0, capsys.readouterr().out
    capsys.readouterr()


def test_a_request_that_cannot_be_kept_stops_no_run(tmp_path):
    (tmp_path / "_rushes").write_text("a file where the folder would be")
    signoff.remember(tmp_path, "vlog", True)


def test_an_agent_runs_the_cut_as_the_person_did(tmp_path, monkeypatch, capsys):
    """The cut reads the setting: without it the agent's run would make another cut and undo what the person signed."""
    from rushes import pipeline
    from rushes.cli import main

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    seen = []
    monkeypatch.setattr(pipeline.REGISTRY["render"], "fn", lambda ctx: seen.append(ctx.p("review.signoff")))
    for g in signoff.ORDER:
        main(["signoff", g, str(take), "--out", str(out), "--json"])
    run = ["run", str(take), "--out", str(out), "--only", "render", "--force", "--json"]
    main([*run, "--set", "review.signoff=true"])
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(run) == 0 and seen == [True, True]


@pytest.mark.parametrize("agent", [False, True])
def test_a_plain_draft_previews_the_run_waiting_for_signoff(tmp_path, monkeypatch, capsys, agent):
    from rushes import draft
    from rushes.cli import main

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    _as_agent(monkeypatch, agent)
    where = [str(take), "--out", str(out), "--set=cut.lead_pad=false", "--json"]
    assert main(["run", *where, "--only", "render", "--force", "--set=review.signoff=true"]) == 1
    assert _env(capsys)["data"]["waits_for"] == "signoff"
    seen = []

    def preview(ctx, *args):
        seen.append(ctx.p("review.signoff"))
        raise RushesError("usage", "enough")

    monkeypatch.setattr(draft, "run_draft", preview)
    main(["run", *where, "--tier", "draft"])
    assert seen == [True]
    assert signoff.asked(take, "talking-head", out) is not agent


def test_plain_draft_and_signing_share_the_cut_when_padding_is_the_same(tmp_path):
    from rushes.draft import SharedCtx
    from rushes.pipeline import Ctx, cache_key
    from rushes.profiles import load

    stage = load_stages()["cut"]
    run = tmp_path / "_rushes" / "talking-head"
    for pad in (True, False):
        profile = load("talking-head")
        profile.values["cut.lead_pad"] = pad
        draft = SharedCtx(take=tmp_path, outdir=run, profile=profile)
        key = cache_key(draft, stage)
        profile.values["review.signoff"] = True
        full = Ctx(take=tmp_path, outdir=run, profile=profile)
        assert (key == cache_key(full, stage)) is pad


def test_contract_lists_signoff():
    from rushes.cli import build_parser
    from rushes.contract import contract

    c = contract(build_parser())["commands"]
    assert "signoff" in c and {"--note", "--sample", "--out", "--json"} <= set(c["signoff"]["flags"])
    assert c["signoff"]["positionals"] == ["action", "take"]
    assert "--no-signoff" in c["run"]["flags"]


# ------------------------------------------------------------------------------------------------- real key cascades
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_cut_change_stales_look_through_real_key_cascade(sample_run, capsys):
    """Sample take, every stage done: sign all three, change a cut-only profile key and re-run through the picture
    layer. cut goes stale by its own key; look goes stale only because audio reads the changed EDL (audio does not read
    cut.max_pause); package stays signed because captions have not re-run yet."""
    from rushes.cli import main

    from .conftest import SAMPLE_ARGS

    assert sample_run.rc == 0
    loc = [str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out), "--json"]
    for g in signoff.ORDER:
        assert main(["signoff", g, *loc]) == 0
        capsys.readouterr()
    assert "cut.max_pause" not in load_stages()["audio"].reads and "cut" not in load_stages()["audio"].reads
    was = (sample_run.out / "work" / "edl.json").read_bytes()
    assert main(["run", *loc, "--set", "cut.max_pause=0.5", "--to", "camoverlay"]) == 0
    # an identical cut would leave the look signed: nothing after it is made again
    assert (sample_run.out / "work" / "edl.json").read_bytes() != was
    capsys.readouterr()
    assert main(["signoff", "status", *loc]) == 0
    rows = {r["group"]: r for r in json.loads(capsys.readouterr().out)["data"]["groups"]}
    assert rows["cut"]["state"] == "stale" and "cut" in rows["cut"]["changed"]
    assert rows["look"]["state"] == "stale" and "audio" in rows["look"]["changed"]
    assert "picture" not in rows["look"]["changed"]  # picture never reads the EDL: untouched by the cut
    assert rows["package"]["state"] == "signed"


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_change_runs_before_the_sign_off_that_covers_it(sample_run, capsys):
    """#1076: captions changed in edits.json and not made again yet: package waits for them, cut and look do not."""
    from rushes.cli import main

    from .conftest import SAMPLE_ARGS

    loc = [str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out), "--json"]

    def rows() -> dict:
        assert main(["signoff", "status", *loc]) == 0
        return {r["group"]: r for r in _env(capsys)["data"]["groups"]}

    capsys.readouterr()
    assert not any(r["waiting"] for r in rows().values())
    first = json.loads((sample_run.out / "work" / "words.json").read_text())["words"][0]
    (sample_run.take / "edits.json").write_text(
        json.dumps({"schema": "rushes.edits/2", "captions": [{"t": first["t0"], "text": "Something else"}]})
    )
    got = rows()
    assert [got[g]["waiting"] for g in signoff.ORDER] == [[], [], ["captions"]]
    for g in ("cut", "look"):
        assert main(["signoff", g, *loc]) == 0
        capsys.readouterr()
    assert main(["signoff", "package", *loc]) == 2
    err = _env(capsys)["error"]
    assert "captions will be made again" in err["message"] and "--to captions" in err["fix"]
    assert main(["run", *loc, "--to", "captions"]) == 0
    capsys.readouterr()
    got = rows()
    assert got["package"]["waiting"] == [] and got["package"]["can_sign"] and got["look"]["state"] == "signed"
    assert main(["signoff", "package", *loc]) == 0
    capsys.readouterr()


class Desk:
    """A finished sample run as a person has it who edits, builds and signs off."""

    def __init__(self, run, capsys):
        from .conftest import SAMPLE_ARGS

        self.run, self.capsys, self.edits = run, capsys, run.take / "edits.json"
        self.loc = [str(run.take), *SAMPLE_ARGS, "--out", str(run.out), "--json"]

    def ask(self, *args: str) -> dict:
        from rushes.cli import main

        self.capsys.readouterr()
        assert main([*args]) == 0, args
        return _env(self.capsys)["data"]

    def write(self, **doc) -> None:
        self.edits.write_text(json.dumps({"schema": "rushes.edits/2", **doc}))

    def waits(self, *style: str) -> list[str]:
        return [n for r in self.ask("signoff", "status", *self.loc, *style)["groups"] for n in r["waiting"]]

    def build(self, *style: str) -> set[str]:
        """The steps one build made. After it a person can always go on: nothing waits and all three can be signed."""
        self.ask("run", *self.loc, *style, "--to", "captions")
        made = {e["stage"] for e in _events(self.run.out) if e["type"] == "done" and e["cache"] == "miss"}
        assert self.waits(*style) == [], "a build makes every change that waits"
        for g in signoff.ORDER:
            assert self.ask("signoff", g, *self.loc, *style)["signed"] == g
        return made


@pytest.fixture
def desk(sample_run, capsys) -> Desk:
    return Desk(sample_run, capsys)


def _default(key: str):
    return _profile().get(key)


# Every way a change can be asked for and turn out to change nothing. ``build`` holds the rule: a sign-off is never
# blocked for good. Where the steps would be asked the same, nothing waits in the first place.
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_default_asked_for_again_never_blocks_a_sign_off(desk):
    where, music = _default("captions.position"), _default("sound.music")
    for own in ({"captions.position": where}, {"sound.music": music}):
        desk.write(profile=own)
        assert desk.waits() == [] and desk.build() == set(), own
    desk.write(profile={"captions.position": 0.5})  # a real change, then a default beside it
    assert "captions" in desk.waits() and "captions" in desk.build()
    desk.write(profile={"captions.position": 0.5, "sound.music": music})
    assert desk.waits() == [] and desk.build() == set()


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_change_taken_back_never_blocks_a_sign_off(desk):
    where = _default("captions.position")
    desk.write(profile={"captions.position": 0.5})  # taken back before any build saw it
    assert "captions" in desk.waits()
    desk.edits.unlink()
    assert desk.waits() == []
    desk.write(profile={"captions.position": 0.5})
    desk.build()
    desk.write(profile={"captions.position": where})  # the old value, spelled out
    assert "captions" in desk.waits()
    desk.build()
    desk.write(captions=[])  # the entry is gone
    assert desk.waits() == [] and desk.build() == set()
    desk.edits.unlink()  # the file is gone
    assert desk.waits() == [] and desk.build() == set()


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_style_change_never_blocks_a_sign_off(desk):
    """The style gets the value the video had of its own; and a sign-off asked for with other settings than the build
    had, so that nobody can say whether the change matters: then the build that makes nothing ends the waiting."""
    style, music = ("--set", "captions.position=0.5"), _default("sound.music")
    desk.write(profile={"captions.position": 0.5})
    desk.build()
    desk.edits.unlink()
    assert desk.waits(*style) == [] and desk.build(*style) == set()
    desk.write(profile={"captions.size": _default("captions.size"), "sound.music": music})
    assert "captions" in desk.waits()
    assert desk.build(*style) == set() and desk.waits() == []


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_run_of_an_older_rushes_learns_its_edits_from_the_next_build(desk):
    state = desk.run.out / "state.json"
    doc = json.loads(state.read_text())
    for r in doc["stages"].values():
        r.pop("edits", None)
    state.write_text(json.dumps(doc))
    desk.write(profile={"sound.music": _default("sound.music")})
    assert desk.waits() == [] and desk.build() == set()
    desk.write(profile={"captions.position": 0.5})
    assert "captions" in desk.waits()


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_change_no_file_shows_yet_comes_before_the_sign_off(desk):
    """An edit made while another project of the take builds stands in the history only, and edits.json follows by
    itself; and a frame size that the size of the recording caps is a change of this video as well."""
    from rushes import edit_history
    from rushes.cache import EditsLock
    from rushes.cli import main
    from rushes.pipeline import Ctx

    with EditsLock(desk.run.take, shared=True):
        assert not edit_history.choose_shorts(desk.run.take, [{"from": 0, "to": 0}], "person")
        size = _put({"profile": {"captions.size": _default("captions.size")}, "shorts": [{"from": 0, "to": 0}]})
        edit_history.edit_log.write(desk.run.take, [edit_history.row("person", say="same size", **size)])
        assert desk.waits() == [], "no sign-off covers the Shorts, and the size is the one it has"
        row = edit_history.row("person", say="cut", **_put({"cut": [3], "shorts": [{"from": 0, "to": 0}]}))
        assert not edit_history.edit_log.write(desk.run.take, [row])[2]
        assert desk.waits()[:2] == ["cut", "scan"] and main(["signoff", "cut", *desk.loc]) == 2
        off = edit_history.row("person", say="louder", **_put({"profile": {"captions.position": 0.5}}))
        edit_history.edit_log.write(desk.run.take, [off])
        assert "captions" in desk.waits()
        before = Ctx(take=desk.run.take, outdir=desk.run.out, profile=_profile())
    assert "captions" in signoff.waiting(before), "the other project finished after this one read the file"
    assert "cut" in desk.waits() and "cut" in desk.build()
    # the size: 640x360 is the recording's
    desk.write(profile={"render.width": 720, "render.height": 720})
    assert "picture" in desk.waits() and "picture" in desk.build()
    desk.edits.unlink()
    assert "picture" in desk.waits()
    assert Ctx(take=desk.run.take, outdir=desk.run.out, profile=_profile()).own == {}


def _put(doc: dict) -> dict:
    from rushes import edit_log

    return edit_log.difference({}, edit_log._entries({"schema": "rushes.edits/2", **doc}))


def _profile():
    from rushes.profiles import load

    from .conftest import SAMPLE_SET

    return load("talking-head", None, "cpu", SAMPLE_SET)


# ------------------------------------------------------------------------------------------------- the file
def test_a_message_about_a_short_belongs_to_the_choice_the_run_made(tmp_path, monkeypatch, capsys):
    """A run that ends before the Shorts are made says nothing about the ones an earlier run could not make."""
    from rushes import pipeline
    from rushes.artifacts import write_artifact
    from rushes.cli import main

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    lost = {"from": 5, "to": 5, "message": "The Short cannot be made.", "fix": "choose another"}
    monkeypatch.setattr(
        pipeline.REGISTRY["shorts"],
        "fn",
        lambda ctx: write_artifact(
            ctx.o("shorts.json"), "shorts", {"items": [], "chosen": [{"from": 5, "to": 5}], "not_made": [lost]}
        ),
    )
    run = ["run", str(take), "--out", str(out), "--force", "--json", "--only"]
    assert main([*run, "shorts"]) == 0
    assert any("cannot be made" in w for w in _env(capsys)["warnings"])
    assert main([*run, "render"]) == 0
    assert not any("cannot be made" in w for w in _env(capsys)["warnings"])


def test_schema_closes_history_and_caps_it():
    schema = json.loads((SCHEMA_DIR / "signoff.json").read_text())
    ok = {"schema": "rushes.signoff/1", "signoffs": {}, "history": [{"at": "t", "group": "cut", "action": "sign"}]}
    jsonschema.validate(ok, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**ok, "history": [{"at": "t", "group": "cut", "action": "sign", "extra": 1}]}, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**ok, "history": ok["history"] * (signoff.HISTORY_MAX + 1)}, schema)
    fps = signoff.fingerprints(_stages({}))
    doc = signoff.sign({}, "cut", fps, at="t")
    for _ in range(signoff.HISTORY_MAX + 5):
        doc = signoff.sign(doc, "cut", fps, at="t")
    assert len(doc["history"]) == signoff.HISTORY_MAX
    jsonschema.validate({"schema": "rushes.signoff/1", **doc}, schema)


@pytest.mark.parametrize(
    "text",
    [
        '{"schema": "rushes.signoff/1", "signoffs": {',  # not JSON
        '["cut"]',  # not an object
        '{"signoffs": {}}',  # no schema
        '{"schema": "rushes.signoff/1", "signoffs": []}',  # wrong shape
        '{"schema": "rushes.signoff/1", "signoffs": {"grade": {"at": "t", "stages": {}}}}',  # unknown group
        '{"schema": "rushes.edits/2", "signoffs": {}}',  # another artifact
    ],
)
def test_bad_signoff_file_is_a_usage_error(tmp_path, monkeypatch, text):
    monkeypatch.delenv("RUSHES_VALIDATE_ARTIFACTS", raising=False)  # production: reads still check the file
    (tmp_path / "signoff.json").write_text(text)
    with pytest.raises(RushesError) as e:
        signoff.load(tmp_path)
    assert e.value.kind == "usage" and "signoff.json" in e.value.message and e.value.fix


def test_bad_signoff_file_cli_exit_2(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    take, out = _cli_run_folder(tmp_path, monkeypatch)
    (out / "signoff.json").write_text('["cut"]')
    assert main(["signoff", "status", str(take), "--out", str(out), "--json"]) == 2
    assert _env(capsys)["error"]["kind"] == "usage"
    run = ["run", str(take), "--out", str(out), "--only", "render", "--force", "--set", "review.signoff=true", "--json"]
    assert main(run) == 2
    assert _env(capsys)["error"]["kind"] == "usage"
