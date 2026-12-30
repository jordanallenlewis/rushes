"""A reason to draw on one part, a reversible answer, and what an approval fixes.

Invariants:
- A request comes from the maker. The spoken words can supply facts and timing only. Test: tests/test_storyboard_plugins.py::test_no_request_or_no_evidence
- Only a local, tested copy can be accepted. Test: tests/test_storyboard_plugins.py::test_install_does_not_accept
- Only the offered data can become a pin. Test: tests/test_storyboard_plugins.py::test_approval_and_pins
- One request for 3D offers one example, without inventing a real object's layer order. Test: tests/test_storyboard_plugins.py::test_three_layers
- Scene styles require the maker's direction and the right job. Test: tests/test_storyboard_plugins.py::test_scene_templates
- With automatic graphics off, existing projects can still request 3D. Test: tests/test_storyboard_plugins.py::test_direct_request
- New projects respect Setup's choices even with automatic graphics on. Test: tests/test_storyboard_plugins.py::test_setup_suggestions
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

from .. import plugin_catalogue, plugin_inventory, plugin_preferences, profiles, templates
from ..broll import norm
from ..contract import RushesError
from ..decision_id import digest
from ..templates.lint import brand_colors
from . import edits

_IDS = tuple(f"graphics/{name}" for name in plugin_catalogue.JOBS)
_ORIGINAL = (None, "speaker", "filmed", "scene")
_PLAIN = re.compile(
    r"\b(?:(?:only|just) (?:simple |straight )?cuts|(?:simple |straight )?cuts only|"
    r"(?:no|without|avoid|skip) (?:any )?(?:effects|motion|animations?|animated titles?|plugins|graphics)|minimal motion)\b",
    re.I,
)
_PHRASE = re.compile(
    r"""\b(?:show|display|highlight|emphasize|animate|write|put)\s+(?:the (?:words?|phrase)\s+)?"""
    r"""(?:["“‘']([^"”]{1,36}?)["”’'](?!\w)|(the total))[^.!?;]{0,50}\b"""
    r"""(?:(?:as|when) (?:I|we|they|the speaker) (?:say|speak)|as (?:it|they) (?:is|are) (?:said|spoken)|word by word|in time)\b""",
    re.I,
)
_TITLE = re.compile(
    r"\b(?:(?:opening|intro|title) (?:card|screen)|opening title|title waves)(?: with waves)?"
    r"""\s*(?:[:\-]|saying|reading|with)?\s*["“‘']([^"”]{1,40}?)["”’'](?!\w)""",
    re.I,
)
_COPY = re.compile(r"""["“][^"”]*["”]|(?<!\w)['‘].*?['’](?!\w)""")
_NO = re.compile(r"\b(no|never|don['’]t|not|avoid|skip|without)\b[^.!?;]*$", re.I)
_THREE_D = re.compile(r"\b(?:3[ -]?d|three[ -]dimensional)\b(?![ -](?:print\w*|scan\w*|glasses)\b)", re.I)
_ORBIT = re.compile(r"\b(?:orbits?|orbiting|orbital|orrery)\b", re.I)
_WAVES = re.compile(r"\b(?:title waves|waves? of light|(?:with|over|on|use|add) (?:moving |light )?waves)\b", re.I)
_NIGHT = re.compile(r"\b(?:night (?:landscape|sky|scene)|moonlit|aurora|northern lights)\b", re.I)
_DRAW = re.compile(
    r"\b(?:add|use|show|include|draw|make|wants?|needs?|animate|render|create|like|asked for|request(?:ed)?|please)\b[^.!?;]*$",
    re.I,
)
_ORDER = re.compile(r"\b(?:layer order|front to back)\s*[:=]?\s*([123])[,\s-]*([123])[,\s-]*([123])\b(?![,\s-]*\d)", re.I)
_META = ("id", "name", "version", "licence", "adapter")
_REQUEST = (
    "t",
    "anchors",
    "params",
    "duration",
    "kind",
    "template",
    "template_sha256",
    "computer",
    "references",
    "reference_state",
)
_FROZEN = (*_META, *_REQUEST, "job", "purpose", "input_sha256", "reason", "alternative")
_LIVE = ("description", "files_sha256", "ready", "installable", "download_bytes")


def _phrases(notes: str) -> list[list[str]]:
    out = []
    for match in _PHRASE.finditer(notes):
        if _NO.search(notes[: match.start()]):
            continue
        if match[2]:
            out.append([])  # a total needs a spoken number, below
        elif 1 <= len(tokens := match[1].split()) <= 5 and all(map(norm, tokens)):
            out.append(list(map(norm, tokens)))
    return out


