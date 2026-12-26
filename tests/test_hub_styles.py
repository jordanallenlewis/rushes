"""Getting, trying, updating and removing shared styles (#825), and what may never happen while doing it."""

import json
import os
import re
import socket
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from rushes import hub, hub_styles, share
from rushes import profile_history as H
from rushes import profiles as P
from rushes.cli import call, main
from rushes.contract import RushesError
from rushes.profile_builder import user_profiles_dir
from tests.hub_fake import start_hub  # noqa: F401 - the fake_hub fixture

REF = "example/quick-cuts"
SLOWER = "[cut]\nmax_pause = 1.8\n[captions]\nsize = 0.045\n"


def _code(f, *a, **kw):
    with pytest.raises(RushesError) as e:
        f(*a, **kw)
    assert e.value.message.isprintable()
    return getattr(e.value, "code", e.value.kind)


def _files(root: Path) -> set[str]:
    return {
        str(f.relative_to(root))
        for f in root.rglob("*")
        if f.is_file() and "user-cache" not in f.parts and "source" not in f.name
    }


# ---- get
def test_get_shows_the_style_then_writes_a_thin_profile(fake_hub, tmp_path):
    plan = hub_styles.get(REF, "mine")
    text = "\n".join(plan.lines)
    assert "version 1, by example" in text and "CC0-1.0" in text and "1.5" in text and "talking-head" in text
    assert plan.data["author"] == "example" and not (user_profiles_dir() / "mine.toml").exists()
    done = plan.do()
    doc = tomllib.loads(Path(done["file"]).read_text())
    assert doc == {"description": "Shared style example/quick-cuts, version 1, by example", "extends": "hub:example/quick-cuts@1"}
    assert P.load("mine").get("cut.max_pause") == 1.5 and hub_styles.mine() == {"mine": f"{REF}@1"}
    lock = share.hub_file(f"hub:{REF}@1").with_suffix(".lock.json")
    assert share.read_lock(lock.read_bytes()).shared  # the look as it was made


def test_get_never_touches_a_profile_you_have(fake_hub):
    f = user_profiles_dir() / "quick-cuts.toml"
    f.write_text('extends = "talking-head"\n')
    assert _code(hub_styles.get, REF) == "usage"
    assert _code(hub_styles.get, REF, "talking-head") == "usage"
    for bad in ("../evil", "a/b", "con", "", ".hidden", "x\x1b[2J"):
        if bad:
            assert _code(hub_styles.get, REF, bad) == "usage"
    plan = hub_styles.get(REF, "late")
    (user_profiles_dir() / "late.toml").write_text("# mine\n")
    assert _code(plan.do) == "usage" and (user_profiles_dir() / "late.toml").read_text() == "# mine\n"
    assert f.read_text() == 'extends = "talking-head"\n'


def test_only_the_listed_file_is_installed(fake_hub, tmp_path):
    raw, lock, _ = fake_hub.styles[REF][1]
    path = f"/hub/v1/profiles/{REF}/versions/1"
    good = {f"{path}.toml": (200, raw, None), f"{path}.lock.json": (200, lock, None)}
    for change in (
        {f"{path}.toml": (200, raw.replace(b"1.5", b"0.1"), None)},
        {f"{path}.toml": (200, raw + b"\n", None)},
        {f"{path}.lock.json": (200, lock.replace(b"1.5", b"0.1"), None)},
        {f"{path}.toml": (200, b"x" * (share.MAX_BYTES + 1), None)},
        {f"{path}.toml": (302, b"", {"Location": "http://127.0.0.1:9/"})},
    ):
        fake_hub.with_snapshot = False
        fake_hub.answers = good | change
        assert _code(hub_styles.get, REF) == "bad_answer"
    assert not (tmp_path / "user-data" / "hub").exists() and not list(user_profiles_dir().iterdir())


