"""The same local model advice for Settings, Setup and a missing model in an edit."""

from __future__ import annotations

import os
import platform
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from .. import model_advice, model_choices, model_copies, model_devices, model_tests, origin, profiles, readiness, tools
from ..contract import RushesError
from ..edge_timing import advice as edge_advice
from .model_work import Work

if TYPE_CHECKING:
    from ..speech_model import Fetch
    from .hub_models import HubModels


def _packages(rows: list[dict], profile: profiles.Profile, device: dict) -> dict | None:
    """Preview what would fit after installing local tools. Never pass this preview to Work.start."""
    blocked = {row["job"] for row in rows if row["enabled"] and not row["options"]}
    if not blocked:
        return None
    missing = {key for key in tools.SETUP_RUNTIMES if not readiness.installed(readiness.PACKAGES[key][1])}
    if not readiness.installed("ctranslate2"):
        missing.add("faster-whisper")
    if platform.system() != "Darwin" and platform.machine().lower() in ("arm64", "aarch64"):
        missing.discard("mediapipe")
    engines = {
        m.engine: m.module.replace("_", "-")
        for m in model_choices.catalogue()
        if m.job in blocked and m.module.replace("_", "-") in missing
    }
    if not engines:
        return None
    cpu = device | {"engines": {key: ["cpu"] for key in engines}}
    previews = {
        row["job"]: row["current"]
        for row in model_advice.advise(profile, [cpu])["rows"]
        if row["job"] in blocked and row["current"]
    }
    if not previews:
        return None
    if not tools.can_install_runtimes():
        if os.getenv("RUSHES_DESKTOP") or not (Path(__file__).resolve().parents[3] / "uv.lock").is_file():
            return None
        extras = dict.fromkeys(readiness.PACKAGES[engines[o["engine"]]][2] for o in previews.values())
        command = "uv sync --inexact --extra serve" + "".join(f" --extra {extra}" for extra in extras)
        return dict(jobs=list(previews), source=True, command=command)

    # Approximate compressed wheels and their dependencies in uv.lock. A shared tool is counted once.
    sizes = {"faster-whisper": 80, "onnxruntime": 30, "mediapipe": 105}
    runtimes = []
    for key in tools.SETUP_RUNTIMES:
        jobs = [job for job, o in previews.items() if engines[o["engine"]] == key]
        if key == "onnxruntime" and key in missing:
            # Faster Whisper also needs ONNX Runtime for voice activity detection.
            jobs.extend(job for job in previews if job == "speech")
        if jobs:
            runtimes.append(
                dict(
                    id=key, jobs=jobs, name=readiness.PACKAGES[key][0], size=sizes[key] * 10**6, licence=readiness.licences()[key]
                )
            )
    return dict(jobs=list(previews), previews=previews, runtimes=runtimes)


@dataclass
class LocalModels:
    """One per studio, sharing both download controls with Hardware and the storyboard."""

    parts: readiness.Preparation
    speech: Fetch
    work: Work = field(init=False)

    def __post_init__(self) -> None:
        self.work = Work(self.parts)

    @staticmethod
    def available(here: bool) -> bool:
        return here and not origin.guarded()

    def progress(self, hub: HubModels) -> dict:
        """A cheap owner-only poll. Never probe hardware or load an account to count bytes."""
        part = self.parts.snapshot()
        preparation = None
        if not part.get("choices") and part.get("state") in ("waiting", "paused", "downloading"):
            preparation = {k: part[k] for k in ("state", "manual", "done", "total", "message", "key") if k in part}
        incoming = None
        with hub.lock:
            t = hub.task
            if t and t.state in ("downloading", "paused", "testing"):
                incoming = dict(id=t.id, state=t.state, done=t.done, size=t.export.model.size, where=t.where)
        return dict(work=self.work.view(), speech=self.speech.transfer(), preparation=preparation, hub=incoming)

    def answer(self, profile: str, dirs: list[str], action: dict | None) -> dict:
        """Validate the profile before any change. Only the public advice goes back to the page."""
        try:
            loaded = profiles.load(profile, dirs)
            if action is not None and set(action) == {"preview"}:
                from .. import profile_builder  # noqa: PLC0415

                draft = action["preview"]
                if not isinstance(draft, dict) or set(draft) != {"answers", "set"} or not isinstance(draft["answers"], dict):
                    raise profiles.ProfileError("Invalid draft.")
                loaded, _, _ = profile_builder.draft_profile(draft["answers"], draft["set"])
                action = None
        except profiles.ProfileError:
            raise RushesError(
                "profile_invalid", "Rushes could not read this profile.", fix="Check the profile in Settings."
            ) from None
        try:
            if action is not None and set(action) == {"speech", "control"}:
                self.speech.control(action["speech"], action["control"])
            elif action is not None and "control" in action:
                self.work.control(action)
            elif action is not None and "picks" not in action:
                with self.work.lock:
                    if any(t.active for t in self.work.tasks.values()):
                        raise RushesError("locked", "A test is running.", fix="Cancel the test or wait until it finishes.")
                    self._change(action)
                    self.work.tasks.clear()
            devices = model_devices.readings(loaded)
            model_tests.include(devices)
            advice = model_advice.advise(loaded, devices)
            for row in advice["rows"]:
                if row["job"] != "matte":
                    continue
                for option in row["options"]:
                    if option["computer"] == "local" and option["engine"] == "matte/birefnet":
                        option["edge"] = edge_advice(option, devices[0]["cards"])
            if packages := _packages(advice["rows"], loaded, devices[0]):
                advice["packages"] = packages
            if action is not None and "picks" in action:
                advice["work"] = self.work.start(action, advice, devices)
            else:
                advice["work"] = self.work.view()
            advice["copies"] = model_copies.previews(devices[0]["installed"])
            return advice
        except (OSError, ValueError):
            raise RushesError(
                "bad_input", "Rushes could not read or save your local model choices.", fix="Check this computer’s settings."
            ) from None

    def _change(self, action: dict) -> None:
        if action.keys() == {"reset"} and isinstance(action["reset"], str) and action["reset"] in model_choices.JOBS:
            model_choices.save(action["reset"])
        elif action.keys() == {"remove", "revision", "space"}:
            if self.speech.downloading():
                raise RushesError("locked", "The speech model is downloading.", fix="Wait until the download finishes.")
            model_copies.remove(action["remove"], action["revision"], action["space"])
        elif (
            action.keys() == {"languages"}
            and isinstance(action["languages"], list)
            and all(isinstance(code, str) and re.fullmatch("[a-z]{2,3}", code) for code in action["languages"])
        ):
            model_choices.save(languages=action["languages"])
        else:
            raise RushesError(
                "usage",
                "Choose one job to reset or the languages you speak.",
                fix="Choose a job from the list or send two- or three-letter language codes.",
            )