def _spoken(words: list[list], wanted: list[list[str]]) -> list[list]:
    heard = [norm(w[0]) for w in words]
    for phrase in wanted:
        for i in range(len(words)):
            if phrase and heard[i : i + len(phrase)] == phrase:
                return words[i : i + len(phrase)]
            if not phrase and heard[i] == "total":
                pos = i + 1
                if pos < len(words) and heard[pos] in ("is", "was", "of"):
                    pos += 1
                if pos < len(words) and re.fullmatch(r"[$£€]?\d+(?:[,.]\d+)*%?[.,!?]?", words[pos][0]):
                    return [words[pos]]
    return []


def _asked(pattern: re.Pattern, notes: str) -> bool:
    return any(not _NO.search(notes[: m.start()]) for m in pattern.finditer(notes))


def _scene_request(notes: str) -> str | None:
    """A topic elsewhere in the brief must not change the scene being requested."""
    for clause in re.split(r"[.!?;]", _COPY.sub("", notes)):
        for pattern in (_THREE_D, _ORBIT):
            for match in pattern.finditer(clause):
                before = clause[: match.start()]
                if _NO.search(before):
                    continue
                if (
                    _DRAW.search(before)
                    or re.fullmatch(r"\s*(?:an?\s+)?", before, re.I)
                    or (pattern is _THREE_D and re.search(r"\bin\s+$", before, re.I))
                ):
                    return "orbit" if _asked(_ORBIT, clause) else "layers"
    return None


def _scene(notes: str, beats: list[dict], entries: dict) -> tuple[str, str] | None:
    """Choose one place for the example. Words in the recording can locate it, never ask for it."""
    scene = _scene_request(notes)
    if not scene:
        return None
    orbit = scene == "orbit"
    if any(_NO.search(notes[: m.start()]) for m in re.finditer(r"\bBloodshot\b", notes, re.I)):
        return None
    if re.search(r"\b(?:one|single|two|four|five|six|seven|eight|nine|ten|(?!3\b)\d+)[ -]layers?\b", notes, re.I):
        return None
    order = "123"  # the reviewed example's colours, never a claim about a particular filter
    if re.search(r"\b(?:layer order|front to back)\b", notes, re.I):
        if not (match := _ORDER.search(notes)) or len(set(match.groups())) != 3:
            return None
        order = "".join(match.groups())
    candidates = [
        b
        for b in beats
        if not b["cards"]
        and (b.get("seen") or {}).get("kind") in _ORIGINAL
        and b["plays"]["s"] >= 1
        and entries.get(f"beats/{b['id']}/keep", {}).get("keep", True)
    ]
    if not candidates:
        return None
    topic = r"\b(?:orbit\w*|planets?|satellites?|moons?)\b" if orbit else r"\b(?:layers?|filters?)\b"
    at = next((b for b in candidates if re.search(topic, b["heard"]["text"], re.I)), candidates[0])
    return at["id"], "orbit" if orbit else order


