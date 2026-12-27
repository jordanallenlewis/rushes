"""A #style in a Studio message. Installed shared styles have local profiles too.

Resolve only names the Studio lists. The current cut, locks, services and sign-off choice stay
with the project. Only a request for the whole style copies its creative settings into the edit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

from . import directions, notes, profiles, share
from .artifacts import read_artifact
from .contract import RushesError
from .setkeys import SAFE_SET_KEYS

# Like the picker, allow dots within a name and quote names with spaces. Leave URL fragments alone.
TAG = re.compile(r'(?<!\S)#(?:"([^"\n]+)"|([^\s,!?;:()“”"。？！]*))')
_CONNECTOR = re.compile(r"\b(?:in(?: the style of)?|with|using)\s+$", re.I)
_PROJECT = re.compile(
    r"(?:please )?(?:use|apply|switch to|change (?:the )?style to|"
    r"(?:(?:use|apply|switch|make|cut|edit|style|restyle) )?(?:for |to |on )?"
    r"(?:the |this |my )?(?:whole |entire )?(?:project|video|edit)(?: to)?)?[.!]*",
    re.I,
)
_OPENING = r"(?:the |my )?(?:intro|opening)\b"
_CUT_OPENING = re.compile(rf"(?:(?:cut|remove|drop|delete|lose|get rid of|take out) {_OPENING}|take {_OPENING} out\b)")


class Unavailable(ValueError):
    """A plain answer for the conversation, before any edit or service call."""


@dataclass(frozen=True)
class Mention:
    name: str
    text: str
    settings: dict
    notes: str

    @property
    def whole(self) -> bool:
        return bool(_PROJECT.fullmatch(" ".join(self.text.split())))

    def for_request(self, current: profiles.Profile) -> profiles.Profile:
        """Use this style's guidance and values without switching the run or its service."""
        values = {**current.values, **self.settings}
        rules = [current.get("style.notes"), self.notes]
        values["style.notes"] = "\n".join(dict.fromkeys(filter(None, rules)))
        return replace(current, name=self.name, values=values)

    def opening_change(self, edl: Path) -> dict | None:
        text, _ = directions._words(self.text)
        if not _CUT_OPENING.match(text):
            return None
        if not _CUT_OPENING.fullmatch(text.rstrip(",")):
            raise Unavailable("I’m not sure which part to cut, so I left the video unchanged.")
        timing = {k: v for k, v in self.settings.items() if k in ("cut.lead_in", "cut.lead_pad", "intro.place")}
        # The output time is always zero. The transcript number distinguishes successive openings in the feedback log.
        opening = notes.opening_cut(read_artifact(edl, "edl")["pieces"] if edl.is_file() else [])
        if opening["status"] != "applied":
            raise Unavailable(opening["why"])
        note = f"{notes.CUT_FIRST} [{opening['cut'][0]}]"
        return {
            "note": {"text": note, "scope": "video", "t": 0.0},
            "profile": timing,
            "say": notes.CUT_FIRST + (f" and use the opening timing from #{self.name}" if timing else ""),
            "stage": "cut",
            "t": None,
        }

    def confirmation(self, confirmed: str | None) -> dict | None:
        if self.whole and self.settings and confirmed != self.name:
            return {"confirm_style": self.name, "next": None, "run": None}
        return None


def resolve(text: str, current: profiles.Profile, dirs: list[str] | None = None) -> Mention | None:
    matches = list(TAG.finditer(text))
    if not matches:
        return None
    if len(matches) > 1:
        raise Unavailable("Choose one style per message. Remove the other # names and try again.")
    match = matches[0]
    name = match[1] or match[2].rstrip(".")
    if not name:
        raise Unavailable("Type # and choose a style from the list.")
    try:
        if name == "base" or profiles.name_problem(name) or not any(n == name for n, _, _ in profiles.list_profiles(dirs)):
            raise profiles.ProfileNotFound(name)
        profile = profiles.load(name, dirs)
    except profiles.ProfileNotFound as e:
        raise Unavailable(f"I can’t find #{name} on this computer. Type # to choose an installed style.") from e
    except (profiles.ProfileError, RushesError, OSError, ValueError) as e:
        raise Unavailable(f"I can’t use #{name}. Check it in Profiles or type # to choose another style.") from e
    before = _CONNECTOR.sub("", text[: match.start()]).rstrip()
    after = text[match.end() :].lstrip()
    if not before:
        after = after.lstrip(",:").lstrip()
    clean = (before + (" " if before and after and after[0] not in ",.!?" else "") + after).strip()
    # Never import a service, device, file, review rule or locked value into the project.
    locks = set(current.get("locks") or [])
    settings = {
        k: v for k, v in share.effective(profile).items() if k in SAFE_SET_KEYS and k not in locks and current.get(k) != v
    }
    return Mention(name, clean, settings, profile.get("style.notes", ""))
