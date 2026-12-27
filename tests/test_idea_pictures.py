"""Pictures a script asks for (#904): made once by the image service, else the storyboard asks for the shot."""

import pytest
from PIL import Image

from rushes.generate import providers as GP
from rushes.idea import pictures, script
from tests.idea_help import ctx_of, profile


class Painter(GP.Provider):
    name, kind = "painter", GP.ProviderKind.LOCAL
    capabilities = frozenset({GP.Capability.IMAGE})
    limits = GP.Limits()
    quality_rank = 99
    asked: list[str] = []
    broken = False

    def available(self, settings=None):
        return True

    def generate(self, request):
        self.asked.append(request.prompt)
        if self.broken:
            raise RuntimeError("out of paint")
        request.output.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", request.size, (200, 120, 40)).save(request.output)
        return GP.Generated(request.output, model="brush")


@pytest.fixture
def painter():
    p = GP.register(Painter())
    p.asked = []
    yield p
    GP.unregister(p.id)


def a_doc(say="a jar of honey on a wooden table"):
    return script.numbered(
        script.new("Honey", lines=[{"say": "Here is honey.", "picture": {"kind": "make", "say": say}}, {"say": "It is sweet."}])
    )


def ctx(tmp_path):
    take = tmp_path / "take"
    take.mkdir(exist_ok=True)
    return ctx_of(take, profile(tmp_path))


def test_a_picture_is_made_once(tmp_path, painter):
    c, doc = ctx(tmp_path), a_doc()
    got = pictures.make(c, doc)
    assert got["made"] == [pictures.made_file(doc["lines"][0])] and got["notices"] == []
    assert Image.open(c.take / got["made"][0]).size == (640, 360) and (c.take / (got["made"][0] + ".json")).is_file()
    assert "a jar of honey on a wooden table" in painter.asked[0]
    assert pictures.make(c, doc)["made"] == [] and len(painter.asked) == 1
    other = a_doc("a honeycomb against the light")
    assert pictures.make(c, other)["made"] != got["made"] and len(painter.asked) == 2


def test_a_made_picture_is_known_as_one(tmp_path, painter):
    from rushes import made_facts

    c, doc = ctx(tmp_path), a_doc()
    name = pictures.make(c, doc)["made"][0]
    assert "picture" in made_facts.look(c.take / name).found.values()


def test_without_a_service_the_shot_is_missing(tmp_path):
    from rushes.storyboard import scripted

    c, doc = ctx(tmp_path), a_doc()
    got = pictures.make(c, doc)
    assert got["made"] == [] and "asks for these pictures" in got["notices"][0]
    assert scripted._over(doc["lines"][0], {}) == {"kind": "missing", "say": "a jar of honey on a wooden table", "hold": 5.0}


def test_a_service_that_fails_is_told(tmp_path, painter):
    painter.broken = True
    got = pictures.make(ctx(tmp_path), a_doc())
    assert got["made"] == [] and "could not be made" in got["notices"][0] and "out of paint" in got["notices"][0]


def test_missing_files_stop_the_script_before_any_picture_is_made(tmp_path, painter):
    from rushes.contract import RushesError
    from rushes.idea import film

    c, doc = ctx(tmp_path), a_doc()
    doc["lines"][1]["picture"] = {"kind": "file", "file": "sunset.jpg"}
    script.save(c.take, doc)
    with pytest.raises(RushesError, match="sunset.jpg"):
        film.board(c.take, c.take / "_rushes" / "idea", c.profile)
    assert not painter.asked and not (c.take / pictures.made_file(doc["lines"][0])).exists()


def test_a_missing_recording_stops_both_pictures_and_speech(tmp_path, painter):
    from rushes.contract import RushesError
    from rushes.idea import film
    from tests.idea_help import said

    c, doc = ctx(tmp_path), a_doc()
    name = "own-0200-0123abcd.mp4"
    doc["lines"][1]["record"] = name
    script.save(c.take, doc)
    with pytest.raises(RushesError, match=name):
        film.board(c.take, c.take / "_rushes" / "idea", c.profile)
    assert not painter.asked and not said(tmp_path)
    assert not script.view(doc, c.take, "en")["ready"]