def _request(
    beat: dict,
    words: list[list],
    wanted: list[list[str]],
    prof: Any,
    opening: str,
    *,
    scene: str = "",
    waves: bool = False,
    night: bool = False,
) -> tuple[str, dict] | None:
    """Match the most specific request with evidence. Never infer permission from the take."""
    if (beat.get("seen") or {}).get("kind") not in _ORIGINAL:
        return None  # the viewer needs to see this picture
    style = prof.get("graphics.type") or {}
    card = next((c for c in beat["cards"] if c["kind"] == "title-card"), None)
    if opening and (card or not beat["cards"]):
        # Use the maker's wording for this take even when the taste supplied a default title.
        card = {"text": opening}
    if card:
        title = prof.get("graphics.title_card") or {}
        if title.get("template") not in (None, "", "title-card/clean", "title-card/waves"):
            return None
        params: dict[str, Any] = {"title": card["text"], "subtitle": card.get("sub") or ""}
        duration = min(float(title.get("hold") or 2.5), beat["plays"]["s"], 8.0)
        if duration < max(2.0, len(" ".join(params.values()).split()) / 3):
            return None
        eid, t, anchors = "graphics/cinetic", beat["at"]["t0"], []
        purpose = "Introduce the subject"
        job = "kinetic-text"
        reason = "Cinetic can open with the title you asked for so viewers know what the video covers."
        if waves or title.get("template") == "title-card/waves":
            job = "title-waves"
            reason = "Cinetic can open with your title between moving waves of light."
    elif scene == "orbit":
        eid, t, anchors = "graphics/bloodshot", beat["at"]["t0"], []
        job = "3d-orbit"
        duration = min(5.0, beat["plays"]["s"])
        params = {}
        purpose = "Show an orbit in 3D"
        reason = "Bloodshot can show rings and satellites orbiting a planet in 3D."
    elif scene:
        eid, t, anchors = "graphics/bloodshot", beat["at"]["t0"], []
        duration = min(3.0, beat["plays"]["s"])
        job = "3d-scene"
        params = {"order": scene, "spacing": 0.45}
        purpose = "Show how three layers fit together"
        reason = "You asked for 3D, so Bloodshot can show three example layers coming apart."
    elif not beat["cards"] and wanted and style.get("entrance", "words") == "words" and style.get("where", "off") == "off":
        if prof.get("graphics.style") not in (None, "", "clean"):
            return None
        anchors = _spoken(words, wanted)
        if not anchors:
            return None
        eid, t = "graphics/hyperframes", anchors[0][1]
        end = min([beat["at"]["t1"], *(a for a, _ in beat["heard"]["trims"] if a > t)])
        duration = edits.r3(min(anchors[-1][2] + 1.0, end) - t)
        if duration < 0.5 or anchors[-1][2] > end:
            return None
        accent = str(style.get("accent", "none"))
        params = {
            "title": " ".join(w[0] for w in anchors).strip(" .,!?:;"),
            "entrance": "words",
            "onsets": ",".join(str(edits.r3(w[1] - t)) for w in anchors),
            "accent": accent if accent.isdecimal() and int(accent) < len(anchors) else "",
        }
        purpose = "Emphasize the spoken words"
        job = "timed-phrase"
        reason = "HyperFrames can show the words as you say them so viewers can follow the point you singled out."
        if night:
            job = "night-landscape"
            reason = "HyperFrames can show each word as you say it over a moonlit landscape."
    else:
        return None
    if prof.get("graphics.engine") not in (None, "", "auto", eid, eid.split("/")[-1]):
        return None
    brand = {"accent": prof.get("brand_values.accent_color"), "card": prof.get("brand_values.card_color")}
    if any(brand.values()):
        template = plugin_catalogue.JOBS[eid.split("/")[1]][job]
        if colors := brand_colors(templates.resolve(template), brand, beat["id"], template, lambda _line: None):
            params["colors"] = colors
    return eid, {
        "job": job,
        "params": params,
        "duration": duration,
        "t": t,
        "anchors": anchors,
        "purpose": purpose,
        "reason": reason,
    }


def _hidden(entries: dict, beat: str, eid: str) -> bool:
    if plugin_preferences.preference(eid)["hidden"]:
        return True
    return any(
        k.startswith("beats/")
        and k.endswith("/plugin")
        and v["id"] == eid
        and (v["decision"] == "video" or (v["decision"] == "scene" and k == f"beats/{beat}/plugin"))
        for k, v in entries.items()
    )


def _input(row: dict) -> str:
    return digest({k: row[k] for k in _REQUEST})


def _valid(row: dict, spec: dict) -> bool:
    from ..engines.graphics import GraphicsReq  # noqa: PLC0415

    job = row.get("job")
    if not isinstance(job, str) or job not in spec["jobs"]:
        return False
    template = spec["jobs"][job]["template"]
    if any(row.get(k) != spec[k] for k in _META) or (
        row.get("kind") != template.split("/")[0]
        or row.get("template") != template
        or row.get("template_sha256") != spec["templates"][template]
        or row.get("computer") != "local"
        or row.get("references") != []
        or row.get("reference_state") not in ("none fit", "switched off")
    ):
        return False
    try:
        params = row["params"]
        if not isinstance(params, dict):
            return False
        if spec["id"] == "graphics/bloodshot":
            if job == "3d-scene" and not {"order", "spacing"} <= params.keys():
                return False
        else:
            text = " ".join(params.get(k, "") for k in ("title", "subtitle", "next_word", "last_word"))
            if not params["title"].strip() or any(
                (c.isalpha() and "LATIN" not in unicodedata.name(c, "")) or unicodedata.category(c) in ("Cc", "So") for c in text
            ):
                return False
        if params.keys() - (spec["jobs"][job]["params"].keys() | {"colors"}):
            return False
        req = GraphicsReq(templates.resolve(template), params, row["duration"], 30, 640, 144)
        plugin_catalogue.check_request(plugin_catalogue.manifest(spec["id"]), req)
        hold = templates.load_spec(req.template)["hold"]
        if not hold["min"] <= req.duration <= hold["max"]:
            return False
        if row["kind"] == "phrase-card":
            anchors = row["anchors"]
            if not 1 <= len(anchors) <= 5 or row["t"] != anchors[0][1]:
                return False
            if params["title"] != " ".join(w[0] for w in anchors).strip(" .,!?:;") or params["onsets"] != ",".join(
                str(edits.r3(w[1] - row["t"])) for w in anchors
            ):
                return False
        elif row["anchors"]:
            return False
        return row["input_sha256"] == _input(row)
    except (RushesError, KeyError, IndexError, TypeError, ValueError):
        return False


