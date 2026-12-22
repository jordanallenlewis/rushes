"""A note drawn on the frame (#601) reaches whoever applies it with a still of that frame, the shape drawn on it."""

from __future__ import annotations

import io

from PIL import Image

from rushes import note_still

RED = (255, 0, 0)


def _png(w: int, h: int) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), (0, 0, 0)).save(b, "PNG")
    return b.getvalue()


def _lit(im: Image.Image, x: int, y: int) -> bool:
    r, g, b = im.convert("RGB").getpixel((x, y))
    return r > 200 and g < 80 and b < 80


def test_a_box_is_drawn_in_fractions_of_the_frame_also_on_a_vertical_master():
    for w, h in ((320, 180), (180, 320)):  # a 16:9 master, and a 9:16 reframe: fractions of the picture itself
        im = Image.open(io.BytesIO(note_still.draw(_png(w, h), {"shape": "box", "x0": 0.25, "y0": 0.5, "x1": 0.75, "y1": 0.9})))
        assert im.size == (w, h)
        assert _lit(im, int(0.25 * w), int(0.7 * h)) and _lit(im, int(0.5 * w), int(0.9 * h) - 1)
        assert not _lit(im, int(0.5 * w), int(0.7 * h))  # the inside stays the picture


def test_a_circle_and_an_arrow_are_drawn_where_they_point():
    im = Image.open(io.BytesIO(note_still.draw(_png(320, 180), {"shape": "circle", "x0": 0.1, "y0": 0.1, "x1": 0.5, "y1": 0.9})))
    assert _lit(im, 96, 18) and not _lit(im, 32, 18) and not _lit(im, 96, 90)  # on the ring, not the corner or centre
    im = Image.open(io.BytesIO(note_still.draw(_png(320, 180), {"shape": "arrow", "x0": 0.1, "y0": 0.5, "x1": 0.9, "y1": 0.5})))
    assert _lit(im, 160, 90) and _lit(im, 287, 90) and not _lit(im, 160, 20)


def test_the_stills_are_written_for_the_marked_notes_left_and_named_in_them(tmp_path, monkeypatch):
    run = tmp_path / "run"
    (run / "out").mkdir(parents=True)
    (run / "out" / "master.mp4").write_bytes(b"x")
    (run / "work" / "draft").mkdir(parents=True)
    (run / "work" / "draft" / "draft.mp4").write_bytes(b"x")
    asked = []

    def grab(video, t, height):
        asked.append((video.name, round(t, 3), height))
        return _png(320, 180)

    monkeypatch.setattr(note_still, "frame_png", grab)
    monkeypatch.setattr(note_still, "_offset", lambda run: 0.5)  # a held lead-in in front of the edit
    mark = {"shape": "box", "x0": 0.1, "y0": 0.1, "x1": 0.2, "y1": 0.2}
    left = [
        {"t": 2.0, "text": "make this pop", "near": [], "mark": mark | {"version": "master"}},
        {"t": 3.0, "text": "and this", "near": [], "mark": mark | {"version": "draft"}},
        {"t": 4.0, "text": "plain note", "near": []},
    ]
    warns = note_still.write(run, left)
    assert warns == []
    assert asked == [("master.mp4", 2.5, note_still.HEIGHT), ("draft.mp4", 3.5, note_still.HEIGHT)]
    for n in left[:2]:
        p = run / n["still"]
        assert p.parent == run / "work" / "notes" and p.suffix == ".png" and p.is_file()
    assert "still" not in left[2]
    again = [dict(n) for n in left]
    note_still.write(run, again)
    assert [n.get("still") for n in again] == [n.get("still") for n in left]  # the same note, the same file


def test_apply_names_the_still_in_the_note_left_for_the_agent_and_a_dry_run_writes_none(tmp_path, monkeypatch):
    import json

    from rushes import feedback as fb
    from rushes.profiles import Profile

    from .test_feedback import _doc, _synthetic_run

    take, run, _p = _synthetic_run(tmp_path)
    (run / "out").mkdir(exist_ok=True)
    (run / "out" / "master.mp4").write_bytes(b"x")
    monkeypatch.setattr(note_still, "frame_png", lambda video, t, height: _png(320, 180))
    mark = {"shape": "circle", "x0": 0.1, "y0": 0.1, "x1": 0.3, "y1": 0.3, "version": "master"}
    (take / "feedback.json").write_text(json.dumps(_doc(notes=[{"t": 0.5, "text": "make this one pop", "mark": mark}])))
    base = Profile(name="t", path=tmp_path / "t.toml", values={})

    class C:
        def __init__(self):
            self.take, self.outdir, self.profile = take, run, base

        def p(self, k, d=None):
            return self.profile.get(k, d)

    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    dry = fb.apply_to_run(C(), base, dry_run=True)
    assert "still" not in dry["for_agent"]["notes"][0] and not (run / note_still.DIR).exists()
    d = fb.apply_to_run(C(), base)
    n = d["for_agent"]["notes"][0]
    assert n["mark"]["shape"] == "circle" and (run / n["still"]).is_file()


def test_without_the_picture_a_marked_note_is_left_without_a_still_and_says_why(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    left = [{"t": 1.0, "text": "this", "near": [], "mark": {"shape": "box", "x0": 0, "y0": 0, "x1": 1, "y1": 1}}]
    warns = note_still.write(run, left)
    assert "still" not in left[0] and warns and "no master" in warns[0]
