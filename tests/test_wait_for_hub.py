"""The wait for the model hub's rate limit in the install checks (.github/scripts/wait-for-hub.py, #727)."""

import importlib.util
import sys
from pathlib import Path

import pytest

_p = Path(__file__).resolve().parents[1] / ".github/scripts/wait-for-hub.py"
_spec = importlib.util.spec_from_file_location("wait_for_hub", _p)
W = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(W)

REFUSED = "error: wav2vec2-base-960h-onnx: download failed, HTTP 429"


@pytest.fixture
def fetch(tmp_path):
    """A command that fails with the given text so many times, and how often it ran."""
    count = tmp_path / "count"

    def make(text, times, code=1):
        body = (
            "import pathlib, sys\n"
            f"f = pathlib.Path({str(count)!r}); n = int(f.read_text()) if f.exists() else 0; f.write_text(str(n + 1))\n"
            f"if n < {times}: print({text!r}, file=sys.stderr); sys.exit({code})\nprint('fetched')\n"
        )
        return [sys.executable, "-c", body]

    make.ran = lambda: int(count.read_text())
    return make


def test_a_refusal_is_waited_for(fetch, capsys):
    assert W.main(fetch(REFUSED, 2), waits=(0, 0, 0)) == 0
    assert fetch.ran() == 3 and "fetched" in capsys.readouterr().out


def test_a_refusal_after_the_last_wait_is_an_error(fetch):
    assert W.main(fetch(REFUSED, 9, code=5), waits=(0, 0)) == 5 and fetch.ran() == 3


@pytest.mark.parametrize("text", ["download failed, HTTP 404", "sha256 does not match", "model.onnx 429.0/378.0 MB"])
def test_any_other_failure_ends_at_once(fetch, text):
    assert W.main(fetch(text, 9, code=3), waits=(0, 0)) == 3 and fetch.ran() == 1


def test_the_waits_outlast_the_hubs_five_minutes_and_the_install_check_uses_them():
    assert sum(W.WAITS_S) > 2 * 300
    text = (_p.parents[1] / "workflows/fresh-install.yml").read_text(encoding="utf-8")
    assert 'python .github/scripts/wait-for-hub.py "$VENV_BIN/rushes" models fetch --core' in text