def suggest(
    doc: dict, look: dict, prof: Any, about: str, entries: dict, work: Path, suggestions: list[str] | None = None
) -> dict:
    """At most one suggestion per kept part. Each job has one reviewed template."""
    notes = f"{prof.get('style.notes') or ''}. {about}"
    for beat in doc["beats"]:
        beat.pop("plugin_offer", None)
        beat.pop("plugin_request", None)
        beat["plugin_reason"] = "The recording already shows what the viewer needs."
    graphics = prof.get("graphics.enabled")
    # An empty Setup selection is an explicit opt-out. Older projects have no snapshot.
    if isinstance(suggestions, list):
        locked_off = not graphics and profiles._locked(["graphics.enabled"], prof.get("locks") or [])
        selected = () if locked_off else tuple(suggestions)
    elif graphics:
        selected = _IDS
    else:
        selected = ("graphics/bloodshot",) if _THREE_D.search(about) else ()
    if "graphics" in (prof.get("stages.skip") or []) or _PLAIN.search(notes) or not selected:
        for beat in doc["beats"]:
            beat["plugin_reason"] = "This edit calls for simple cuts or has graphics switched off."
        return doc
    directions = notes if graphics else about
    requests = {}
    if "graphics/cinetic" in selected or "graphics/hyperframes" in selected:
        wanted = _phrases(directions)
        # Quoted copy is content, not an instruction to cover the recording with a scene.
        style = _COPY.sub("", directions)
        waves, night = _asked(_WAVES, style), _asked(_NIGHT, style)
        # Only a title supplied for this recording can stand in for a missing card.
        opening = next((m[1] for m in _TITLE.finditer(about) if not _NO.search(about[: m.start()])), "")
        said = edits.words_of(doc, {f["name"]: f.get("words") or [] for f in look["files"]}) if wanted else {}
        for index, b in enumerate(doc["beats"]):
            if not graphics and b["cards"] and (index or not opening):
                continue
            key = b["id"]
            words = [w for w in said.get(key, {}).get("words", []) if not edits.taken_out(w[1], w[2], b["heard"]["trims"])]
            pair = _request(b, words, wanted, prof, "" if index else opening, waves=waves, night=night)
            if pair and pair[0] in selected:
                requests[key] = pair
    # A 3D example has flexible timing. Never displace a title or words requested at a specific time.
    # With automatic graphics off, the maker can still ask for this one scene in the brief.
    scene = None
    if "graphics/bloodshot" in selected:
        scene = _scene(directions, [b for b in doc["beats"] if b["id"] not in requests], entries)
    available = {}
    for b in doc["beats"]:
        key = b["id"]
        pair = requests.get(key)
        if scene and key == scene[0]:
            pair = _request(b, [], [], prof, "", scene=scene[1])
        if not pair:
            continue
        eid, request = pair
        if eid not in available:
            available[eid] = plugin_inventory.status(eid, work=work)
        spec = available[eid]
        job = request["job"]
        template = spec["jobs"][job]["template"]
        offer = {
            **{k: spec[k] for k in _META},
            **request,
            "kind": template.split("/")[0],
            "template": template,
            "template_sha256": spec["templates"][template],
            "computer": "local",
            "alternative": spec["jobs"][job]["alternative"],
            "references": [],
            "reference_state": "none fit",
            "estimate": "No estimate yet",
            "estimate_source": None,
            "preview_id": None,
        }
        offer["input_sha256"] = _input(offer)
        if not _valid(offer, spec):
            b["plugin_reason"] = "The details or timing do not fit this template."
        elif (spec["ready"] or spec["installable"]) and not _hidden(entries, key, eid):
            b["plugin_offer"] = _live(offer, spec)
            del b["plugin_reason"]
        else:
            # Keep the original request so Undo, Reset or freeing disk space can restore the choice.
            # Nothing about private preferences is stored here.
            b["plugin_request"] = offer
            b["plugin_reason"] = spec["reason"] or "Keep the recording."
    return doc