def test_a_signed_file_must_still_pass_every_rule_here(fake_hub):
    """The hub was broken into together with its key: what this program refuses, it refuses all the same."""
    raw, lock, note = fake_hub.styles[REF][1]
    for bad in (
        raw.replace(b"[cut]", b'[hooks]\nafter = "rm -rf ~"\n[cut]'),
        raw.replace(b'extends = "builtin:talking-head"', b'extends = "/etc/passwd"'),
        raw.replace(b'id = "example/quick-cuts"', b'id = "../../evil"'),
        raw.replace(b'"Calm"', b'"see https://evil.example"'),
        b"\x00" * 50,
    ):
        assert bad != raw
        fake_hub.styles[REF][1] = (bad, lock, note)
        fake_hub.sequence += 1
        with pytest.raises(RushesError) as e:
            hub_styles.get(REF)
        assert e.value.kind == "profile_invalid" or getattr(e.value, "code", "") == "bad_answer"
    assert not list(user_profiles_dir().iterdir())


def test_a_style_not_in_the_list_is_not_there(fake_hub):
    fake_hub.answers["/hub/v1/index.json"] = (200, fake_hub.signed(fake_hub.body() | {"versions": []}), None)
    assert _code(hub_styles.get, REF) == "not_listed"


def test_an_old_list_installs_nothing_new(fake_hub):
    from tests.hub_fake import when

    hub_styles.get(REF, "had")
    fake_hub.add("example/other@1")
    fake_hub.expires = when(-1)
    fake_hub.sequence += 1
    assert _code(hub_styles.get, "example/other") == "expired"
    assert hub_styles.get(REF, "again").data["version"] == 1  # it is here already


def test_get_works_from_the_copy_when_the_hub_is_down(fake_hub):
    hub.search()
    fake_hub.close()
    plan = hub_styles.get(REF)
    assert "cannot be reached" in plan.lines[-2] or "cannot be reached" in "\n".join(plan.lines)
    plan.do()
    assert P.load("quick-cuts").get("cut.max_pause") == 1.5


def test_closed_says_so_everywhere(fake_hub, capsys, tmp_path):
    """The live site today: every address answers the site's own page."""
    page = (404, b"<!doctype html>", None)
    fake_hub.reply = lambda *_a: page
    (tmp_path / "take").mkdir()
    (user_profiles_dir() / "my.toml").write_text('extends = "talking-head"\n')
    for line in ("search", f"look {REF}", f"get {REF}", f"get {REF}@1", f"try {REF} {tmp_path}/take", f"fork {REF} x", "publish my",
                 f"withdraw {REF}", f"rate {REF} --stars 4", f"report {REF} --reason spam", "sign-in"):  # fmt: skip
        assert call(["profile", *line.split()])[0]["error"]["message"] == "shared styles are not open yet", line


# ---- a change of your own, a new version
def _got_and_changed(fake_hub):
    hub_styles.get(REF, "mine").do()
    f = user_profiles_dir() / "mine.toml"
    f.write_text(f.read_text() + "\n[captions]\nsize = 0.07  # bigger\n")
    return f


def test_an_update_keeps_your_own_changes(fake_hub):
    f = _got_and_changed(fake_hub)
    assert hub_styles.update("mine")["current"]
    before = f.read_bytes()
    fake_hub.add(f"{REF}@2", SLOWER, "Calmer", "slower")
    assert [r["newest"] for r in hub_styles.overview()] == [2]
    assert P.load("mine").get("cut.max_pause") == 1.5 and f.read_bytes() == before  # never by itself
    plan = hub_styles.update("mine")
    rows = {r["key"]: r for r in plan.data["changes"]}
    assert (rows["cut.max_pause"]["from"], rows["cut.max_pause"]["to"], rows["cut.max_pause"]["yours_wins"]) == (1.5, 1.8, False)
    assert rows["captions.size"]["yours_wins"] and rows["captions.size"]["yours"] == 0.07
    assert "yours stays: 0.07" in "\n".join(plan.lines) and f.read_bytes() == before
    back = plan.do()["back"]
    prof = P.load("mine")
    assert (prof.get("cut.max_pause"), prof.get("captions.size")) == (1.8, 0.07)
    assert "# bigger" in f.read_text() and "version 2" in f.read_text()
    assert Path(H.versions(f)[-1]["path"]).read_bytes() == before
    assert back == "rushes profile restore mine@1"
    call(["profile", "restore", "mine@1"])
    assert P.load("mine").get("cut.max_pause") == 1.5


