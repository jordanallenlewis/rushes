"""Shared styles: the file format, the reviewed list of settings it may hold, and the lock that keeps a look the same.

A shared style is one small text file of settings, ``<slug>.rushes-profile.toml``: a normal profile with a ``[share]``
table (docs/reference/shared-styles.md, docs/design/plans/profile-sharing.md). Beside it travels
``<slug>@<version>.lock.json``, every shared setting's effective value on the day the file was made.

``RULES`` puts every key of the profile schema in one of three classes:

- ``shared``: it shapes the edit and its value is a number, a switch, a fixed choice or a colour. In the file.
- ``local``: it changes the result but belongs to one video, one computer or a file. Not in the file. For the few a
  viewer sees or hears (``LOCK_TELLS``) the lock says that the author had set it, never to what.
- ``never``: it is private, spends money, contacts a service, runs a program, or protects the person. In neither.

Invariants:

- There is no default class: a key without a rule fails a test, and a file that holds one is refused.
- Every shared number has a minimum and a maximum here, every shared list a most. Text is shared only through a check of
  its own. Numbers are finite; the ones between 0 and ``TINY`` are refused, because code divides by them.
- No shared value starts a program that is not already part of a run, opens a page or names a file.
- A style read with its lock has every shared value of the lock, today's defaults or not (``resolved``).
- What the lock filled in is kept apart from what the author wrote (``parted``) and counts as inherited: a stage that asks
  whether a setting was chosen gets the same answer with and without the lock. Test: tests/test_share_look.py::test_every_stage_reads_the_same_with_and_without_the_lock
- The description is its author's text: shown as plain text, read by no stage and put into no prompt.
- A file is never copied through. ``read`` checks it and ``Shared.text`` writes it again from the parsed values.
- The size is checked before the text is parsed; ``read`` and ``read_lock`` raise ``ShareError`` and nothing else.
- This module opens no connection. A ``hub:`` style is read from this computer's own folder, checked by hash.
- Nothing here is part of a stage's code: ``rushes.profiles`` imports it by name, so it changes no cache key.
"""

from __future__ import annotations

import copy
import functools
import getpass
import hashlib
import ipaddress
import json
import os
import re
import socket
import tempfile
import tomllib
import unicodedata
import urllib.parse
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

import jsonschema

from . import profiles as P
from .contract import RushesError
from .schema import json_schema

FORMAT = 1  # version of the [share] table and of the lock
SCHEMA = 1  # version of the profile keys (#50); an older file would be migrated, a newer one is refused
LICENCE = "CC0-1.0"
NEEDS = "0.4.0"  # the first Rushes version that reads a [share] table
SUFFIX = P.SHARED_SUFFIX

MAX_BYTES = 64 * 1024
MAX_KEYS = 400
MAX_LOCK_KEYS = 1000  # a lock holds every setting, not only the ones a style changes
MAX_DEPTH = 4
MAX_STRING = 300
MAX_LIST = 100
MAX_DESCRIPTION = 200
MAX_DOTS = 400  # in one line: the TOML parser's time and memory grow with the square of a dotted key's parts
MAX_NUMBER, TINY = 1e15, 1e-6

SET = "set"
MADE = "made"  # [share.made] of a style on this computer: the values its lock filled in
CHECKS = "checks"  # [share.checks] there: the checks Rushes wrote with them (COUPLED), so that one the person changed is known

_NAME = r"[a-z0-9]+(?:-[a-z0-9]+)*"  # no "--": it separates the two in a run folder's name
HANDLE = re.compile(rf"(?=.{{3,30}}\Z){_NAME}\Z")
SLUG = re.compile(rf"(?=.{{1,60}}\Z){_NAME}\Z")
_REF = re.compile(rf"({_NAME})/({_NAME})@([1-9][0-9]{{0,5}})\Z")


# Names that open a device instead of a file on Windows, with any ending.
_DEVICES = frozenset({"con", "prn", "aux", "nul", "conin$", "conout$", *(f"{d}{n}" for d in ("com", "lpt") for n in range(10))})


# ------------------------------------------------------------------------------------------------ problems
@dataclass(frozen=True)
class Problem:
    """One reason a file is refused: a stable ``code``, the ``key`` it is about (or "") and a sentence."""

    code: str
    key: str
    text: str

    def __str__(self) -> str:
        return f"{self.key}: {self.text}" if self.key else self.text


class ShareError(RushesError):
    def __init__(self, problems: list[Problem], *, fix: str = "ask for a new export"):
        self.problems = problems
        shown = "; ".join(str(p) for p in problems[:8])
        more = f"; and {len(problems) - 8} more" if len(problems) > 8 else ""
        super().__init__("profile_invalid", shown + more, fix=fix)


def _refuse(code: str, text: str, key: str = "", fix: str = "ask for a new export") -> ShareError:
    return ShareError([Problem(code, key, text)], fix=fix)


# ------------------------------------------------------------------------------------------------ checks of text
_URL = re.compile(r"://|\bwww\.|\bmailto:|\b(?:data|javascript):\S", re.I)
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+")
_PATH = re.compile(r"(?:^|[\s\"'(=\[,:;])(?:~[\w-]*|\.{1,2})?/[\w.~-]|\b[A-Za-z]:[\\/]|\\")
_ADDRESS = re.compile(
    r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])|\blocalhost\b|::|(?:\b[0-9a-f]{1,4}:){4,}|\b[a-z][\w-]*:\d{2,5}\b", re.I
)
# A web address or a file name. A part is digits and dashes, then its first letter, then anything: only one way to read
# it, so a hostile text cannot make the search try every combination.
_DOTTED = re.compile(r"(?<![\w.])(?:[\d-]*[^\W\d][\w-]*\.)+[^\W\d_]\w+", re.I)
_COMMON_NAMES = frozenset({"root", "user", "admin", "home", "runner", "ubuntu", "debian", "localhost", "rushes", "computer"})


_JOINERS = "\u200c\u200d"
# Letters and marks that show nothing, though Unicode does not call them format characters.
_BLANK = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u180b\u180c\u180d\u180f\u2800\u3164\uffa0")


def clean(text: str) -> str:
    """``text`` without control, direction-changing and other invisible characters (the rule of
    ``engines.remote.printable``), so that nothing is in it that a reader does not see. The two joiners and the emoji
    selectors that some scripts and emoji need stay, one at a time and only after a visible character."""
    from .engines.remote import printable  # noqa: PLC0415

    out: list[str] = []
    for c in printable(text, len(text)):
        if c in _JOINERS or "\ufe00" <= c <= "\ufe0f":
            last = out[-1] if out else " "
            joined = last in _JOINERS or "\ufe00" <= last <= "\ufe0f"
            if not (last.isspace() or joined and (c not in _JOINERS or last in _JOINERS)):
                out.append(c)
        elif c in _BLANK or "\U000e0100" <= c <= "\U000e01ef" or unicodedata.category(c) in ("Cf", "Co", "Cn", "Cs"):
            continue
        else:
            out.append(c)
    return "".join(out).strip().strip(_JOINERS).strip()


