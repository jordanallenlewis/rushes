"""rushes eval: corpus files, criteria states, eval.json, the CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rushes import eval as ev
from rushes.artifacts import write_artifact
from rushes.cli import main
from rushes.contract import RushesError

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "examples" / "corpus" / "public.toml"


def _corpus(tmp_path: Path, body: str, takes: tuple[str, ...] = ("a", "b")) -> Path:
    for t in takes:
        (tmp_path / t).mkdir(exist_ok=True)
        (tmp_path / t / "take.mp4").write_bytes(b"video " + t.encode())
    f = tmp_path / "corpus.toml"
    f.write_text('schema = "rushes.corpus/1"\nname = "t"\n' + body)
    return f


def test_public_corpus_loads() -> None:
    c = ev.load_corpus(PUBLIC)
    assert c.name == "public" and [x.id for x in c.clips] == ["sample"]
    assert c.take_dir(c.clips[0]) == ROOT / "examples" / "sample-take"
    ev.check_sha(c, c.clips[0])  # the pinned hash matches the committed take


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ("", "no .*clip.* entries"),
        ('[[clip]]\nid = "A"\ntake = "a"\n', "id must match"),
        ('[[clip]]\nid = "a"\ntake = "a"\n[[clip]]\nid = "a"\ntake = "b"\n', "duplicate clip id"),
        ('[[clip]]\nid = "a"\ntake = "missing"\n', "take folder not found"),
        ('[[clip]]\nid = "a"\ntake = "a"\ncolour = 1\n', "unknown keys"),
        ('[[clip]]\nid = "a"\ntake = "a"\nsha256 = "abc"\n', "sha256 must be a table"),
        ('[[clip]]\nid = "a"\ntake = "a"\nset = "x=1"\n', "set must be a list"),
        ('extra = 1\n[[clip]]\nid = "a"\ntake = "a"\n', "unknown keys"),
    ],
)
def test_bad_corpus_is_refused(tmp_path: Path, body: str, msg: str) -> None:
    with pytest.raises(RushesError, match=msg) as e:
        ev.load_corpus(_corpus(tmp_path, body))
    assert e.value.kind == "bad_input"


def test_wrong_schema_and_wrong_pin_are_refused(tmp_path: Path) -> None:
    f = _corpus(tmp_path, '[[clip]]\nid = "a"\ntake = "a"\n')
    f.write_text(f.read_text().replace("rushes.corpus/1", "rushes.corpus/9"))
    with pytest.raises(RushesError, match="schema must be"):
        ev.load_corpus(f)
    pin = "0" * 64
    c = ev.load_corpus(_corpus(tmp_path, f'[[clip]]\nid = "a"\ntake = "a"\nsha256 = {{ "take.mp4" = "{pin}" }}\n'))
    with pytest.raises(RushesError, match="not the pinned"):
        ev.check_sha(c, c.clips[0])
    c = ev.load_corpus(_corpus(tmp_path, f'[[clip]]\nid = "a"\ntake = "a"\nsha256 = {{ "gone.mp4" = "{pin}" }}\n'))
    with pytest.raises(RushesError, match="cannot be read"):
        ev.check_sha(c, c.clips[0])


QA = {
    "pass": False,
    "gates": {"loudness": True, "no_black": False, "pauses": False},
    "failed": ["no_black"],
    "warned": ["pauses"],
}


def test_clip_vector_states() -> None:
    v = ev.clip_vector({"qa": QA, "replay": {"misses": 0}}, "replay")
    assert v["criteria"] == {"loudness": "verified", "no_black": "failed", "pauses": "failed"}
    assert v["pass"] is False and v["warned"] == ["pauses"]
    gone = ev.clip_vector({"qa": None, "failed": "render", "replay": {}}, "record")
    assert gone["criteria"] == {} and "render" in gone["reason"]
    missed = ev.clip_vector({"qa": QA, "replay": {"misses": 2}}, "replay")
    assert set(missed["criteria"].values()) == {"unmeasured"} and missed["pass"] is None
    # recording (no --replay): a miss is the normal path, the gates are measured
    assert ev.clip_vector({"qa": QA, "replay": {"misses": 2}}, "record")["criteria"]["loudness"] == "verified"


def _fake_runs(monkeypatch: pytest.MonkeyPatch, results: dict[str, dict]) -> list[str]:
    ran: list[str] = []

    def run_clip(corpus, clip, outdir, replay, force):  # noqa: ANN001, ANN202
        ran.append(clip.id)
        return {"replay": {"mode": replay, "hits": 1, "misses": 0, "recorded": 0}, **results[clip.id]}

    monkeypatch.setattr(ev, "run_clip", run_clip)
    return ran


def test_evaluate_writes_the_same_bytes_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c = ev.load_corpus(_corpus(tmp_path, '[[clip]]\nid = "b"\ntake = "b"\n[[clip]]\nid = "a"\ntake = "a"\n'))
    ok = {"pass": True, "gates": {"loudness": True, "no_black": True}, "failed": []}
    _fake_runs(monkeypatch, {"a": {"qa": QA}, "b": {"qa": ok}})
    out = tmp_path / "out"
    doc = ev.evaluate(c, out, replay="replay")
    first = (out / "eval.json").read_bytes()
    (out / "eval.json").unlink()  # the second run must write the file again, not leave the first one
    ev.evaluate(c, out, replay="replay")
    assert (out / "eval.json").read_bytes() == first
    assert str(tmp_path) not in first.decode()  # no absolute paths: the same corpus elsewhere writes the same bytes
    s = doc["summary"]
    assert (s["clips"], s["passed"], s["failing"]) == (2, 1, ["no_black", "pauses"])
    assert s["states"] == {"verified": 3, "failed": 2, "unavailable": 0, "unmeasured": 0}
    assert s["criteria"]["loudness"]["verified"] == 2
    assert list(doc["clips"]) == ["b", "a"]  # corpus order
    text = ev.table(doc)
    assert "no_black, pauses" in text and "1/2 clips passed" in text


def test_only_and_unknown_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c = ev.load_corpus(_corpus(tmp_path, '[[clip]]\nid = "a"\ntake = "a"\n[[clip]]\nid = "b"\ntake = "b"\n'))
    ran = _fake_runs(monkeypatch, {"a": {"qa": None, "failed": "cut"}, "b": {"qa": QA}})
    doc = ev.evaluate(c, tmp_path / "o", only=["a"])
    assert ran == ["a"] and doc["summary"]["unavailable"] == ["a"]
    with pytest.raises(RushesError, match="unknown clip ids"):
        ev.evaluate(c, tmp_path / "o", only=["zz"])


def test_run_clip_reads_this_runs_qa_and_replays(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real run_clip with the pipeline replaced: the clip's reply store reaches the run, qa.json is read only when
    the run passed or QA failed it, and strict replay fails on a miss."""
    from rushes import pipeline

    c = ev.load_corpus(PUBLIC)
    seen = {}

    def fake_run(ctx, force=False, **kw):  # noqa: ANN001, ANN202
        store = ctx._shared["reply_cache"]
        seen["mode"] = store.mode
        if seen.get("miss"):
            store.misses.append({"kind": "ask_tiers", "key": "k", "label": "plan"})
        write_artifact(ctx.o("qa.json"), "qa", {"pass": True, "gates": {"loudness": True}, "failed": []})
        ctx.failed = seen.get("fail")
        return not seen.get("fail")

    monkeypatch.setattr(pipeline, "run", fake_run)
    res = ev.run_clip(c, c.clips[0], tmp_path / "sample", "replay", False)
    assert seen["mode"] == "replay" and res["ok"] and res["qa"]["gates"] == {"loudness": True}
    seen["fail"] = "render"  # stopped before QA: the qa.json on disk is an older run's
    assert ev.run_clip(c, c.clips[0], tmp_path / "sample", "record", False)["qa"] is None
    seen.update(fail=None, miss=True)
    with pytest.raises(RushesError, match="replay=strict"):
        ev.run_clip(c, c.clips[0], tmp_path / "sample", "strict", False)


