"""The designed thumbnails through the stage (#1143, #652): three ideas, three layouts, for every kind of recording."""

import errno
import json
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes import made_facts
from rushes.artifacts import read_artifact, write_artifact
from rushes.contract import RushesError
from rushes.stages import thumbnails as stage_module
from rushes.stages.thumbnails import thumbnails
from rushes.thumbs import design_set, rounds
from rushes.thumbs.ideas import LEAST

from .test_thumbs import _stage_ctx, ffmpeg_only
from .test_thumbs_ideas import said
from .thumb_scenes import boat, desktop, faint, film, machine, mountains, person

FACE_BOX = [0.25, 0.194, 0.167, 0.4]
TALKS = {
    "talk": "I saved 4,000 dollars in one year. Check your bank account tonight. You will find 5 subscriptions you forgot. "
    "Nobody told me this. The rain never stops here. My first bill was cheap. The last one was expensive.",
    "film": "The boat crossed 300 miles of open sea. The engine never stops. It was cold at night and hot at noon. "
    "The crew sleeps 4 hours a day. Waves break over the deck. Nobody talks at night. One mistake costs 9 months of work.",
    "screen": "The build took 12 minutes every time. You only read the first line. Now the same build takes 40 seconds. "
    "That is 18 times faster. Check your settings twice. 3 tests failed on the first try. Nobody told me this.",
}


def _spoken(text: str, seconds: float = 11.0) -> list[dict]:
    """The words of a talk, spread over the recording."""
    words = said(text)
    pace = seconds / max(1.0, words[-1]["t1"]) if words else 1.0
    return [{"w": word["w"], "t0": round(0.4 + word["t0"] * pace, 3), "t1": round(0.4 + word["t1"] * pace, 3)} for word in words]