def test_an_update_of_a_file_changed_meanwhile_does_nothing(fake_hub):
    f = _got_and_changed(fake_hub)
    fake_hub.add(f"{REF}@2", SLOWER)
    plan = hub_styles.update("mine")
    f.write_text('extends = "talking-head"\n')
    assert _code(plan.do) == "locked" and f.read_text() == 'extends = "talking-head"\n'


def test_a_withdrawn_style_keeps_working(fake_hub):
    _got_and_changed(fake_hub)
    fake_hub.withdrawn.add(REF)
    d = hub_styles.update("mine")
    assert (
        "no longer on the hub" in d["note"]
        and hub_styles.overview()[0]["newest"] is None
        and P.load("mine").get("cut.max_pause") == 1.5
    )


# ---- blocked
def test_a_blocked_style_warns_and_keeps_working(fake_hub, monkeypatch):
    _got_and_changed(fake_hub)
    assert hub_styles.warnings(P.load("mine")) == []
    fake_hub.blocked = {share.sha256(fake_hub.styles[REF][1][0]): "harmful\x1b[2J"}
    fake_hub.withdrawn.add(REF)
    fake_hub.sequence += 1
    assert _code(hub_styles.get, f"{REF}@1", "again") == "blocked"
    fake_hub.close()

    def no_network(*_a, **_kw):
        raise AssertionError("a connection was opened")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    said = hub_styles.warnings(P.load("mine"))
    assert len(said) == 1 and "blocked" in said[0] and "rushes profile remove mine" in said[0] and "\x1b" not in said[0]
    assert P.load("mine").get("cut.max_pause") == 1.5  # until the person decides
    assert "blocked" in call(["profile", "validate", "mine"])[0]["warnings"][0]


def test_blocked_is_said_with_its_reason_by_name_and_version(fake_hub):
    _got_and_changed(fake_hub)
    fake_hub.blocked = {share.sha256(fake_hub.styles[REF][1][0]): "loud\x1b[2J flashes"}
    fake_hub.withdrawn.add(REF)
    fake_hub.sequence += 1
    share_file = share.hub_file(f"hub:{REF}@1")
    for text in (f"{REF}@1", REF):  # also when the style's own page is gone
        for f in (hub_styles.get, hub_styles.fork):
            with pytest.raises(hub.HubError) as e:
                f(text, "again")
            said = e.value.message + e.value.fix
            assert e.value.code == "blocked" and "flashes" in said and f"{REF}@1" in said and "\x1b" not in said
        assert _code(hub_styles.bring, text) == "blocked"  # what "try" does
    d = hub_styles.update("mine")
    assert not d["current"] and "flashes" in d["note"] and d["blocked"]
    assert "flashes" in hub_styles.overview()[0]["blocked"] and share_file.is_file()
    fake_hub.withdrawn.clear()
    fake_hub.add(f"{REF}@2", SLOWER)
    assert "flashes" in "\n".join(hub_styles.update("mine").lines)  # a good newer one is the way out


def test_a_blocked_newest_version_is_not_brought(fake_hub):
    _got_and_changed(fake_hub)
    sha = fake_hub.add(f"{REF}@2", SLOWER)
    fake_hub.answers[f"/hub/v1/profiles/{REF}"] = (200, fake_hub.page(REF), None)  # a page from before it was blocked
    fake_hub.blocked = {sha: "loud"}
    assert _code(hub_styles.update, "mine") == "blocked" and P.load("mine").get("cut.max_pause") == 1.5