def name_problem(name: str, dest: Path | None = None) -> str | None:
    """Why ``name`` cannot be the name an imported style is installed under, or None. ``dest`` is the folder it goes to:
    its own name there is fine (the caller asks before it replaces a file), one that only looks the same is not."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name):
        return "is not a plain profile name (letters, digits, dash, dot and underscore, at most 64)"
    low = name.lower()
    if low.split(".")[0] in _DEVICES:
        return "is the name of a device on Windows"
    if name.endswith(".") or low.endswith(".toml"):
        return "has an ending that a file name loses or hides"
    if "--" in name:
        return "holds '--', which marks a style kept by version (hub:)"
    if low.startswith("brand"):
        return "is a name for brand files"
    alike = {_skeleton(b): b for b in _builtin_names()}
    if (b := alike.get(_skeleton(name))) is not None:
        return f"is, or looks like, the built-in profile {b}; yours would be used in its place"
    if dest is not None and dest.is_dir():
        for f in sorted(dest.glob("*.toml")):
            if f.stem != name and _skeleton(f.stem) == _skeleton(name):
                return f"looks like your profile {f.stem}"
    return None


def _skeleton(name: str) -> str:
    return re.sub(r"[-_.]", "", name.lower()).translate(str.maketrans("01i", "oll"))


def local_names() -> tuple[str, ...]:
    """This computer's name and its user's, so that no text sent to others holds them."""
    host = socket.gethostname()
    found = {host, host.split(".")[0], Path.home().name}
    try:
        found.add(getpass.getuser())
    except (KeyError, OSError, ImportError):  # no such user (a container)
        pass
    return tuple(sorted(n for n in found if len(n) >= 3 and n.lower() not in _COMMON_NAMES))


def text_problem(text: str, names: tuple[str, ...] = ()) -> tuple[str, str] | None:
    """``(code, sentence)`` of the first private thing in ``text``, or None. The sentence never repeats the text."""
    from .secrets import SECRETS  # noqa: PLC0415

    plain = unicodedata.normalize("NFKC", text).replace("\u200c", "").replace("\u200d", "")
    if any(re.search(p, plain, re.I) for _n, p in SECRETS):
        return "secret", "looks like a password or an account key"
    if _URL.search(plain):
        return "url", "holds a web address"
    if _EMAIL.search(plain):
        return "email", "holds an e-mail address"
    if _PATH.search(plain):
        return "path", "holds a path of a file or folder"
    if _ADDRESS.search(plain):
        return "address", "holds the address of a computer"
    if _DOTTED.search(plain):
        return "url", "holds a web address or a file name"
    if any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", plain, re.I) for n in names):
        return "name", "holds the name of this computer or of its user"
    return None


_PHONE = re.compile(r"\+[1-9](?:[ ()\u2010-\u2015-]{0,3}\d){8,14}(?!\d)")  # with its country: other numbers are too much like any


def sent_problem(text: str, names: tuple[str, ...] = ()) -> tuple[str, str] | None:
    """``text_problem`` for a text that is about to leave this computer, and more: a telephone number, and an address written
    with signs that only look like a dot or a slash. A style that is already public is not held to these: it would stop
    working for the people who have it, and the full stop of Chinese and Japanese is one of the signs."""
    if bad := text_problem(text, names):
        return bad
    plain = unicodedata.normalize("NFKC", text)
    if _PHONE.search(plain):
        return "phone", "holds a telephone number"
    return text_problem(
        re.sub("[\u2215\u2044]", "/", re.sub(r"(?<=[A-Za-z0-9])[\u3002\u2027](?=[A-Za-z0-9])", ".", plain)), names
    )


# Names that lead somewhere only inside one home or company, and what routers and private networks add to a machine's name.
_HOME_NET = re.compile(
    r"(?<![\w-])(?:(?:[\w-]+\.)*(?:[\w-]+\.(?:local|localdomain|localhost|localnet|lan|home|internal|intranet|corp|private|router"
    r"|workgroup|home\.arpa)|fritz\.box|speedport\.ip|ts\.net))\.?(?![\w.-])",
    re.I,
)
_IPV4_IN_NAME = re.compile(r"(?<![0-9])[0-9]{1,3}(?:[.-][0-9]{1,3}){3}(?![0-9])")  # 192-168-1-5.example
_IPV4 = re.compile(r"(?<![0-9.])[0-9]{1,3}(?:\.[0-9]{1,3}){3}(?!\.?[0-9])")
_INNER_HOST = re.compile(r"[:=]//(?:[^/?#\s@]*@)?(\[[^\]]*\]|[^/?#\s:&]*)")
# the value is only looked at, not passed over: it may be an address with parameters of its own
_PARAMETER = re.compile(r"(?:^|[=?&;#/\s])([^=?&;#/\s]{1,80})=(?=([^?&;#\s]+))")
_ACCOUNT = frozenset(  # what a parameter is called that says who somebody is, or lets others in, without its dashes
    "email emailaddress mail user username userid login loginname account accountname accountid auth authorization pass passwd pwd "
    "sig jwt".split()
)
_ACCOUNT_END = re.compile(
    r"(?:token|secret|signature|passwords?|credentials?|apikey|accesskey|accesskeyid|authkey|privatekey|secretkey|passcode|sessid)\Z"
)
_SESSION = re.compile(r"(?:sid|session|sessionid)\Z")
UNPACK = 8  # how often an address may be packed into another one


def home_network(host: str) -> bool:
    """Whether a host is a machine in somebody's own network, or an address by numbers: nothing for a public page."""
    return bool(_HOME_NET.search(host) or _IPV4_IN_NAME.search(host))


def ip_address_public(text: str) -> bool:
    """Whether ``text`` may stand in a public address: no number of a private network (a version like 1.2.3.4 is fine)."""
    try:
        ip = ipaddress.ip_address(".".join(str(int(x)) for x in text.split(".")))
    except ValueError:
        return True
    return ip.is_global or ip.is_multicast


def _inner_private(host: str) -> bool:
    """Whether the host of an address inside another one is no public name."""
    return "." not in host or host.startswith("[") or home_network(host)


def address_problem(url: str, names: tuple[str, ...] = ()) -> tuple[str, str] | None:
    """``text_problem`` for the address of a public web page: all of it, unpacked as often as it was packed, since whoever
    opens it can do that too. The sentence never repeats the address."""
    from .secrets import SECRETS  # noqa: PLC0415

    plain = url
    for _ in range(UNPACK):
        before, plain = plain, urllib.parse.unquote_plus(plain)
        if plain == before:
            break
    else:
        return "url", "is packed too often to be read"
    plain = clean(unicodedata.normalize("NFKC", plain))
    if any(re.search(p, x, re.I) for _n, p in SECRETS for x in (url, plain)):
        return "secret", "looks like it holds a password or an account key"
    if _EMAIL.search(plain):
        return "email", "holds an e-mail address"
    if "\\" in plain or _HOME_NET.search(plain) or any(map(_inner_private, _INNER_HOST.findall(plain[8:]))):
        return "address", "holds the address of a computer in somebody's own network"
    if any(not ip_address_public(x) for x in _IPV4.findall(plain)):
        return "address", "holds the address of a computer in somebody's own network"
    for name, value in _PARAMETER.findall(plain):
        what = re.sub(r"[^a-z0-9]", "", name.lower())
        long = len(value) >= 16  # a session of somebody, not the number of a talk
        if what in _ACCOUNT or _ACCOUNT_END.search(what) or (long and _SESSION.search(what)):
            return "name", "names an account or holds a key"
    if any(re.search(rf"(?<![^\W_]){re.escape(n)}(?![^\W_])", plain, re.I) for n in names):
        return "name", "holds the name of this computer or of its user"
    return None


# ------------------------------------------------------------------------------------------------ the three classes
Verdict = tuple[str, str] | None  # ("own", why): stays on its computer; any other code: the value is wrong


@dataclass(frozen=True)
class Rule:
    cls: str  # shared | local | never
    why: str
    lo: float | None = None
    hi: float | None = None
    check: Callable[[Any], Verdict] | None = None


RULES: dict[str, Rule] = {}


def _classify(cls: str, section: str, why: str, plain: str = "", **limits: Any) -> None:
    """Put keys of ``section`` in one class. ``plain`` lists switches and choices; ``limits`` gives a number its own
    ``(minimum, maximum)``, a text or a list its check, and ``(minimum, maximum, check)`` both. ``*`` in ``section`` stands for any entry name."""
    for name, how in (dict.fromkeys(plain.split()) | limits).items():
        key = f"{section}.{name}" if section else name
        if key in RULES:
            raise ValueError(f"{key} is already in the class {RULES[key].cls!r}")
        lo, hi, check = (*how, None)[:3] if isinstance(how, tuple) else (None, None, how)
        RULES[key] = Rule(cls, why, lo, hi, check)


_shared = functools.partial(_classify, "shared")
_local = functools.partial(_classify, "local")
_never = functools.partial(_classify, "never")


def _templates() -> frozenset[str]:
    """The built-in graphics templates, as ``<kind>/<style>`` and by style alone."""
    root = P.DATA / "templates"
    full = {f"{d.parent.name}/{d.name}" for d in root.glob("*/*") if (d / "index.html").is_file()}
    return frozenset({"", *full, *(f.split("/")[1] for f in full)})


def _template(v: Any) -> Verdict:
    return None if v in _templates() else ("own", "a card template of your own; only the built-in ones travel")


def _platforms(v: Any) -> Verdict:
    known = {f.stem for f in (P.BUILTIN / "platforms").glob("*.toml")}
    if len(set(v)) < len(v):
        return "list", "holds an item twice"
    return None if all(x in known for x in v) else ("own", "a platform file of your own; only the built-in ones travel")


def _music(v: Any) -> Verdict:
    from .audio.soundpack import BEDS  # noqa: PLC0415

    return None if v in ("auto", "none", *BEDS) else ("own", "a track of your own library")


def _cold_open(v: Any) -> Verdict:
    return None if v in ("off", "auto") else ("own", "a phrase of one video")


def _at_most(count: int) -> Callable[[Any], Verdict]:
    def check(v: Any) -> Verdict:
        if len(v) > count:
            return "list", f"holds more than {count} items"
        return ("list", "holds an item twice") if len({str(x) for x in v}) < len(v) else None

    return check


def _off_or(least: float) -> Callable[[Any], Verdict]:
    return lambda v: None if v == 0 or v >= least else ("limit", f"must be 0 or at least {least:g} in a shared style")


def _even(v: Any) -> Verdict:
    return None if v % 2 == 0 else ("limit", "must be an even number of pixels")


def _program(name: str) -> Callable[[Any], Verdict]:
    return lambda v: None if v != name else ("own", f"starts {name}, a program that has to be installed")


def _font(v: Any) -> Verdict:  # it reaches CSS, the caption file and fontconfig: no quote, comma, colon, dot or slash
    ok = isinstance(v, str) and re.fullmatch(r"(?:[^\W_][\w +-]{0,59})?", v)
    return None if ok else ("choice", "is not the plain name of a font family")


def _builtin_parent(v: Any) -> Verdict:
    if isinstance(v, str) and v.startswith("builtin:") and v[8:] in _builtin_names():
        return None
    return "extends", "a shared style builds on a built-in profile only, such as builtin:talking-head"


def _description(v: Any) -> Verdict:
    if len(v) > MAX_DESCRIPTION:
        return "string", f"is longer than {MAX_DESCRIPTION} characters"
    return text_problem(v)


_EQ = {  # option of ffmpeg's eq filter -> (minimum, maximum) for a simple grade
    "contrast": (0.5, 2.0),
    "brightness": (-0.3, 0.3),
    "saturation": (0.0, 3.0),
    "gamma": (0.5, 2.0),
    "gamma_r": (0.5, 2.0),
    "gamma_g": (0.5, 2.0),
    "gamma_b": (0.5, 2.0),
    "gamma_weight": (0.0, 1.0),
}


