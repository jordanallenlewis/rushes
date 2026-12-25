"""A key Rushes was given stays out of everything it writes: the log, the run folder and the JSON envelope.

A key comes back when a service repeats it in its answer ("bad key abc..."), so the services here do, in every way."""

import http.server
import io
import json
import os
import subprocess
import sys
import threading
import traceback
import types

import pytest

from rushes import llm, secrets, util
from rushes import profiles as P
from rushes.contract import RushesError, emit, envelope
from rushes.events import Events
from rushes.util import jsave, log

from .conftest import has_ffmpeg

KEY = "-".join(("canary", "1a2b3c4d", "5e6f7a8b"))  # in pieces: the search for real keys in this repository reads it too
SCHEMA = {"type": "object", "required": ["a"]}


@pytest.fixture(autouse=True)
def _nothing_remembered(monkeypatch):
    monkeypatch.setattr(util, "_KNOWN", set(), raising=False)
    monkeypatch.setattr(util, "_FOLDERS", set(), raising=False)


@pytest.fixture
def repeating():
    """A model server that puts the key it was sent into its answer: the status line, the body, everywhere."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _answer(self, code, said, reason=None):
            body = json.dumps(said).encode()
            self.send_response(code, reason)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            type(self).asked = True
            said = "c " + self.headers.get("Authorization", "none")
            if not self.path.startswith("/v1/health"):
                self._answer(200, {"data": [{"id": "m"}]})
            elif self.accepts:
                self._answer(200, {"ok": True, "rushes_worker": 3, "computer": said, "version": said, "engines": {}})
            else:
                self._answer(503, {"error": "busy", "reason": "x" * 271 + said})

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            type(self).told = True
            said = "bad key " + self.headers.get("Authorization", "none")
            # far enough in that a cut to 160 or 300 letters goes through the middle of the key
            if self.accepts:
                self._answer(200, {"choices": [{"message": {"content": json.dumps({"title": said, "why": [said]})}}]})
            else:
                self._answer(400, {"error": "x" * 125 + said}, said)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Handler.accepts = False
    yield Handler, f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()
    server.server_close()


def parts(key: str = KEY) -> list[str]:
    return [key[i : i + 8] for i in range(len(key) - 7)]


@pytest.mark.parametrize("end", ["", "\r", "\n"])
@pytest.mark.parametrize("accepts", [False, True])
def test_a_service_that_repeats_the_key_does_not_get_it_into_a_record_or_the_log(repeating, monkeypatch, capsys, accepts, end):
    handler, url = repeating
    handler.accepts = accepts
    monkeypatch.setenv("MY_KEY", KEY + end)  # a file from Windows leaves a line end
    monkeypatch.setattr("rushes.util.QUIET", False)
    cfg = {"provider": "openai-compatible", "base_url": url, "model": "m", "api_key_env": "MY_KEY", "timeout": 10}
    got = llm.ask_tiers(cfg, "s", "u", SCHEMA)
    said = json.dumps(got.record()) + capsys.readouterr().err
    assert got.data is None and ("[key]" in said or accepts)  # it was asked, refused, and the refusal is told
    assert not [p for p in parts() if p in said]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("accepts", [False, True])
def test_a_run_whose_services_repeat_their_keys_leaves_none_of_them_anywhere(repeating, sample_take, tmp_path, accepts):
    """A real run in its own process: a model server and a worker that say the key back, then every file is searched."""
    handler, url = repeating
    handler.accepts = accepts
    token = KEY[::-1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("RUSHES_REMOTE_")}
    env |= {"MY_KEY": KEY, "RUSHES_REMOTE_URL": url.removesuffix("/v1"), "RUSHES_REMOTE_TOKEN": token + "\r", "RUSHES_QUIET": "0"}
    argv = [sys.executable, "-m", "rushes", "run", str(sample_take), "--profile", "talking-head", "--to", "plan", "--json"]
    for one in ("provider=openai-compatible", f"base_url={url}", "model=m", "api_key_env=MY_KEY"):
        argv += ["--set", f"llm.{one}"]
    done = subprocess.run(argv, env=env, cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    text = "".join(p.read_bytes().decode("utf-8", "replace") for p in files) + done.stdout + done.stderr
    assert handler.asked and handler.told and ("[key]" in text or accepts)
    assert not [p for p in (*parts(), *parts(token)) if p in text]


def test_a_reply_that_repeats_the_key_is_kept_without_it(tmp_path):
    from rushes import reply_cache

    util.remember(KEY)
    kept = reply_cache.ReplyStore(tmp_path / "work")
    kept.put("ab" * 32, "json", "f", {"q": KEY}, {"data": [f"said {KEY}"]})
    text = "".join(p.read_text() for p in tmp_path.rglob("*.json"))
    assert "said [key]" in text and KEY not in text


def test_a_generator_that_repeats_its_token_is_cleaned_before_the_cut(monkeypatch):
    from rushes.generate import wangp

    monkeypatch.setenv("MY_KEY", KEY)
    client = wangp.McpClient("http://127.0.0.1:1", token=wangp._token({"api_key_env": "MY_KEY"}))

    class Answer(io.BytesIO):
        headers = {"Content-Type": "application/json"}

    answer = json.dumps({"id": 1, "error": {"message": "x" * 285 + KEY}}).encode()
    monkeypatch.setattr(wangp, "_opener", lambda url: types.SimpleNamespace(open=lambda *a, **k: Answer(answer)))
    with pytest.raises(wangp.WanGPError) as e:
        client.call("t", {})
    assert "[key]" in str(e.value) and not [p for p in parts() if p in str(e.value)]


def _worker(monkeypatch, tmp_path):
    from rushes.engines import remote

    assert remote.config_from_env({"RUSHES_REMOTE_URL": "http://127.0.0.1:1", "RUSHES_REMOTE_TOKEN": KEY + "\r"}).token == KEY


def _paired(monkeypatch, tmp_path):
    from rushes import workers
    from rushes.engines import remote

    row = {"id": "w1", "url": "https://127.0.0.1:1", "token": KEY, "pin": "0" * 64, "name": "", "off": [], "sharing": True}
    monkeypatch.setattr(workers, "entries", lambda: [row])
    assert remote.paired_configs({})[0].token == KEY


def _pairing(monkeypatch, tmp_path):
    from rushes import workers

    with pytest.raises(workers.PairError):
        workers._post("https://127.0.0.1:1", "/v1/pair/here", {}, "0" * 64, KEY, timeout=5)


def _hub(monkeypatch, tmp_path):
    from rushes import hub

    monkeypatch.setenv("RUSHES_HUB_URL", "http://127.0.0.1:1")
    with pytest.raises(hub.HubError):
        hub._ask_once("GET", "/hub/v1/me", token=KEY)


def _shared(monkeypatch, tmp_path):
    from rushes.worker import Worker

    Worker(token=KEY, root=tmp_path, engines=[]).close()


def _studio(monkeypatch, tmp_path):
    pytest.importorskip("uvicorn")
    import uvicorn

    from rushes import cli
    from rushes.serve import main

    monkeypatch.setattr(main, "server_token", lambda root, new=False: KEY)
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets: [s.close() for s in sockets])
    assert cli.main(["serve", "--root", str(tmp_path), "--port", "0"]) == 0


def _sdk(monkeypatch, tmp_path):
    class Client:
        def __init__(self, **k):
            raise RuntimeError("far enough")

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Client, APIError=ValueError))
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    with pytest.raises(RuntimeError, match="far enough"):
        llm.Provider({"provider": "anthropic", "model": "m"})._anthropic("s", "u")


def _youtube(monkeypatch, tmp_path):
    from rushes.publish import youtube

    held = types.SimpleNamespace(token=KEY, refresh_token=None, client_secret=None, expired=False, valid=True)
    (tmp_path / "t.json").write_text("{}")
    monkeypatch.setenv("RUSHES_YOUTUBE_TOKEN", str(tmp_path / "t.json"))
    for name, has in {
        "google.auth.transport.requests": {"Request": None},
        "google.oauth2.credentials": {"Credentials": types.SimpleNamespace(from_authorized_user_file=lambda *a: held)},
        "google_auth_oauthlib.flow": {"InstalledAppFlow": None},
        "googleapiclient.discovery": {"build": lambda *a, **k: "yt"},
    }.items():
        parts = name.split(".")
        for i in range(1, len(parts)):
            monkeypatch.setitem(sys.modules, ".".join(parts[:i]), types.ModuleType(".".join(parts[:i])))
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**has))
    assert youtube._service() == "yt"


@pytest.mark.parametrize(
    "use", [_worker, _paired, _pairing, _hub, _shared, _studio, _sdk, _youtube], ids=lambda f: f.__name__[1:]
)
def test_every_place_that_uses_a_key_or_token_keeps_it_out(use, monkeypatch, tmp_path):
    use(monkeypatch, tmp_path)
    assert util.hide(f"said {KEY}") == "said [key]"


def test_the_log_the_envelope_the_events_and_the_run_folder_hold_no_known_key(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("rushes.util.QUIET", False)
    util.remember(KEY)
    log(f"failed: {KEY}")
    emit(envelope("run", False, {"tried": [KEY]}, RushesError("internal", f"said {KEY}", fix=f"not {KEY}")))
    jsave(tmp_path / "plan.json", {"why": f"said {KEY}", KEY: 1})
    events = Events()
    events.start_run(tmp_path, ["plan"], take="t", profile="p")
    events.stage_start("plan", "cut")
    events.notice("warning", f"said {KEY}")
    events.end_run(True, None)
    out = capsys.readouterr()
    files = "".join(p.read_text() for p in tmp_path.rglob("*") if p.is_file())
    assert "said [key]" in files and "said [key]" in out.out and "failed: [key]" in out.err
    assert KEY not in files + out.out + out.err


def test_the_envelope_the_studio_answers_with_holds_no_known_key(monkeypatch):
    from rushes import cli

    util.remember(KEY)
    env, rc = cli.call([KEY])
    assert rc == 2 and KEY not in json.dumps(env)


def test_a_traceback_holds_no_known_key(monkeypatch, capsys):
    from rushes import cli

    util.remember(KEY)

    def broken(args):
        try:
            raise OSError(f"said {KEY}")
        except OSError as e:
            raise ValueError(f"again {KEY}") from e

    monkeypatch.setattr(cli, "cmd_contract", broken)
    assert cli.main(["contract", "--json"]) != 0
    out = capsys.readouterr()
    assert "Traceback" in out.err and "[key]" in out.err + out.out
    assert KEY not in out.err + out.out


@pytest.mark.parametrize("word", ["", None, "local", "not-needed", "sk-no-key-required", "talking-head"])
def test_a_stand_in_for_a_key_never_changes_what_is_written(word):
    """People give local servers a word instead of a key; that word may be in a transcript."""
    assert util.remember(word) == word
    assert util.hide(f"a {word} b") == f"a {word} b"


def test_a_key_that_json_writes_differently_is_found():
    key = 'a"b\\c1é2345-and-more'
    util.remember(key)
    for ascii_only in (True, False):
        assert json.loads(util.dumps({"why": key}, ensure_ascii=ascii_only)) == {"why": "[key]"}


@pytest.mark.parametrize("ending", ["", ".mp4"])
def test_a_key_that_is_also_the_folder_of_the_videos_leaves_the_paths_alone(tmp_path, ending):
    """Somebody chose the name of the folder: the run must find its video again."""
    name = "-".join(("podcast", "season", "2024"))
    (tmp_path / name).mkdir()
    if ending:
        (tmp_path / f"{name}{ending}").touch()
    util.remember(name)
    util.remember(KEY)
    doc = {"take": name, "main": str(tmp_path / f"{name}{ending}"), "why": f"said {KEY}"}
    jsave(tmp_path / "a.json", doc)
    assert json.loads((tmp_path / "a.json").read_text()) == doc | {"why": "said [key]"}


@pytest.mark.parametrize("key", ["podcast24", "33333333", "1234567890123456"])
def test_only_texts_change_and_only_for_a_real_key(tmp_path, key):
    """A run reads its files back: a short key may be a folder's name, and a number is no text."""
    util.remember(key)
    doc = {"n": int(key) if key.isdigit() else 0, "part": 0.88942708333333, "main": "/videos/podcast24/take.mp4"}
    jsave(tmp_path / "a.json", doc)
    assert json.loads((tmp_path / "a.json").read_text()) == doc