def test_a_blocked_style_whose_author_left(fake_hub):
    _got_and_changed(fake_hub)
    sha = share.sha256(fake_hub.styles[REF][1][0])
    fake_hub.gone.add(REF)
    fake_hub.sequence += 1
    d = hub_styles.update("mine")
    assert d["blocked"] is None and "no longer on the hub" in d["note"] and hub_styles.warnings(P.load("mine")) == []
    fake_hub.blocked = {sha: "loud"}
    fake_hub.sequence += 1
    assert "loud" in hub_styles.update("mine")["note"]
    assert "loud" in hub_styles.warnings(P.load("mine"))[0]
    assert _code(hub_styles.get, f"{REF}@1", "again") == "blocked" and _code(hub_styles.get, REF, "again") == "not_found"


def test_the_style_it_came_from_may_have_left(fake_hub, capsys):
    card = fake_hub.card(REF)
    row = {"version": 1, "release": "0.4.0", "extends": "talking-head", "parent": None, "parent_left": True, "changes": "",
           "changed_settings": [], "file_sha256": card["file_sha256"], "published_at": card["published_at"]}  # fmt: skip
    fake_hub.answers[f"/hub/v1/profiles/{REF}"] = (200, card | {"versions": [row], "preview": None}, None)
    assert main(["profile", "look", REF]) == 0 and "someone who has left the hub" in capsys.readouterr().out


