"""One sentence in, a checked film out (#904): the whole way with the real steps, hands off, without a model or an agent."""

import json
import subprocess
import sys

import pytest

from rushes.media import probe, video_stream

from .conftest import has_ffmpeg
from .idea_help import VOICE

SCRIPT = """# Rain for the garden
Rain falls on the house and runs into a barrel.
One barrel waters 20 flowers.
And the garden drinks it all summer.
"""
IDEA = "Show how rain from the roof waters 20 flowers in the garden"


@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("spoken", [True, False], ids=["spoken", "silent"])
def test_from_one_sentence_to_a_film_a_vertical_cut_and_a_still(tmp_path, spoken):
    (tmp_path / "voice.py").write_text(VOICE)
    command = [sys.executable, str(tmp_path / "voice.py"), "{text}", "{output}", str(tmp_path / "said.txt")]
    voice = f'[generate]\npreference = ["cli:test"]\n[generate.providers."cli:test"]\ncapability = "voice"\ncommand = {json.dumps(command)}\n'
    if not spoken:  # no voice program at all: the words are read, and the music plays
        voice = "[generate]\npreference = []\nproviders = {}\n"
    small = {"mine": (1280, 720), "mine-tall": (720, 1280)}
    (tmp_path / "profiles").mkdir()
    for name, (w, h) in small.items():
        text = (
            f'extends = "{name.replace("mine", "idea")}"\n[llm]\nprovider = "none"\n[render]\nwidth = {w}\nheight = {h}\n{voice}'
        )
        (tmp_path / "profiles" / f"{name}.toml").write_text(text)
    (tmp_path / "script.txt").write_text(SCRIPT)
    argv = [sys.executable, "-m", "rushes", "idea", "new", "rain", "--idea", IDEA, "--script", "script.txt", "-p", "mine"]
    done = subprocess.run([*argv, "--level", "hands-off", "--json"], cwd=tmp_path, capture_output=True, text=True, check=False)
    env = json.loads(done.stdout)
    assert env["ok"], (env["error"], done.stderr[-3000:])
    film = env["data"]["film"]
    for name, key in (("mine", "video"), ("mine-tall", "vertical")):
        v = video_stream(probe(film[key]))
        assert (v["width"], v["height"]) == small[name]
        run = tmp_path / "rain" / "_rushes" / name
        qa = json.loads((run / "out" / "qa.json").read_text())
        assert qa["pass"], qa["failed"]
        drawn = json.loads((run / "work" / "scenes.json").read_text())["scenes"]
        assert any(c["do"] == "count" for s in drawn for c in s["changes"])  # twenty of them, counted out
        assert json.loads((run / "out" / "meta.json").read_text())["thumbnail"] is None  # none was made, so none is named
        made = json.loads((run / "out" / "master.json").read_text())["generated"]
        assert set(made["found"]) == ({"voice"} if spoken else set()) and not made["unsure"]  # the upload details will say so
        agreed = json.loads((run / "storyboard.json").read_text())
        assert agreed["by"] == "profile"
        # the last line has large words right after a drawing: they are agreed on, they are in the film, and the check saw them
        assert agreed["parts"][-1]["type"] and json.loads((run / "work" / "type.json").read_text())["groups"]
        assert qa["gates"]["storyboard_match"] is True
    assert film["still"].endswith("mine/out/still.png")
