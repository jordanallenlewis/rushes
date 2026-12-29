"""The same local model advice for Settings, Setup and a missing model in an edit."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .. import model_advice, model_choices, model_copies, model_devices, model_tests, origin, profiles
from ..contract import RushesError
from .model_work import Work

if TYPE_CHECKING:
    from ..readiness import Preparation
    from ..speech_model import Fetch


@dataclass
class LocalModels:
    """One per studio, sharing both download controls with Hardware and the storyboard."""

    parts: Preparation
    speech: Fetch
    work: Work = field(init=False)

    def __post_init__(self) -> None:
        self.work = Work(self.parts)

    @staticmethod
    def available(here: bool) -> bool:
        return here and not origin.guarded()

    def answer(self, profile: str, dirs: list[str], action: dict | None) -> dict:
        """Validate the profile before any change. Only the public advice goes back to the page."""
        try:
            loaded = profiles.load(profile, dirs)
        except profiles.ProfileError:
            raise RushesError(
                "profile_invalid", "Rushes could not read this profile.", fix="Check the profile in Settings."
            ) from None
        try:
            if action is not None and "control" in action:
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
