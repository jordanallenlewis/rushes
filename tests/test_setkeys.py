"""The shared set-key allowlist (rushes.setkeys): every key is a reviewed, schema-backed creative or quality key."""

import re

import pytest

_FORBIDDEN_SECTIONS = {"llm", "hardware", "publish", "plugins", "cache", "ingest", "stages", "scan", "qa", "lint", "brand"}
# free text that only ends up in the video, its metadata or a word match (reviewed one by one)
# reviewed one by one: safe ingest choices accept no path (the boolean changes the role of an already matched camera;
# audio_track picks an existing stream by auto / index / title substring)
_REVIEWED_EXCEPTIONS = {"ingest.audio_track", "ingest.cam_as_main_when_alone"}
# the device of one stage (#93): an enum of auto/cpu/gpu/remote; remote never overrides the user's hardware.remote = off
# (tests/test_where.py::test_a_stage_set_to_the_worker_uses_it_and_never_overrides_remote_off)
_REVIEWED_EXCEPTIONS |= {
    f"hardware.where.{s}" for s in ("transcribe", "analyze", "matte", "skin", "bokeh", "thumbnails", "render")
}
_TEXT_KEYS = {"package.title", "package.tags", "package.hashtags", "retakes.filler_words"}
# phrases matched against the transcript (like retakes.filler_words), never shown or executed
_TEXT_KEYS |= {f"layout.{k}" for k in ("opinion", "address", "demo", "cta", "visual")}
# ids, not free text: each is pattern-checked by the schema and only looked up (a track id in the sound library and the
# starter pack, never a path; SFX decision ids from the review pack)
_ID_KEYS = {"sound.music": "^[a-z0-9][a-z0-9._-]{0,63}$", "sound.sfx_mute": "^sfx:[0-9a-f]{10,64}(-[0-9]+)?$"}
_ID_KEYS["cut.straight_joins"] = "^split:[0-9a-f]{10,64}(-[0-9]+)?$"


def test_safe_set_keys_are_reviewed_creative_keys():
    from rushes.schema import SPEC
    from rushes.setkeys import SAFE_SET_KEYS

    assert len(SAFE_SET_KEYS) > 50
    for key in SAFE_SET_KEYS:
        sec, _, name = key.partition(".")
        head, _, leaf = name.partition(".")
        assert sec in SPEC and head in SPEC[sec], f"{key} is not a profile key"
        typ, desc, extra = SPEC[sec][head]
        assert sec not in _FORBIDDEN_SECTIONS or key in _REVIEWED_EXCEPTIONS, key
        assert not name.endswith("_env") and "env" not in name.split("_"), key
        if leaf:
            # A nested profile namespace (rushes.main.video_delay_ms, added with per-rush picture delays): the
            # reviewed key is the leaf, so check the leaf's own schema rather than the namespace object.
            props = extra.get("properties", {}) if typ == "object" else {}
            assert leaf in props, f"{key} is not a profile key"
            child = props[leaf]
            typ, desc = child["type"], child.get("description", "")
            extra = {k: v for k, v in child.items() if k not in ("type", "description")}
            assert typ != "object" and "object" not in typ, key
            if isinstance(typ, list):
                # number-or-keyword ("auto"): the string branch must be a fixed anchored word, never free text
                pat = extra.get("pattern", "")
                assert set(typ) <= {"number", "integer", "string"}, key
                assert "string" not in typ or re.fullmatch(r"\^[a-z_|()]+\$", pat), key
                continue
        if key.startswith("transitions.") and typ == "object":  # closed: a word from a fixed list and a bounded number
            assert extra["additionalProperties"] is False and set(extra["properties"]) == {"style", "duration_s"}, key
            assert extra["properties"]["style"]["enum"] and extra["properties"]["duration_s"]["maximum"] <= 2, key
            continue
        assert typ != "object", key  # objects can hide paths and URLs (graphics.links, lower_third)
        free = (typ == "string" and "enum" not in extra) or (
            typ == "array" and extra.get("items", {}).get("type") == "string" and "enum" not in extra.get("items", {})
        )
        if key in _ID_KEYS:
            pat = extra.get("pattern") or extra.get("items", {}).get("pattern")
            assert pat == _ID_KEYS[key], key
            assert "/" not in pat and "\\" not in pat, key  # an id pattern can never spell a path
            continue
        if free:
            assert key in _TEXT_KEYS, f"{key}: free text must be reviewed"
            for word in ("path", "url", "environment", "glob", "template", "ffmpeg", "file"):
                assert not re.search(r"\b" + word, desc.lower()), (key, word)
        elif typ == "array":
            items = extra.get("items", {})
            assert items.get("type") in ("number", "array") or (items.get("type") == "string" and items.get("enum")), key


@pytest.mark.parametrize(
    "key", ["llm.provider", "llm.base_url", "llm.api_key_env", "hardware.accel", "hardware.remote", "publish.privacy",
            "plugins.allow", "picture.lut", "audio.music", "sound.library", "render.intro", "ingest.main", "scan.enabled", "qa.max_pause",
            "stages.skip", "graphics.links", "picture.eq", "transcribe.whisper_cpp_model", "retakes.editor_phrases"]
)  # fmt: skip
def test_dangerous_keys_are_not_safe(key):
    from rushes.setkeys import is_safe_set_key

    assert not is_safe_set_key(key)


def test_source_card_local_file_keys_are_not_safe_for_remote_callers():
    """The source-card section can carry local paths, so it stays off every untrusted set-key surface."""
    from rushes.schema import SPEC
    from rushes.setkeys import is_safe_set_key

    assert not any(is_safe_set_key(f"cards.{name}") for name in SPEC["cards"])


def test_sound_keys_are_safe_and_the_library_path_is_not():
    from rushes.schema import SPEC
    from rushes.setkeys import is_safe_set_key

    # sfx_source picks a generation provider, like the [generate] section: never from a remote caller
    for name in SPEC["sound"]:
        assert is_safe_set_key(f"sound.{name}") == (name not in ("library", "sfx_source")), name


def test_sound_track_id_pattern_refuses_paths():
    import re

    pat = _ID_KEYS["sound.music"]
    for bad in ("../x", "/etc/passwd", "a/b", "~/music", "C:\\x", ".hidden", "x" * 65):
        assert not re.fullmatch(pat, bad), bad
    for ok in ("auto", "none", "calm-pad", "my_song.v2"):
        assert re.fullmatch(pat, ok), ok


def test_ingest_audio_track_is_a_stream_selector_not_a_path():
    """The one reviewed ingest key: integer or text, matched only against the stream titles of a file already chosen by
    the profile (ingest.main / ingest.audio stay unsafe); its description names no path, glob or file to open."""
    from rushes.schema import SPEC
    from rushes.setkeys import is_safe_set_key

    typ, desc, _extra = SPEC["ingest"]["audio_track"]
    assert typ == ["integer", "string"]
    for word in ("path", "glob", "url", "environment", "folder"):
        assert word not in desc.lower(), word
    assert not any(is_safe_set_key(f"ingest.{k}") for k in SPEC["ingest"] if k not in {"audio_track", "cam_as_main_when_alone"})


def test_ingest_camera_fallback_is_a_boolean_safe_set_key():
    from rushes.schema import SPEC
    from rushes.setkeys import is_safe_set_key

    typ, _desc, extra = SPEC["ingest"]["cam_as_main_when_alone"]
    assert (typ, extra) == ("boolean", {})
    assert is_safe_set_key("ingest.cam_as_main_when_alone")