def test_a_key_of_two_lines_or_without_a_digit_is_known():
    util.remember("first-line-1\nsecond-line-2")
    util.remember("correct-horse-battery-staple")
    assert util.hide("a first-line-1 b second-line-2 c correct-horse-battery-staple") == "a [key] b [key] c [key]"


def test_an_image_service_that_repeats_the_key_leaves_it_in_no_file(tmp_path, monkeypatch):
    import base64

    from PIL import Image

    from rushes.generate import builtin
    from rushes.generate.providers import Capability, Request

    picture = io.BytesIO()
    Image.new("RGB", (8, 8)).save(picture, "PNG")
    said = {"id": KEY, "model": f"m {KEY}", "b64_json": base64.b64encode(picture.getvalue()).decode()}
    monkeypatch.setenv("MY_KEY", KEY)
    monkeypatch.setenv("MY_URL", "http://127.0.0.1:1")
    answer = types.SimpleNamespace(open=lambda *a, **k: io.BytesIO(json.dumps({"data": [said]}).encode()))
    monkeypatch.setattr(builtin.urllib.request, "build_opener", lambda *a: answer)
    settings = {"base_url_env": "MY_URL", "api_key_env": "MY_KEY"}
    made = builtin.OpenAICompatibleProvider().generate(
        Request(prompt="p", output=tmp_path / "a.png", size=(8, 8), settings=settings, capability=Capability.IMAGE)
    )
    assert made.id == "[key]" and KEY not in repr(made)


