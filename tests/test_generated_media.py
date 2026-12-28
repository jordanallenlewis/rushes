"""The upload details say by themselves whether a video or its thumbnail holds generated pictures, clips or a voice, and
never say no when nobody can know (#1063)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from rushes import generated_media as M
from rushes import made_facts as F
from rushes.artifacts import read_artifact, write_artifact
from rushes.cli import main
from rushes.pipeline import Ctx, load_stages
from rushes.profiles import load
from rushes.stages import render as R
from rushes.stages import shorts as S
from tests.test_publish import short_cut
from tests.test_voiceover import fake_voice  # noqa: F401 - a fixture

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
YES, NO, NOT_KNOWN = M.YES, M.NO, M.NOT_KNOWN
META = {
    "thumbnail": "out/thumbnail_1.jpg",
    "snippet": {"title": "A title", "description": "d"},
    "status": {"privacyStatus": "private"},
}


WORDS = {"tier": "rules", "model": None, "attempts": [], "flags": []}  # a thumbnail's words, as its schema wants them


# ------------------------------------------------------------------------------------------- a run, step by step
def _record(file: Path, capability: str, *, provider="x", **more) -> Path:
    """What ``rushes.generate`` writes beside a file it made (records from before #1063 have no hash)."""
    file.parent.mkdir(parents=True, exist_ok=True)
    if not file.exists():
        file.write_bytes(f"{capability} {file.name}".encode())
    doc = {"schema": "rushes.generated-asset/1", "generated": True, "capability": capability, "provider": provider, **more}
    Path(f"{file}.json").write_text(json.dumps(doc))
    return file


def _known(file: Path) -> dict:
    return {"bytes": file.stat().st_size, "sha256": F.sha256_of(file)}


@pytest.fixture(autouse=True)
def _the_talk_has_a_length(monkeypatch):
    """The made-up recording of `Run` plays five seconds, like its ingest.json says."""
    real = F._length
    monkeypatch.setattr(F, "_length", lambda path, *ident: 5.0 if path.name == "talk.mp4" else real(path, *ident))


class Run:
    """A take and its run folder. Every way in puts something into them; `make` then finishes the files with the same
    functions of the stages that say what is in them (a whole run: `test_a_real_run_notes_it_in_the_finished_files`)."""

    def __init__(self, tmp_path: Path, asked=None, **values):
        self.take = tmp_path / "take"
        self.take.mkdir(parents=True, exist_ok=True)
        prof = load("talking-head", hardware="cpu")
        if asked is not None:
            prof.values["publish.synthetic_media"] = asked
        prof.values.update(values)
        self.ctx = Ctx(take=self.take, outdir=self.take / "_rushes" / "t", profile=prof)
        self.out = self.ctx.outdir / "out"
        (self.take / "talk.mp4").write_bytes(b"filmed")
        self.ing = {"main": str(self.take / "talk.mp4"), "duration": 5.0, "fps": 30.0}
        self.pieces = [{"src0": 0.0, "src1": 5.0, "f0": 0, "f1": 150}]
        self.overlays: list[dict] = []
        self.files: list[Path] = []
        self.cards: list[dict] = [self.card()]
        self.short_shows: set[str] | None = None  # the overlays the Short keeps; None: all

    def card(self, **more) -> dict:
        rest = {"brief": "b", "creative": WORDS, "compositor": {}, "gates": {}, "needs_a_look": False, "needs_a_look_reasons": []}
        return {**rest, "generated": False, "source_t": 1.0, **more}

    def broll(self, **span) -> None:
        n = len(self.overlays)
        self.overlays.append({"id": f"broll-{n:04d}", "owner": "broll", "clip": "x.mkv"})
        path = self.ctx.w("broll.json")
        spans = read_artifact(path, "broll")["spans"] if path.is_file() else []
        path.write_text(json.dumps({"reason": None, "spans": [*spans, {"id": f"b{n}", "overlay": f"broll-{n:04d}", **span}]}))

    def scene(self, **shown) -> None:
        self.overlays.append({"id": "scene-00", "owner": "scenes", "clip": "s.mkv"})
        self.ctx.w("scenes.json").write_text(json.dumps({"scenes": [{"id": "scene-00", **shown}]}))

    def package(self) -> None:
        meta = {**META, "video": str(self.out / "master.mp4"), "thumbnail": str(self.out / "thumbnail_1.jpg")}
        M.start(self.ctx.o("meta.json"), meta, self.ctx.profile)

    def render(self) -> None:
        master = self.ctx.o("master.mp4")
        master.write_bytes(b"the finished video")
        self.ctx.w("ingest.json").write_text(json.dumps(self.ing))
        for owner in {o["owner"] for o in self.overlays}:
            self.ctx.profile.values[f"{owner}.enabled"] = True
            box = {"x": 0, "y": 0, "w": 1, "h": 1}
            rows = [
                {"kind": "x", "out0": 0.0, "out1": 1.0, "box": box, "z": 1, **o} for o in self.overlays if o["owner"] == owner
            ]
            write_artifact(self.ctx.w("overlays") / f"{owner}.json", "overlays", {"owner": owner, "overlays": rows})
        for f in self.files:  # an outro, or the mark in the corner
            still = f.suffix == ".png"
            self.ctx.profile.values["render.watermark_image" if still else "render.outro"] = str(f)
            self.ctx.profile.values["render.watermark"] = still
        facts = R._generated(self.ctx, {"pieces": self.pieces})
        made = {"file": str(master), "runtime": 5.0, "generated": facts.record(master), "shown": {}}
        write_artifact(self.ctx.o("master.json"), "master", made)

    def shorts(self) -> None:
        short = self.ctx.o("short_1.mp4")
        short.write_bytes(b"a short")
        laid = [o for o in self.overlays if self.short_shows is None or o["id"] in self.short_shows]
        facts = S._generated(self.ctx, {"pieces": self.pieces}, {"overlays": laid}, 0, 210)
        row = {
            "file": str(short),
            "t0": 0.0,
            "t1": 5.0,
            "title": "Short",
            "text": "Short.",
            "cut_hash": short_cut(self.ctx.work, ["Short."]),
            "generated": facts.record(short),
            "shown": {},  # it shows nothing of others
        }
        write_artifact(self.ctx.o("shorts.json"), "shorts", [row])

    def thumbnails(self) -> None:
        from rushes.stages.thumbnails import _noted

        for k, card in enumerate(self.cards, 1):
            self.ctx.o(f"thumbnail_{k}.jpg").write_bytes(b"picture %d" % k)
            card["file"] = str(self.ctx.o(f"thumbnail_{k}.jpg"))
        write_artifact(self.ctx.o("thumbnails.json"), "thumbnails", {"items": _noted(self.ctx, self.ing, self.cards)})

    def make(self) -> Run:
        self.package(), self.render(), self.shorts(), self.thumbnails(), M.finish(self.ctx)
        return self

    def meta(self) -> dict:
        return read_artifact(self.ctx.o("meta.json"), "meta")

    def state(self, **stages) -> None:
        (self.ctx.outdir / "state.json").write_text(json.dumps({"stages": {k: {"status": v} for k, v in stages.items()}}))


# ---------------------------------------------------------------------------------------------- the ways out
@pytest.fixture
def sent(monkeypatch, capsys):
    """Every way a finished video leaves Rushes: ``sent(run)`` gives what each says, ``sent(run, "publish")`` one."""
    bodies: list[dict] = []
    monkeypatch.setattr("rushes.publish.gate.check_publishable", lambda *_, **__: None)

    def upload(meta, privacy=None, confirm_public=False):
        from rushes.publish.youtube import build_body

        bodies.append(build_body(meta, privacy, confirm_public)[0])
        return {"video_id": "v", "requested": "private", "read_back": "private"}

    monkeypatch.setattr("rushes.publish.youtube.upload", upload)
    named = {True: YES, False: NO, None: NOT_KNOWN}

    def publish(run, *more):
        bodies.clear()
        capsys.readouterr()
        rc = main(["publish", str(run.take), "--profile", "talking-head", "--out", str(run.ctx.outdir), "--json", *more])
        return rc, json.loads(capsys.readouterr().out)

    def dry(run, *more):
        rc, doc = publish(run, "--dry-run", *more)
        assert rc == 0 and not bodies
        doc = doc.get("data", doc)
        said = named[doc["body"]["status"].get("containsSyntheticMedia")]
        assert said == doc["generated"]["answer"]
        return said

    def real(run, *more):
        rc, _doc = publish(run, *more)
        if rc:  # it is asked, and nothing left the computer
            assert rc == 4 and not bodies
            return NOT_KNOWN
        return named[bodies[0]["status"]["containsSyntheticMedia"]]

    def by_hand(run, *_):  # out/meta.json and the page of the Studio, which shows its sentence
        meta = run.meta()
        assert (meta["generated"]["text"] != "") or meta["generated"]["answer"] == NO
        assert named[meta["status"].get("containsSyntheticMedia")] == meta["generated"]["answer"]
        return meta["generated"]["answer"]

    ways = {"publish": real, "dry run": dry, "by hand": by_hand}
    ways["target none"] = lambda run, *more: dry(run, "--set", "publish.target=none", *more)
    ways["short"] = lambda run, *more: real(run, "--short", "1", *more)
    ways["short, dry run"] = lambda run, *more: dry(run, "--short", "1", *more)

    def ask(run, way=None, *more):
        return ways[way](run, *more) if way else {name: go(run) for name, go in ways.items()}

    return ask


# ----------------------------------------------------------------------------------------------- the ways in
def _renamed_voice(r, hashed: bool, name="demo.mkv"):
    film = r.take / name
    film.write_bytes(b"narrated")
    r.ing["main"] = str(film)
    files = {"files": {"screen.mkv": _known(film)}} if hashed else {}
    (r.take / "voiceover.json").write_text(json.dumps({"schema": "rushes.voiceover/1", "generated": True, **files}))


def _narrated(r, name="screen.mkv"):
    _renamed_voice(r, False, name)


def _own_sound(r, name="line.wav", capability="voice"):
    r.ing["audio_file"] = str(_record(r.take / name, capability))


def _main_is(r, file):
    r.ing["main"] = str(file)


def _clips(r, *, kept: bool):
    _record(r.take / "two.mp4", "video_clip", duration_s=4.0)
    r.ing["clips"] = [{"file": "talk.mp4", "t0": 0.0, "t1": 5.0}, {"file": "two.mp4", "t0": 5.0, "t1": 9.0}]
    if kept:
        r.pieces.append({"src0": 6.0, "src1": 8.0, "f0": 150, "f1": 210})


def _still_file(r):
    r.ctx.w("broll").mkdir(parents=True, exist_ok=True)
    r.ctx.w("broll/still-00.mkv").write_bytes(b"still")


def _embedded(path: Path, text: str | None = None) -> Path:
    """A made picture that was copied without its record: the note inside it is all there is."""
    from PIL import PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("rushes.generate", text or json.dumps({"generated": True, "capability": "image", "provider": "x"}))
    Image.new("RGB", (8, 8)).save(path, pnginfo=info)
    return path


def _montage(r, generated):
    clip = r.take / "opener.mp4"
    clip.write_bytes(b"wall")
    doc = {"clip": str(clip), "steps": [], "gates": {}}
    if generated is not None:
        doc["generated"] = {"found": generated, "unsure": [], "bytes": clip.stat().st_size}
    clip.with_suffix(".json").write_text(json.dumps(doc))
    r.files.append(clip)


def _templates(r):
    r.ctx.profile.values["brand_values.templates_dir"] = str(r.take / "cards")
    _record(r.take / "cards" / "stat-card" / "bg.png", "image")
    r.overlays.append({"id": "stat", "owner": "graphics", "clip": "g.mov"})


def _music(r):
    r.ctx.w("audio.json").write_text(json.dumps({"generated_music": {"generated": True, "provider": "x"}}))


def _bed(made):
    asset = {"kind": "music", "origin": "library", **({"made": made} if made else {})}
    return lambda r: r.ctx.w("audio.json").write_text(
        json.dumps({"sound": {"assets": [asset, {"kind": "music", "origin": "pack"}]}})
    )


def _spoken_outro(r):
    folder = r.take.parent / "outro"
    folder.mkdir()
    (folder / "screen.mkv").write_bytes(b"narrated")
    (folder / "voiceover.json").write_text('{"generated": true}')
    r.files.append(folder / "screen.mkv")


def _source_card(**noted):
    def put(r):
        r.overlays.append({"id": "source-card-0000", "owner": "cards", "clip": "c.mov"})
        r.ctx.w("cards.json").write_text(json.dumps({"cards": [{"overlay": "source-card-0000", **noted}]}))

    return put


def _linked(r):
    _record(r.take.parent / "gen" / "a.mp4", "video_clip")
    (r.take / "b.mp4").symlink_to(r.take.parent / "gen" / "a.mp4")
    _main_is(r, r.take / "b.mp4")


def _template_clip(r):
    _templates(r)
    for f in (r.take / "cards" / "stat-card").iterdir():
        f.unlink()
    _record(r.take / "cards" / "stat-card" / "bg.mp4", "video_clip")


def _still_of_presenter(r):
    still = _record(r.take / "me.png", "image")
    r.ctx.profile.values["thumbnails.subject_still"] = [str(still)]
    r.cards = [r.card(source_t=None, subject_source={"kind": "still", "reason": "r", "path": str(still)})]


A_CLIP, A_PICTURE, A_VOICE = "a generated clip", "a generated picture", "a generated voice"
IN_THUMB = "a generated picture in the thumbnail"
# way in -> (what puts it there, the answer for the video, for its Short, what the sentence names)
WAYS_IN = {
    "nothing generated": (lambda r: None, NO, NO, None),
    "B-roll made from a prompt": (lambda r: r.broll(generated={"provider": "x", "asset": "a.mp4"}), YES, YES, A_CLIP),
    "a still made from a prompt": (
        lambda r: r.broll(generated={"provider": "x", "asset": "a.mp4", "capability": "image"}), YES, YES, A_PICTURE),
    "a made clip put in by hand": (lambda r: r.broll(made="clip", file="a.mp4"), YES, YES, A_CLIP),
    "a made still on the storyboard": (lambda r: r.broll(made="picture", file="still-00.mkv"), YES, YES, A_PICTURE),
    "filmed B-roll": (lambda r: r.broll(made="none", file="a.mp4"), NO, NO, None),
    "B-roll nobody could check": (lambda r: r.broll(made="unknown", file="a.mp4"), NOT_KNOWN, NOT_KNOWN, None),
    "B-roll noted before this change, its file there": (
        lambda r: r.broll(file=str(_record(r.take / "a.mp4", "video_clip"))), YES, YES, A_CLIP),
    "B-roll noted before this change, its file gone": (lambda r: r.broll(file="/gone/a.mp4"), NOT_KNOWN, NOT_KNOWN, None),
    "a scene of made pictures": (lambda r: r.scene(pictures=[{"file": "p.png", "generated": True}]), YES, YES, A_PICTURE),
    "a scene drawn with icons": (lambda r: r.scene(style="icons"), NO, NO, None),
    "a narrated screen recording": (_narrated, YES, YES, A_VOICE),
    "a narrated recording, renamed": (lambda r: _renamed_voice(r, True), YES, YES, A_VOICE),
    "an older narrated recording, renamed": (lambda r: _renamed_voice(r, False), NOT_KNOWN, NOT_KNOWN, None),
    "a made voice as the separate sound": (_own_sound, YES, YES, A_VOICE),
    "a made voice under the narrated recording's name": (lambda r: _own_sound(r, "narration.wav"), YES, YES, A_VOICE),
    "the sound of a made clip": (lambda r: _own_sound(r, "a.mp4", "video_clip"), NOT_KNOWN, NOT_KNOWN, None),
    "a made clip as the recording": (lambda r: _main_is(r, _record(r.take / "a.mp4", "video_clip")), YES, YES, A_CLIP),
    "a made clip as the camera": (lambda r: r.ing.update(cam=str(_record(r.take / "a.mp4", "video_clip"))), YES, YES, A_CLIP),
    "a made clip among joined ones": (lambda r: _clips(r, kept=True), YES, YES, A_CLIP),
    "a made clip that was cut out": (lambda r: _clips(r, kept=False), NO, NO, None),
    "a made clip as the outro": (lambda r: r.files.append(_record(r.take / "outro.mp4", "video_clip", duration_s=2.0)), YES, NO, A_CLIP),
    "a made picture as the mark": (lambda r: r.files.append(_embedded(r.take / "logo.png")), YES, NO, A_PICTURE),
    "a mark whose inner note is damaged": (
        lambda r: r.files.append(_embedded(r.take / "logo.png", '{"generated": tr')), NOT_KNOWN, NO, None),
    "a montage of made pictures": (lambda r: _montage(r, ["picture"]), YES, NO, A_PICTURE),
    "a montage from before this change": (lambda r: _montage(r, None), NOT_KNOWN, NO, None),
    "a made picture in the card templates": (_templates, NOT_KNOWN, NOT_KNOWN, None),
    "a made music bed": (_music, NOT_KNOWN, NOT_KNOWN, None),
    "a made track of the person's library": (_bed("music"), NOT_KNOWN, NOT_KNOWN, None),
    "a track of the person's own": (_bed("none"), NO, NO, None),
    "a track of the person's own, by the default sound chain": (
        lambda r: r.ctx.w("audio.json").write_text(json.dumps(
            {"steps": ["music bed a.wav, ducked"], "sound": {"assets": [{"kind": "music", "origin": "path", "made": "none"}]}})),
        NO, NO, None),
    "a track nobody noted": (_bed(None), NOT_KNOWN, NOT_KNOWN, None),
    "a made picture on a source card": (_source_card(made="picture", capture_kind="screenshot"), YES, YES, A_PICTURE),
    "a source card nobody noted": (_source_card(capture_kind="html"), NOT_KNOWN, NOT_KNOWN, None),
    "a web page on a source card": (_source_card(capture_kind="network"), NO, NO, None),
    "a link to a made clip": (_linked, YES, YES, A_CLIP),
    "a made clip in the card templates": (_template_clip, NOT_KNOWN, NOT_KNOWN, None),
    "an outro with a made voice": (_spoken_outro, YES, NO, A_VOICE),
    "a clip laid over by another step": (
        lambda r: r.overlays.append({"id": "p", "owner": "plugin", "clip": str(_record(r.take / "a.mp4", "video_clip"))}),
        YES, YES, A_CLIP),
    "a scene put in by hand": (
        lambda r: r.overlays.append(
            {"id": "s", "owner": "scenes", "reason": "by hand", "clip": str(_record(r.take / "a.mp4", "video_clip"))}),
        YES, YES, A_CLIP),
    "a scene nobody noted": (lambda r: r.overlays.append({"id": "s", "owner": "scenes", "clip": "s.mkv"}), NOT_KNOWN, NOT_KNOWN, None),
    "a drawn plate": (lambda r: r.files.append(_record(r.take / "plate.png", "image", provider="none")), NO, NO, None),
    "a made picture in the thumbnail": (lambda r: r.cards.insert(0, r.card(generated=True)), YES, NO, IN_THUMB),
    "a thumbnail nobody could check": (lambda r: r.cards.insert(0, r.card(generated=None)), NOT_KNOWN, NO, None),
    "a made photo of the presenter": (_still_of_presenter, YES, NO, IN_THUMB),
    "a made picture on another thumbnail": (lambda r: r.cards.append(r.card(generated=True)), NO, NO, None),
}  # fmt: skip


@pytest.mark.parametrize("way", list(WAYS_IN))
def test_every_way_in_and_out(tmp_path, sent, way):
    """One table: each way a generated picture, clip, voice or thumbnail gets into a video, against each way it leaves."""
    put, video, short, name = WAYS_IN[way]
    run = Run(tmp_path)
    put(run)
    run.make()
    assert sent(run) == {
        **dict.fromkeys(("publish", "dry run", "by hand", "target none"), video),
        **dict.fromkeys(("short", "short, dry run"), short),
    }
    if video == YES:
        assert name in run.meta()["generated"]["text"]


def test_it_is_all_named_in_one_sentence(tmp_path):
    run = Run(tmp_path)
    _narrated(run)
    still = {"provider": "x", "capability": "image"}
    run.broll(generated={"provider": "x"}, file="a.mp4")
    run.broll(generated=still, file="b.mp4")
    run.broll(generated=still, file="c.mp4")
    run.broll(generated={"provider": "x"}, file="a.mp4")  # the same clip again is still one clip
    run.cards.insert(0, run.card(generated=True))
    assert run.make().meta()["generated"]["text"] == (
        "Marked as containing generated media: it has generated pictures, a generated clip, a generated voice and "
        "a generated picture in the thumbnail."
    )


def test_another_thumbnail_with_a_generated_picture_is_named_for_who_uses_it(tmp_path):
    run = Run(tmp_path)
    run.cards.append(run.card(generated=True))
    kept = run.make().meta()["generated"]
    assert kept["answer"] == NO and kept["text"].startswith("thumbnail_2.jpg shows a generated picture")


# ----------------------------------------------------------------------------------------- the person's choice
@pytest.mark.parametrize("told", [True, False])
def test_a_choice_by_hand_comes_first(tmp_path, sent, told):
    """Also when only the run was told (``rushes run --set``), the profile says nothing, and publish is called plainly."""
    run = Run(tmp_path, asked=told)
    if not told:
        run.broll(generated={"provider": "x"}, file="a.mp4")
    run.make()
    assert set(sent(run).values()) == {YES if told else NO}
    text = run.meta()["generated"]["text"]
    assert text == (
        "Marked as containing generated media, because you set it so."
        if told
        else "Not marked as containing generated media, because you set it so. It has a generated clip."
    )
    say = "publish.synthetic_media="
    assert sent(run, "publish", "--set", f"{say}{str(not told).lower()}") == (NO if told else YES)  # said again now
    assert sent(run, "publish", "--set", f"{say}auto") == (NO if told else YES)  # taken back: what was found counts
    run.ctx.profile.values["publish.synthetic_media"] = "auto"
    M.finish(run.ctx)  # a later run of one other step was not told: the choice stays
    assert run.meta()["generated"]["asked"] is told


def test_what_one_run_was_told_beats_the_profile_until_it_is_taken_back(tmp_path, sent, capsys, monkeypatch):
    """Many a profile holds ``false`` from the time when that was what everybody had."""
    run = Run(tmp_path, asked=True)
    run.ctx.profile.source["publish.synthetic_media"] = "--set"
    run.make()
    mine = tmp_path / "mine.toml"
    mine.write_text('extends = "talking-head"\n[publish]\nsynthetic_media = false\n')
    args = ["publish", str(run.take), "--profile", str(mine), "--out", str(run.ctx.outdir), "--dry-run"]
    assert main(args) == 0 and '"containsSyntheticMedia": true' in capsys.readouterr().out
    assert main([*args, "--set", "publish.synthetic_media=false"]) == 0
    assert '"containsSyntheticMedia": false' in capsys.readouterr().out
    run.ctx.profile = load("talking-head", hardware="cpu")
    M.finish(run.ctx)  # a later run of one step, told nothing
    assert run.meta()["generated"] | {"text": ""} == {
        "answer": YES, "asked": True, "by_run": True, "video": [], "thumbnail": False, "text": ""}  # fmt: skip
    monkeypatch.setattr("rushes.util.QUIET", False)
    run.make()  # a whole new run, told nothing: it starts from the profile, and says so
    assert run.meta()["generated"]["answer"] == NO
    assert "was true for the run before, not for this one" in capsys.readouterr().err


def test_auto_given_to_the_run_still_overrides_the_profile_at_publish(tmp_path, sent, monkeypatch, capsys):
    mine = tmp_path / "mine.toml"
    mine.write_text('extends = "talking-head"\n[publish]\nsynthetic_media = false\n')
    run = Run(tmp_path)
    run.ctx.profile = load(str(mine), hardware="cpu", overrides=["publish.synthetic_media=auto"])
    run.broll(made="clip", file="a.mp4")
    run.short_shows = set()
    run.make()
    profile = ["--profile", str(mine)]
    assert sent(run, "by hand") == YES
    assert sent(run, "publish", *profile) == sent(run, "dry run", *profile) == YES
    assert sent(run, "short", *profile) == NO
    assert sent(run, "publish", *profile, "--set", "publish.synthetic_media=false") == NO
    run.ctx.profile = load(str(mine), hardware="cpu")
    M.finish(run.ctx)
    assert sent(run, "by hand") == YES
    monkeypatch.setattr("rushes.util.QUIET", False)
    run.package()
    assert "was auto for the run before, not for this one: false" in capsys.readouterr().err


def test_the_profile_decides_for_a_run_that_was_told_nothing(tmp_path, sent):
    run = Run(tmp_path).make()
    for told in ("true", "false"):
        mine = tmp_path / f"{told}.toml"
        mine.write_text(f'extends = "talking-head"\n[publish]\nsynthetic_media = {told}\n')
        now = M.chosen(run.meta(), M.told(load(str(mine), hardware="cpu")))
        assert now == M.Choice(told == "true")


def test_a_choice_by_hand_answers_what_nobody_can_know(tmp_path, sent):
    run = Run(tmp_path)
    run.broll(made="unknown", file="a.mp4")
    run.make()
    assert sent(run, "publish") == NOT_KNOWN
    assert sent(run, "publish", "--set", "publish.synthetic_media=false") == NO
    assert sent(run, "publish", "--set", "publish.synthetic_media=true") == YES


def test_the_question_says_what_to_do(tmp_path, sent, capsys):
    run = Run(tmp_path)
    run.broll(made="unknown", file="a.mp4")
    run.make()
    args = ["publish", str(run.take), "--profile", "talking-head", "--out", str(run.ctx.outdir)]
    assert main(args) == 4
    said = capsys.readouterr().err
    assert "Not known whether it has generated media: nobody noted how a.mp4 was made." in said
    assert "--set publish.synthetic_media=true" in said and "--set publish.synthetic_media=false" in said
    assert main([*args, "--dry-run"]) == 0
    said = capsys.readouterr().out
    assert "containsSyntheticMedia" not in said and "Nothing is uploaded until that is known" in said


HAND = "publish.synthetic_media"


@pytest.mark.parametrize("own_profile", [None, False], ids=["profile auto", "profile false"])
@pytest.mark.parametrize("put", ["nothing generated", "a made clip put in by hand", "B-roll nobody could check"])
@pytest.mark.parametrize("written", [True, False])
def test_an_answer_written_into_the_file_is_the_persons(tmp_path, sent, put, written, own_profile):
    """``status.containsSyntheticMedia`` changed by hand in out/meta.json is sent, also when more steps run later."""
    run = Run(tmp_path)
    WAYS_IN[put][0](run)
    run.make()
    meta = run.meta()
    if meta["status"].get(M.FIELD) is written:
        return  # nothing to change
    meta["status"][M.FIELD] = written
    write_artifact(run.ctx.o("meta.json"), "meta", meta)
    more = []
    if own_profile is not None:
        mine = tmp_path / "mine.toml"
        mine.write_text(f'extends = "talking-head"\n[publish]\nsynthetic_media = {str(own_profile).lower()}\n')
        more = ["--profile", str(mine)]
    said = YES if written else NO
    assert sent(run, "publish", *more) == sent(run, "dry run", *more) == sent(run, "short", *more) == said
    assert sent(run, "publish", "--set", f"{HAND}={str(not written).lower()}") == (NO if written else YES)  # said again now
    M.finish(run.ctx)
    assert sent(run, "by hand") == said and "because you set it so" in run.meta()["generated"]["text"]
    M.reopen(run.ctx)  # the video is rendered again
    M.finish(run.ctx)
    assert sent(run, "by hand") == sent(run, "publish", *more) == said


@pytest.mark.parametrize("asked", [None, True, False])
@pytest.mark.parametrize("change", ["answer", "asked", "answer and status"])
def test_a_yes_written_anywhere_in_the_file_never_becomes_a_no(tmp_path, sent, change, asked):
    run = Run(tmp_path, asked=asked).make()
    meta = run.meta()
    if "answer" in change:
        meta["generated"]["answer"] = YES
    if "status" in change:
        meta["status"][M.FIELD] = True
    if change == "asked":
        meta["generated"]["asked"] = True
    write_artifact(run.ctx.o("meta.json"), "meta", meta)
    assert sent(run, "publish") == YES


@pytest.mark.parametrize("asked", [None, True, False])
@pytest.mark.parametrize("put", ["nothing generated", "a made clip put in by hand", "B-roll nobody could check"])
def test_what_rushes_wrote_itself_is_no_choice_by_hand(tmp_path, put, asked):
    run = Run(tmp_path, asked=asked)
    WAYS_IN[put][0](run)
    for step in (run.package, run.make):
        step()
        assert M._written(run.meta()["status"], run.meta()["generated"]) is None


def test_an_odd_word_in_place_of_yes_or_no_is_not_sent_as_no(tmp_path, sent):
    run = Run(tmp_path).make()
    path = run.ctx.o("meta.json")
    clean = path.read_text()
    path.write_text(clean.replace('"containsSyntheticMedia": false', '"containsSyntheticMedia": "Yes"'))
    assert path.read_text() != clean and sent(run, "publish") == YES
    path.write_text(clean.replace('"containsSyntheticMedia": false', '"containsSyntheticMedia": "perhaps"'))
    before = path.read_text()
    args = ["publish", str(run.take), "--profile", "talking-head", "--out", str(run.ctx.outdir)]
    assert main(args) == 2
    assert sent(run, "publish", "--set", f"{HAND}=true") == YES
    M.finish(run.ctx)
    assert path.read_text() == before  # what the person wrote stays, for them to put right
    run.package()
    assert run.meta()["generated"]["answer"] == NOT_KNOWN


def test_a_choice_that_ends_when_an_earlier_result_is_brought_back_is_said(tmp_path, capsys, monkeypatch):
    """The real way through ``rushes.kept``: the package step's earlier out/meta.json is put over the one of now."""
    from rushes import kept

    monkeypatch.setattr("rushes.util.QUIET", False)
    run = Run(tmp_path).make()
    path = run.ctx.o("meta.json")
    first = path.read_text()
    meta = run.meta()
    meta["status"][M.FIELD] = True  # a person's yes
    write_artifact(path, "meta", meta)
    monkeypatch.setattr(kept, "_put_back", lambda *_: bool(path.write_text(first)))
    assert kept._restore(run.ctx, SimpleNamespace(name="package"), "k") is True
    assert "was true for the run before, not for this one: auto" in capsys.readouterr().err
    kept._restore(run.ctx, SimpleNamespace(name="package"), "k")
    assert "for the run before" not in capsys.readouterr().err  # nothing was lost
    write_artifact(path, "meta", meta)
    meta["snippet"] = {"title": "Another", "description": "d"}
    for status in ({**meta["status"], M.FIELD: True}, {**meta["status"], M.FIELD: "perhaps"}):
        first = json.dumps({**meta, "schema": "rushes.meta/1", "status": status})
        write_artifact(path, "meta", {**meta, "snippet": META["snippet"]})
        kept._restore(run.ctx, SimpleNamespace(name="package"), "k")  # the same yes, then a word nobody can read
        assert "for the run before" not in capsys.readouterr().err


def test_a_word_for_yes_does_not_make_the_file_unusable(tmp_path):
    from rushes.pipeline import stale_reason

    run = Run(tmp_path).make()
    path = run.ctx.o("meta.json")
    path.write_text(path.read_text().replace('"containsSyntheticMedia": false', '"containsSyntheticMedia": "true"'))
    assert '"true"' in path.read_text() and stale_reason(path) is None


def test_an_older_mark_by_hand_beats_a_profile_that_says_false(tmp_path, sent):
    """``rushes publish`` sent what the file said, before Rushes looked by itself."""
    run = Run(tmp_path).make()
    meta = {**run.meta(), "status": {"privacyStatus": "private", M.FIELD: True}}
    del meta["generated"]
    write_artifact(run.ctx.o("meta.json"), "meta", meta)
    mine = tmp_path / "mine.toml"
    mine.write_text('extends = "talking-head"\n[publish]\nsynthetic_media = false\n')
    assert sent(run, "publish", "--profile", str(mine)) == YES


def test_an_upload_without_an_answer_is_refused(tmp_path):
    from rushes.publish.youtube import PublishError, upload

    with pytest.raises(PublishError, match="not known whether"):
        upload({**META, "video": str(tmp_path / "x.mp4")}, service=SimpleNamespace())


# --------------------------------------------------------------------------------------- unsure is never no
def _broken(name, text='{"scenes": ['):
    return lambda r: (r.ctx.w(name) if name != "voiceover.json" else r.take / name).write_text(text)


def _changed_after(r, name):
    file = r.take / name
    file.write_bytes(b"made")
    _record(file, "video_clip", **_known(file))
    file.write_bytes(b"made, then edited")
    _main_is(r, file)


UNSURE = {
    "a voice-over in the same folder that is not the recording": lambda r: (_narrated(r), _main_is(r, r.take / "talk.mp4")),
    "a voice-over lies beside a recording that may use it": lambda r: _narrated(r, "talk.mp4"),
    "the notes on the voice-over are damaged": lambda r: (_narrated(r), _broken("voiceover.json", '{"gen')(r)),
    "the scenes file is damaged": lambda r: (r.scene(pictures=[]), _broken("scenes.json")(r)),
    "the B-roll file is damaged": lambda r: (r.broll(made="none"), _broken("broll.json")(r)),
    "the B-roll file is gone": lambda r: (r.broll(made="none"), r.ctx.w("broll.json").unlink()),
    "the sound notes are damaged": lambda r: _broken("audio.json")(r),
    "the record of a file is damaged": lambda r: (r.take / "talk.mp4.json").write_text('{"schema":"rushes.generated-asset/1",'),
    "a file was edited after it was generated": lambda r: _changed_after(r, "a.mp4"),
    "a record is left whose file has another name now": lambda r: _record(r.take / "a.mp4", "video_clip").unlink(),
    "an older record is damaged": lambda r: (r.take / "talk.mp4.json").write_text('{"capability": "video-clip", "generated":'),
    "the record of a file lost its answer": lambda r: (r.take / "talk.mp4.json").write_text('{"capability": "video_clip"}'),
    "the record of a file lost its words": lambda r: (r.take / "talk.mp4.json").write_text(
        '{"schema": "rushes.generated-asset/1"}'
    ),
    "the notes on the voice-over are empty": lambda r: (_narrated(r), (r.take / "voiceover.json").write_text("{}")),
    "damaged notes on a voice-over that lies beside": lambda r: (
        _narrated(r),
        _main_is(r, r.take / "talk.mp4"),
        _broken("voiceover.json", "{")(r),
    ),
    "a music bed from before it was noted": lambda r: r.ctx.w("audio.json").write_text('{"steps": ["music bed a.wav, ducked"]}'),
    "a still from before it was noted": lambda r: (
        _still_file(r),
        r.broll(insert="gone.png", file=str(r.ctx.w("broll/still-00.mkv"))),
    ),
    "the recording is gone": lambda r: r.ing.update(main="/gone/x.mp4"),
}


@pytest.mark.parametrize("case", list(UNSURE))
def test_unsure_is_never_no(tmp_path, sent, case):
    run = Run(tmp_path)
    UNSURE[case](run)
    run.make()
    assert set(sent(run).values()) == {NOT_KNOWN}


@pytest.mark.parametrize("name", ["master.json", "thumbnails.json", "shorts.json"])
@pytest.mark.parametrize(
    "text", ["", "{", "[]", "{}", '{"items": 3, "generated": 3}', '{"generated": {"found": ["x"], "unsure": []}}']
)
def test_damaged_notes_beside_the_finished_files_are_not_known(tmp_path, name, text):
    run = Run(tmp_path).make()
    run.ctx.o(name).write_text(text)
    M.finish(run.ctx)
    assert run.meta()["generated"]["answer"] == (NO if name == "shorts.json" else NOT_KNOWN)


@pytest.mark.parametrize("damage", ["{", "{}", '{"schema":"rushes.master/1","file":"master.mp4","runtime":5}'])
def test_a_damaged_master_record_is_rebuilt_on_an_ordinary_render(tmp_path, monkeypatch, damage):
    from rushes.pipeline import run_stage

    run = Run(tmp_path).make()
    render = load_stages()["render"]
    monkeypatch.setattr(render, "fn", lambda _: run.render())
    assert run_stage(run.ctx, render)
    run.ctx.o("master.json").write_text(damage)
    M.finish(run.ctx)
    assert run.meta()["generated"]["answer"] == NOT_KNOWN
    assert run_stage(run.ctx, render)
    M.finish(run.ctx)
    assert run.meta()["generated"]["answer"] == NO


def test_a_damaged_file_never_ends_a_run(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("rushes.util.QUIET", False)
    run = Run(tmp_path)
    (run.take / "voiceover.json").write_text("{")
    run.scene()
    _broken("scenes.json")(run)
    run.make()  # nothing raised
    assert "WARNING: could not check for generated media" in capsys.readouterr().err
    run.package()
    whole = run.ctx.o("meta.json").read_text()
    run.ctx.o("meta.json").write_text(whole[:-9])
    M.finish(run.ctx)
    assert "WARNING: out/meta.json does not say" in capsys.readouterr().err


@pytest.mark.parametrize(
    "sidecar",
    [
        b"[]",
        b'{"t": 1}\n{"t": 2}\n',
        '{"lens":"35mm"}'.encode("utf-16"),
        b'{"generated":true}',
        b'{"schema":"another/1","generated":true}',
        b'{"capability":"transcript","generated":true}',
    ],
)
def test_another_programs_sidecar_does_not_mark_or_block_an_upload(tmp_path, sent, sidecar):
    run = Run(tmp_path)
    (run.take / "talk.mp4.json").write_bytes(sidecar)
    assert sent(run.make(), "publish") == NO


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_a_bad_byte_in_a_rushes_record_leaves_the_answer_unknown(tmp_path, monkeypatch, platform):
    from rushes import cache

    monkeypatch.setattr(cache, "_on_windows", lambda: platform == "win32")
    monkeypatch.setattr(cache.locale, "getencoding", lambda: "cp1252")
    clip = tmp_path / "clip.mp4"
    clip.touch()
    (tmp_path / "clip.mp4.json").write_bytes(b'{"schema":"rushes.generated-asset/1","generated":true,"note":"\xff"}')
    assert F.look(clip).generated is None


def test_files_that_are_not_records_say_nothing(tmp_path, sent):
    """The sidecars of other programs, the person's own notes and an unused made clip are no reason to ask."""
    run = Run(tmp_path)
    (run.take / "talk.mp4.json").write_text('{"lens": "35mm"}')
    (run.take / "voiceover.json").write_text('{"language":"English"}')
    (run.take / "notes.json").write_text("not json")
    (run.take / "talk.json").write_text('{"t": 1}\n{"t": 2}\n')  # lines, from another program
    (run.take / "list.mp4.json").write_text("[1, 2]")
    (run.take / ".#notes.json").symlink_to("me@host.1:2")  # an editor's lock
    (run.take / "deep.json").write_text("[" * 200_000)
    _record(run.take / "unused.mp4", "video_clip", duration_s=4.0)  # shorter than the talk, which is no copy of it then
    _record(run.take / "old-plate.png", "image").unlink()  # a picture is no recording under another name
    assert set(sent(run.make()).values()) == {NO}


# --------------------------------------------------------------------------- half-finished, older, changed later
def test_a_half_finished_run_is_not_known(tmp_path, sent):
    run = Run(tmp_path)
    run.package()
    assert sent(run, "by hand") == NOT_KNOWN and "has not finished" in run.meta()["generated"]["text"]
    M.finish(run.ctx)  # the run was asked to stop after the package step
    assert sent(run, "by hand") == NOT_KNOWN
    run.render()
    M.finish(run.ctx)
    assert sent(run, "by hand") == sent(run, "publish") == NOT_KNOWN  # its thumbnail is not made yet
    run.ctx.o("thumbnail_1.jpg").write_bytes(b"x")  # the step was stopped after its first picture
    M.finish(run.ctx)
    assert sent(run, "by hand") == sent(run, "publish") == NOT_KNOWN
    run.thumbnails()
    M.finish(run.ctx)
    assert sent(run, "by hand") == sent(run, "publish") == NO


def test_a_run_without_thumbnails_is_complete(tmp_path, sent):
    run = Run(tmp_path)
    run.package(), run.render(), run.state(thumbnails="skipped"), M.finish(run.ctx)
    assert sent(run, "by hand") == sent(run, "publish") == NO
    run.cards = []
    run.state(thumbnails="done")
    run.thumbnails()
    M.finish(run.ctx)
    assert sent(run, "by hand") == sent(run, "publish") == NO


def test_a_failed_thumbnail_step_leaves_a_video_without_one(tmp_path, sent):
    """Nothing but the video is uploaded then. A step that was only interrupted will still make one."""
    run = Run(tmp_path)
    run.package(), run.render()
    for more, said in (({"kind": "interrupted"}, NOT_KNOWN), ({"kind": "stage_failed"}, NO)):
        state = {"stages": {"thumbnails": {"status": "failed", **more}}}
        (run.ctx.outdir / "state.json").write_text(json.dumps(state))
        M.finish(run.ctx)
        assert sent(run, "by hand") == sent(run, "publish") == said


OLD_CARDS = {
    "a scene": ({"staged": {"concept": {}}}, YES),
    "a scene, by its background": ({"plates": [{"id": "scene", "kind": "generated-scene"}]}, YES),
    "a made background": ({"concept_key": {"plate": "provider + panel-1"}}, YES),
    "a made background that was only offered": ({"plates": [{"kind": "provider"}], "concept_key": {"plate": "procedural"}}, NOT_KNOWN),
    "anything else": ({"plates": [{"kind": "broll"}]}, NOT_KNOWN),
    "damaged words": ({"plates": 5, "concept_key": "x"}, NOT_KNOWN),
}  # fmt: skip


@pytest.mark.parametrize("card", list(OLD_CARDS))
def test_an_older_thumbnail_says_what_it_knows(tmp_path, sent, card):
    fields, said = OLD_CARDS[card]
    run = Run(tmp_path).make()
    items = [{"file": r"C:\old\out\thumbnail_1.jpg", **fields}]  # written on another system
    run.ctx.o("thumbnails.json").write_text(json.dumps({"schema": "rushes.thumbnails/1", "items": items}))
    assert sent(run, "publish") == sent(run, "dry run") == said


@pytest.mark.parametrize(("was", "said"), [(True, YES), (False, NOT_KNOWN)])
def test_an_older_project_is_asked_about_unless_the_person_had_set_it(tmp_path, sent, was, said):
    """Then the mark was true only when somebody set it, and false for everybody else."""
    run = Run(tmp_path).make()
    meta = {**run.meta(), "status": {"privacyStatus": "private", "containsSyntheticMedia": was}}
    del meta["generated"]
    write_artifact(run.ctx.o("meta.json"), "meta", meta)
    write_artifact(run.ctx.o("master.json"), "master", {"file": "master.mp4", "runtime": 5.0})
    [short] = read_artifact(run.ctx.o("shorts.json"), "shorts")
    del short["generated"]
    write_artifact(run.ctx.o("shorts.json"), "shorts", [short])
    assert sent(run, "publish") == sent(run, "short") == said
    M.finish(run.ctx)
    assert sent(run, "by hand") == said


def test_the_answer_is_only_read_later(tmp_path, sent):
    """The finished video still shows the clip, whatever becomes of the step, the take or the working files."""
    run = Run(tmp_path)
    run.broll(made="clip", file=str(_record(run.take / "a.mp4", "video_clip")))
    run.make()
    before = run.ctx.o("meta.json").stat().st_mtime_ns
    M.finish(run.ctx)
    assert run.ctx.o("meta.json").stat().st_mtime_ns == before  # nothing new: the file is left alone
    run.state(broll="skipped", thumbnails="done")
    for path in run.ctx.work.iterdir():
        if path.name not in ("words.json", "edl.json"):
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    for f in run.take.glob("*.*"):
        f.unlink()
    M.finish(run.ctx)
    assert set(sent(run).values()) == {YES}
    moved = run.take.rename(tmp_path / "moved")
    run.take, run.ctx.outdir = moved, moved / "_rushes" / "t"
    assert sent(run, "publish") == sent(run, "short") == YES


def test_a_replaced_file_is_not_the_one_the_notes_speak_of(tmp_path, sent):
    run = Run(tmp_path).make()
    run.ctx.o("thumbnail_1.jpg").write_bytes(b"another picture")
    assert sent(run, "publish") == NOT_KNOWN and sent(run, "short") == NO
    _record(run.ctx.o("thumbnail_1.jpg"), "image")
    assert sent(run, "publish") == YES
    run.thumbnails()
    assert sent(run, "publish") == NOT_KNOWN or run.ctx.o("thumbnail_1.jpg.json").unlink() is None
    run.ctx.o("master.mp4").write_bytes(b"a video from another program")
    run.ctx.o("short_1.mp4").write_bytes(b"cut again")
    assert set(sent(run, way) for way in ("publish", "dry run", "short")) == {NOT_KNOWN}


def test_a_step_that_replaces_the_video_takes_the_answer_back(tmp_path):
    """A run that is killed after the render leaves no answer that was given for the video before."""
    run = Run(tmp_path).make()
    assert run.meta()["generated"]["answer"] == NO
    M.reopen(run.ctx)
    meta = run.meta()
    assert meta["generated"]["answer"] == NOT_KNOWN and "containsSyntheticMedia" not in meta["status"]
    assert meta["snippet"] == META["snippet"] and meta["status"]["privacyStatus"] == "private"


# --------------------------------------------------------------------------------------------- one file (look)
def test_a_file_is_known_again_under_another_name(tmp_path):
    made = _record(tmp_path / "a.mp4", "video_clip")
    shutil.copy(made, tmp_path / "copy.mp4")
    assert F.look(tmp_path / "copy.mp4").found == {"copy.mp4": "clip"}  # an older record has no hash, but its file is there
    (tmp_path / "a.mp4.json").write_text(json.dumps({"generated": True, "capability": "video_clip", **_known(made)}))
    made.unlink()
    assert F.look(tmp_path / "copy.mp4").found == {"copy.mp4": "clip"}
    (tmp_path / "copy.mp4").write_bytes(b"something else")
    assert F.look(tmp_path / "copy.mp4").generated is None


COPIES = {  # the generated file, what a program made from it, how it is used
    "a cut clip": ("gen.mp4", "video-clip", "sky.mp4", {}),
    "a clip in another format": ("gen.mp4", "video-clip", "sky.mov", {}),
    "a resized picture": ("gen.png", "image", "sky.png", {}),
    "a picture as JPEG": ("gen.png", "image", "sky.jpg", {}),
    "a picture out of a clip": ("gen.mp4", "video-clip", "sky.jpg", {}),
    "music in another format": ("gen.wav", "music", "bed.mp3", {"shown": False, "heard": True}),
    "music as AIFF": ("gen.wav", "music", "bed.aif", {"shown": False, "heard": True}),
    "music as WMA": ("gen.wav", "music", "bed.wma", {"shown": False, "heard": True}),
    "a cut voice": ("gen.wav", "voice", "line.mp3", {"shown": False, "heard": True}),
}


@pytest.mark.parametrize("there", [True, False], ids=["original there", "original gone"])
@pytest.mark.parametrize("hashed", [True, False])
@pytest.mark.parametrize("case", list(COPIES))
def test_a_changed_copy_beside_its_original_is_not_clean(tmp_path, case, hashed, there):
    original, capability, copy, use = COPIES[case]
    made = _record(tmp_path / original, capability)
    _record(made, capability, **(_known(made) if hashed else {}))
    (tmp_path / copy).write_bytes(b"other bytes")
    if not there:
        made.unlink()
    said = F.look(tmp_path / copy, **use)
    assert said.generated is None and original in said.unsure[0]


def test_a_changed_copy_as_broll_is_asked_about(tmp_path, sent):
    from rushes.stages.broll import _made

    run = Run(tmp_path)
    _record(run.take / "gen-full.mp4", "video-clip", duration_s=2.0)
    (run.take / "sky.mp4").write_bytes(b"cut")
    run.broll(made=_made(run.take / "sky.mp4", run.ctx), file=str(run.take / "sky.mp4"))
    assert set(sent(run.make()).values()) == {NOT_KNOWN}
    assert "sky.mp4 may be made from gen-full.mp4, which was generated" in run.meta()["generated"]["text"]


def test_a_second_look_never_turns_not_known_into_no(tmp_path):
    """The record that made the B-roll step unsure is gone when the video is rendered."""
    (tmp_path / "sky.mp4").write_bytes(b"cut")
    assert F.look(tmp_path / "sky.mp4").generated is False
    assert F.of_span({"file": str(tmp_path / "sky.mp4"), "made": "unknown"}, tmp_path).generated is None


def test_a_recording_that_plays_longer_is_no_copy_of_a_generated_clip(tmp_path, monkeypatch):
    long = {"talk.mp4": 60.0, "short.mp4": 3.0, "gen.mp4": 5.0, "talk.wav": 60.0}
    monkeypatch.setattr(F, "_length", lambda path, *_: long.get(path.name))
    for name in ("talk.mp4", "short.mp4", "odd.mp4", "talk.wav", "me.jpg"):
        (tmp_path / name).write_bytes(name.encode())
    made = _record(tmp_path / "gen.mp4", "video-clip")
    _record(tmp_path / "bed.wav", "music")
    said = lambda name, **use: F.look(tmp_path / name, filmed=True, **use).generated  # noqa: E731
    assert said("talk.mp4") is False and said("talk.wav", shown=False, heard=True) is False
    assert said("short.mp4") is None and said("odd.mp4") is None  # may be cut from it, or nobody can say how long it is
    assert F.look(tmp_path / "talk.mp4").generated is None  # put in as B-roll: slowed down or repeated, perhaps
    made.unlink()
    assert said("talk.mp4") is None  # its length is not known any more
    _record(made, "video-clip", duration_s=5.0)
    made.unlink()
    assert said("talk.mp4") is False


def test_every_recording_that_plays_longer_is_left_alone(tmp_path, monkeypatch):
    """The camera and the separate sound too, not only the main recording."""
    monkeypatch.setattr(F, "_length", lambda path, *_: 3.0 if path.name.startswith("gen") else 60.0)
    run = Run(tmp_path)
    for name in ("cam.mp4", "mic.wav"):
        (run.take / name).write_bytes(name.encode())
    run.ing |= {"cam": str(run.take / "cam.mp4"), "audio_file": str(run.take / "mic.wav")}
    _record(run.take / "gen.mp4", "video-clip")
    _record(run.take / "gen.wav", "music")
    assert run.make().meta()["generated"]["answer"] == NO


def test_a_template_that_may_be_a_copy_is_not_called_generated(tmp_path):
    run = Run(tmp_path)
    _templates(run)
    (run.take / "cards" / "stat-card" / "a.png").write_bytes(b"own, perhaps")
    unsure = run.make().meta()["generated"]["unsure"]
    assert "your card templates hold bg.png, which was generated" in unsure
    assert "a.png may be made from bg.png, which was generated" in unsure and len(unsure) == 2


@ffmpeg_only
@pytest.mark.parametrize("capability", ["video-clip", "music", "voice"])
def test_a_copy_of_generated_media_keeps_its_mark(tmp_path, capability):
    """Made by the real function of ``rushes.generate``, then cut or converted, and taken to a folder of its own."""
    from rushes import generate as G
    from rushes.media import probe
    from tests.test_generate_wangp import _ff

    video = capability == "video-clip"
    pictures = ("-f", "lavfi", "-i", "testsrc=s=64x64:r=10:d=2")
    source, out = tmp_path / f"in{'.mp4' if video else '.wav'}", tmp_path / f"out{'.mp4' if video else '.wav'}"
    _ff(*(pictures if video else ()), "-f", "lavfi", "-i", "sine=d=2:r=48000", "-metadata", "comment=a prompt", source)
    G._normalise_media(source, out, G.Capability(capability))
    if video:  # the pictures and the sound are the ones that were delivered
        hashes = [
            subprocess.check_output(["ffmpeg", "-v", "error", "-i", f, "-map", "0", "-c", "copy", "-f", "streamhash", "-"])
            for f in (source, out)
        ]
        assert hashes[0] == hashes[1] and len(probe(out)["streams"]) == 2
        assert "a prompt" in probe(out)["format"]["tags"]["comment"].splitlines()
    for ext in (".mp4", ".mov", ".mkv") if video else (".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aiff"):
        alone = tmp_path / ext[1:]
        alone.mkdir()
        _ff("-i", out, "-t", "1", alone / f"cut{ext}")
        said = F.look(alone / f"cut{ext}", shown=video, heard=not video)
        want = {"video-clip": ({f"cut{ext}": "clip"}, []), "voice": ({f"cut{ext}": "voice"}, []), "music": ({}, [F.MUSIC])}
        assert (said.found, said.unsure) == want[capability]


@ffmpeg_only
def test_a_generated_mp4_keeps_every_track_and_the_index_at_the_front(tmp_path):
    from rushes import generate as G
    from rushes.media import probe
    from tests.test_generate_wangp import _ff

    source, out, subs = tmp_path / "in.mp4", tmp_path / "out.mp4", tmp_path / "words.srt"
    subs.write_text("1\n00:00:00,000 --> 00:00:00,500\nHello\n")
    _ff("-f", "lavfi", "-i", "color=s=64x64:r=10:d=1", "-f", "lavfi", "-i", "sine=d=1:r=48000", "-i", subs,
        "-map", "0", "-map", "1", "-map", "1", "-map", "2", "-c:s", "mov_text", "-movflags", "+faststart", source)  # fmt: skip
    G._normalise_media(source, out, G.Capability.VIDEO_CLIP)
    assert [s["codec_type"] for s in probe(out)["streams"]] == ["video", "audio", "audio", "subtitle"]
    data = out.read_bytes()
    assert data.index(b"moov") < data.index(b"mdat")
    assert F.look(out).found == {"out.mp4": "clip"}


@ffmpeg_only
@pytest.mark.parametrize("ext", [".mp4", ".mov"])
def test_a_generated_clip_leaves_its_makers_tags_and_timecode_behind(tmp_path, ext):
    """The comment, which often holds the prompt, and the languages stay. MP4 cannot take a copied timecode track."""
    from rushes import generate as G
    from rushes.media import probe
    from tests.test_generate_wangp import _ff

    source, out = tmp_path / f"in{ext}", tmp_path / "out.mp4"
    _ff("-f", "lavfi", "-i", "color=s=64x64:r=10:d=1", "-f", "lavfi", "-i", "sine=d=1:r=48000", "-map", "0", "-map", "1",
        "-map", "1", "-metadata", "title=Invented Title", "-metadata", "artist=Invented Owner", "-metadata", "comment=a prompt",
        "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=spa", "-timecode", "01:00:00:00", source)  # fmt: skip
    said = {s["codec_type"]: s["tags"].get("language") for s in probe(source)["streams"]}
    assert "data" in said and said["audio"] == "spa"
    G._normalise_media(source, out, G.Capability.VIDEO_CLIP)
    made = probe(out)
    assert [s["codec_type"] for s in made["streams"]] == ["video", "audio", "audio"]
    assert [s["tags"].get("language") for s in made["streams"][1:]] == ["eng", "spa"]
    assert made["format"]["tags"]["comment"].splitlines() == ["rushes.generate: clip", "a prompt"]
    assert b"Invented" not in out.read_bytes() and "timecode" not in json.dumps(made)
    assert F.look(out).found == {"out.mp4": "clip"}


@ffmpeg_only
@pytest.mark.parametrize("ext", [".mov", ".mkv"])
def test_a_generated_clip_survives_an_incompatible_extra_track(tmp_path, ext):
    from rushes import generate as G
    from rushes.media import probe
    from tests.test_generate_wangp import _ff

    source, out = tmp_path / f"in{ext}", tmp_path / "out.mp4"
    extra = ["-map", "1", "-c:a:1", "pcm_mulaw"] if ext == ".mov" else ["-map", "0", "-c:v:1", "ffv1"]
    _ff("-f", "lavfi", "-i", "color=s=64x64:r=10:d=1", "-f", "lavfi", "-i", "sine=d=1:r=8000",
        "-map", "0", "-map", "1", "-c:v:0", "libx264", "-c:a:0", "aac", *extra,
        "-metadata:s:a:0", "language=eng", "-metadata", "comment=original", source)  # fmt: skip
    G._normalise_media(source, out, G.Capability.VIDEO_CLIP)
    made = probe(out)
    assert [s["codec_name"] for s in made["streams"]] == ["h264", "aac"]
    assert made["streams"][1]["tags"]["language"] == "eng"
    assert made["format"]["tags"]["comment"].splitlines() == ["rushes.generate: clip", "original"]


@ffmpeg_only
def test_a_long_comment_of_a_generated_clip_is_kept_whole(tmp_path):
    """Some makers write their whole recipe into it, more than a command line can take."""
    from rushes import generate as G
    from rushes.media import probe
    from tests.test_generate_wangp import _ff

    recipe = "one\r\ntwo" + json.dumps({"text": "a=b; #c \\ d\nnext", "steps": ["ä" * 200] * 1000}) + "\\"
    note = tmp_path / "note.txt"
    note.write_text(";FFMETADATA1\ncomment=" + G._escaped(recipe), encoding="utf-8")
    _ff("-f", "lavfi", "-i", "color=s=64x64:r=10:d=1", "-i", note, "-map_metadata", "1", tmp_path / "in.mp4")
    assert probe(tmp_path / "in.mp4")["format"]["tags"]["comment"] == recipe
    G._normalise_media(tmp_path / "in.mp4", tmp_path / "out.mp4", G.Capability.VIDEO_CLIP)
    assert probe(tmp_path / "out.mp4")["format"]["tags"]["comment"] == f"rushes.generate: clip\n{recipe}"
    assert F.look(tmp_path / "out.mp4").found == {"out.mp4": "clip"}


@ffmpeg_only
def test_a_file_with_an_unlisted_ending_is_known_by_what_is_inside(tmp_path):
    """An intro or a music file may have any ending that ffmpeg reads."""
    from tests.test_generate_wangp import _ff

    mark = ("-metadata", "comment=rushes.generate: clip+voice")
    film, song = tmp_path / "gen.mp4", tmp_path / "gen.wav"
    _ff("-f", "lavfi", "-i", "testsrc=s=64x64:r=10:d=1", "-f", "lavfi", "-i", "sine=d=1:r=48000", film)
    _ff("-f", "lavfi", "-i", "sine=d=1:r=48000", song)
    alone = tmp_path / "alone"
    alone.mkdir()
    _ff("-i", film, *mark, alone / "intro.wmv")
    _ff("-i", song, "-metadata", "comment=rushes.generate: music", alone / "bed.mka")
    run = Run(tmp_path)
    assert sorted(F.in_video(run.ctx, []).found) == []
    run.render()
    assert sorted(F.in_video(run.ctx, [], alone / "intro.wmv").found.values()) == ["clip", "voice"]
    assert F.track(alone / "bed.mka") == "music"
    _record(film, "video-clip"), _record(song, "music")
    _ff("-i", film, "-map_metadata", "-1", tmp_path / "intro.ts")
    _ff("-i", song, "-map_metadata", "-1", tmp_path / "bed.ac3")
    Image.new("RGB", (64, 64), "red").save(tmp_path / "cover.png")
    Image.new("RGB", (64, 64), "red").save(tmp_path / "own.tga")
    _ff("-i", song, "-i", tmp_path / "cover.png", "-map", "0", "-map", "1", "-disposition:v", "attached_pic", "-f", "mp3",
        tmp_path / "cover.mp2")  # fmt: skip
    assert [F._type(tmp_path / n) for n in ("own.tga", "cover.mp2", "gone.xyz")] == ["still", "sound", ""]
    assert F.look(tmp_path / "intro.ts").generated is None
    assert F.track(tmp_path / "bed.ac3") == "unknown"


@ffmpeg_only
@pytest.mark.parametrize("label", ["signed", "xmp"])
def test_a_generated_clip_with_content_credentials_or_xmp_is_kept(tmp_path, label):
    from rushes import generate as G
    from tests.test_generate_wangp import _ff

    source = tmp_path / "in.mp4"
    box = lambda kind, data: (8 + len(data)).to_bytes(4, "big") + kind + data  # noqa: E731
    _ff("-f", "lavfi", "-i", "testsrc=s=64x64:r=10:d=1", source)
    xmp = bytes.fromhex("be7acfcb97a942e89c71999491e3afac") + b"<x:xmpmeta>generated</x:xmpmeta>"
    source.write_bytes(source.read_bytes() + box(b"uuid", G.C2PA + b"signed" if label == "signed" else xmp))
    assert G._labelled(source)
    large = tmp_path / "large.mp4"  # a box over 4 GB gives its size in 8 more bytes
    large.write_bytes((1).to_bytes(4, "big") + b"mdat" + (24).to_bytes(8, "big") + b"x" * 8 + box(b"uuid", G.C2PA))
    assert G._labelled(large)
    G._normalise_media(source, tmp_path / "out.mp4", G.Capability.VIDEO_CLIP)
    assert (tmp_path / "out.mp4").read_bytes() == source.read_bytes()
    assert F.look(tmp_path / "out.mp4").generated is None
    _record(source, "video-clip")
    assert F.look(tmp_path / "out.mp4").generated is True  # exact copy beside its original
    source.write_bytes(box(b"ftyp", b"isom") + box(b"uuid", b"another kind of box") + b"\0" * 9)
    assert not G._labelled(source)


def test_a_picture_is_known_by_its_mark_under_any_name_and_size(tmp_path, monkeypatch):
    made = _embedded(tmp_path / "a.png")
    made.rename(tmp_path / "a.jpg")
    assert F.look(tmp_path / "a.jpg").found == {"a.jpg": "picture"}
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 8)
    assert F.look(tmp_path / "a.jpg").generated is None  # too large to look into


def test_the_notes_a_mac_leaves_beside_a_file_are_no_records(tmp_path):
    (tmp_path / "talk.mp4").write_bytes(b"filmed")
    (tmp_path / "._other.mp4.json").write_bytes(b"\0\5\x16\7")
    assert F.look(tmp_path / "talk.mp4").generated is False


def test_long_transcripts_are_read_once(tmp_path, monkeypatch):
    from rushes import cache

    for n in range(4):
        (tmp_path / f"c{n}.mp4").write_bytes(b"%d" % n)
        (tmp_path / f"c{n}.json").write_text('{"words": []}')
    note = tmp_path / "c0.mp4.json"
    note.write_text('{"generated": true, "capability": "video-clip"}')
    read = []
    real = cache.read_text_shared
    monkeypatch.setattr(cache, "read_text_shared", lambda path, **kw: read.append(path) or real(path, **kw))
    for n in range(4):
        F.beside(tmp_path / f"c{n}.mp4")
    assert len(read) == 5  # one read of each transcript and the sidecar for the whole folder
    note.write_text('{"generated": false, "capability": "video-clip"}')
    assert F.beside(tmp_path / "c0.mp4").generated is False  # changed in place, same directory


def test_old_records_only_need_one_hash_of_the_recording(tmp_path, monkeypatch):
    talk = tmp_path / "talk.mp4"
    talk.write_bytes(b"filmed")
    for i in range(4):
        _record(tmp_path / f"c{i}.mp4", "video-clip", sha256="0" * 64, duration_s=1).unlink()
    hashed = []
    real = F.sha256_of
    monkeypatch.setattr(F, "sha256_of", lambda path: hashed.append(path) or real(path))
    assert F.look(talk, filmed=True).generated is False
    assert hashed == [talk]


@ffmpeg_only
def test_a_generated_clip_that_takes_no_mark_is_kept_as_delivered(tmp_path, monkeypatch):
    from rushes import generate as G

    source = tmp_path / "in.mp4"
    source.write_bytes(b"plays, but cannot be copied")
    G._normalise_media(source, tmp_path / "out.mp4", G.Capability.VIDEO_CLIP)
    assert (tmp_path / "out.mp4").read_bytes() == source.read_bytes()


def test_the_record_of_a_file_put_in_by_hand_survives_a_moved_take(tmp_path):
    clip = _record(tmp_path / "new" / "take" / "b" / "a.mp4", "video_clip")
    assert F.look("/old/take/b/a.mp4", tmp_path / "new" / "take").found == {"a.mp4": "clip"}
    assert clip.is_file() and F.look("/old/take/b/other.mp4", tmp_path / "new" / "take").generated is None


def test_a_muted_clip_has_no_voice_and_a_sound_has_no_picture(tmp_path):
    (tmp_path / "screen.mkv").write_bytes(b"narrated")
    (tmp_path / "voiceover.json").write_text(json.dumps({"generated": True}))
    assert F.look(tmp_path / "screen.mkv").generated is False
    assert F.look(tmp_path / "screen.mkv", heard=True).found == {"screen.mkv": "voice"}
    run = Run(tmp_path / "x")
    _narrated(run)
    run.ing["audio_file"] = str(run.take.parent / "own.wav")  # another folder: the person spoke it again
    (run.take.parent / "own.wav").write_bytes(b"spoken")
    assert run.make().meta()["generated"]["answer"] == NO


def test_a_finished_video_used_in_another_one_brings_its_answer_along(tmp_path):
    first = Run(tmp_path / "1")
    _narrated(first)
    first.broll(made="clip", file="a.mp4")
    first.make()
    assert set(F.look(first.out / "master.mp4").found.values()) == {"clip"}  # laid over: its voice is muted
    assert set(F.look(first.out / "master.mp4", heard=True).found.values()) == {"clip", "voice"}
    assert set(F.look(first.out / "short_1.mp4").found.values()) == {"clip"}
    assert F.look(first.out / "thumbnail_1.jpg").generated is False
    (first.out / "contact.jpg").write_bytes(b"x")  # its pictures are the video's
    assert set(F.look(first.out / "contact.jpg").found.values()) == {"clip"}
    first.ctx.o("master.json").unlink()
    first.ctx.o("master.json").write_text("{}")
    assert F.look(first.out / "master.mp4").generated is None


def test_the_frames_of_a_generated_recording_make_a_generated_thumbnail(tmp_path):
    run = Run(tmp_path)
    _main_is(run, _record(run.take / "a.mp4", "video_clip"))
    run.cards = [run.card(), run.card(source_t=None), run.card(source_t=None, concept_key={"plate": "screen-1 + panel-1"})]
    run.make()
    assert [c["generated"] for c in read_artifact(run.ctx.o("thumbnails.json"), "thumbnails")] == [True, False, True]


@pytest.mark.parametrize(
    ("span", "said"), [({"made": "clip"}, True), ({"generated": {"provider": "x"}}, True), ({"made": "none"}, False), ({}, None)]
)
def test_a_thumbnail_from_broll_knows_what_the_broll_is(tmp_path, monkeypatch, span, said):
    import numpy as np

    from rushes.thumbs import context

    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(context, "_grab_rgb", lambda *_: np.full((8, 8, 3), 90, np.uint8))
    rows = context.broll_frames({"inserts": {"a": {"file": str(clip)}}, "spans": [{"insert": "a", "clip_f1": 30, **span}]})
    assert [r["generated"] for r in rows] == [said]


def test_a_choice_of_one_run_that_the_profile_replaces_does_not_end_in_silence(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("rushes.util.QUIET", False)
    run = Run(tmp_path, asked=True)
    run.ctx.profile.source["publish.synthetic_media"] = "--set"
    run.package()
    run.ctx.profile.values["publish.synthetic_media"] = False
    run.ctx.profile.source["publish.synthetic_media"] = "mine.toml"
    run.package()
    assert "was true for the run before, not for this one: false" in capsys.readouterr().err


def test_a_short_without_the_clip_is_not_marked_for_it(tmp_path, sent):
    run = Run(tmp_path)
    run.broll(made="clip", file="a.mp4")
    run.broll(made="none", file="b.mp4")
    run.short_shows = {"broll-0001"}
    run.make()
    assert sent(run, "publish") == YES and sent(run, "short") == NO


def test_a_file_that_only_has_the_same_name_does_not_answer_for_one_that_is_gone(tmp_path):
    (tmp_path / "sky.mp4").write_bytes(b"filmed")
    assert F.of_span({"file": "/gone/gen/sky.mp4"}, tmp_path).generated is None


def test_an_older_mark_by_hand_does_not_end_in_silence(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("rushes.util.QUIET", False)
    run = Run(tmp_path)
    write_artifact(
        run.ctx.o("meta.json"),
        "meta",
        {**META, "video": "v", "status": {"privacyStatus": "private", "containsSyntheticMedia": True}},
    )
    run.package()
    assert "was true for the run before, not for this one" in capsys.readouterr().err


def test_an_older_storyboard_still_is_known_by_the_picture_it_was_made_from(tmp_path):
    picture = _record(tmp_path / "p.png", "image")
    span = {"insert": picture.name, "file": "/run/work/broll/still-00.mkv"}
    assert F.of_span(span, tmp_path).found == {"p.png": "picture"}


def test_a_local_page_on_a_source_card_is_what_its_pictures_are(tmp_path):
    from rushes.stages.cards import _made

    _record(tmp_path / "img" / "a.png", "image")
    (tmp_path / "own.html").write_text("<p>words</p>")
    (tmp_path / "shows.html").write_text('<img src="img/a.png">')
    (tmp_path / "look.css").write_text("body { background: url(img/a.png) }")
    (tmp_path / "styled.html").write_text('<link rel="stylesheet" href="look.css"><p>words</p>')
    pages = {n: _made({"_html": str(tmp_path / f"{n}.html")})["made"] for n in ("own", "shows", "styled")}
    assert pages == {"own": "none", "shows": "picture", "styled": "picture"}
    assert _made({"_screenshot": str(tmp_path / "img" / "a.png")}) == {"made": "picture"}
    assert _made({"_screenshot": str(tmp_path / "gone.png")}) == {"made": "unknown"} and _made({}) == {}


def test_a_link_to_a_finished_video_and_a_montage_under_a_new_name(tmp_path):
    first = Run(tmp_path / "1")
    first.broll(made="clip", file="a.mp4")
    first.make()
    (tmp_path / "film.mp4").symlink_to(first.out / "master.mp4")
    assert set(F.look(tmp_path / "film.mp4").found.values()) == {"clip"}
    folder = tmp_path / "m"
    folder.mkdir()
    (folder / "intro.mp4").write_bytes(b"wall")
    (folder / "opener.json").write_text('{"clip": "opener.mp4", "steps": [], "gates": {}}')
    assert F.look(folder / "intro.mp4").generated is None
    (folder / "opener.json").write_text('{"clip": "opener.mp4", "steps": [], "gates": {}, "generated": {}}')
    assert F.look(folder / "intro.mp4").generated is False  # a montage of today has its own mark: the manifest is not needed
    (folder / "opener.json").write_text('{"clip": "opener.mov", "steps": [], "gates": {}}')
    (folder / "opener.mov").write_bytes(b"own wall")
    assert F.look(folder / "intro.mp4").generated is False  # nothing was renamed
    notes = (folder / "opener.json").rename(folder / "intro.json")
    notes.write_text("")
    assert F.look(folder / "intro.mp4").generated is False
    notes.write_text('{"clip": "intro.mp4",')
    assert F.look(folder / "intro.mp4").generated is None


def test_the_sample_take_says_that_its_voice_is_generated():
    take = Path(__file__).parents[1] / "examples" / "sample-take" / "take.mp4"
    assert F.look(take, heard=True).found == {"take.mp4": "voice"}


def test_a_damaged_older_meta_file_is_written_anew(tmp_path):
    run = Run(tmp_path)
    run.ctx.o("meta.json").write_text('{"status": "x"}')
    run.package()
    assert run.meta()["generated"]["answer"] == NOT_KNOWN


def test_a_music_file_is_noted_by_its_record(tmp_path):
    (tmp_path / "own.wav").write_bytes(b"x")
    assert F.track(tmp_path / "own.wav") == "none" and F.track(_record(tmp_path / "a.wav", "music")) == "music"
    assert F.track(tmp_path / "gone.wav") == "unknown"


# ------------------------------------------------------------------------------------------------ the real steps
@ffmpeg_only
def test_the_storyboard_keeps_the_record_of_a_still_and_of_a_clip(tmp_path, monkeypatch):
    from rushes.stages import broll as B
    from tests.test_broll_stage import _aroll

    run = Run(tmp_path)
    Image.new("RGB", (64, 48)).save(run.take / "p.png")
    _record(run.take / "p.png", "image")
    Image.new("RGB", (64, 48), "white").save(run.take / "own.png")
    _aroll(run.take / "c.mp4", 1.0)
    _record(run.take / "c.mp4", "video_clip")
    shows = [{"file": "p.png", "still": True}, {"file": "own.png", "still": True}, {"file": "c.mp4", "still": False}]
    monkeypatch.setattr(B.pins, "asks", lambda _ctx, _stage: [{"key": "x", "shows": shows}])
    found = B._board_found(run.ctx, 30.0)
    assert {k: v["made"] for k, v in found.items()} == {"p.png": "picture", "own.png": "unknown", "c.mp4": "clip"}
    for f in (*run.take.glob("p.png*"), *run.take.glob("c.mp4*")):  # nothing generated lies beside it now
        f.unlink()
    assert B._board_found(run.ctx, 30.0)["own.png"]["made"] == "none"


@ffmpeg_only
def test_a_narrated_take_is_known_by_its_own_marks(tmp_path, fake_voice):  # noqa: F811
    """``rushes voiceover`` for real: known by name, renamed beside its notes, and alone without them."""
    from rushes import voiceover as V
    from tests.test_voiceover import CTX, SCRIPT, _recording

    rec, out = tmp_path / "demo-recording.mp4", tmp_path / "narrated"
    _recording(rec)
    _record(tmp_path / "unused.mp4", "video-clip", duration_s=0.5)  # shorter: no reason to ask about the recording
    V.build(rec, SCRIPT, out, ctx=CTX, cache_dir=tmp_path / "cache")
    assert F.look(out / "screen.mkv").generated is False
    assert F.look(out / "screen.mkv", heard=True).found == {"screen.mkv": "voice"}
    (out / "screen.mkv").rename(out / "demo.mkv")
    assert F.look(out / "demo.mkv", heard=True).found == {"demo.mkv": "voice"}
    alone = tmp_path / "alone"
    alone.mkdir()
    shutil.move(out / "demo.mkv", alone / "demo.mkv")
    assert F.look(alone / "demo.mkv", heard=True).found == {"demo.mkv": "voice"}
    (out / "narration.wav").rename(out / "sound.wav")
    assert F.look(out / "sound.wav", shown=False, heard=True).found == {"sound.wav": "voice"}


@ffmpeg_only
def test_a_voice_over_a_generated_clip_and_a_sting_with_a_generated_logo(tmp_path, fake_voice):  # noqa: F811
    """What Rushes builds from a generated file is known too, also without the records beside it."""
    from rushes import sting
    from rushes import voiceover as V
    from tests.test_voiceover import CTX, _recording

    rec, out = tmp_path / "rec.mp4", tmp_path / "narrated"
    _recording(rec, 2.0)
    _record(rec, "video_clip")
    V.build(rec, "0:00 Hi.", out, ctx=CTX, cache_dir=tmp_path / "cache")
    assert sorted(F.look(out / "screen.mkv", heard=True).found.values()) == ["clip", "voice"]
    (out / "voiceover.json").unlink()
    assert sorted(F.look(out / "screen.mkv", heard=True).found.values()) == ["clip", "voice"]
    assert list(F.look(out / "screen.mkv").found.values()) == ["clip"]
    (tmp_path / "brand").mkdir()
    logo = tmp_path / "brand" / "logo.png"
    Image.new("RGB", (64, 32), "red").save(logo)
    size = {"width": 64, "height": 36, "fps": 10.0, "seconds": 0.5}
    sting.render({"logo": str(logo)}, tmp_path / "s" / "own.mp4", **size)
    assert F.look(tmp_path / "s" / "own.mp4").generated is False
    _record(logo, "image")
    sting.render({"logo": str(logo)}, tmp_path / "s" / "made.mp4", **size)
    assert list(F.look(tmp_path / "s" / "made.mp4").found.values()) == ["picture"]


@ffmpeg_only
def test_a_montage_says_what_its_pictures_are(tmp_path):
    from rushes import montage

    src = tmp_path / "src"
    src.mkdir()
    Image.new("RGB", (64, 36), (90, 20, 20)).save(src / "a.png")
    _record(src / "a.png", "image")
    files, roots = montage.collect(str(src), None)
    plan = montage.plan(files, roots, width=64, height=36, fps=10.0, seed=0, max_tiles=1, tilt=False, mask=None)
    montage.render(plan, tmp_path / "opener.mp4")
    assert set(F.look(tmp_path / "opener.mp4").found.values()) == {"picture"}
    (tmp_path / "opener.mp4").rename(tmp_path / "intro.mp4")
    assert set(F.look(tmp_path / "intro.mp4").found.values()) == {"picture"}


def _voiced(folder: Path) -> Path:
    """A second of picture and sound that carries the mark of ``rushes voiceover``."""
    from tests.test_generate_wangp import _ff

    folder.mkdir()
    film = folder / "end.mkv"
    _ff("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=30:d=1", "-f", "lavfi", "-i", "sine=d=1:r=48000",
        "-metadata", "comment=rushes.generate: voice", film)  # fmt: skip
    return film


@pytest.mark.e2e
@ffmpeg_only
def test_a_real_run_notes_it_in_the_finished_files(tmp_path, sent, monkeypatch):
    """The real steps, from a clip put in by hand to the upload: rendered, a Short, a thumbnail, then B-roll switched off."""
    from tests.test_broll_generated_still import _profile
    from tests.test_generate_wangp import _ff, _gen_take

    take, out = _gen_take(tmp_path), tmp_path / "out"
    _ff("-f", "lavfi", "-i", "color=c=red:s=320x176:r=30:d=3", "-pix_fmt", "yuv420p", take / "sky.mp4")
    _record(take / "sky.mp4", "video_clip")
    said = take / "transcript.json"
    said.write_text(said.read_text().replace('"w23"', '"w23."'))  # a Short is made of whole sentences
    profile = _profile(tmp_path)
    text = profile.read_text()
    profile.write_text(text.replace('generate_as = "still"', 'file = "sky*"\nkind = "footage"'))
    args = ["run", str(take), "--profile", str(profile), "--hardware", "cpu", "--out", str(out)]
    for s in ("audio.chain=simple", "cut.lead_in=0", "cut.tail=0", "qa.min_lead_s=0", "qa.min_tail_s=0", "package.llm=false", "thumbnails.count=1",
              "shorts.count=1", "shorts.min_s=3", "shorts.max_s=20"):  # fmt: skip
        args += ["--set", s]
    outro, mark = _voiced(tmp_path / "end"), _embedded(tmp_path / "logo.png")
    args += ["--set", f"render.outro={outro}", "--set", "render.watermark=true", "--set", f"render.watermark_image={mark}"]
    args += ["--set"]
    assert main([*args, 'stages.skip=["qa"]']) == 0  # a test tone is no voice: the sound checks would stop it
    notes = lambda name: read_artifact(out / "out" / f"{name}.json", name)  # noqa: E731
    assert sorted(notes("master")["generated"]["found"]) == ["clip", "picture", "voice"]  # B-roll, the mark, the outro
    assert [s["generated"]["found"] for s in notes("shorts")] == [["clip"]]
    assert [c["generated"] for c in notes("thumbnails")] == [True]  # a frame of the B-roll
    run = SimpleNamespace(take=take, ctx=SimpleNamespace(outdir=out), meta=lambda: read_artifact(out / "out/meta.json", "meta"))
    meta = run.meta()
    assert meta["generated"]["answer"] == YES and "a generated clip" in meta["generated"]["text"]
    assert sent(run, "publish") == YES
    assert sent(run, "short") == YES
    stages = lambda: json.loads((out / "state.json").read_text())["stages"]  # noqa: E731
    made_at = {k: stages()[k]["at"] for k in ("render", "package", "thumbnails")}
    assert main([*args, 'stages.skip=["qa"]', "--from", "render"]) == 0
    assert {k: stages()[k]["at"] for k in made_at} == made_at  # completing meta.json made no step run again
    one = [*args, 'stages.skip=["qa"]', "--only"]
    assert main([*one, "package", "--set", "publish.synthetic_media=false"]) == 0
    assert run.meta()["generated"]["by_run"] is True and sent(run, "publish") == NO  # told to the run, kept for the upload
    assert main([*one, "package"]) == 0 and sent(run, "publish") == YES

    def killed(_ctx):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(load_stages()["render"], "fn", killed)
        assert main([*one, "render", "--force"]) != 0
    assert run.meta()["generated"]["answer"] == NOT_KNOWN  # the video is being replaced, and nobody finished it
    assert main([*args, 'stages.skip=["qa"]', "--from", "render"]) == 0
    assert run.meta()["generated"]["answer"] == YES
    assert main([*args, 'stages.skip=["qa", "broll"]', "--only", "broll"]) == 0
    assert run.meta()["generated"]["answer"] == YES and sent(run, "publish") == YES  # the finished video still shows it