def _eq(v: Any) -> Verdict:
    seen = set()
    for pair in v.split(":") if v else []:
        m = re.fullmatch(r"([a-z_]+)=(-?[0-9]{1,3}(?:\.[0-9]{1,6})?)", pair)
        if not m or m[1] not in _EQ or m[1] in seen:
            return "choice", f"takes only name=number pairs joined by ':', each name once: {', '.join(_EQ)}"
        seen.add(m[1])
        lo, hi = _EQ[m[1]]
        if not lo <= float(m[2]) <= hi:
            return "limit", f"{m[1]} must be between {lo:g} and {hi:g}"
    return None


# ---- the top of a profile and the brand
_shared("", "says what the style is and what it builds on", description=_description, extends=_builtin_parent)
_shared("", "the platforms the style is made for", platforms=_platforms)
_local("", "the file name is the name of a profile", "name")
_local("", "names a file of yours; its colours and font family are in the shared file", "brand")
_never("", "your own notes about your profile", "changelog provenance")
_never("", "locks would silently win over the other person's own changes; they travel as advice (share.fixed)", "locks")
_never("", "written by Rushes for each file", "share")
_shared("brand_values", "the colours of the look", "text_color outline_color accent_color card_color")
_shared("brand_values", "a font travels by its family name", font=_font)
_local("brand_values", "a file or folder of yours", "font_dir logo templates_dir")
_never("brand_values", "says who you are", "name credits links")

# ---- the cut and the story
_shared(
    "cut",
    "how tightly the talk is cut",
    "lead_pad loud_moments fillers repeats false_starts split_edits",
    engine=_program("auto-editor"),
    cold_open=_cold_open,
    cold_open_max_s=(2, 30),
    voice_lead_frames=(-12, 12),
    max_pause=(0.1, 1.9),  # 1.9 + 0.1 is the most qa.max_pause is derived to (COUPLED)
    key_pause=(0, 1.9),
    loud_max_s=(1, 60),
    pre_roll=(0, 1.5),
    post_roll=(0, 1.5),
    lead_in=(0.1, 3),  # not under the edges_clean gate (qa.min_lead_s, qa.min_tail_s)
    tail=(0.3, 3),
    key_post=(0, 1.5),
    end_complete_within_s=(0, 60),
    edge_fade=(0, 2),
    min_piece=(0, 5),
    fade_ms=(0, 200),
    silence_db=(-70, -15),
    max_cuts_per_min=(0, 120),
    max_false_start_words=(1, 12),
    max_restart_words=(2, 16),
    min_trim=(0, 1),
    min_gap=(0, 1),
)
_shared("cut", "whether the cuts follow the beat of the music", "on_beat")
_shared("cut", "how long one shot lasts; never three cuts a second, which flickers", shot_min_s=(0.4, 60), shot_max_s=(0.4, 120))
_local("cut", "chosen for the length and the moments of one video", "target_s include")
_local("cut", "drops sentences to reach the length of one video", "selector selector_density selector_target_s")
_local("cut", "words of one speaker; free text can remove speech", "filler_words")
_shared("retakes", "which attempts are dropped", "enabled cut_fragments script_pick", min_shared_words=(2, 10))
_local("retakes", "free text can remove sentences", "filler_words editor_phrases")
_local("retakes", "a text file of one video", "script")
_never("retakes", "asks a language model", "llm")
_shared("plan", "how the video is split into chapters", "chapters", chapter_every=(30, 1800), chapter_min_gap=(10, 600))
_shared("plan", "how the video is split into chapters", min_chapters=(0, 20))
_never("plan", "asks a language model", "llm")
_shared("chapters", "how chapter labels look", "strip strip_corner strip_screen_corner strip_style", strip_duration=(0.5, 15))

# ---- the picture
_shared(
    "picture",
    "framing and light of the picture",
    "layout pip_corner fit denoise exposure",
    pip_size=(0.05, 0.6),
    pip_margin=(0, 0.2),
    match_max_stops=(0, 1),
    exposure_strength=(0, 1),
    eq=_eq,
)
_local("picture", "a colour table file of yours", "lut")
_never("picture", "names code to run", "plugins")
_shared("matte", "whether the person is cut out, and how carefully", "enabled stride refine")
_shared("skin", "how the face is retouched", "enabled rushes protect_beard", strength=(0, 0.8), feather=(0.015, 0.05))
_shared("skin", "how the face is retouched", redness=(0, 1), work_height=(0, 2160, _off_or(240)))
_local("skin", "the device of one computer", "device")
_shared("bokeh", "how the background is blurred", "enabled grain", strength=(0, 1.5), keep_sharp=(0, 1), face_sharpen=(0, 1))
_never("cards", "opens web pages", "enabled sources")
_local("cards", "how cards made from web pages look; a style does not switch those on", "accent tilt_deg min_s max_s")
_shared("screen", "how a screen recording is framed", "reframe crop_chrome", max_zoom=(1, 4), max_upscale=(1, 2))
_local("screen", "says what one recording shows", "source")

# ---- movement and layout
_shared(
    "moves",
    "how the camera moves",
    "style cover_screen_cuts flow over_headroom",
    min_cut_step=(0, 0.5),
    close_up=(1, 1.5),
    idle_s=(0, 60),
    max_per_min=(0, 30),
    min_gap_s=(0, 120),
    min_salience=(0, 1),
    max_upscale=(0, 2),
)
_shared(
    "layout",
    "when the presenter fills the frame",
    "enabled mode close_beat transition",
    share=(0, 1),
    share_band=(0, 0.5),
    min_s=(0.5, 60),
    max_s=(1, 300),
    target_gap_s=(1, 600),
    spread=(0, 100),
    max_screen_s=(5, 3600),
    min_screen_s=(0, 120),
    first_beat_s=(0, 600),
    hook_s=(0, 120),
    outro_share=(0, 0.5),
    busy=(0, 1),
    face_height=(0, 0.9),
    transition_s=(0, 2),
)
_local("layout", "phrases of one speaker and language: free text", "opinion address demo cta visual")
_shared("transitions", "how one picture gives way to the next", "style", min_match=(0, 1), match_frames=(6, 30))
for _join, _most in (("broll_in", 2), ("broll_out", 2), ("layout", 2), ("bumper", 1)):
    _shared(f"transitions.{_join}", "how one picture gives way to the next", "style", duration_s=(0, _most))
_shared(
    "camoverlay",
    "how the camera sits over the screen",
    "enabled consistent style corner shadow keep_foreground",
    size=(0.05, 0.6),
    margin=(0, 0.2),
    face_share=(0.1, 0.9),
    busy=(0, 5),
    calm_ratio=(0, 1),
    min_dwell=(0, 60),
    hide_busy=(0, 5),
    morph_s=(0, 2),
)
_shared("intro", "where the intro plays", "place")
_shared(
    "broll",
    "how often and how B-roll is laid in; a limit that is also a check can only be stricter than the built-in one",
    "enabled fit screen",
    max_per_min=(0, 30),
    min_gap_s=(0, 120),
    lead_s=(0, 2),
    merge_gap_s=(0, 30),
    join_guard_s=(0, 2),
    min_on_screen_s=(0, 10),
    transition_s=(0, 2),
    push_in=(1, 1.2),
    static_motion=(10, 40),
    max_static_s=(0.5, 3),
    focus_fill=(0.2, 0.95),
    focus_max_scale=(1, 6),
    focus_speed=(0.05, 4),
    focus_min_phone_px=(180, 390),
    screen_max_tilt_deg=(0, 12),
)
_local("broll", "clips of yours", "library inserts")
_local("montage", "a wall built from your own videos", "source max_tiles resolve_to tilt seed")

# ---- cards and captions
_shared(
    "graphics",
    "which cards show and how they look",
    "enabled phrase_cards link_cards chapter_cards subscribe backdrop avoid_text",
    style=_template,
    min_gap=(0, 600),
    hold=(1, 20),
)
_shared("graphics.lower_third", "the card's template and place", "at", template=_template)
_shared("graphics.title_card", "the card's template and time", template=_template, hold=(0, 15))
_shared("graphics.end_card", "the card's template", template=_template)
_shared("graphics.end_screen", "the end screen's shape and time", "layout side background", hold=(5, 20))
_shared(
    "graphics.type",
    "how words enter on a card, and how spoken words are set large",
    "entrance where fonts side colour",
    accent=(0, 4),
    size=(0.5, 1.6),
    dark=(0.4, 0.97),
    max_zoom=(1, 2),
)
_shared("graphics.credit", "where a credit line sits", "place when", size=(16, 80))
_shared("graphics.params", "colours and layout of the cards", "endscreen_layout", palette=_at_most(8))
for _card in ("lower_third", "title_card", "end_card", "end_screen"):
    _local(f"graphics.{_card}", "the text of one video", "title subtitle")