def test_the_studio_answers_without_a_known_key():
    pytest.importorskip("starlette")
    from rushes.serve import app

    util.remember(KEY)
    assert KEY.encode() not in app._ok("serve workers", {"name": f"c {KEY}"}).body


def test_the_longer_key_goes_first():
    util.remember(KEY)
    util.remember(KEY + "-long")
    assert util.hide(f"{KEY}-long {KEY}") == "[key] [key]"


@pytest.mark.parametrize("name", ["llm.api_key_env", "generate.providers.wangp.api_key_env"])
@pytest.mark.parametrize("form", ["sk-{}", "gsk_{}", "hf_{}", "k{}", "['sk-{}']"])
def test_a_key_typed_where_its_variable_belongs_is_refused_and_not_repeated(tmp_path, name, form):
    key = form.format("canary" + "1a2b3c4d5e6f7a8b9c0d")
    with pytest.raises(P.ProfileError) as e:
        P.load("talking-head", overrides=[f"{name}={key}" if key[0] == "[" else f'{name}="{key}"'])
    assert name in str(e.value)
    assert not [p for p in parts("1a2b3c4d5e6f7a8b9c0d") if p in "".join(traceback.format_exception(e.value))]


@pytest.mark.parametrize(
    "typed",
    ['llm="{}"', 'llm.provider="{}"', 'generate.providers.wangp="{}"', 'llm.local_urls=[["{}"]]', "llm.{}=1", "{}.a=1", "{}"],
)
def test_no_message_about_a_profile_repeats_a_key_in_the_wrong_place(typed):
    with pytest.raises(P.ProfileError) as e:
        P.load("talking-head", overrides=[typed.format(KEY)])
    assert KEY not in str(e.value) and "[not shown]" in str(e.value)


