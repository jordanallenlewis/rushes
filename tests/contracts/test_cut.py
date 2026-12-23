"""Layer-1 contract of the cut family (DESIGN 8.3): auto-editor's command line is the one components/registry.yaml
states."""

from __future__ import annotations

import json

import pytest

from rushes import contracts
from rushes.stages import cut

CONTRACT = contracts.invocation("auto-editor")


@pytest.fixture
def call(ctx_factory, monkeypatch, tmp_path):
    """Runs cut.auto_editor_pieces with a recorder in place of the program; returns (argv, wanted flags, pieces)."""
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    seen: list[list[str]] = []

    def fake_run(cmd, **kw):
        seen.append([str(c) for c in cmd])
        clip = {"src": "v.wav", "start": 0, "dur": 60, "offset": 30, "stream": 0}
        ctx.w("auto-editor.v3").write_text(json.dumps({"version": "3", "timebase": "30/1", "v": [], "a": [[clip]]}))

    monkeypatch.setattr(cut, "run", fake_run)
    monkeypatch.setattr(cut, "which", lambda name: name)
    pieces = cut.auto_editor_pieces(tmp_path / "voice.wav", ctx, {"pre_roll": 0.08, "post_roll": 0.12}, -40.0)
    (argv,) = seen
    want = contracts.filled(CONTRACT["argv"], threshold=0.01, pre=0.08, post=0.12, out=ctx.w("auto-editor.v3"))
    return argv, want, pieces


def test_the_command_line_honours_the_contract(call, tmp_path):
    argv, want, pieces = call
    assert argv[:2] == ["auto-editor", str(tmp_path / "voice.wav")]
    assert contracts.argv_mismatches(argv, want) == []
    assert pieces == [{"src0": 1.0, "src1": 3.0, "sids": []}]  # the v3 timeline, read back in seconds


@pytest.mark.parametrize("flag", sorted(CONTRACT["argv"]))
def test_a_mutated_flag_fails_the_contract(call, flag):
    argv, want, _pieces = call
    if want[flag] is False:
        assert contracts.argv_mismatches([*argv, flag, "0"], want)
        return
    i = argv.index(flag)
    assert contracts.argv_mismatches(argv[:i] + argv[i + (1 if want[flag] is True else 2) :], want)
    if want[flag] is not True:
        assert contracts.argv_mismatches([*argv[: i + 1], "zz", *argv[i + 2 :]], want)