_local("graphics.credit", "names the footage of one video", "text main")
_local("graphics", "texts and web addresses of one video", "callouts quotes links")
_shared(
    "scenes", "where explained things are drawn, and how", "enabled style paper ink accent fonts", most=(0, 20), apart_s=(0, 600)
)
_never("scenes", "asks a language model", "llm")
_shared(
    "captions",
    "how captions look and read",
    "mode burn clean_repeats style highlight animate case show keyword_colour bold srt vtt place scrim accent_numbers "
    "emphasis_build emphasis_overlays",
    max_chars=(8, 80),
    lines=(1, 2),
    size=(0.02, 0.2),
    position=(0.1, 0.98),
    outline=(0, 0.3),
    shadow=(0, 0.3),
    box=(0, 1),
    max_cps=(10, 40),
    min_duration=(0.1, 3),
    max_duration=(1, 15),
    min_gap_frames=(0, 30),
    pause_split=(0.1, 5),
    max_late=(0, 1),
    candidates=(0.1, 0.98, _at_most(12)),
    busy=(0, 1),
    halo_above=(0, 255),
    scrim_busy=(0, 1),
    scrim_opacity=(0, 1),
    emphasis_max_per_min=(0, 12),
    emphasis_min_gap=(0, 600),
)
_local("captions", "phrases of one video", "accent_words")
_local("captions", "a style cannot loosen a check", "over_faces")

# ---- the sound
_shared(
    "audio",
    "how the voice is finished and how music gives way to it",
    "compress deess joins chain deplosive expander deesser warmth warmth_guard warmth_mud_cut tone_match",
    denoise=_program("deepfilternet"),  # auto uses it where it is installed
    target_lufs=(-24, -10),
    true_peak=(-9, -1.2),  # the mix stays under the true-peak gate
    highpass=(0, 200),
    music_duck_db=(6, 40),
    crossfade_ms=(2, 30),
    duck_hold=(0, 10),
    breaths_db=(0, 12),
    level_lra=(0, 5),
    air_db=(0, 2),
    warmth_shelf_db=(0, 4),
    warmth_saturation=(0, 1),
    warmth_parallel=(0, 1),
    duck_db=(0, 40),
    duck_attack=(0.001, 2),
    duck_release=(0.01, 5),
)
_local("audio", "made for one voice and microphone", "eq")
_local("audio", "a music file of yours, and a place in it", "music music_start_s music_end")
_never("audio", "starts a paid or remote generator", "music_generate music_generate_s")
_local("sound", "a place in one music track", "music_start")
_shared(
    "sound",
    "how much music and how many effects",
    "music_mood music_sections music_where beat_align ambience sfx sfx_family sfx_density sfx_character",
    sfx_on=_at_most(7),
    music=_music,
    bookend_max_s=(8, 60),
    music_under_db=(12, 40),
    music_gap_db=(0, 30),
    ambience_db=(-60, -40),
    peak_dip_db=(0, 15),
    sfx_max_per_min=(0, 20),
)
_local("sound", "a folder of yours", "library")
_local("sound", "a generator of one computer", "sfx_source")
_local("sound", "decisions about one video", "sfx_mute")
_local("cut", "decisions about one video", "straight_joins")

# ---- what comes out
_shared("render", "size, shape and frame rate", "upscale", width=(240, 3840, _even), height=(240, 3840, _even))
_shared("render", "size, shape and frame rate", fps=(0, 60, _off_or(10)))
_shared("render", "how the intro and outro join", bumper_transition_s=(0, 1))
_shared("render", "how a brand mark sits", "watermark_corner", watermark_size=(0.02, 0.5), watermark_opacity=(0.05, 1))
_local("render", "a mark of yours, on one video", "watermark watermark_image watermark_start watermark_end")
_local("render", "a video file of yours", "intro outro")
_local("render", "files one computer writes and keeps", "audio_bitrate export_timeline mezzanine keep_mezzanine")
_shared(
    "thumbnails",
    "how thumbnails look",
    "style presenter_source broll_plates",
    count=(0, 12),
    width=(320, 3840),
    height=(180, 3840),
    max_candidates=(3, 240),
    work_height=(0, 2160, _off_or(240)),
    skin_finish=(0, 0.2),
    min_phash_distance=(1, 32),
    min_eye_open=(0, 1.5),
    max_pucker=(0, 1),
    max_mouth_open=(0, 0.5),
    min_face_sharpness=(0, 1.5),
    max_edge_halo=(0, 20),
    defringe_px=(0, 160),
)
_shared(
    "thumbnails.score",
    "which thumbnail wins; the headline can only be asked to be easier to read",
    "ocr",
    min_text_px_168=(7, 40),
    min_text_px_320=(12, 80),
    min_text_contrast=(3, 21),
    min_subject_contrast=(0, 100),
    min_face_share=(0, 1),
    max_face_share=(0, 1),
    min_saliency_share=(0, 1),
    max_words=(1, 12),
)
_shared("thumbnails.poster", "how a poster looks", "look position accent crop", max_words=(1, 6), font=_font)
_shared("thumbnails.band", "how the headline band looks", "position accent")
_local("thumbnails.poster", "the text of one video", "text number")
_local("thumbnails.band", "the text of one series", "series_text")
_local("thumbnails", "pictures of you", "subject_still")
_never("thumbnails", "asks a model, which can cost money or send frames", "creative judge provider_plate")
_shared(
    "shorts",
    "how many vertical clips, and their shape",
    "enabled fit base",
    count=(0, 10),
    min_s=(3, 180),
    max_s=(5, 180),
    width=(240, 2160, _even),
    height=(240, 3840, _even),
    group_s=(0, 60),
    move_s=(0.05, 5),
    max_speed=(0.05, 5),
    target_lufs=(-24, -10),
    true_peak=(-9, -1),
)
_shared("style.targets.*", "the numbers the style aims at", value=(0, 1e5), tolerance=(0, 1e5), weight=(0, 100))
_local("style", "your own words about your style", "notes")
_local("style", "what you let a model change for one video", "choose")

# ---- one take, one computer
_local("ingest", "finds the files of one take", "main clips cam cam_as_main_when_alone audio audio_track sync")
_local("rushes", "the timing of one camera", "main cam")
_local("analyze", "the working size of one computer", "workers fps width")
_local(
    "transcribe",
    "the language and the recogniser of one creator and computer",
    "engine model english_only whisper_cpp_model language sign_names vocabulary batched sentence_gap verbatim align",
)
_local("stages", "a style cannot skip a step", "skip")
_local(
    "package",
    "would be added to every video of everyone who uses the style",
    "title description tags hashtags category language title_max",
)
_never("package", "asks a language model", "llm")
_local(
    "qa",
    "a style cannot loosen a check",
    "loudness_tolerance max_true_peak max_black max_freeze max_freeze_speech_s av_sync_ms max_pause min_tail_s "
    "card_reading_margin_s end_card_must_read end_card_over_speech max_subject_step tail_max_jump min_lead_s "
    "caption_min_contrast caption_legible_contrast contact_sheet warn_only expect_features min_crest max_limiter_share "
    "max_harshness max_lowmid max_boom max_pause_floor matte_stability matte_min_area overlay_margin overlay_min_variance "
    "max_static_s retranscribe max_word_shift_frames reocr_step min_text_px overlay_min_edge_density min_vmaf "
    "min_align_coverage max_align_spread",
)
for _family, _keys in {
    "face": "engine params",
    "matte": "engine params",
    "depth": "engine params",
    "graphics": "engine",
    "asr": "engine",
    "audiotag": "engine",
}.items():
    _local(_family, "the engine one computer can run", _keys)

# ---- private, paid, connected or protective
_never(
    "hardware",
    "how one computer works, and where it sends work",
    "accel encode codec quality max_memory_gb schedule parallel threads reserve_cores utilization remote missing reserve "
    "where remote_families remote_busy remote_wait_max remote_cold_start_s",
)
_never("plugins", "lets a program run", "allow")
_never("cache", "the disk of one computer", "range_max_gb take_ranges_max_gb")
_never(
    "generate",
    "starts paid or remote generators",
    "enabled provider preference send_frames timeout_s max_per_run providers",
)
_never("models", "downloads files", "auto_fetch_core")
_never(
    "scan",
    "protects the person: a style never switches off the privacy check",
    "enabled secrets pii words ocr ocr_step ocr_scene redact redact_pad on_hit",
)
_never(
    "publish",
    "where and how a video is published",
    "target privacy made_for_kids synthetic_media paid_placement publish_at playlist",
)
_never("lint", "your own list of words", "banned soft proper")
_never("review", "your own way of approving, and how much you are asked", "signoff storyboard level")
_never(
    "llm",
    "which AI service is used, and with which key",
    "routing services pins frames provider base_url model detect local_urls local_model thinking detect_timeout "
    "api_key_env timeout max_tokens seed structured_output",
)


# The local settings a viewer sees or hears. A lock names the ones the author had set, so that the person who gets the
# style knows what is missing. No value and no other key: numbers such as a microphone's equalizer or a camera's delay
# would identify a setup.
LOCK_TELLS = frozenset(
    "picture.lut audio.eq audio.music sound.library broll.library render.intro render.outro render.watermark "
    "render.watermark_image brand_values.logo brand_values.font_dir brand_values.templates_dir".split()
)

# Settings where the first may not be larger than the second (``profiles.validate`` has a few more).
ORDERED = (
    ("cut.shot_min_s", "cut.shot_max_s"),
    ("captions.min_duration", "captions.max_duration"),
    ("layout.min_s", "layout.max_s"),
    ("layout.min_screen_s", "layout.max_screen_s"),
    ("plan.chapter_min_gap", "plan.chapter_every"),
)


# ------------------------------------------------------------------------------------------------ walking the schema
def _children(node: dict) -> tuple[dict, dict | None]:
    """``(named children, the node of any other entry)`` of an object in the profile schema."""
    other = node.get("additionalProperties")
    return node.get("properties") or {}, other if isinstance(other, dict) else None