def test_line_ends_and_a_console_without_every_letter(fake_hub, tmp_path):
    """Windows: an editor's line ends stay as they are, and a console that lacks a letter shows a question mark."""
    f = _got_and_changed(fake_hub)
    f.write_bytes(f.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))  # on Windows it has them already
    fake_hub.add(f"{REF}@2", SLOWER)
    hub_styles.update("mine").do()
    raw = f.read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n") and f"{REF}@2".encode() in raw
    fake_hub.about[REF] = {"description": "\u6620\u753b \u2026"}
    env = os.environ | {"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    r = subprocess.run([sys.executable, "-m", "rushes", "profile", "look", REF], env=env, capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr
    # on Windows Rushes always writes UTF-8, whatever the console's code page (rushes.util)
    assert ("\u6620\u753b".encode() if os.name == "nt" else b"??") in r.stdout


def test_validate_and_run_open_no_connection(fake_hub, monkeypatch):
    _got_and_changed(fake_hub)
    fake_hub.asked.clear()
    call(["profile", "validate", "mine"])
    call(["profile", "list"])
    call(["profile", "hub"])
    assert fake_hub.asked == []


def test_a_draft_and_a_run_with_a_style_ask_nobody(fake_hub, sample_take, capsys):
    """The whole command, up to the first stage, with a style from the hub."""
    _got_and_changed(fake_hub)
    fake_hub.asked.clear()
    call(["run", str(sample_take), "--profile", "mine", "--to", "ingest", "--no-signoff"])
    assert fake_hub.asked == []


def test_a_run_and_a_draft_say_that_a_style_was_blocked(fake_hub, sample_take, monkeypatch, capsys):
    _got_and_changed(fake_hub)
    fake_hub.blocked = {share.sha256(fake_hub.styles[REF][1][0]): "loud flashes"}
    fake_hub.sequence += 1
    hub.index()
    fake_hub.close()
    monkeypatch.setattr("rushes.util.QUIET", False)  # an earlier --json command of this process set it
    monkeypatch.setattr("rushes.draft.run_draft", lambda *_a: (_ for _ in ()).throw(RushesError("usage", "far enough", fix="x")))
    for line in (
        ["run", str(sample_take), "--profile", "mine", "--to", "ingest"],
        ["draft", str(sample_take), "--profile", "mine"],
    ):
        capsys.readouterr()
        main(line)
        assert "was blocked by the people who run the hub (loud flashes)" in capsys.readouterr().err, line


@pytest.mark.e2e
def test_a_whole_run_asks_nobody(fake_hub, sample_take):
    """Every stage to the finished video, with the programs they start: none of them asks the hub."""
    _got_and_changed(fake_hub)
    fake_hub.asked.clear()
    call(["run", str(sample_take), "--profile", "mine", "--no-signoff"])
    assert (sample_take / "_rushes" / "mine" / "out" / "master.mp4").is_file() and fake_hub.asked == []


# ---- fork, remove
def test_a_fork_follows_nobody(fake_hub):
    hub_styles.fork(REF, "own").do()
    f = user_profiles_dir() / "own.toml"
    doc = tomllib.loads(f.read_text())
    assert doc["share"]["parent"] == f"{REF}@1" and doc["share"]["id"] == "" and doc["extends"] == "builtin:talking-head"
    assert P.load("own").get("cut.max_pause") == 1.5 and "own" not in hub_styles.mine()
    assert share.export(P.load("own"), names=()).shared.share["parent"] == f"{REF}@1"


def test_remove_keeps_a_copy_and_takes_only_what_builds_on_a_style(fake_hub):
    f = _got_and_changed(fake_hub)
    assert _code(hub_styles.remove, f"{REF}@1") == "usage"  # in use
    plan = hub_styles.remove("mine")
    assert f.exists() and "captions.size" in "\n".join(plan.lines)
    assert Path(plan.do()["kept"]).is_file() and not f.exists()
    hub_styles.remove(f"{REF}@1").do()
    assert not share.hub_file(f"hub:{REF}@1").exists()
    own = user_profiles_dir() / "own.toml"
    own.write_text('extends = "talking-head"\n')
    for bad in ("own", "talking-head", "../own"):
        assert _code(hub_styles.remove, bad) == "usage"
    assert own.exists()


# ---- an agent session, and the commands
def test_an_agent_session_only_reads(fake_hub, monkeypatch, tmp_path):
    _got_and_changed(fake_hub)
    before = _files(tmp_path)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    for line in (f"get {REF} x --yes", f"fork {REF} x --yes", "update mine --yes", "remove mine --yes", "publish mine", "sign-in", "hub off",
                 f"rate {REF} --stars 5", f"report {REF} --reason spam", f"withdraw {REF} --yes", f"try {REF} {tmp_path}"):  # fmt: skip
        assert "for the person to do" in call(["profile", *line.split()])[0]["error"]["message"], line
    assert call(["profile", "search"])[0]["data"]["styles"] and _files(tmp_path) == before


def _json(capsys, *argv):
    assert main(["profile", *argv, "--json"]) == 0
    return json.loads(capsys.readouterr().out)["data"]


def test_the_commands_show_first_and_do_it_with_yes(fake_hub, capsys):
    assert _json(capsys, "search", "quick", "cuts")["styles"][0]["id"] == REF
    assert _json(capsys, "look", REF)["aspects"][0]["well"] == 4
    assert _json(capsys, "get", REF, "mine")["done"] is False and not hub_styles.mine()
    assert _json(capsys, "get", REF, "mine", "--yes")["done"] is True
    assert _json(capsys, "update")[0]["newest"] == 1
    fake_hub.add(f"{REF}@2", SLOWER)
    assert _json(capsys, "update", "mine")["done"] is False and hub_styles.mine() == {"mine": f"{REF}@1"}
    assert _json(capsys, "update", "mine", "--yes")["done"] is True and hub_styles.mine() == {"mine": f"{REF}@2"}
    assert _json(capsys, "hub", "off")["enabled"] is False
    assert main(["profile", "search"]) != 0 and "switched off" in capsys.readouterr().err
    assert _json(capsys, "hub", "on")["profiles"] == {"mine": f"{REF}@2"}
    assert _json(capsys, "remove", "mine", "--yes")["done"] is True


def test_the_terminal_gets_plain_text(fake_hub, capsys):
    fake_hub.about[REF] = {"description": "\x1b]0;x\x07Calm\u202e", "good_for": "\x9b31m"}
    fake_hub.styles[REF][1] = (*fake_hub.styles[REF][1][:2], "\x1b[2Jnew")
    for line in (["search"], ["look", REF], ["get", REF]):
        assert main(["profile", *line]) == 0
        got = capsys.readouterr()
        assert not [c for c in got.out + got.err if c != "\n" and not c.isprintable()]


def test_try_installs_nothing(fake_hub, monkeypatch, tmp_path, capsys):
    seen = []
    monkeypatch.setattr("rushes.cli.cmd_draft", lambda a: seen.append((a.take, a.profile)) or 0)
    assert main(["profile", "try", REF, str(tmp_path)]) == 0
    assert seen == [(str(tmp_path), f"hub:{REF}@1")] and not list(user_profiles_dir().iterdir())
    assert hub_styles.used_version(REF) == 1  # a rating of theirs is about this one


# ---- the commands while there is no site to ask
def _help(capsys, *argv):
    with pytest.raises(SystemExit):
        main([*argv, "--help"])
    return capsys.readouterr().out


def test_nothing_is_offered_before_the_site_is_open(monkeypatch, capsys):
    """Help, the list of commands for programs and the studio name no command that could only say "not open yet"."""
    from rushes import hub_cli
    from rushes.cli import build_parser
    from rushes.contract import contract
    from rushes.serve.spec import capabilities

    monkeypatch.delenv("RUSHES_HUB_URL")
    monkeypatch.setattr(hub, "OPEN", False)
    text = _help(capsys, "profile")
    listed = re.search(r"\{([^}]*)\}\s+\[name\]", text).group(1).split(",")
    assert "list" in listed and not {*hub_cli.ACTIONS} & {*listed}
    for word in ("--stars", "--aspect", "--reason", "--good-for", "hub", "internet", "withdraw", "sign-in", "fork"):
        assert not re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text), word
    assert "shared" not in _help(capsys)
    doc = contract(build_parser())["commands"]["profile"]
    assert not {"--stars", "--sort", "--note"} & set(doc["flags"])
    assert not set(hub_cli.ACTIONS) & set(doc["inputSchema"]["properties"]["action"]["enum"])
    assert not {"stars", "sort", "note"} & doc["inputSchema"]["properties"].keys()
    with pytest.raises(SystemExit):
        main(["profile", "nonsense"])
    assert "sign-in" not in capsys.readouterr().err
    assert capabilities(build_parser())["hub"] is False