def _live(offer: dict, spec: dict) -> dict:
    return {**offer, **{k: spec[k] for k in _LIVE}, "candidates": [spec["id"]]}


def visible(doc: dict, entries: dict, work: Path) -> dict[str, dict]:
    """Recheck installation and choices without changing a proposal or an approval."""
    seen, out = {}, {}
    for beat in doc["beats"]:
        key, offer = beat["id"], beat.get("plugin_offer") or beat.get("plugin_request")
        if not offer or offer.get("id") not in _IDS or not entries.get(f"beats/{key}/keep", {}).get("keep", True):
            continue
        eid = offer["id"]
        selected = entries.get(f"beats/{key}/plugin") or {}
        using = selected.get("decision") == "use" and selected["id"] == eid
        start = entries.get(f"beats/{key}/start", {}).get("t0", beat["at"]["t0"])
        end = entries.get(f"beats/{key}/end", {}).get("t1", beat["at"]["t1"])
        if not using and (
            _hidden(entries, key, eid)
            or (beat.get("seen") or {}).get("kind") not in _ORIGINAL
            or not start <= offer["t"] < end
            or offer["t"] + offer["duration"] > end + 0.02
        ):
            continue
        if using:
            spec = plugin_inventory.for_choice(offer, work)
        else:
            if eid not in seen:
                seen[eid] = plugin_inventory.status(eid, work=work)
            spec = seen[eid]
        if _valid(offer, spec) and (using or spec["ready"] or spec["installable"]):
            out[key] = _live(offer, spec) | {"accepted": bool(chosen(beat, entries))}
    return out


def valid_decision(value: object, *, logged: bool = True) -> bool:
    if not isinstance(value, dict) or value.get("id") not in _IDS:
        return False
    if value.get("decision") not in ("use", "scene", "video", "always") or value.get("fallback", "stop") not in (
        "recording",
        "stop",
    ):
        return False
    extra = value.keys() - {"id", "decision", "fallback"}
    return not extra or (
        logged
        and value["decision"] == "use"
        and extra == {"files_sha256", "offer_sha256"}
        and all(isinstance(value[k], str) and re.fullmatch(r"[0-9a-f]{64}", value[k]) for k in extra)
    )


def _hash(offer: dict) -> str:
    return digest({k: offer[k] for k in _FROZEN})


def stamp(doc: dict, entries: dict, operation: dict, work: Path) -> None:
    """Fill hashes from our own inventory. No edit may supply a renderer, parameters or hashes."""
    live = None
    for change in operation.get("set", []):
        if not isinstance(change, dict) or not isinstance(change.get("entry"), str):
            continue  # edit_log will reject the malformed operation
        path = change["entry"].split("/")
        value = change.get("to")
        if len(path) != 3 or path[0] != "beats" or path[2] != "plugin" or value is None:
            continue
        if live is None:
            live = visible(doc, entries, work)
        offer = live.get(path[1])
        if not valid_decision(value, logged=False) or not offer or value["id"] != offer["id"]:
            raise RushesError("usage", "That plugin is not offered here.", fix="Look at the latest storyboard.")
        if value["decision"] == "use":
            if not offer["ready"]:
                raise RushesError("usage", "Install and test the plugin before choosing it.")
            change["to"] = value | {"files_sha256": offer["files_sha256"], "offer_sha256": _hash(offer)}


def chosen(beat: dict, entries: dict) -> dict | None:
    """Replaying a decision never reads the current machine."""
    answer = entries.get(f"beats/{beat['id']}/plugin") or {}
    offer = beat.get("plugin_offer") or beat.get("plugin_request")
    if answer.get("decision") != "use" or not offer or answer["id"] != offer["id"]:
        return None
    if answer.get("offer_sha256") != _hash(offer):
        return None
    return {k: offer[k] for k in _FROZEN} | {"files_sha256": answer["files_sha256"], "fallback": answer.get("fallback", "stop")}


def verify(frozen: dict, work: Path) -> None:
    """Check both the reviewed request and the local program just before approval or drawing."""
    if frozen.get("id") not in _IDS or frozen.get("fallback") not in ("stop", "recording"):
        raise RushesError("bad_input", "Unknown plugin or fallback.")
    spec = plugin_inventory.for_choice(frozen, work)
    if not _valid(frozen, spec):
        raise RushesError("bad_input", "The plugin request has changed.", fix="Review the suggestion again.")
    if not spec["ready"] or spec["files_sha256"] != frozen.get("files_sha256"):
        raise RushesError(
            "missing_tool",
            "The approved plugin is unavailable or has changed.",
            fix="Install the tested version or keep the recording.",
        )
