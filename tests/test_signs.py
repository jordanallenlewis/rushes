"""Repeated camera lettering can settle the spelling of a spoken name."""

from types import SimpleNamespace

import pytest
from PIL import Image

from rushes import signs
from rushes.artifacts import read_artifact, write_artifact
from rushes.stages import transcribe as tr

from .conftest import heard_voice

HITS = [{"t": 20, "frame": 600}, {"t": 22, "frame": 660}]
NAMES = {"THALLEES": HITS}


def words():
    return [
        {"w": text, "t0": t, "t1": t + 0.2}
        for t, text in [
            (0, "the"),
            (1, "telly"),
            (1.3, "sign."),
            (20, "At"),
            (21, "Tally’s,"),
            (23, "always"),
            (24, "Tally's."),
            (25, "Watch"),
            (26, "telly"),
            (27, "tonight."),
            (60, "Tally's."),
        ]
    ]


def test_repeated_name():
    ws = words()
    ws[1]["confidence"] = 0.98
    ws[8]["confidence"] = 0.99
    assert len(signs.correct(signs.mentions(ws, []), NAMES)) == 3
    assert [w["w"] for w in ws] == [
        "the",
        "Thallees",
        "sign.",
        "At",
        "Thallees’s,",
        "always",
        "Thallees's.",
        "Watch",
        "telly",
        "tonight.",
        "Tally's.",
    ]


@pytest.mark.parametrize(
    ("names", "listed"),
    [
        ({"DRAVEN": HITS}, []),
        ({"THALLEES": HITS[:1]}, []),
        ({"THALLEES": HITS[:1] * 2}, []),
        (NAMES, ["Tally"]),
        (NAMES, ["Thallees"]),
        (NAMES | {"TALLE": HITS}, []),
    ],
)
def test_insufficient_or_conflicting_evidence(names, listed):
    ws = words()
    assert not signs.correct(signs.mentions(ws, listed), names)
    assert ws == words()


def test_no_independent_mention_or_user_edit():
    ws = words()[:3]
    assert not signs.correct(signs.mentions(ws, []), NAMES)
    ws = words()
    ws[4]["edited"] = True
    signs.correct(signs.mentions(ws, []), NAMES)
    assert ws[4]["w"] == "Tally’s,"


def test_uncertain_and_acronym():
    ws = [{"w": "zrk", "t0": 20, "t1": 20.2, "_probability": 0.3}, {"w": "zrk", "t0": 21, "t1": 21.2, "_probability": 0.4}]
    signs.correct(signs.mentions(ws, []), {"ZRK": HITS})
    assert [w["w"] for w in ws] == ["ZRK", "ZRK"]


def test_frames(tmp_path, monkeypatch):
    seen = []

    def read(image):
        assert image.getbbox() is None  # white burned caption is outside the crop
        seen.append(1)
        large = [[10, 5], [90, 5], [90, 16], [10, 16]]
        small = [[10, 5], [90, 5], [90, 8], [10, 8]]
        return SimpleNamespace(
            txts=["THALLEES", "TINY", "BLUR", "ONCE" if len(seen) == 1 else "OTHER"],
            scores=[0.99, 0.99, 0.4, 0.99],
            boxes=[large, small, large, large],
        )

    def decode(src, groups, d, timing):
        frames = {}
        for i in range(3):
            image = Image.new("RGB", (120, 100))
            image.paste("white", (0, 80, 120, 95))
            path = d / f"{i}.png"
            image.save(path)
            frames[i] = (i, path)
        return {"sign": frames}

    monkeypatch.setattr(signs, "engine", lambda: read)
    monkeypatch.setattr(signs, "clock", lambda src: (0, (1, 30)))
    monkeypatch.setattr(signs, "probe", lambda src: {"streams": [{"codec_type": "video", "avg_frame_rate": "30/1"}]})
    monkeypatch.setattr(signs, "decode_frames", decode)
    args = (tmp_path / "picture", 3, 1, "v1", tmp_path / "signs.json")
    result = signs.evidence(*args, "a")
    assert set(result["names"]) == {"THALLEES", "OTHER"}
    assert result["names"]["THALLEES"][2] == {"t": 1, "frame": 60, "score": 0.99}
    assert signs.evidence(*args, "a") == result
    assert len(seen) == 3
    signs.evidence(*args, "b")
    assert len(seen) == 6