def test_with_a_site_everything_is_offered(monkeypatch, capsys):
    from rushes.cli import build_parser
    from rushes.serve.spec import capabilities

    for url, opened in (("http://127.0.0.1:9", False), ("", True)):
        monkeypatch.setenv("RUSHES_HUB_URL", url)
        monkeypatch.setattr(hub, "OPEN", opened)
        text = _help(capsys, "profile")
        assert all(x in text for x in ("search", "sign-in", "--stars", "shared styles on the internet"))
        assert capabilities(build_parser())["hub"] is True
    monkeypatch.setenv("RUSHES_HUB_URL", "none")
    assert capabilities(build_parser())["hub"] is False


def test_a_command_typed_before_the_site_is_open_says_what_works_today(fake_hub, monkeypatch, tmp_path):
    """No request: the answer is known here, and it names a way that leads somewhere."""
    monkeypatch.setattr(hub, "URL", fake_hub.url)
    monkeypatch.setattr(hub, "OPEN", False)
    monkeypatch.delenv("RUSHES_HUB_URL")
    for line in ("search", f"look {REF}", f"get {REF}", f"try {REF} {tmp_path}", f"fork {REF} x", "update", "update my", "publish my",
                 f"withdraw {REF}", f"rate {REF} --stars 4 --yes", f"report {REF} --reason spam", "sign-in"):  # fmt: skip
        e = call(["profile", *line.split()])[0]["error"]
        assert e["message"] == "shared styles are not open yet" and "rushes profile export" in e["fix"], line
    assert fake_hub.asked == []
    assert call(["profile", "hub"])[1] == 0
