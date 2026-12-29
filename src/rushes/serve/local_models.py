"""The same local model advice for Settings, Setup and a missing model in an edit."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from .. import __version__, model_advice, model_choices, model_copies, model_devices, model_tests, origin, profiles, readiness
from ..contract import RushesError
from .model_work import Work

if TYPE_CHECKING:
    from ..speech_model import Fetch
    from .hub_models import HubModels


def _packages(rows: list[dict]) -> dict | None:
    """Give the owner a matching command only when a required Python runtime is actually absent."""
    if os.getenv("RUSHES_DESKTOP") not in (None, "external"):
        return None
    requires = {
        "speech": ("asr", ("faster_whisper", "ctranslate2")),
        "align": ("align", ("onnxruntime",)),
        "face": ("face", ("onnxruntime",)),
        "landmarks": ("face", ("mediapipe",)),
        "matte": ("matte", ("onnxruntime",)),
        "thumbnail": ("matte", ("onnxruntime",)),
        "depth": ("matte", ("onnxruntime",)),
        "audiotag": ("audiotag", ("onnxruntime",)),
    }
    extras, jobs = [], []
    for row in rows:
        job = row["job"]
        if not row["enabled"] or row["options"] or job not in requires:
            continue
        extra, modules = requires[job]
        if not all(readiness.installed(m) for m in modules):
            jobs.append(job)
            if extra not in extras:
                extras.append(extra)
    if not jobs:
        return None
    pinned = f"rushes[serve,{','.join(extras)}]=={__version__}"
    prefix = Path(sys.prefix)
    if (Path(__file__).resolve().parents[3] / "uv.lock").is_file():
        location = "the Rushes source folder"
        command = "uv sync --inexact --extra serve" + "".join(f" --extra {e}" for e in extras)
    elif (prefix / "pipx_metadata.json").is_file():
        location = "a terminal on this computer"
        command = f'pipx runpip rushes install "{pinned}"'
    elif (prefix / "uv-receipt.toml").is_file():
        location = "a terminal on this computer"
        command = f'uv tool install "{pinned}"'
    else:
        location = "the active Rushes Python environment"
        command = f'python -m pip install "{pinned}"'
    return dict(jobs=jobs, location=location, command=command)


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
            if packages := _packages(advice["rows"]):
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
