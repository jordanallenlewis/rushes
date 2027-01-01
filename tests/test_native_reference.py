"""Batches of reference pictures. Scoring the finished video keeps the Python path."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from rushes import native
from rushes.cache import fingerprint_modules
from rushes.look import picture, read
from rushes.look.frames import Video
from rushes.native import reference
from tests.native_decisions import built, modes, same


def _colour(pic):
    few = cv2.resize(pic, (96, 54), interpolation=cv2.INTER_AREA).reshape(-1, 3)
    r, g, b = (few // 12).astype(np.int32).T
    codes = r * 10000 + g * 100 + b
    colour = np.median(few[codes == np.bincount(codes).argmax()], axis=0)
    near = np.abs(few.astype(np.int16) - colour).max(axis=1) <= 9
    if near.mean() < 0.62 or colour.max() < 6:
        return None
    return tuple(map(float, colour))


def _frame(pics):
    h, w = pics[0].shape[:2]
    top = [p[:2].reshape(-1, 3) for p in pics]
    side = [p[:, :2].reshape(-1, 3) for p in pics]
    corner = np.median(np.concatenate(top + side), axis=0)
    sizes = {}
    for name, edge in (("across", top), ("down", side)):
        hue = np.median(np.concatenate(edge), axis=0)
        off = np.max([np.abs(p.astype(np.int16) - hue).max(axis=2) for p in pics], axis=0)
        if name == "down":
            off = off.T
        plain = np.percentile(off, 97, axis=1) <= 16
        best = 0.0
        if plain[0] and plain[-1] and not plain.all() and picture._straight(off, plain):
            best = min(int(np.argmin(plain)), int(np.argmin(plain[::-1]))) / len(plain)
        sizes[name] = round(best, 3) if best >= 0.02 else 0.0
        if sizes[name]:
            corner = hue
    y, x = round(sizes["across"] * h), round(sizes["down"] * w)
    inside = [p[y : h - y, x : w - x] for p in pics]
    told = float(np.mean([(np.abs(p.astype(np.int16) - corner).max(axis=2) <= 16).mean() for p in inside])) < 0.4
    return {**(sizes if told else {"across": 0.0, "down": 0.0}), "colour": tuple(map(float, corner)), "told": told}


def _pics(rng, case):
    h, w = ((54, 96), (96, 54), (35, 65), (17, 32), (64, 40), (90, 160))[case % 6]
    pics = rng.integers(0, 256, (1 + case % 5, h, w, 3), np.uint8)
    for i, p in enumerate(pics):
        if (case + i) % 3 == 0:
            c = rng.integers(0, 256, 3)
            p[: int(h * rng.choice([0.6, 0.62, 0.8, 1]))] = c
        elif (case + i) % 3 == 1:
            p[:] = rng.choice([0, 5, 6, 120, 248])
            p[:, w // 2 :] = rng.choice([4, 6, 128, 255])
        if case % 7 in (1, 3):
            p[:3] = p[-3:] = [1, 1, 1]
        if case % 7 in (2, 3):
            p[:, :3] = p[:, -3:] = [135, 129, 120]
    return list(pics[:, ::-1])


@built
def test_reference_batches_and_report_bytes(monkeypatch):
    calls = []
    colours = reference.colours

    def counted(pics):
        result = colours(pics)
        assert result is not None
        calls.append(len(result))
        return result

    monkeypatch.setattr(reference, "colours", counted)
    rng = np.random.default_rng(197)
    for case in range(510):
        calls.clear()
        pics = _pics(rng, case)
        h, w = pics[0].shape[:2]
        fps = (25, 30, 24000 / 1001, 30000 / 1001)[case % 4]
        v = Video(Path("take.mp4"), (w, h), fps, float(len(pics)), False, "")
        looks = [(round(i * fps) / fps, p) for i, p in enumerate(pics)]
        same(picture.frame_of(pics), _frame(pics))
        want = [_colour(pic) for pic in pics]
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        same(read._colours_of(pics), want)
        before, after = {}, {}
        read._frame(before, v, looks)
        assert not calls
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        same(read._colours_of(pics), want)
        read._frame(after, v, looks)
        assert calls == [len(pics), len(pics)]
        same(after, before)
        assert json.dumps(after, ensure_ascii=False).encode() == json.dumps(before, ensure_ascii=False).encode()


@built
def test_half_colours_lowest_tied_bin_and_exact_threshold(monkeypatch):
    pics = np.full((4, 54, 96, 3), 200, np.uint8)
    flat = pics.reshape(4, -1, 3)
    flat[0, :2592] = [23, 23, 23]
    flat[0, 2592:] = [24, 24, 24]
    flat[1, :2592] = 201
    flat[2, :3214] = 0
    flat[3, :3215] = 0
    flat[2:] = 255 - flat[2:]
    want = [(23.0, 23.0, 23.0), (200.5, 200.5, 200.5), None, (255.0, 255.0, 255.0)]
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    same(reference.colours(pics), want)
    same(reference.colours(pics[:0]), [])
    assert reference.colours(pics[:, :, :-1]) is None
    assert reference.colours(pics.astype(np.float32)) is None
    modes(monkeypatch, "reference_colours", lambda: reference.colours(pics))
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    monkeypatch.delitem(native.differences, "reference_colours", raising=False)
    same(read._colours_of(list(pics)), want)
    assert native.differences["reference_colours"] == 0


def test_finished_video_is_measured_without_loading_blood(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from rushes import cli
    from rushes.look import match, save

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda *_: pytest.fail("the score loaded Blood"))
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "master.mp4").touch()
    prof = SimpleNamespace(name="sample", path=tmp_path / "sample.toml", get={}.get)
    monkeypatch.setattr(save, "load", lambda *_: {"reading": {}, "kept": []})
    monkeypatch.setattr(cli, "_outdir", lambda *_: tmp_path)
    monkeypatch.setattr(Video, "open", lambda path, stop: Video(path, (96, 54), 25, 1.0, False, ""))
    monkeypatch.setattr(Video, "each", lambda *_: iter([np.full((54, 96, 3), 180, np.uint8)]))
    monkeypatch.setattr(read.shots, "read", lambda _: read.shots.Shots(seconds=1.0))
    monkeypatch.setattr(read.passing, "seen", lambda *_: [])
    monkeypatch.setattr(read.sound, "read", lambda *_: {})
    monkeypatch.setattr(match, "compare", lambda original, finished, kept: finished)
    out = cli._look_match(tmp_path, prof, None)
    assert out["values"]["picture.drawn"]["value"] == 1.0
    assert "rushes.native.reference" not in fingerprint_modules("rushes.look.read")
