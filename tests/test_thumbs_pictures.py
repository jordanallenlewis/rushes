"""Picture selection on synthetic footage, including the portrait boundary."""

import subprocess

import numpy as np
from PIL import Image

from rushes.artifacts import read_artifact, write_artifact
from rushes.stages.thumbnails import thumbnails
from rushes.thumbs import pick, pictures, poster

from .test_thumbs import _analysis, _row, _stage_ctx, ffmpeg_only
from .test_thumbs_speed import _ntsc_clip


@ffmpeg_only
def test_portraits_come_from_the_edit_and_keep_their_rank_with_story_hints(tmp_path):
    rush = _ntsc_clip(tmp_path)
    analysis = _analysis([_row(i / 5, 0.1, 0.02) for i in range(30)])
    edit = [(1, 2), (3, 4)]
    expected = pick.pick_frame_scores(analysis, rush, 3, measure=False, windows=edit)
    actual = pick.pick_frame_scores(analysis, rush, 3, measure=False, windows=edit, moments=[(3, 4)], position="bottom")
    assert expected and actual == expected
    assert all(any(a <= row["t"] <= b for a, b in edit) for row in actual)


def test_samples_honour_offsets_redactions_and_short_shots():
    plan = pictures.samples([(0, 10), (11, 11.2), (15, 18)], [(3, 3), (16, 17)], [(2, 4)], 24, 1)
    assert {shot for shot, _ in plan.values()} == {0, 1, 2}
    assert all(not 2.8 <= t <= 5.2 for t in plan)
    assert plan[17.5] == (2, 1)


def test_detail_and_headline_room_beat_blank_sky_and_clipping():
    frame = np.full((180, 320, 3), 90, np.uint8)
    frame[120:, 80:240:4] = [255, 140, 20]

    def score(rgb, position="auto"):
        return pictures.picture(rgb, pick.quality(rgb), position)[0]

    assert score(frame)["headline_position"] == "top"
    assert score(frame)["total"] > score(frame, "bottom")["total"]
    assert score(frame)["total"] > score(np.full_like(frame, 180))["total"]
    assert score(frame)["total"] > score(np.maximum(frame, 245))["total"]


def test_dissolve_is_not_the_lead_even_with_a_story_bonus():
    rng = np.random.default_rng(7)
    a, b = rng.uniform(0, 255, (2, 14, 24, 3))
    rows = [{"shot": 0, "t": i / 2, "total": score} for i, score in enumerate([1, 1.45, 1])]
    got = pictures.distinct(rows, {0: a, 0.5: (a + b) / 2, 1: b}, 2, 1)
    assert rows[1]["transition"]
    assert [r["t"] for r in got] == [0, 1]


@ffmpeg_only
def test_poster_uses_distinct_shots_and_retries_failed_lead(ctx_factory, tmp_path, monkeypatch):
    ctx = _stage_ctx(
        ctx_factory,
        tmp_path,
        face=False,
        **{"thumbnails.style": "poster", "thumbnails.poster.text": "TEST", "graphics.callouts": {"event": {"at": 9}}},
    )
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = [dict(edl["pieces"][0], src0=i, src1=i + 3) for i in (0, 4, 8)]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=10:duration=12",
            "-vf",
            "hflip=enable='between(t,4,7)',vflip=enable='gte(t,8)'",
            ctx.take / "take.mp4",
        ],
        check=True,
    )
    original = poster.render_poster
    attempts = []

    def render(*args, **kwargs):
        result = original(*args, **kwargs)
        attempts.append(result)
        if len(attempts) == 1:
            result.gates["legible_at_168"] = False
        return result

    monkeypatch.setattr(poster, "render_poster", render)
    thumbnails(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert cards[0]["pass"] and len(attempts) == 4
    # the picture that failed does not lead. (The three views are one pattern, mirrored: which comes first is near a tie.)
    lead = np.asarray(Image.open(ctx.o(cards[0]["file"])).convert("RGB"), np.float32)
    apart = [float(np.abs(lead - np.asarray(made.image.convert("RGB"), np.float32)).mean()) for made in attempts]
    assert apart[0] > 10 * min(apart[1:]), apart
    assert {c["frame_scores"]["shot"] for c in cards} == {0, 1, 2}
    for card in cards:
        assert all(card["frame_scores"][key] is None for key in ("expression", "eye_contact", "pose"))


@ffmpeg_only
def test_a_still_take_gives_one_card_and_says_so(ctx_factory, tmp_path):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "band"})
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "smptebars=size=320x180:rate=10:duration=12", ctx.take / "take.mp4"],
        check=True,
    )
    thumbnails(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert len(cards) == 1
    assert [p.name for p in ctx.o("thumbnails.json").parent.glob("thumbnail_*.jpg")] == ["thumbnail_1.jpg"]
    assert any("only 1 distinct usable frame for 3" in s for s in cards[0]["notices"])


def test_only_weak_stationary_detections_or_faces_outside_the_edit_are_ignored():
    track = [{"t": i / 5, "box": None} for i in range(500)]
    track[10].update(box=[0.4, 0.1, 0.06, 0.1], score=0.65)
    rush = {"faces": track, "face_engine": "face/yunet", "face_stats": {"jitter": 0.001}}
    assert not pick.presenter_faces(rush, [(1, 3)])
    track[10]["score"] = 0.9
    assert pick.presenter_faces(rush, [(1, 3)]) == [track[10]]
    assert not pick.presenter_faces(rush, [(4, 10)])


def test_promote_readable_staged_or_plain_card_with_its_image(tmp_path):
    from rushes.stages.thumbnails import _readable_first

    cards = []
    for i in range(3):
        path = tmp_path / f"thumbnail_{i + 1}.jpg"
        path.write_bytes(bytes([i]))
        cards.append({"file": str(path), "source_t": i, "gates": {"readable_at_168": i != 0, "text_readable_at_320": i != 1}})
    _readable_first(cards)
    assert cards[0]["source_t"] == 2
    assert (tmp_path / "thumbnail_1.jpg").read_bytes() == bytes([2])
