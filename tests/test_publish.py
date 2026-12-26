import pytest

from rushes.publish.youtube import PublishError, build_body, upload

META = {"video": "x.mp4", "snippet": {"title": "A title", "description": "d"}, "status": {"containsSyntheticMedia": False}}


def test_privacy_always_explicit_default_private():
    body, part = build_body({"video": "x", "snippet": {"title": "t", "description": ""}})
    assert body["status"]["privacyStatus"] == "private"
    assert "status" in part.split(",")


def test_privacy_never_omitted_even_if_meta_has_none():
    body, _ = build_body(dict(META, status={"privacyStatus": None}))
    assert body["status"]["privacyStatus"] == "private"


def test_public_needs_confirmation():
    with pytest.raises(PublishError, match="confirm"):
        build_body(META, privacy="public")
    body, _ = build_body(META, privacy="public", confirm_public=True)
    assert body["status"]["privacyStatus"] == "public"


def test_invalid_privacy_and_schedule_rules():
    with pytest.raises(PublishError):
        build_body(META, privacy="friends")
    with pytest.raises(PublishError, match="publishAt"):
        build_body(dict(META, status={"publishAt": "2030-01-01T00:00:00Z"}), privacy="unlisted")


def test_paid_placement_explicit():
    body, part = build_body(META)
    assert body["paidProductPlacementDetails"] == {"hasPaidProductPlacement": False}
    assert "paidProductPlacementDetails" in part


class FakeReq:
    def __init__(self, resp):
        self.resp = resp

    def next_chunk(self):
        return None, self.resp

    def execute(self):
        return self.resp


class FakeYT:
    """Records the insert body; reports back `reported` as the stored privacy."""

    def __init__(self, reported):
        self.reported, self.body = reported, None

    def videos(self):
        return self

    def insert(self, part, body, media_body):
        self.body = body
        return FakeReq({"id": "vid123"})

    def list(self, part, id):
        return FakeReq({"items": [{"status": {"privacyStatus": self.reported}}]})


def _meta(tmp_path):
    v = tmp_path / "x.mp4"
    v.write_bytes(b"0" * 10)
    return dict(META, video=str(v))


def test_upload_reads_back_privacy(tmp_path):
    pytest.importorskip("googleapiclient")
    yt = FakeYT("private")
    res = upload(_meta(tmp_path), service=yt)
    assert yt.body["status"]["privacyStatus"] == "private" and res["read_back"] == "private"


def test_upload_mismatch_raises(tmp_path):
    pytest.importorskip("googleapiclient")
    with pytest.raises(PublishError, match="mismatch"):
        upload(_meta(tmp_path), service=FakeYT("public"))


def test_thumbnail_for_upload_shrinks_only_an_oversize_file(tmp_path):
    np = pytest.importorskip("numpy")
    from PIL import Image

    from rushes.publish.youtube import THUMB_MAX_BYTES, thumbnail_for_upload

    small = tmp_path / "small.jpg"
    Image.new("RGB", (1280, 720), (20, 40, 60)).save(small)
    assert thumbnail_for_upload(small, tmp_path) == small
    noise = np.random.default_rng(0).integers(0, 255, (2160, 3840, 3), dtype=np.uint8)
    big = tmp_path / "big.jpg"
    Image.fromarray(noise).save(big, quality=98)
    assert big.stat().st_size > THUMB_MAX_BYTES
    out = thumbnail_for_upload(big, tmp_path)
    assert out != big and out.stat().st_size <= THUMB_MAX_BYTES
    assert Image.open(out).size == (1280, 720)


@pytest.mark.parametrize(("number", "why"), [("5", "no short 5"), ("0", "no short 0"), ("-1", "no short -1"), ("2", None)])
def test_a_short_that_is_not_there_is_refused(number, why, tmp_path, monkeypatch, capsys):
    """Never a traceback, and never another video than the one asked for: 0 is not the whole video, -1 not the last short."""
    import json

    from rushes import artifacts
    from rushes.cli import main
    from rushes.publish import gate

    shorts = [
        {"file": f"short_{n}.mp4", "title": f"Part {n}", "text": f"Part {n}.", "t0": n, "t1": n + 1, "text_source": "words_out"}
        for n in (1, 2)
    ]
    out = tmp_path / "run" / "out"
    out.mkdir(parents=True)
    (out / "meta.json").write_text(json.dumps(META))
    monkeypatch.setattr(gate, "check_publishable", lambda _: None)
    artifacts.write_artifact(out / "shorts.json", "shorts", shorts)
    code = main(["publish", str(tmp_path), "--out", str(tmp_path / "run"), "--short", number, "--dry-run", "--json"])
    said = json.loads(capsys.readouterr().out)
    if why:
        assert code == 2 and why in said["error"]["message"] and "1 to 2" in said["error"]["fix"]
    else:
        assert code == 0 and said["data"]["body"]["snippet"]["title"] == "Part 2"


@pytest.mark.parametrize("number", [-1, 0, 1, 2, 99])
@pytest.mark.parametrize("contents", [None, "{", "{}", "[]"])
def test_a_missing_or_broken_shorts_list_stops_before_upload(number, contents, tmp_path, monkeypatch, capsys):
    import json

    from rushes.cli import main

    out = tmp_path / "out"
    out.mkdir()
    (out / "meta.json").write_text(json.dumps(META))
    if contents is not None:
        (out / "shorts.json").write_text(contents)
    monkeypatch.setattr("rushes.publish.gate.check_publishable", lambda _: None)
    monkeypatch.setattr("rushes.publish.youtube.upload", lambda *_: pytest.fail("unexpected upload"))
    args = ["publish", str(tmp_path), "--out", str(tmp_path), "--short", str(number), "--json"]
    for flags in (["--dry-run"], []):
        code = main([*args, *flags])
        error = json.loads(capsys.readouterr().out)["error"]
        assert code == 2 and error["kind"] == "usage" and "short" in error["message"].lower()


@pytest.mark.parametrize(
    "title, text",
    [("", ""), ("", "Words"), ("Old", ""), ("Old words", "Old words."), ("Old", "Words."), ("Unverified", "Unverified.")],
)
def test_no_master_title_or_old_words_when_a_short_cannot_be_verified(title, text, tmp_path, monkeypatch, capsys):
    import json

    from rushes.artifacts import write_artifact
    from rushes.cli import main

    out = tmp_path / "out"
    out.mkdir()
    (out / "meta.json").write_text(json.dumps(META))
    row = {"file": "short_1.mp4", "t0": 1, "t1": 2, "title": title, "text": text}
    write_artifact(out / "shorts.json", "shorts", [row])
    if title != "Unverified":
        write_artifact(tmp_path / "work/words_out.json", "words_out", [[1, 2, "Words."]])
    monkeypatch.setattr("rushes.publish.gate.check_publishable", lambda _: None)
    monkeypatch.setattr("rushes.publish.youtube.upload", lambda *_: pytest.fail("unexpected upload"))
    args = ["publish", str(tmp_path), "--out", str(tmp_path), "--short", "1", "--json", "--set", "publish.synthetic_media=false"]
    for flags in (["--dry-run"], []):
        code = main([*args, *flags])
        result = json.loads(capsys.readouterr().out)
        assert code == 2 and "Short" in result["error"]["message"]
