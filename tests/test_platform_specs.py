"""Platform spec files stay consistent: name, dates, safe zones, limits."""

import datetime
import re
import tomllib

import pytest

from rushes import profiles as P

PLATFORM_SPECS = sorted((P.BUILTIN / "platforms").glob("*.toml"))
SAFE_ZONE_KEYS = ("safe_bottom_px", "safe_right_px", "safe_top_px")


def _is_positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


@pytest.mark.parametrize("path", PLATFORM_SPECS, ids=lambda path: path.stem)
def test_platform_spec_is_consistent(path):
    spec = tomllib.loads(path.read_text())

    assert spec["name"] == path.stem
    assert spec["aspect"] in {"9:16", "16:9", "any"}

    for key in ("max_width", "max_height", "max_duration_s"):
        assert _is_positive_int(spec[key]), key
    assert isinstance(spec["container"], str) and spec["container"]
    assert isinstance(spec["video_codecs"], list) and spec["video_codecs"]
    assert all(isinstance(codec, str) and codec for codec in spec["video_codecs"])
    assert isinstance(spec["audio_codec"], str) and spec["audio_codec"]

    verified = spec["verified"]
    assert isinstance(verified, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", verified)
    datetime.date.fromisoformat(verified)

    safe_zones = [key for key in SAFE_ZONE_KEYS if key in spec]
    for key in safe_zones:
        value = spec[key]
        assert isinstance(value, int) and not isinstance(value, bool), key
        assert 0 <= value <= 1920, key
    if safe_zones:
        assert spec["aspect"] == "9:16"
