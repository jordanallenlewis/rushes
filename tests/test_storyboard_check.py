"""The finished video against the approved storyboard: a whole made-up run, then every fault planted in it (#849)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.media import probe
from rushes.stages import qa
from rushes.storyboard import approve, bind, check

from .conftest import atomic_ffmpeg, has_ffmpeg
from .test_graphics import fake_graphics  # noqa: F401 - a fixture
from .test_storyboard_approve import approve_cli, board, ctx_of, edit, go, started  # noqa: F401 - a fixture
from .test_storyboard_bind import approved, part

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
ENGINE = "graphics.engine=graphics/fake"


def judge(run, *sets):
    ctx = ctx_of(run, *(sets or [ENGINE]))
    master = ctx.o("master.mp4")
    r = qa.QARun(ctx=ctx, Q=ctx.profile.section("qa"), master=master, probe=probe(master))
    qa.storyboard_family(r)
    return r.gates["storyboard_match"], r.info["storyboard_match"]


def faults(res):
    return [d for d in res["differences"] if d["state"] == "fault"]


@pytest.fixture
def built(sample_run, capsys, fake_graphics, share_run):  # noqa: F811
    """The sample take built from an approved storyboard: the third part first, a clip over one part, a card on another."""
    sample_run.long, sample_run.carded = share_run("built-storyboard", sample_run, lambda: _build(sample_run, capsys))
    return sample_run


def _build(sample_run, capsys):
    board(sample_run, capsys)
    src = ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=6,hue=h=90"]
    atomic_ffmpeg(sample_run.take / "cutaway.mp4", *src, "-pix_fmt", "yuv420p")
    f = sample_run.out / "work/storyboard/proposal.json"
    doc = json.loads(f.read_text())
    kept = [b for b in doc["beats"] if b["keep"]]
    long = max(kept, key=lambda b: b["at"]["t1"] - b["at"]["t0"])
    long["seen"] = {
        "kind": "clip",
        "file": "cutaway.mp4",
        "from": 1.0,
        "hold": 2.0,
        "why": "it shows it",
        "otherwise": long["seen"],
    }
    carded = next(b for b in kept if b is not long)
    carded["cards"] = [{"kind": "callout", "text": "One idea", "sub": ""}]
    write_artifact(f, "storyboard", doc)
    edit(sample_run, f"order/{kept[2]['id']}", {"rank": -1.0}, "first")
    assert approve_cli(sample_run) == 0
    rc, out = go(sample_run, capsys, "--set", ENGINE)
    assert rc == 0, out.get("error")
    return long["id"], carded["id"]


def over(run, *vf_af, audio_only=False):
    """The finished file with something done to it."""
    f = run.out / "out/master.mp4"
    was = f.with_name("was.mp4")
    if not was.exists():
        shutil.copy(f, was)
    video = ["-c:v", "copy"] if audio_only else ["-c:v", "libx264", "-preset", "ultrafast"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", was, *vf_af, *video, f], check=True)


def test_the_finished_file_is_looked_at(built):
    ok, res = judge(built)
    assert ok, res["text"]
    assert res["as_approved"] == res["parts"] and res["text"].endswith(f"{res['parts']} of {res['parts']} parts as approved.")
    assert res["looked_at"]["pictures"] == 1 and res["looked_at"]["cards"] == 1 and res["looked_at"]["sounds"] >= 2, res
    said = json.loads((built.out / "out/qa.json").read_text())
    assert said["gates"]["storyboard_match"] and said["info"]["storyboard_match"]["as_approved"] == res["parts"]
    edl = read_artifact(built.out / "work/edl.json", "edl")
    starts = [p["src0"] for p in edl["pieces"]]
    assert starts != sorted(starts), "the order is the approved one"

    # another clip where the approved one belongs
    span = read_artifact(built.out / "work/broll.json", "broll")["spans"][0]
    lead = qa.master_offset_s(edl, read_artifact(built.out / "out/master.json", "master"))
    a, b = span["out0"] + lead, span["out1"] + lead
    over(built, "-vf", f"drawbox=c=red:t=fill:enable='between(t,{a},{b})'", "-c:a", "copy")
    ok, res = judge(built)
    assert not ok and [f["id"] for f in faults(res)] == [built.long] and "does not show cutaway.mp4" in res["text"]

    # the card is painted over
    cue = read_artifact(built.out / "work/graphics.json", "graphics")["cues"][0]
    x = cue["box"]
    box = f"x=iw*{x['x']}:y=ih*{x['y']}:w=iw*{x['w']}:h=ih*{x['h']}"
    over(
        built,
        "-vf",
        f"drawbox={box}:c=green:t=fill:enable='between(t,{cue['out0'] + lead},{cue['out1'] + lead})'",
        "-c:a",
        "copy",
    )
    ok, res = judge(built)
    assert not ok and [f["id"] for f in faults(res)] == [built.carded] and 'does not show the card "One idea"' in res["text"]

    # the two halves the other way round
    cut = next(p["out0"] for p in edl["pieces"] if p["out0"] > edl["runtime"] / 3) + lead
    swap = f"[0:a]atrim={cut},asetpts=N/SR/TB[b];[0:a]atrim=0:{cut},asetpts=N/SR/TB[a];[b][a]concat=v=0:a=1[o]"
    over(built, "-filter_complex", swap, "-map", "0:v", "-map", "[o]", audio_only=True)
    ok, res = judge(built)
    assert not ok and any("is heard there instead" in f["why"] for f in faults(res)), res["text"]


def test_an_ignored_part_is_found(built):
    """The records are not believed: what a step leaves out, says wrongly or does not mention is a fault."""
    f = built.out / "work/followed/broll.json"
    was = f.read_text()
    doc = read_artifact(f, "followed")
    write_artifact(f, "followed", doc | {"rows": [r for r in doc["rows"] if r["key"] == "only"]})
    ok, res = judge(built)
    assert not ok and [d["id"] for d in faults(res)] == [built.long] and "says nothing about it" in res["text"]
    f.write_text(was)

    # a step that says it followed and did not
    g = built.out / "work/graphics.json"
    kept = g.read_text()
    write_artifact(g, "graphics", read_artifact(g, "graphics") | {"cues": []})
    ok, res = judge(built)
    assert not ok and 'the card "One idea" is missing' in res["text"]
    g.write_text(kept)

    # the cut in another order than the one approved
    e = built.out / "work/edl.json"
    edl = read_artifact(e, "edl")
    rows = sorted(edl["pieces"], key=lambda p: p["src0"])
    at = 0
    for p in rows:
        n = p["f1"] - p["f0"]
        p |= {"f0": at, "f1": at + n, "out0": at / 30.0, "out1": (at + n) / 30.0}
        at += n
    before = e.read_text()
    write_artifact(e, "edl", edl | {"pieces": rows})
    ok, res = judge(built)
    assert not ok and any(d["what"] == "The order" for d in faults(res)), res["text"]
    e.write_text(before)

    # something the storyboard does not have
    b = built.out / "work/broll.json"
    doc = read_artifact(b, "broll")
    extra = {k: v for k, v in doc["spans"][0].items() if k != "ask"} | {"insert": "other.mp4"}
    write_artifact(b, "broll", doc | {"spans": [*doc["spans"], extra]})
    ok, res = judge(built)
    assert not ok and "other.mp4 is shown and is not on the storyboard" in res["text"]


def test_a_difference_with_only_a_reason_is_a_fault(built):
    f = built.out / "work/followed/broll.json"
    doc = read_artifact(f, "followed")
    why = "the clip is 3.1 s, you asked for 4.5 s; the file ends there"
    rows = [r | ({"why": why} if r["id"] == built.long else {}) for r in doc["rows"]]
    write_artifact(f, "followed", doc | {"rows": rows})
    b = built.out / "work/broll.json"
    made = read_artifact(b, "broll")
    write_artifact(b, "broll", made | {"spans": [s for s in made["spans"] if s.get("part") != built.long]})
    ok, res = judge(built)
    n = res["parts"]
    k = next(d["part"] for d in res["differences"])
    name = next(p["seen"]["file"] for p in approve.load(built.out)["parts"] if p["id"] == built.long)
    assert not ok and res["text"] == f"Storyboard: {n - 1} of {n} parts as approved. Part {k}: the picture {name}: {why}."


def test_without_an_approval_there_is_nothing_to_check(sample_run):
    ctx = ctx_of(sample_run)
    master = ctx.o("master.mp4")
    r = qa.QARun(ctx=ctx, Q=ctx.profile.section("qa"), master=master, probe=probe(master))
    qa.storyboard_family(r)
    assert not r.gates and not r.info
    assert not [p for p in qa._inputs(ctx) if p.name == approve.FILE or "followed" in p.parts]


def test_two_pictures_are_compared_however_they_were_fitted(tmp_path):
    def still(name, *vf, src="testsrc2=s=640x360"):
        f = Path(tmp_path) / name
        chain = ["-vf", ",".join(vf)] if vf else []
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, *chain, "-frames:v", "1", f], check=True)
        return check._still(f, None, None)

    a = check.details(still("a.png"))
    alike = lambda b: check.spots(check.details(b), a)[0]  # noqa: E731
    assert alike(still("graded.png", "eq=brightness=0.08:contrast=1.1")) >= check.KNOWN
    assert alike(still("caption.png", "drawbox=x=100:y=300:w=440:h=50:c=white:t=fill")) >= check.KNOWN
    assert alike(still("tall.png", "crop=202:360,scale=360:640")) >= check.KNOWN
    assert alike(still("bars.png", "scale=360:-2,pad=360:640:0:(oh-ih)/2")) >= check.KNOWN
    assert alike(still("other.png", src="mandelbrot=s=640x360")) < check.SPOTS
    assert alike(still("blue.png", src="color=c=blue:s=640x360")) < check.SPOTS


def test_a_changed_card_makes_only_what_shows_it_again(built, capsys, started):  # noqa: F811
    was = {p["id"]: p["approved"] for p in approve.load(built.out)["parts"]}
    f = built.out / "work/storyboard/proposal.json"
    doc = json.loads(f.read_text())
    beat = next(b for b in doc["beats"] if b["id"] == built.carded)
    beat["cards"][0]["text"] = "Two ideas"
    write_artifact(f, "storyboard", doc)
    assert go(built, capsys, "--set", ENGINE)[0] != 0, "it waits for the new card to be approved"
    assert started == []
    assert approve_cli(built) == 0
    rc, out = go(built, capsys, "--set", ENGINE)
    assert rc == 0, out.get("error")
    assert "graphics" in started and "render" in started and "qa" in started
    assert not set(started) & {"ingest", "transcribe", "cut", "scan", "picture", "broll", "audio", "moves"}, started
    now = {p["id"]: p["approved"] for p in approve.load(built.out)["parts"]}
    assert [i for i in now if now[i] != was[i]] == [built.carded] or now == was  # the same second
    cue = read_artifact(built.out / "work/graphics.json", "graphics")["cues"][0]
    assert cue["params"]["title"] == "Two ideas" and judge(built)[0]


def test_a_part_without_words_is_known_by_its_picture(tmp_path):
    """Two shots in which nobody speaks, the wrong way round in the finished file."""
    a = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=3", "-f", "lavfi", "-i", "mandelbrot=s=320x180:r=30"]
    join = lambda x, y: f"[{x}:v]trim=0:3,setpts=PTS-STARTPTS[a];[{y}:v]trim=0:3,setpts=PTS-STARTPTS[b];[a][b]concat=n=2:v=1[o]"  # noqa: E731
    for name, order in (("take.mp4", (0, 1)), ("film.mp4", (1, 0))):
        cmd = ["ffmpeg", "-v", "error", "-y", *a, "-filter_complex", join(*order), "-map", "[o]", "-pix_fmt", "yuv420p"]
        subprocess.run([*cmd, tmp_path / name], check=True)
    parts = [part(1, 0.0, 3.0, words=[]), part(2, 3.0, 6.0, words=[])]
    pieces = [{"src0": 0.0, "src1": 6.0, "f0": 0, "f1": 180, "out0": 0.0, "out1": 6.0}]
    ing = {"main": str(tmp_path / "take.mp4"), "duration": 6.0, "offsets": {}}
    docs = {"words": [], "ingest": ing, "edl": {"pieces": pieces, "fps": 30.0, "out_fps": 30.0}}
    asks = bind.pins_of(approved(parts, []), bind.fit(approved(parts, []), [], ing))
    said = {k: [{"key": x["key"], "id": x["id"], "why": ""} for x in rows] for k, rows in asks.items()}
    for name, faults_ in (("take.mp4", 0), ("film.mp4", 2)):
        film = check.Film(tmp_path / name, 30.0, 0, (320, 180))
        res = check.match(approved(parts, []), docs, said, film, {})
        assert res["faults"] == faults_, res["text"]
    assert "Part 1: part 2 is seen there instead." in res["text"]


def test_the_approved_title_and_thumbnail_moment_are_used(sample_run, capsys, started):  # noqa: F811
    board(sample_run, capsys)
    f = sample_run.out / "work/storyboard/proposal.json"
    doc = json.loads(f.read_text())
    doc |= {"title": "A shelf from two boards", "thumbnail": {"shot": 1, "file": "take.mp4", "time": 14.5, "idea": "the shelf"}}
    write_artifact(f, "storyboard", doc)
    assert approve_cli(sample_run) == 0
    # the taste would write another word there: the approved title stays
    small = ["--set", "thumbnails.count=1", "--set", 'lint.proper={shelf="rack"}']
    rc, out = go(sample_run, capsys, *small)
    assert rc == 0, out.get("error")
    meta = lambda: read_artifact(sample_run.out / "out/meta.json", "meta")["snippet"]["title"]  # noqa: E731
    assert meta() == "A shelf from two boards"

    def shown():
        res = {"faults": 0, "differences": [], "how": []}
        check.add_named(res, sample_run.out, {})
        return res

    res = shown()
    assert not res["differences"] and [h["what"] for h in res["how"]] == ["The title", "The thumbnail idea"], res
    items = read_artifact(sample_run.out / "out/thumbnails.json", "thumbnails")
    assert items[0]["source_t"] == pytest.approx(14.5, abs=0.05)

    # another title in the finished files than the one approved
    p = sample_run.out / "out/meta.json"
    was = p.read_text()
    p.write_text(was.replace("A shelf from two boards", "Something else"))
    assert shown()["faults"] == 1 and 'it is "Something else"' in shown()["differences"][0]["why"]
    p.write_text(was)

    # a new title waits for the person and makes only the texts again
    edit(sample_run, "title", "Two boards and a rope", "title")
    started.clear()
    rc, out = go(sample_run, capsys, *small)
    assert rc != 0 and "the title" in out["error"]["message"] and started == []
    assert approve_cli(sample_run) == 0
    assert go(sample_run, capsys, *small)[0] == 0 and meta() == "Two boards and a rope"
    assert set(started) <= {"package", "thumbnails", "qa"}, started  # qa reads the approval


@pytest.mark.parametrize("fault", ["assignment", "result", "clip", "sound"])
def test_qa_refuses_missing_or_unreadable_evidence(built, fault):
    work = built.out / "work"
    if fault == "assignment":
        (work / "pins/graphics.json").unlink()
    elif fault == "result":
        (work / "followed/graphics.json").write_text("{")
    elif fault == "clip":
        doc = read_artifact(work / "broll.json", "broll")
        doc["spans"][0]["clip"] = str(work / "missing.mkv")
        write_artifact(work / "broll.json", "broll", doc)
        ctx = ctx_of(built, ENGINE)
        assert check.missing(ctx, "broll", approve.load(built.out))
    else:
        (work / "voice.wav").write_bytes(b"broken")
    ok, res = judge(built)
    assert not ok and faults(res)
    assert ("One idea" if fault == "assignment" else "read") in res["text"]
    if fault == "assignment":
        assert res["as_approved"] == res["parts"] - 1 and faults(res)[0]["id"] == built.carded
