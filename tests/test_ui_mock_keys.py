"""The UI's mock server checks `set` against the same reviewed keys as `rushes serve` (rushes.setkeys.SAFE_SET_KEYS).

ui/mock/safe-set-keys.json is that list; regenerate it when the keys change:
python -c "import json; from rushes.setkeys import SAFE_SET_KEYS as S; print(json.dumps(sorted(S), indent=1))" > ui/mock/safe-set-keys.json
"""

from __future__ import annotations

import json
from pathlib import Path

from rushes.profile_builder import questions
from rushes.schema import SPEC
from rushes.setkeys import SAFE_SET_KEYS

MOCK_KEYS = Path(__file__).resolve().parents[1] / "ui" / "mock" / "safe-set-keys.json"


def test_mock_set_keys_match_serve():
    assert json.loads(MOCK_KEYS.read_text(encoding="utf-8")) == sorted(SAFE_SET_KEYS)


def test_mock_has_profile_builder_api_parity():
    server = (MOCK_KEYS.parent / "server.mjs").read_text(encoding="utf-8")
    assert json.loads((MOCK_KEYS.parent / "profile-questions.json").read_text(encoding="utf-8")) == questions()
    for method, path in (
        ("GET", "/api/profile/questions"),
        ("POST", "/api/profile/draft"),
        ("POST", "/api/profile/save"),
    ):
        assert f"route('{method}', '{path}'" in server


def test_mock_takes_the_levels_a_profile_can_start_with():
    server = (MOCK_KEYS.parent / "server.mjs").read_text(encoding="utf-8")
    line = next(x for x in server.splitlines() if x.startswith("const LEVELS = "))
    assert json.loads(line.split(" = ")[1].rstrip(";").replace("'", '"')) == SPEC["review"]["level"][2]["enum"]