def schema_leaves() -> Iterator[tuple[str, dict]]:
    """Every setting of the profile schema as ``(dotted key, node)``; ``*`` stands for an entry's own name."""

    def walk(key: str, node: dict) -> Iterator[tuple[str, dict]]:
        named, other = _children(node)
        if not named and other is None:
            yield key, node
        for name, child in named.items():
            yield from walk(f"{key}.{name}" if key else name, child)
        if other is not None and key:  # at the top it stands for a plugin's own section
            yield from walk(f"{key}.*", other)

    yield from walk("", json_schema())


def rule_of(key: str) -> Rule | None:
    """The rule of a key: its own, or that of the table it is in."""
    parts = key.split(".")
    return next((r for n in range(len(parts), 0, -1) if (r := RULES.get(".".join(parts[:n])))), None)


class LeftOut(NamedTuple):
    key: str
    cls: str  # local | never | unknown
    why: str


@dataclass
class _Sifted:
    tree: dict[str, Any] = field(default_factory=dict)  # only what may be shared
    own: dict[str, Any] = field(default_factory=dict)  # only what is local, for the author's own computer
    left: list[LeftOut] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)


_NOTHING = object()


@functools.lru_cache(maxsize=1)
def _schema() -> dict:
    return json_schema()


def _numbers_in(v: Any) -> list[float]:
    if isinstance(v, list):
        return [n for x in v for n in _numbers_in(x)]
    return [v] if isinstance(v, int | float) and not isinstance(v, bool) else []


def _number_ok(v: float) -> bool:
    return v == 0 or TINY <= abs(v) <= MAX_NUMBER  # false for infinity and "not a number" too


def _value_problem(rule: Rule, node: dict, v: Any) -> Verdict:
    """What is wrong with one shared value: its type and choices (the schema's), its own limits, its own check."""
    if not all(_number_ok(n) for n in _numbers_in(v)):
        return "limit", "is not a number a setting can have"
    if rule.lo is not None and rule.hi is not None:
        bad = [n for n in _numbers_in(v) if not rule.lo <= n <= rule.hi]
        if bad:
            return "limit", f"must be between {rule.lo:g} and {rule.hi:g} in a shared style"
    if not jsonschema.Draft202012Validator(node).is_valid(v):
        choices = [str(c).lower() if isinstance(c, bool) else str(c) for c in node.get("enum", [])]
        kinds = node.get("type", "value")
        kind = " or ".join(kinds) if isinstance(kinds, list) else kinds
        return "choice", f"must be one of {', '.join(choices)}" if choices else f"is not a valid {kind} for this setting"
    return rule.check(v) if rule.check else None


def _sift(doc: dict[str, Any], check: bool = True) -> _Sifted:
    """Sort a profile's nested values by class. Shared values are checked (``check``); the rest is listed with its
    reason."""
    out = _Sifted()

    def walk(key: str, canon: str, node: dict, v: Any) -> tuple[Any, Any]:
        """``(shared part, local part)`` of ``v``."""
        rule = RULES.get(canon)
        if rule is None and isinstance(v, dict):
            named, other = _children(node)
            allowed = (node.get("propertyNames") or {}).get("enum")
            shared: dict[str, Any] = {}
            own: dict[str, Any] = {}
            for k, x in v.items():
                child = named.get(k) or (other if key and (allowed is None or k in allowed) else None)
                full = f"{key}.{k}" if key else str(k)
                if child is None:
                    out.left.append(LeftOut(clean(full)[:120], "unknown", "is not a setting Rushes knows"))
                    continue
                name = k if k in named else "*"
                got = walk(full, f"{canon}.{name}" if canon else name, child, x)
                for part, value in zip((shared, own), got, strict=True):
                    if value is not _NOTHING:
                        part[k] = value
            return shared, own or _NOTHING  # an empty shared table counts: it replaces the built-in's
        if rule is None:
            out.problems.append(Problem("choice", key, "must be a table of settings"))
            return _NOTHING, _NOTHING
        if rule.cls != "shared":
            out.left.append(LeftOut(key, rule.cls, rule.why))
            return _NOTHING, v if rule.cls == "local" else _NOTHING
        bad = _value_problem(rule, node, v) if check else None
        if bad and bad[0] == "own":
            out.left.append(LeftOut(key, "local", bad[1]))
            return _NOTHING, _NOTHING
        if bad:
            out.problems.append(Problem(bad[0], key, bad[1]))
            return _NOTHING, _NOTHING
        return v, _NOTHING

    tree, mine = walk("", "", _schema(), doc)
    out.tree, out.own = tree, {} if mine is _NOTHING else mine
    return out


# ------------------------------------------------------------------------------------------------ built-in values
def _builtin_names() -> set[str]:
    return {f.stem for f in P.BUILTIN.glob("*.toml")}


@functools.lru_cache(maxsize=32)
def _builtin_flat(folder: Path, name: str) -> dict[str, Any]:
    data = P._read(folder / f"{name}.toml")
    parent = data.get("extends") or ("" if name == "base" else "base")
    flat = dict(_builtin_flat(folder, str(parent).removeprefix("builtin:"))) if parent else {}
    P._layer(flat, {}, data, name)
    return flat


def _over_builtin(values: dict[str, Any]) -> dict[str, Any]:
    """``values`` (flat) over the built-in profile they extend, without anything of this computer."""
    flat = copy.deepcopy(_builtin_flat(P.BUILTIN, str(values["extends"]).removeprefix("builtin:")))
    P._layer(flat, {}, P.unflatten(values), "shared")
    return flat


@dataclass(frozen=True)
class Couple:
    """A check that follows shared settings: ``check`` becomes the larger of the built-in value and the longest of
    ``settings`` plus ``margin``, never above ``cap``."""

    check: str
    settings: tuple[str, ...]
    margin: float
    cap: float
    why: str


COUPLED = (
    Couple(
        "qa.max_pause",
        ("cut.max_pause", "cut.key_pause"),
        0.1,
        2.0,
        "the pauses check would fail every video of a calm style: the cut leaves pauses the check does not allow",
    ),
)


def derived(values: dict[str, Any]) -> dict[str, Any]:
    """The checks that follow from the settings of a style that are not the built-in's (``COUPLED``), as flat keys."""
    out, usual = {}, _over_builtin({"extends": values["extends"]})
    for c in COUPLED:
        if any(k in values and values[k] != usual[k] for k in c.settings):
            flat = _over_builtin(values)
            longest = max(float(flat[k]) for k in c.settings)
            out[c.check] = min(c.cap, max(float(flat[c.check]), round(longest + c.margin, 3)))
    return out


# ------------------------------------------------------------------------------------------------ the file
@dataclass
class Shared:
    """A checked shared style: its settings as flat profile keys, and its ``[share]`` table."""

    values: dict[str, Any]
    share: dict[str, Any]

    def text(self, *notes: str) -> str:
        """The file, written from the values alone."""
        from .profile_history import dumps  # noqa: PLC0415

        head = {k: self.values[k] for k in ("description", "extends", "platforms") if k in self.values}
        head |= {f"share.{k}": self.share[k] for k in _SHARE if k in self.share}
        rest = {k: v for k, v in sorted(self.values.items()) if k not in head}
        note = f"A Rushes style. Needs Rushes {NEEDS} or newer: rushes profile import <this file>"
        return dumps(head | rest, [note, *notes])

    def installed(self, lock: Lock | None = None, keep: str = "made") -> str:
        """The profile written on this computer: the file's settings and the checks that follow from them. With its
        ``lock`` every other shared setting is written out too, in a table of its own (``MADE``), so that no later Rushes
        changes the look; without, whatever the file does not set follows the built-in profile. ``keep="today"``: they stand
        there, and today's count until the person says otherwise (``profiles.kept_as``)."""
        made = filled(self, lock) if lock else {}
        notes = ("[share.made] holds the other settings as they were made. What you write above it wins.",) if lock else ()
        checks = derived({**made, **self.values})
        text = Shared({**self.values, **checks}, self.share).text(*notes)
        if lock and keep == "today":
            text = text.replace("\n[share]\n", '\n[share]\nkeep = "today"\n', 1)
        return text + _made_text(checks if made else {}, CHECKS) + _made_text(made)


def _is(kind: type, ok: Callable[[Any], Any]) -> Callable[[Any], bool]:
    return lambda v: isinstance(v, kind) and not (kind is int and isinstance(v, bool)) and bool(ok(v))


def _families() -> set[str]:
    from .engines import builtin_ports  # noqa: PLC0415

    return {p.family for p in builtin_ports()}


def _ref_ok(v: str) -> bool:
    m = _REF.match(v)
    return bool(m and HANDLE.match(m[1]) and SLUG.match(m[2]) and not {m[1], m[2]} & _DEVICES)  # both are folder names


def _id_ok(v: str) -> bool:
    return v == "" or _ref_ok(f"{v}@1")


def _setting_names(v: list) -> bool:
    known = {k for k, r in _flat_rules().items() if "shared" in r}
    return all(isinstance(x, str) and x in known for x in v) and len(set(v)) == len(v)


