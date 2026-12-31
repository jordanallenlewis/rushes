"""A signed-in program sees pictures only with a permission of its own, and only what was shown counts as looked at."""

import base64
import json

import pytest

from rushes import draft_review, llm, roles
from rushes.agent import detect, text

from .test_agent_detect import program

CLAUDE = "cli:claude-code"
PICTURE = base64.b64encode(b"\xff\xd8picture").decode()
ASKED = {"job": "critic", "routing": "first", "services": [CLAUDE], "provider": "none", "frames": True, "detect": False}


@pytest.fixture
def claude(tmp_path, monkeypatch):
    """A stand-in for the program: it keeps what it was sent and answers with an empty list of findings."""
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.delenv(detect.DETECT_ENV, raising=False)
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    answer = json.dumps({"type": "result", "result": '{"findings":[]}'})
    program(
        tmp_path,
        "claude",
        f"""case "$1" in
--version) echo 2.1.300; exit;;
auth) exit 0;;
esac
printf '%s\\n' "$@" > {tmp_path}/argv
cat > {tmp_path}/sent
echo '{answer}'
""",
    )
    return tmp_path


def test_the_program_reads_the_pictures_from_the_message(claude):
    reply, _ = text.complete(CLAUDE, "Look.", 30, "", [PICTURE])
    assert json.loads(reply) == {"findings": []}
    content = json.loads((claude / "sent").read_text())["message"]["content"]
    assert content[0] == {"type": "text", "text": "Look."} and content[1]["source"]["data"] == PICTURE
    argv = (claude / "argv").read_text()
    assert "stream-json" in argv and "Look." not in argv and PICTURE not in argv


@pytest.mark.parametrize("allowed", [False, True])
def test_a_permission_of_its_own(claude, monkeypatch, allowed):
    cfg = {**ASKED, "program_frames": allowed}
    assert roles.sees(CLAUDE, cfg) == allowed and roles.sees("local", cfg)
    monkeypatch.setattr(roles, "order", lambda c: [CLAUDE])
    provider = llm.Provider({"provider": CLAUDE, "frames": True, "program_frames": allowed, "images": [PICTURE]})
    if allowed:
        assert roles.with_eyes(cfg)["services"] == [CLAUDE]
    else:
        assert roles.with_eyes(cfg) is None
        with pytest.raises(llm.LLMError, match="frames not allowed"):
            provider.complete("s", "u")


def test_words_alone_are_never_called_a_look(monkeypatch):
    monkeypatch.setattr(roles, "order", lambda c: [CLAUDE])
    asked = []
    monkeypatch.setattr(draft_review, "assess", lambda cfg, d, data, images, *a: asked.append(images) or [])
    data = {"times": [1.0], "pictures": [{"time": 1.0, "why": "a cut", "view": "full"}], "cuts": [], "captions": [], "sound": {}}
    found, seconds = draft_review.look({**ASKED, "program_frames": False}, 10.0, data, [PICTURE])
    assert asked == [[]] and found == [] and seconds["pictures"] == 0 and not seconds["seen"]
