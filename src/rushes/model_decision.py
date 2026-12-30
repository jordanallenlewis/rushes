"""Resolve local choices once, after take overrides and before any edit cache lookups.

Only the run's copy of the profile changes. A saved model names an exact variant.
A profile naming a speech size still follows the profile's English suffix rule.
"""

from __future__ import annotations

from dataclasses import replace

from . import model_advice, model_choices, model_devices, model_origins, model_tests
from .contract import RushesError
from .profiles import Profile


def material(profile: Profile, job: str) -> dict:
    """Only output identity belongs in a cache or project. Routing stays private."""
    choice = (getattr(profile, "model_decisions", None) or {}).get(job, {})
    return {k: choice[k] for k in ("engine", "model", "variant", "revision", "reason") if k in choice}


def _automatic(profile: Profile, prefs: dict, paired: bool) -> dict:
    """Use the same ranking as Settings, only after passing the sample on that computer."""
    if not model_tests.has_results():
        return {}
    local = replace(profile, values={**profile.values, "hardware.remote": "off"})
    devices = model_devices.readings(profile if paired else local)
    model_tests.include(devices)
    tested = model_tests.passed(devices)
    result = {}
    for row in model_advice.advise(profile, devices, prefs)["rows"]:
        option = row["current"]
        if not option or not option["installed"] or row["origin"] == "manual":
            continue
        if (row["job"], option["model"], option["computer"], option["backend"]) in tested:
            result[row["job"]] = option
    return result


def apply(profile: Profile, *, paired: bool = False) -> Profile:
    """Profile origins win over a manual choice, then tested advice, then engine defaults."""
    if profile.model_decisions is not None:
        return profile
    try:
        prefs = model_choices.read()
    except (ValueError, OSError):
        raise RushesError("bad_input", "Cannot read your model choices.", fix="Check Local models in Settings.") from None
    values = profile.values.copy()
    decisions = {}
    original = {k: v for k, v in values.items() if k.startswith("matte.")}
    resolved = replace(profile, values=values, model_decisions=decisions, matte_defaults=original)
    automatic = _automatic(profile, prefs, paired)
    usual = prefs["languages"]
    codes = model_origins.languages(profile, usual)
    if usual and len(codes) == 1 and model_origins.origin(profile, "transcribe.language") == "automatic":
        values["transcribe.language"] = codes[0]
    if not profile.source and not prefs["choices"] and not automatic:
        return resolved  # a partial profile supplied by an embedding tool
    items = model_choices.catalogue()
    for job in model_choices.JOBS:
        if not model_choices.enabled(profile, job):
            continue
        saved = prefs["choices"].get(job)
        try:
            pin = model_origins.resolve(profile, job, saved, usual)
        except RushesError as exc:
            # A supplied transcript may still bypass an incompatible speech model.
            decisions[job] = {"reason": exc.message}
            continue
        if pin.get("reason"):
            continue  # external tool or job controlled by another setting
        option = automatic.get(job)
        if option:
            pin = option
        if job == "speech" and not pin.get("model") and "transcribe.model" in profile.source:
            from .engines.asr_model import profile_model  # noqa: PLC0415

            pin = {"engine": "asr/faster-whisper", "model": profile_model(values.get)}
        if not pin.get("model"):
            continue
        match = next((m for m in items if m.job == job and m.model == pin["model"] and m.engine == pin["engine"]), None)
        computer = pin.get("computer", "")
        if not match or (pin.get("origin") == "manual" and match.choice(computer) != saved):
            decisions[job] = {"reason": "The saved model has changed. Choose a version in Local models."}
            continue
        if match.english and codes != ("en",):
            if job == "speech":
                decisions[job] = {"reason": "Choose a multilingual speech model or set the spoken language to English."}
            continue
        decision = match.choice(computer)
        if option:
            decision["backend"] = option["backend"]
        decisions[job] = decision
        if job == "speech" and (option or pin.get("origin") == "manual"):
            values["transcribe.model"] = match.model
            values["transcribe.english_only"] = False
        elif job in ("face", "matte", "depth", "audiotag"):
            values[f"{job}.engine"] = match.engine
            if job == "matte":
                key = "model" if match.engine == "matte/birefnet" else "mediapipe_model"
                values[f"matte.params.{key}"] = match.variant
    return resolved
