"""The model visible in the studio becomes a stable run decision, never a profile edit."""

from rushes import model_choices, model_decision, model_devices, model_tests, pipeline, profiles

from .test_model_advice import device


def test_applied_once_with_profile_precedence_and_no_routing_in_keys(tmp_path):
    tiny = next(m for m in model_choices.catalogue() if m.model == "tiny")
    model_choices.save("speech", tiny, "desk", languages=["en"])
    base = profiles.load("base")
    ctx = pipeline.Ctx(tmp_path, tmp_path / "run", base)
    assert ctx.p("transcribe.model") == "tiny" and ctx.p("transcribe.english_only") is False
    assert ctx.p("transcribe.language") == "en"
    assert ctx.profile.model_decisions["speech"] == tiny.choice("desk")
    assert "desk" not in str(model_decision.material(ctx.profile, "speech"))
    assert base.get("transcribe.model") == "small" and base.model_decisions is None
    explicit = profiles.load("base", overrides=["transcribe.model=medium"])
    assert model_decision.apply(explicit).model_decisions["speech"]["model"] == "medium.en"
    model_choices.save("speech")
    assert model_decision.apply(ctx.profile) is ctx.profile
    assert ctx.for_stage("transcribe").p("transcribe.model") == "tiny"
    assert model_decision.apply(base).get("transcribe.model") == "small"


def test_automatic_choice_requires_passed_current_files(monkeypatch):
    model = next(m for m in model_choices.catalogue() if m.model == "base")
    profile = profiles.load("base")
    peer = device("peer", installed={model.model: model.revision})
    monkeypatch.setattr(model_devices, "readings", lambda p: [peer])
    model_tests.record(model, peer, "cuda", dict(load=1, seconds=1, ram=123, graphics=None, workload="Speech."))
    choice = model_decision.apply(profile, paired=True)
    assert choice.model_decisions["speech"] == {**model.choice("peer"), "backend": "cuda"}
    peer["installed"][model.model] = "stale"
    assert model_decision.apply(profile, paired=True).get("transcribe.model") == "small"


def test_small_source_and_draft_retain_the_chosen_computer(tmp_path, monkeypatch):
    from rushes import canvas, draft

    model = next(m for m in model_choices.catalogue() if m.model == "tiny")
    model_choices.save("speech", model, "desktop")
    monkeypatch.setattr(canvas, "source_size", lambda _: (1280, 720))
    ctx = pipeline.Ctx(tmp_path, tmp_path / "run", profiles.load("base"))
    assert ctx.p("render.width") == 1280
    assert ctx.profile.model_decisions["speech"] == model.choice("desktop")
    proxy = draft.draft_profile(ctx.profile)
    assert proxy.get("render.height") == 480
    assert proxy.model_decisions is ctx.profile.model_decisions


def test_removed_version_and_incompatible_language_block_substitution():
    model = next(m for m in model_choices.catalogue() if m.model == "tiny.en")
    model_choices.save("speech", model, "local")
    assert "multilingual" in model_decision.apply(profiles.load("base")).model_decisions["speech"]["reason"]
    path = model_choices.path()
    path.write_text(path.read_text().replace(model.revision, "old"))
    profile = profiles.load("base", overrides=["transcribe.language=en"])
    assert "changed" in model_decision.apply(profile).model_decisions["speech"]["reason"]


def test_prior_trials_do_not_force_recognition_for_an_incompatible_profile(monkeypatch):
    profile = profiles.load("base", overrides=["transcribe.model=tiny.en"])
    monkeypatch.setattr(model_tests, "has_results", lambda: True)
    monkeypatch.setattr(model_devices, "readings", lambda _: [device()])
    resolved = model_decision.apply(profile)
    assert "multilingual" in resolved.model_decisions["speech"]["reason"]
    assert resolved.get("transcribe.model") == "tiny.en"