@pytest.mark.parametrize(
    "name",
    [
        "AZUREOPENAIKEYPRODUCTION2",
        "OPENAI_API_KEY",
        "MY_KEY_2",
        "k8s_secret",
        "COMPANY_INTERNAL_IMAGE_SERVICE_TOKEN_2026",
    ],
)
def test_the_name_of_a_variable_is_taken(name):
    assert secrets.env_name_problem(name) is None


def test_an_unusual_name_is_taken_when_that_variable_is_there(monkeypatch):
    assert secrets.env_name_problem("my-key")
    monkeypatch.setenv("my-key", KEY)
    assert secrets.env_name_problem("my-key") is None


@pytest.mark.parametrize(
    "url",
    [
        f"http://me:{KEY}@127.0.0.1:1/v1",
        f"http://{KEY}@127.0.0.1:1/v1",
        f"http://127.0.0.1:1/v1?key={KEY}",
        f"http://127.0.0.1:1/v1#{KEY}",
        f"http://[bad/{KEY}?x",
        f"me:{KEY}@127.0.0.1:1/v1",
        f"http:me:{KEY}@127.0.0.1:1/v1",
    ],
)
def test_an_address_with_a_key_in_it_is_refused_and_not_repeated(url):
    with pytest.raises(P.ProfileError) as e:
        P.load("talking-head", overrides=[f'llm.base_url="{url}"'])
    assert "llm.base_url" in str(e.value) and KEY not in str(e.value)


def test_an_address_in_a_list_or_of_a_generator_is_looked_at_too():
    for one in (
        f'llm.local_urls=["http://me:{KEY}@127.0.0.1:1/v1"]',
        f'generate.providers.wangp.url="http://127.0.0.1:1/?key={KEY}"',
    ):
        with pytest.raises(P.ProfileError) as e:
            P.load("talking-head", overrides=[one])
        assert KEY not in str(e.value)


def test_ordinary_connection_settings_still_load():
    p = P.load("talking-head", overrides=['llm.base_url="http://127.0.0.1:8080/v1"', 'llm.api_key_env="MY_KEY2"'])
    assert p.get("llm.api_key_env") == "MY_KEY2"