@pytest.mark.parametrize("mode", ["recogniser", "sidecar", "disabled", "absent", "ordinary"])
def test_transcript(ctx_factory, monkeypatch, mode):
    ctx = ctx_factory(
        **{
            "transcribe.align": "none",
            "transcribe.sign_names": mode != "disabled",
            "transcribe.engine": "sidecar" if mode == "sidecar" else "faster-whisper",
        }
    )
    path = ctx.take / "picture"
    path.touch()
    write_artifact(ctx.w("ingest.json"), "ingest", {"main": str(path), "fps": 30, "width": 120, "height": 100, "duration": 65})
    if mode == "sidecar":
        write_artifact(ctx.take / "words.json", "words", words())
    heard_voice(ctx.w("voice.wav"), 65)
    monkeypatch.setattr(tr, "run", lambda *a: None)
    monkeypatch.setattr(tr, "faster_whisper", lambda *a, **kw: words()[:3] if mode == "ordinary" else words())
    import importlib.metadata

    def version(name):
        if mode == "absent":
            raise importlib.metadata.PackageNotFoundError(name)
        return "1"

    monkeypatch.setattr(importlib.metadata, "version", version)
    scans = []

    def scan(*args):
        scans.append(args)
        return {"reads": 2, "names": NAMES}

    monkeypatch.setattr(signs, "scan", scan)
    tr.transcribe(ctx)
    enabled = mode == "recogniser"
    assert bool(scans) == enabled
    assert read_artifact(ctx.w("words.json"), "words")[1]["w"] == ("Thallees" if enabled else "telly")
    assert ("Thallees" in ctx.w("transcript.txt").read_text()) == enabled
    if enabled:
        assert len(read_artifact(ctx.w("transcribe.json"), "transcribe")["signs"]["changes"]) == 3


def test_shared_spelling_reaches_captions_chapters_and_package():
    from rushes.copytext import Said
    from rushes.stages.captions import output_words
    from rushes.stages.package import checked_copy
    from rushes.stages.plan import chapter_title

    ws = [dict(word, i=i) for i, word in enumerate(words()[:7])]
    signs.correct(signs.mentions(ws, []), NAMES)
    captions = output_words(ws, [{"src0": 0, "src1": 25, "out0": 0, "out1": 25}])
    assert captions[1][2] == "Thallees"
    texts = [s["text"] for s in tr.sentences_from_words(ws)]
    assert chapter_title(texts[:1], 1) == "Thallees sign"
    copy = checked_copy(
        {"titles": ["Back at Tally's", "Back at Thallees's"], "lead": "At Tally's. At Thallees's.", "tags": []},
        Said(" ".join(texts)),
        lambda _: True,
    )
    assert copy["titles"] == ["Back at Thallees's"]
    assert copy["lead"] == "At Thallees's."


def test_sharp_selection_is_bounded(tmp_path):
    soft, sharp = tmp_path / "soft.png", tmp_path / "sharp.png"
    Image.new("L", (64, 36), 128).save(soft)
    striped = Image.new("L", (64, 36))
    for x in range(0, 64, 2):
        striped.paste(255, (x, 0, x + 1, 36))
    striped.save(sharp)
    samples = [(i, sharp if i % 3 == 1 else soft) for i in range(3 * signs.MAX_READS)]
    picked = signs._sharp(samples)
    assert len(picked) == signs.MAX_READS
    assert all(path == sharp for _, path in picked)