_SHARE: dict[str, tuple[bool, Callable[[Any], bool], str]] = {  # key -> (required, check, what it is)
    "format": (True, _is(int, lambda v: v == FORMAT), f"the format, {FORMAT}"),
    "id": (True, _is(str, _id_ok), "handle/name in small letters, digits and dashes, or empty"),
    "version": (True, _is(int, lambda v: 1 <= v <= 999_999), "a whole number from 1"),
    "schema": (True, _is(int, lambda v: v == SCHEMA), f"the version of the settings, {SCHEMA}"),
    "made_with": (True, _is(str, re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}[a-z0-9.-]{0,24}\Z").match), "a Rushes version"),
    "licence": (True, _is(str, lambda v: v == LICENCE), LICENCE),
    "parent": (False, _is(str, _ref_ok), "handle/name@version of the style it came from"),
    "values_sha256": (True, _is(str, re.compile(r"[0-9a-f]{64}\Z").match), "the SHA-256 of the lock file"),
    "works_best_with": (
        False,
        _is(list, lambda v: all(isinstance(x, str) and x in _families() for x in v) and len(set(v)) == len(v)),
        "names of engine families",
    ),
    "fixed": (False, _is(list, _setting_names), "names of settings a style may share, each once"),
}


def _newer(what: str, have: Any, known: int) -> None:
    if isinstance(have, int) and not isinstance(have, bool) and have > known:
        raise _refuse("newer", f"made for a newer Rushes ({what} {have})", fix="Update Rushes to use this style")


def _share_problems(table: Any) -> list[Problem]:
    if not isinstance(table, dict):
        return [Problem("share", "share", "the [share] table is missing, so this is not a shared style")]
    _newer("format", table.get("format"), FORMAT)
    _newer("settings", table.get("schema"), SCHEMA)
    out = [Problem("share", f"share.{clean(k)[:80]}", "is not part of the format") for k in table if k not in _SHARE]
    for k, (required, ok, what) in _SHARE.items():
        if k not in table:
            out += [Problem("share", f"share.{k}", f"is missing ({what})")] if required else []
        elif not ok(table[k]):
            out.append(Problem("share", f"share.{k}", f"must be {what}"))
    return out


def _shape_problems(doc: dict[str, Any], max_keys: int) -> list[Problem]:
    """Depth, number of keys, length of texts and lists, and kinds of value: without recursion, before anything else
    reads the values."""
    out: list[Problem] = []
    keys = 0
    todo: list[tuple[str, int, Any]] = [("", 0, doc)]
    while todo:
        key, depth, v = todo.pop()
        if isinstance(v, dict | list) and depth >= MAX_DEPTH and v:
            return [Problem("depth", "", f"tables are nested more than {MAX_DEPTH} deep")]
        if isinstance(v, dict):
            keys += len(v)
            if keys > max_keys:
                return [Problem("keys", "", f"holds more than {max_keys} keys")]
            todo += [(f"{key}.{k}" if key else k, depth + 1, x) for k, x in v.items()]
            if any(len(k) > MAX_STRING for k in v):
                return [Problem("string", "", f"a name is longer than {MAX_STRING} characters")]
        elif isinstance(v, list):
            if len(v) > MAX_LIST:
                out.append(Problem("list", clean(key), f"holds more than {MAX_LIST} items"))
                continue
            todo += [(key, depth + 1, x) for x in v]
        elif isinstance(v, str):
            if len(v) > MAX_STRING:
                out.append(Problem("string", clean(key), f"is longer than {MAX_STRING} characters"))
        elif not isinstance(v, bool | int | float):
            out.append(Problem("choice", clean(key), "must be a number, a switch or a text"))
        elif not _number_ok(v):
            out.append(Problem("limit", clean(key), "is not a number a setting can have"))
    return out


def _cleaned(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _cleaned(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_cleaned(x) for x in v]
    return clean(v) if isinstance(v, str) else v


def _decode(raw: bytes, parse: Callable[[str], Any], kind: str, max_keys: int = MAX_KEYS) -> dict[str, Any]:
    if len(raw) > MAX_BYTES:
        raise _refuse("size", f"larger than {MAX_BYTES // 1024} KB")
    try:
        doc = parse(raw.decode("utf-8"))
    except (ValueError, RecursionError) as e:  # broken text, broken TOML or JSON, a number of thousands of digits
        raise _refuse("syntax", f"not a valid {kind} file ({clean(str(e))[:120]})") from None
    if not isinstance(doc, dict):
        raise _refuse("syntax", f"not a valid {kind} file")
    if bad := _shape_problems(doc, max_keys):
        raise ShareError(bad)
    return _cleaned(doc)


def read(raw: bytes) -> Shared:
    """Check a shared file's bytes. Everything that is wrong is in ``ShareError.problems``."""
    if len(raw) <= MAX_BYTES and any(line.count(b".") > MAX_DOTS for line in raw.split(b"\n")):  # before it is parsed
        raise _refuse("depth", f"tables are nested more than {MAX_DEPTH} deep, or a line holds more than {MAX_DOTS} dots")
    doc = _decode(raw, tomllib.loads, "TOML")
    table = doc.pop("share", None)
    problems = _share_problems(table)
    if "extends" not in doc:
        problems.append(Problem("extends", "extends", "is missing: say which built-in profile the style builds on"))
    sifted = _sift(doc)
    problems += [Problem(x.cls, x.key, _why_not(x)) for x in sifted.left] + sifted.problems
    if problems:
        raise ShareError(problems)
    values = P.flatten(sifted.tree)
    _check_whole(values)
    return Shared(values, table)


def _why_not(x: LeftOut) -> str:
    return x.why if x.cls == "unknown" else f"does not belong in a shared style ({x.why})"


def _check_whole(values: dict[str, Any]) -> None:
    """The rules that need more than one value: the profile's own validation, over the built-in it extends. Last, the
    check every import already had (#396): programs, connections and private values."""
    from .profile_history import refusals  # noqa: PLC0415

    flat = _over_builtin(values)
    errors = P.validate(P.Profile("shared", Path("shared"), flat, dict.fromkeys(flat, "this file")))
    num = lambda k: float(flat.get(k) or 0)  # noqa: E731
    errors += [f"{a} is larger than {b}" for a, b in ORDERED if num(a) > num(b)]
    if bad := [Problem("together", "", e) for e in errors] + [Problem("private", "", r) for r in refusals(values)]:
        raise ShareError(bad)


# ------------------------------------------------------------------------------------------------ the lock
@functools.lru_cache(maxsize=1)
def _flat_rules() -> dict[str, set[str]]:
    """Each key as a profile holds it (``graphics.lower_third`` is one key) -> the classes inside it."""
    out: dict[str, set[str]] = {}
    for leaf, _node in schema_leaves():
        rule = rule_of(leaf)
        key = next((k for k in P._DICT_KEYS if leaf == k or leaf.startswith(k + ".")), leaf)
        out.setdefault(key, set()).add(rule.cls if rule else "unknown")
    return out


def _plain(v: Any) -> Any:
    """One spelling per number (1.0 and 1), so equal values have equal hashes in every language."""
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return int(v) if isinstance(v, float) and v.is_integer() else v


def effective(prof: P.Profile) -> dict[str, Any]:
    """Every shared setting of a loaded profile with its effective value, as flat keys."""
    settings = {k: v for k, v in prof.values.items() if k in _flat_rules() and k not in ("name", "description", "brand")}
    return _plain(dict(sorted(P.flatten(_sift(P.unflatten(settings), check=False).tree).items())))


def _told(own: dict[str, Any], base: str) -> dict[str, str]:
    """The lock's ``local`` part: which of ``LOCK_TELLS`` the author's own layers set (flat), over ``base``."""
    usual = _builtin_flat(P.BUILTIN, base)
    return {k: SET for k in sorted(LOCK_TELLS & own.keys()) if own[k] and own[k] != usual.get(k)}


def lock_text(shared: dict[str, Any], local: dict[str, str]) -> str:
    """The lock file. It holds settings only, so two styles with the same values have the same hash."""
    doc = {"format": FORMAT, "schema": SCHEMA, "shared": _plain(shared), "local": _plain(local)}
    return json.dumps(doc, indent=1, sort_keys=True) + "\n"


def sha256(data: str | bytes) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


@dataclass
class Lock:
    shared: dict[str, Any]
    local: dict[str, str]  # LOCK_TELLS -> "set"

    @property
    def sha256(self) -> str:
        return sha256(lock_text(self.shared, self.local))


def _no_constant(name: str) -> None:
    raise ValueError(f"{name} is not a number")


def read_lock(raw: bytes) -> Lock:
    """Check a lock file. "Keep it as it was made" writes its shared values into a profile, so they pass the same
    checks as a shared file's; the name of a setting this Rushes does not know is only reported."""
    doc = _decode(raw, functools.partial(json.loads, parse_constant=_no_constant), "lock", MAX_LOCK_KEYS)
    _newer("format", doc.get("format"), FORMAT)
    _newer("settings", doc.get("schema"), SCHEMA)
    whole = set(doc) == {"format", "schema", "shared", "local"} and doc["format"] == FORMAT and doc["schema"] == SCHEMA
    if not whole or not isinstance(doc["shared"], dict) or not isinstance(doc["local"], dict):
        raise _refuse("syntax", "not a valid lock file")
    known = _flat_rules()
    problems = []
    for part, key, v in [(p, k, x) for p in ("shared", "local") for k, x in doc[p].items()]:
        if not re.fullmatch(r"[a-z0-9_]+(\.[a-z0-9_]+)*", key):
            problems.append(Problem("unknown", clean(key)[:80], "is not the name of a setting"))
        elif key in known and part == "shared":
            sifted = _sift(P.unflatten({key: v}))
            problems += [Problem(x.cls, x.key, _why_not(x)) for x in sifted.left] + sifted.problems
        elif part == "local" and ((key in known and key not in LOCK_TELLS) or v != SET):
            problems.append(Problem("local", key, f'a lock says only "{SET}" here, and only of a few settings'))
        elif part == "shared" and key not in known and any(text_problem(x) for x in _texts(v)):
            problems.append(Problem("unknown", key, "is not a setting Rushes knows, and holds private text"))
    if problems:
        raise ShareError(problems)
    return Lock(doc["shared"], doc["local"])


def _texts(v: Any) -> Iterator[str]:
    if isinstance(v, dict):
        v = [*v, *v.values()]
    if isinstance(v, list):
        for x in v:
            yield from _texts(x)
    elif isinstance(v, str):
        yield v


def resolved(shared: Shared, lock: Lock) -> dict[str, Any]:
    """Every shared setting of a style as it was made: the lock's values, the ones equal to today's defaults too. A
    setting this Rushes no longer has is left out."""
    match_lock(shared, lock)
    known, today = _flat_rules(), _builtin_flat(P.BUILTIN, str(shared.values["extends"]).removeprefix("builtin:"))
    values = {**shared.values, **{k: copy.deepcopy(v) for k, v in lock.shared.items() if k in known}}
    for k in values.keys() - shared.values.keys():  # a card's table is one setting: keep its empty texts beside the look
        if isinstance(values[k], dict) and k not in P.MERGED_KEYS:
            values[k] = {**today.get(k, {}), **values[k]}
    for k in P.MERGED_KEYS & shared.values.keys():  # an empty entry removes a built-in's: the lock cannot say that
        values[k] = {**shared.values[k], **values[k]}
    _check_whole(values)
    return values


def filled(shared: Shared, lock: Lock) -> dict[str, Any]:
    """What the lock says beyond the author's file, as flat keys: every setting the author left alone, a table whose
    entries merge as a whole, and the number of a value the file takes from the platform."""
    resolved(shared, lock)  # refuses a lock that does not belong here
    left = lambda k: k not in shared.values or k in P.MERGED_KEYS or shared.values[k] == "platform"  # noqa: E731
    return {k: v for k, v in lock.shared.items() if k in _flat_rules() and left(k)}


def _made_text(made: dict[str, Any], table: str = MADE) -> str:
    from .profile_history import _toml_scalar  # noqa: PLC0415

    rows = [f"{json.dumps(k)} = {_toml_scalar(v)}" for k, v in sorted(made.items())]
    return "\n".join(["", f"[share.{table}]", *rows, ""]) if made else ""


def _made(table: Any) -> dict[str, Any]:
    """The ``MADE`` table of an installed style, held to the rules of a shared file: it is no way around them."""
    try:
        if not isinstance(table, dict):
            raise _refuse("syntax", "must be a table")
        sifted = _sift(P.unflatten(table))
        if problems := [Problem(x.cls, x.key, _why_not(x)) for x in sifted.left] + sifted.problems:
            raise ShareError(problems)
    except ShareError as e:
        raise P.ProfileError(f"[share.{MADE}] was changed: {e.message} (import the style again)") from None
    return dict(table)


def parted(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """A profile file's nested values in two parts: what its author or its owner wrote, and what a lock filled in (flat).
    A file from before ``MADE`` has both in one: there, a value the built-in has too counts as filled in."""
    table = data.get("share")
    if not isinstance(table, dict):
        return data, {}
    if MADE in table:
        return data, _made(table[MADE])
    base = str(data.get("extends")).removeprefix("builtin:")
    if "values_sha256" not in table or base not in _builtin_names():
        return data, {}
    flat, shareable = P.flatten(data), {k for k, c in _flat_rules().items() if "shared" in c}
    if 2 * len(shareable & flat.keys()) < len(shareable):  # nobody writes that many by hand
        return data, {}
    usual = _builtin_flat(P.BUILTIN, base)
    same = lambda k: usual.get(k) in ("platform", flat[k]) or _plain(flat[k]) == _plain(usual.get(k))  # noqa: E731
    made = {k: flat[k] for k in shareable & flat.keys() if k != "description" and same(k)}
    now, all_of_it = derived({k: v for k, v in flat.items() if k not in made}), _over_builtin(flat)
    for c in COUPLED:  # the check was written for the built-in's own pauses too
        longest = round(max(float(all_of_it[k]) for k in c.settings) + c.margin, 3)
        if c.check not in now and flat.get(c.check) == min(c.cap, max(float(usual[c.check]), longest)):
            flat.pop(c.check)
    look = P.flatten(_sift(P.unflatten(made), check=False).tree)  # a card's texts are not part of a style
    return P.unflatten({k: v for k, v in flat.items() if k not in made}), look


def as_today(data: dict[str, Any], made: dict[str, Any]) -> dict[str, Any]:
    """A profile's nested values without what its lock filled in (``made``): the checks that followed from both together now
    follow from the rest (``COUPLED``). One the person changed stays."""
    if not made or str(data.get("extends")).removeprefix("builtin:") not in _builtin_names():
        return data
    flat = P.flatten(data)
    own = {k: v for k, v in flat.items() if k not in {c.check for c in COUPLED}}
    table = data.get("share")
    then = table.get(CHECKS) if isinstance(table, dict) else None
    if not isinstance(then, dict):  # a file from before CHECKS
        all_of_it = _over_builtin({**made, **own, "extends": data["extends"]})
        then = {c.check: min(c.cap, round(max(float(all_of_it[k]) for k in c.settings) + c.margin, 3)) for c in COUPLED}
        if not any(flat.get(k) == v for k, v in then.items()):
            then = derived({**made, **own})
    now = derived(own)
    out = copy.deepcopy(data)
    for key in [c.check for c in COUPLED if c.check in then and flat.get(c.check) == then[c.check]]:
        table, name = key.split(".")
        out[table].pop(name)
        if key in now:
            out[table][name] = now[key]
    return out


@dataclass
class LockCheck:
    """What differs between the day a style was made and today."""

    changed: list[tuple[str, Any, Any]]  # shared settings the installed Rushes changed: (key, as it was made, today)
    local: list[str]  # settings the author had set that a style cannot carry
    added: list[str]  # shared settings that did not exist yet: they have today's value
    gone: list[str]  # settings this Rushes no longer has: they cannot be kept


def check_lock(prof: P.Profile, lock: Lock) -> LockCheck:
    """Compare a style, loaded with the installed Rushes and without its lock, with that lock."""
    now, known = effective(prof), _flat_rules()
    made = {k: _plain(v) for k, v in sorted(lock.shared.items()) if k in known}
    return LockCheck(
        changed=[(k, v, now.get(k)) for k, v in made.items() if v != now.get(k)],
        local=sorted(k for k in lock.local if k in known),
        added=sorted(now.keys() - lock.shared.keys()),
        gone=sorted((lock.shared.keys() | lock.local.keys()) - known.keys()),
    )


def since_made(name: str, paths: list[str] | None = None) -> list[tuple[str, Any, Any]]:
    """What the installed Rushes changed under a profile that builds on a shared style or holds an imported one, whichever
    of the two the person chose: ``(key, as it was made, today)``. Empty for every other profile."""
    then = P.load(name, paths, validate_it=False, keep="made")
    if not then.made:
        return []
    builtin = P.BUILTIN.resolve()
    usual = _usual(builtin, next(f.stem for f in then.chain if f.resolve().parent == builtin))
    same = then.get("platforms") == usual.get("platforms") and all(then.get(k) == usual.get(k) for k in then.made)
    return [] if same else P.diff(then, P.load(name, paths, validate_it=False, keep="today"))


@functools.lru_cache(maxsize=16)
def _usual(_builtin: Path, base: str) -> dict[str, Any]:
    """A built-in profile's own values, only to see quickly that a style's lock says the same."""
    return P.load(f"builtin:{base}", validate_it=False).values


def load_text(text: str) -> P.Profile:
    """Load a shared style's text as any profile is loaded, without installing it."""
    with tempfile.TemporaryDirectory(prefix="rushes-share-") as d:
        f = Path(d) / "shared.toml"
        f.write_text(text, encoding="utf-8")
        return P.load(str(f))


# ------------------------------------------------------------------------------------------------ export
@dataclass
class Export:
    slug: str
    shared: Shared
    lock: str
    left_out: list[LeftOut]

    @property
    def lock_name(self) -> str:
        return lock_name(self.slug, self.shared.share["version"])


def lock_name(slug: str, version: int) -> str:
    return f"{slug}@{version}.lock.json"


def slug_of(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower())
    return slug[:60].strip("-") or "style"


_BEST_WITH: dict[str, Callable[[dict[str, Any]], bool]] = {  # engine family -> when the look needs it
    "matte": lambda v: bool(
        v.get("matte.enabled")
        or v.get("bokeh.enabled")
        or (v.get("camoverlay.enabled") and v.get("camoverlay.style") == "cutout")
    ),
}


def export(prof: P.Profile, *, names: tuple[str, ...] | None = None) -> Export:
    """The shared file and the lock of a person's own profile, and what stays on this computer. A value that may be
    shared but is wrong or private (a limit, a web address in the description) stops the export and names the key."""
    from . import __version__  # noqa: PLC0415

    builtin = P.BUILTIN.resolve()
    own = [Path(f) for f in prof.chain if builtin not in Path(f).resolve().parents]
    if not own:
        raise RushesError("usage", f"{prof.name} is a built-in profile", fix="export your own profile (rushes profile new)")
    base = next(Path(f) for f in prof.chain if builtin in Path(f).resolve().parents)
    flat: dict[str, Any] = {}
    made: dict[str, Any] = {}  # what the lock of a style below filled in: it goes into the new lock, not into the file
    parent = ""
    today = P.kept_as(prof.chain) == "today"
    for f in reversed(own):
        data, kept = parted(P._read(f))
        kept = {} if today else kept
        flat = {k: v for k, v in flat.items() if k not in kept}
        made = {k: v for k, v in made.items() if k in P.MERGED_KEYS or k not in P.flatten(data)} | kept
        table = data.get("share")
        parent = _made_from(f, table if isinstance(table, dict) else {}) or parent
        P._layer(flat, {}, data, str(f))  # tables keyed by entry merge
    flat |= {
        k: v for k, v in prof.values.items() if k.startswith("brand_values.") and k not in prof.made
    }  # read from the brand file
    flat = {k: v for k, v in flat.items() if k not in P.DEPRECATED_THUMBNAIL_KEYS}
    doc = _cleaned(P.unflatten(flat | {"extends": f"builtin:{base.stem}"}))
    sifted = _sift(doc)
    names = local_names() if names is None else names
    problems = sifted.problems + [
        Problem(bad[0], key, bad[1])
        for key in ("description", "brand_values.font", "thumbnails.poster.font")
        if (bad := sent_problem(str(_at(sifted.tree, key) or ""), names)) and not any(p.key == key for p in sifted.problems)
    ]
    if problems:
        raise ShareError(problems, fix="change those values in your profile, then export again")
    values = P.flatten(sifted.tree)
    shared = Shared(values, {})
    lock = lock_text(effective(load_text(shared.text() + _made_text(made))), _told(P.flatten(sifted.own), base.stem))
    locked = P._locked(dict.fromkeys(k for k, c in _flat_rules().items() if "shared" in c), prof.get("locks") or [])
    needs = sorted(f for f, when in _BEST_WITH.items() if when(_over_builtin(values)))
    shared.share = {
        "format": FORMAT,
        "id": "",
        "version": 1,
        "schema": SCHEMA,
        "made_with": __version__.partition("+")[0],  # what follows describes one checkout
        "licence": LICENCE,
        "values_sha256": sha256(lock),
        **({"parent": parent} if parent else {}),
        **({"works_best_with": needs} if needs else {}),
        **({"fixed": locked[:MAX_LIST]} if locked else {}),
    }
    checked = read(shared.text().encode())  # exactly what the other side will check
    return Export(slug_of(prof.name), checked, lock, _left(sifted, doc, base.stem))


def _left(sifted: _Sifted, doc: dict[str, Any], base: str) -> list[LeftOut]:
    """What a style of ``doc`` does not hold, without the local settings that are empty there and in the built-in."""
    usual = P.unflatten(_builtin_flat(P.BUILTIN, base))
    same = lambda x: x.cls == "local" and not (v := _at(doc, x.key)) and v == _at(usual, x.key)  # noqa: E731
    return sorted(x for x in sifted.left if x.key != "share" and not same(x))


def yours(data: dict[str, Any]) -> list[LeftOut]:
    """The settings of a profile's own file that no shared style can bring back when it replaces that file."""
    skip = {"name", "provenance", *(c.check for c in COUPLED)}
    return [x for x in _left(_sift(data, check=False), data, "base") if x.key not in skip]


def _at(tree: dict[str, Any], key: str) -> Any:
    for part in key.split("."):
        tree = tree.get(part, {}) if isinstance(tree, dict) else {}
    return tree


def _made_from(file: Path, table: dict[str, Any]) -> str:
    """``handle/name@version`` of the shared style a layer is or came from."""
    ref = P.hub_ref(file) or (f"{table.get('id')}@{table.get('version')}" if table.get("id") else table.get("parent"))
    return ref if isinstance(ref, str) and _ref_ok(ref) else ""


# ------------------------------------------------------------------------------------------------ hub: styles on this computer
def split_hub(name: str) -> tuple[str, str, int]:
    """``"hub:example/quick-cuts@4"`` -> ``("example", "quick-cuts", 4)``."""
    ref = name.removeprefix(P.HUB)
    if not _ref_ok(ref):
        at = "" if "@" in ref else " (a version is needed, so that a run never changes by itself)"
        raise P.ProfileError(f"'{clean(name)[:80]}' is not a shared style: write hub:handle/name@version{at}")
    handle, slug, version = _REF.match(ref).groups()  # type: ignore[union-attr]
    return handle, slug, int(version)


def hub_file(name: str) -> Path:
    handle, slug, version = split_hub(name)
    return P.hub_dir() / handle / slug / f"{version}.toml"


def checked(raw: bytes, name: str, lock: bytes) -> tuple[Shared, Lock]:
    """One version of a shared style and its lock, by every rule, and really the one ``name`` says. Writes nothing."""
    handle, slug, version = split_hub(name)
    shared, made = read(raw), read_lock(lock)
    if (shared.share["id"], shared.share["version"]) != (f"{handle}/{slug}", version):
        raise _refuse("share", f"is another style than {handle}/{slug}@{version}", "share.id")
    match_lock(shared, made)
    resolved(shared, made)
    return shared, made


def store(raw: bytes, name: str, lock: bytes) -> Path:
    """Put one version of a shared style, and its lock, into this computer's own folder: checked, rewritten from its
    values, read-only, with its hash beside it. A version never changes: other values under the same number are refused."""
    from .cache import atomic_write  # noqa: PLC0415

    handle, slug, version = split_hub(name)
    shared, made = checked(raw, name, lock)
    dest = hub_file(name)
    body = shared.text().encode()
    files = {
        dest: body,
        dest.with_suffix(".lock.json"): lock_text(made.shared, made.local).encode(),
        dest.with_suffix(".sha256"): f"{sha256(body)}\n".encode(),
    }
    here = dest.read_bytes() if dest.is_file() else body  # read once: another program may be repairing it
    if here != body and _is_whole(here, dest):  # a damaged one is no version: it is replaced
        raise _refuse("share", f"{handle}/{slug}@{version} is already here with other values", "share.version")
    dest.parent.mkdir(parents=True, exist_ok=True)
    for f, content in reversed(files.items()):  # the style itself last: it is there only when it is complete
        if f.exists():
            if f.read_bytes() == content:
                continue
            os.chmod(f, 0o644)  # a damaged file beside the style: Windows does not replace a read-only one
        with atomic_write(f) as tmp:
            Path(tmp).write_bytes(content)  # the bytes that were hashed: no line ending of this system
        os.chmod(f, 0o444)
    return dest


def _is_whole(here: bytes, dest: Path) -> bool:
    """Whether the bytes of a stored style are the ones that were written there."""
    try:
        return sha256(here) == dest.with_suffix(".sha256").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return False


def match_lock(shared: Shared, lock: Lock) -> None:
    """Refuse a lock that is not this very version's, or that says other values than the file a person can read."""
    if lock.sha256 != shared.share["values_sha256"]:
        raise _refuse("lock", "the lock file belongs to another version of this style", "share.values_sha256")
    for key, v in shared.values.items():
        if key in ("extends", "description") or v == "platform":  # the lock has the platform's number
            continue
        made = lock.shared.get(key)
        if key in P.MERGED_KEYS and isinstance(made, dict):
            made = {k: made.get(k, {}) for k in v}
        if made != v:
            raise _refuse("lock", "the lock file says another value than the style", key)


@functools.lru_cache(maxsize=256)
def _read_once(raw: bytes, _builtin: Path) -> Shared:
    return read(raw)


@functools.lru_cache(maxsize=256)
def _filled_once(raw: bytes, lock: bytes, builtin: Path) -> dict[str, Any]:
    return filled(_read_once(raw, builtin), read_lock(lock))


def _file_bytes(file: Path) -> bytes:
    with file.open("rb") as h:
        return h.read(MAX_BYTES + 1)  # one byte more than allowed is enough to refuse it


def unpacked(file: Path) -> dict[str, Any]:
    """The nested values of a shared file that is used where it lies (``--profile x.rushes-profile.toml``): the rules
    hold without an import too."""
    try:
        shared = read(_file_bytes(file))
    except OSError as e:
        raise P.ProfileError(f"{file} cannot be read ({e.strerror})") from e
    except ShareError as e:
        raise P.ProfileError(
            f"{file} is not a valid shared style: {e.message} (a profile of your own has a name that ends in .toml alone)"
        ) from e
    return {**P.unflatten(shared.values), "share": shared.share}


def _fetch_again(said: str) -> P.ProfileError:
    e = P.ProfileError(said)
    e.fix = P.FETCH_AGAIN
    return e


def stored(file: Path) -> dict[str, Any]:
    """The nested values of a style in the ``hub`` folder as it was made (``resolved``), checked by hash and by the rules
    on every load. What the lock filled in is in ``share.made``."""
    ref = P.hub_ref(file)
    try:
        raw = _file_bytes(file)
        want = file.with_suffix(".sha256").read_text(encoding="utf-8").strip()
        if len(raw) <= MAX_BYTES and sha256(raw) != want:
            raise _fetch_again(f"{ref} was changed on this computer")
        shared = _read_once(raw, P.BUILTIN)
        made = _filled_once(raw, _file_bytes(file.with_suffix(".lock.json")), P.BUILTIN)
    except (OSError, UnicodeDecodeError) as e:
        raise _fetch_again(f"{ref} cannot be read ({e.strerror if isinstance(e, OSError) else 'damaged'})") from e
    except ShareError as e:
        raise _fetch_again(f"{ref} is not a valid shared style: {e.message}") from e
    return copy.deepcopy({**P.unflatten(shared.values), "share": {**shared.share, MADE: made}})