def test_cli_eval_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    f = _corpus(tmp_path, '[[clip]]\nid = "a"\ntake = "a"\n')
    _fake_runs(monkeypatch, {"a": {"qa": QA}})
    assert main(["eval", str(f), "--json", "--replay"]) == 0
    env = json.loads(capsys.readouterr().out)
    assert env["ok"] and env["data"]["clips"]["a"]["criteria"]["loudness"] == "verified"
    assert (tmp_path / "_eval" / "t" / "eval.json").exists()
    assert main(["eval", str(tmp_path / "nope.toml")]) == 2


@pytest.mark.e2e
def test_two_replayed_evals_of_the_public_corpus_are_identical(tmp_path: Path) -> None:
    import shutil

    shutil.copytree(ROOT / "examples" / "sample-take", tmp_path / "sample-take")  # a run keeps its lock in the take
    (tmp_path / "corpus").mkdir()
    corpus = tmp_path / "corpus" / "public.toml"
    from .conftest import SMALL_SET

    # Same pinned recording, all three independent runs, fewer pixels per encode.
    corpus.write_text(PUBLIC.read_text() + f"\nset = {json.dumps(SMALL_SET)}\n")
    out = tmp_path / "eval"
    assert main(["eval", str(corpus), "--out", str(out)]) == 0
    report = out / "eval.json"
    assert json.loads(report.read_bytes())["replay"] == "record"
    runs = []
    for _ in range(2):
        report.unlink()  # A replay must publish a new report, even when its bytes are identical.
        assert main(["eval", str(corpus), "--out", str(out), "--replay", "--force"]) == 0
        runs.append(report.read_bytes())
    assert runs[0] == runs[1]
    doc = json.loads(runs[0])
    assert doc["replay"] == "replay"
    assert doc["clips"]["sample"]["criteria"] and doc["summary"]["clips"] == 1