def _recording(ctx_factory, tmp_path, monkeypatch, kind: str, **values):  # noqa: ANN001, ANN003, ANN202
    """A recording of one kind: somebody who talks, a film without faces, or a recorded screen."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=kind == "talk", **{"thumbnails.style": "auto", "matte.engine": "none", **values})
    size = {}
    if kind == "talk":
        shots = [person(), person(), boat()]
    elif kind == "film":
        shots = [boat(), machine(), mountains()]
    else:
        shots, lines = [], {}
        for heading, at in (("Build took 12 minutes", 150), ("Build took 40 seconds", 560), ("3 tests failed", 350)):
            image, read = desktop(heading, at=at)
            shots.append(image)
            lines[heading] = read
        size = {"width": 1920, "height": 1080}

        def reader(image):  # noqa: ANN001, ANN202
            small = np.asarray(image.convert("L").resize((192, 108)), float)
            near = [np.abs(small - np.asarray(shot.convert("L").resize((192, 108)), float)).mean() for shot in shots]
            return list(lines.values())[int(np.argmin(near))]

        monkeypatch.setattr(stage_module, "ocr_lines", reader)
        spans = [{"src0": 0.2, "src1": 11.8}]
        monkeypatch.setattr(stage_module, "_screen_pieces", lambda *_a: spans)
    film(ctx.take / "take.mp4", shots)
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    write_artifact(ctx.w("ingest.json"), "ingest", {**ingest, **size})
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = [dict(edl["pieces"][0], src0=0.2, src1=11.8)]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    track = analysis["rushes"]["main"]
    track["scenes"] = [{"t": 4.0, "frame": 40}, {"t": 8.0, "frame": 80}] if kind != "screen" else []
    for sample in track["faces"]:
        sample.update(box=FACE_BOX) if sample["t"] < 8 else sample.update(
            box=None, score=None, yaw=None, pitch=None, frontal=False, n=0
        )
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    write_artifact(ctx.w("words.json"), "words", _spoken(TALKS.get(kind, "")))
    ctx.o("meta.json").write_text(json.dumps({"snippet": {"title": "What nobody tells you"}}))
    if kind == "talk":
        monkeypatch.setattr(stage_module, "detect_faces", lambda _image: [])
        rows = [
            {
                "t": t,
                "eye_open": 1.0,
                "face_sharpness_rel": 1.0,
                "total": 9.0 - t,
                "expression": {"smile": 0.6 - t / 20, "expression": "smile", "mouth_open": False},
            }
            for t in (1.0, 2.6, 5.0, 6.8)
        ]
        search = stage_module.pick_frame_scores
        monkeypatch.setattr(
            stage_module, "pick_frame_scores",
            lambda a, *args, **k: rows if a["rushes"]["main"]["faces"] else search(a, *args, **k),
        )  # fmt: skip
    return ctx


def _made(ctx) -> dict:  # noqa: ANN001
    doc = json.loads(ctx.o("thumbnails.json").read_text())
    read_artifact(ctx.o("thumbnails.json"), "thumbnails")  # as its schema says
    return doc


@ffmpeg_only
@pytest.mark.parametrize("kind", ["talk", "film", "screen"])
def test_three_layouts_and_three_ideas_for_every_kind_of_recording(ctx_factory, tmp_path, monkeypatch, kind):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, kind)
    thumbnails(ctx)
    doc = _made(ctx)
    cards = doc["items"]
    assert len(cards) == 3 and doc["missing"] == [] and doc["summary"] == ""
    assert len({card["layout"] for card in cards}) == 3, [card["layout"] for card in cards]
    assert len({card["text"].lower() for card in cards}) == 3
    assert all(card["design"]["why"] and card["design"]["promise"] for card in cards)
    assert len(doc["ideas"]) >= LEAST and doc["ideas"] == sorted(doc["ideas"], key=lambda row: -row["wins"])
    assert set(doc["formats"]) >= {card["layout"] for card in cards} and all(row["why"] for row in doc["formats"].values())
    for card in cards:
        assert card["pass"], [name for name, ok in card["gates"].items() if not ok]
        with Image.open(card["file"]) as image:
            assert image.size == (ctx.p("thumbnails.width"), ctx.p("thumbnails.height"))
    said_words = {word["w"].strip(".,").lower() for word in said(TALKS[kind])} | {"min", "sec"}
    for card in cards:
        for word in card["text"].split():
            plain = word.strip("$°×−").lower()
            assert not plain or plain in said_words, card["text"]


@ffmpeg_only
def test_cheap_looks_come_first(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "talk")
    order = []
    draw, cut = design_set.draw, stage_module._cutter
    monkeypatch.setattr(design_set, "draw", lambda design, size: order.append(("draft", size)) or draw(design, size))
    monkeypatch.setattr(stage_module, "_cutter", lambda *a: lambda shot: order.append(("cut", shot["t"])))
    start = design_set.start
    monkeypatch.setattr(
        design_set, "start", lambda idea, design, size, *rest: order.append(("card", size)) or start(idea, design, size, *rest)
    )
    thumbnails(ctx)
    assert cut is not None
    kinds = [kind for kind, _ in order]
    assert kinds.index("draft") < kinds.index("cut"), "small looks need no cut-out"
    full = (ctx.p("thumbnails.width"), ctx.p("thumbnails.height"))
    assert all(size[0] <= design_set.DRAFT[0] for kind, size in order if kind == "draft")
    drawn_full = [size for kind, size in order if kind == "card" and size == full]
    assert 3 <= len(drawn_full) <= 9, "only what is kept is drawn at full size"
    cuts = [at for kind, at in order if kind == "cut"]
    assert len(cuts) == len(set(cuts)), "nobody is cut out twice"


@ffmpeg_only
def test_every_step_says_how_long_it_took(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    told = []
    monkeypatch.setattr(stage_module, "log", told.append)
    thumbnails(ctx)
    steps = _made(ctx)["steps"]
    assert set(steps) == {"pick", "ideas", "drafts", "cutout", "rounds", "finish", "judge"} and all(
        v >= 0 for v in steps.values()
    )
    assert any("rounds" in text and "finish" in text for text in told)


@ffmpeg_only
def test_the_rounds_are_written_down(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    thumbnails(ctx)
    log = _made(ctx)["rounds"]
    assert log and {row["candidate"] for row in log} <= {1, 2, 3}
    assert all(row["score_after"] >= row["score"] - 1e-6 for row in log if row["round"] != "bar" and not row.get("started_again"))


@ffmpeg_only
def test_what_fails_the_bar_is_not_shown(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    monkeypatch.setattr(design_set, "passes", lambda seen: seen.score >= 0.82 and not seen.serious)
    monkeypatch.setattr(rounds, "passes", lambda _seen: True)
    monkeypatch.setattr(design_set, "WAITING", 0)
    thumbnails(ctx)
    doc = _made(ctx)
    if len(doc["items"]) < 3:
        assert doc["missing"] and all(row["reason"] for row in doc["missing"]) and str(len(doc["items"])) in doc["summary"]
    ctx._shared["forced"] = {"thumbnails"}
    monkeypatch.setattr(design_set, "passes", lambda _seen: False)
    thumbnails(ctx)
    doc = _made(ctx)
    assert len(doc["items"]) == 1 and len(doc["missing"]) == 2 and doc["summary"].startswith("1 thumbnail")


@ffmpeg_only
def test_fewer_formats_than_asked_are_said_and_filled_with_other_pictures(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "silent film")
    film(ctx.take / "take.mp4", [boat(), machine(), mountains()])
    monkeypatch.undo()
    thumbnails(ctx)
    cards = _made(ctx)["items"]
    assert len(cards) >= 2 and all(card["text"] == "" for card in cards)
    assert len({card["source_t"] for card in cards}) == len(cards), "each shows another picture"
    if len({card["layout"] for card in cards}) < len(cards):
        assert all(any("supports" in text and "layout" in text for text in card["notices"]) for card in cards)


@ffmpeg_only
def test_named_formats_are_the_ones_that_are_made(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(
        ctx_factory, tmp_path, monkeypatch, "film", **{"thumbnails.formats": ["statement", "number"], "thumbnails.count": 2}
    )
    thumbnails(ctx)
    assert {card["layout"] for card in _made(ctx)["items"]} == {"statement", "number"}


@ffmpeg_only
def test_formats_off_keeps_the_older_designs(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film", **{"thumbnails.formats": "off"})
    thumbnails(ctx)
    doc = _made(ctx)
    assert {card["layout"] for card in doc["items"]} == {"band"} and "ideas" not in doc


@ffmpeg_only
def test_a_place_before_and_after_is_found(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    film(ctx.take / "take.mp4", [faint(boat(), "dim"), boat(), mountains()])
    write_artifact(
        ctx.w("words.json"), "words", said("This is the boat before. And this is the boat after. The work took 9 months.")
    )
    thumbnails(ctx)
    doc = _made(ctx)
    assert doc["formats"]["before_after"]["fits"]
    card = next(card for card in doc["items"] if card["layout"] == "before_after")
    assert card["text"] == "Before After" and card["source_t"] < 4, "the earlier view is on the left"


@ffmpeg_only
def test_private_text_on_a_screen_is_never_shown(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "screen")
    monkeypatch.setattr(stage_module, "ocr_lines", lambda _image: [("mail me@example.org", 0.98, (100.0, 100.0, 400.0, 130.0))])
    thumbnails(ctx)
    doc = _made(ctx)
    assert all(card["source_t"] is None for card in doc["items"]), "no picture of that screen"
    assert any("private" in text for card in doc["items"] for text in card["notices"])


@ffmpeg_only
def test_words_that_look_private_are_no_idea(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film", **{"scan.words": ["engine"]})
    thumbnails(ctx)
    doc = _made(ctx)
    assert not any("engine" in " ".join(row["words"]).lower() for row in doc["ideas"])


@ffmpeg_only
def test_no_model_and_no_network_are_needed(ctx_factory, tmp_path, monkeypatch):
    import urllib.request

    def closed(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise AssertionError("something was sent")

    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film", **{"llm.provider": "none"})
    monkeypatch.setattr(urllib.request, "urlopen", closed)
    monkeypatch.setattr(stage_module, "generate_image", closed)
    thumbnails(ctx)
    assert len(_made(ctx)["items"]) == 3


@ffmpeg_only
def test_the_same_recording_gives_the_same_thumbnails(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    thumbnails(ctx)
    first = [Path(card["file"]).read_bytes() for card in _made(ctx)["items"]]
    ctx._shared["forced"] = {"thumbnails"}
    thumbnails(ctx)
    assert [Path(card["file"]).read_bytes() for card in _made(ctx)["items"]] == first


@ffmpeg_only
def test_a_very_short_recording_and_one_without_words_still_work(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=10:duration=0.6",
            "-pix_fmt",
            "yuv420p",
            str(ctx.take / "take.mp4"),
        ],
        check=True,
    )
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = [dict(edl["pieces"][0], src0=0.0, src1=0.6)]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    write_artifact(ctx.w("words.json"), "words", [])
    thumbnails(ctx)
    assert len(_made(ctx)["items"]) >= 1


def test_a_designed_thumbnail_says_whether_a_generated_picture_shows(ctx_factory, tmp_path, monkeypatch):
    """By every picture in it, not only the first; and the file it was said of."""
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    thumbnails(ctx)
    for item in _made(ctx)["items"]:
        assert item["generated"] is False and item["sha256"] == made_facts.sha256_of(Path(item["file"]))
    pictures = [{"t": 1.0, "path": "a.png"}, {"t": None, "path": "insert.png"}]
    facts = {"offset": 0.0, "ingest": read_artifact(ctx.w("ingest.json"), "ingest"), "material": {"shots": []}}
    for made in (True, None, False):
        facts["material"]["shots"] = [{"t": None, "path": "insert.png", "generated": made}]
        assert stage_module._generated_in(ctx, pictures, facts) is made
    monkeypatch.setattr(made_facts, "look", lambda *_a, **_k: made_facts.Facts(found={"x": "clip"}))
    assert stage_module._generated_in(ctx, [{"t": 1.0}, {"t": 2.0}], facts) is True, (
        "the second half of a before and after counts"
    )


def test_named_formats_that_do_not_fit_are_said_and_others_are_made(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film", **{"thumbnails.formats": ["chart", "episode"]})
    thumbnails(ctx)
    items = _made(ctx)["items"]
    assert len(items) == 3 and all("does not support the layout" in " ".join(item["notices"]) for item in items)


@ffmpeg_only
def test_a_picture_that_ends_before_the_sound_costs_no_thumbnail(ctx_factory, tmp_path, monkeypatch):
    """The last shot of the edit has sound and no picture: the others are still there."""
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film")
    whole, short = ctx.take / "take.mp4", tmp_path / "short.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(whole), "-t", "7.9", "-c", "copy", "-an", str(short)], check=True)
    short.replace(whole)
    thumbnails(ctx)
    items = _made(ctx)["items"]
    assert items and all(item["take_t"] is None or item["take_t"] < 8 for item in items)


@ffmpeg_only
def test_a_full_disk_is_said_in_plain_words(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film", **{"thumbnails.count": 1})

    def full(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(stage_module, "save_set", full)
    with pytest.raises(RushesError, match="could not be kept: No space left") as caught:
        thumbnails(ctx)
    assert "free some disk space" in caught.value.fix


@ffmpeg_only
def test_ideas_are_written_and_compared_before_anything_is_drawn(ctx_factory, tmp_path, monkeypatch):
    ctx = _recording(ctx_factory, tmp_path, monkeypatch, "film", **{"thumbnails.count": 1})
    order: list[str] = []
    for module, name in (
        (design_set.thinking, "write"),
        (design_set.thinking, "compare"),
        (design_set, "draw"),
        (rounds, "draw"),
    ):
        real = getattr(module, name)
        monkeypatch.setattr(module, name, lambda *a, _real=real, _name=name, **k: (order.append(_name), _real(*a, **k))[1])
    thumbnails(ctx)
    assert order[:3] == ["write", "compare", "draw"] and len(_made(ctx)["ideas"]) >= LEAST
