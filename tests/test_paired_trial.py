"""The other computer tries its own bundled sample. No user file or download crosses the connection."""

import io
import json
import threading
import time
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rushes import __version__, lan, model_choices, model_devices, model_tests, paired_trial, worker, workers
from rushes.contract import RushesError
from rushes.engines import remote
from rushes.worker import worker_engines


@pytest.fixture
def pair(monkeypatch):
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    monkeypatch.delenv(remote.SERVING_ENV, raising=False)
    monkeypatch.setattr(paired_trial, "_POLL", 0.005)
    monkeypatch.setattr(paired_trial, "_RETRY", (0, 0, 0))
    m = next(m for m in model_choices.catalogue() if m.model == "small.en")
    manifest = worker_engines([m.engine])[m.engine].manifest
    engine = SimpleNamespace(manifest=manifest, probe=lambda b: b == "cuda")
    row = dict(
        at=int(time.time()),
        cpu="Processor",
        threads=3,
        cores=4,
        ram=8 << 30,
        installed={m.model: m.revision},
        versions={m.engine: manifest.version},
        engines={m.engine: ["cuda"]},
        cards={"cuda": dict(name="Card", driver="One", total=8 << 30)},
    )
    client = dict(row, id="desktop", paired=True, online=True, version=__version__)
    receiver = SimpleNamespace(
        active_lock=threading.RLock(),
        _closed=False,
        lan_only=True,
        pairing=SimpleNamespace(pairs=lambda: [{"id": "sender"}, {"id": "other"}]),
        active={},
        running=0,
        preparation=SimpleNamespace(downloading=lambda: False),
        busy_check=lambda: "",
        engines=lambda: {m.engine: engine},
        keep_awake=nullcontext,
    )
    trials = paired_trial.Trials(receiver)
    peer = {"url": "https://paired", "token": "test", "pin": "test", "off": []}
    posts, checks = [], []

    def post(url, path, body, pin, token, *, timeout):
        assert url == "https://checked" and path == "/v1/model-test"
        assert pin == peer["pin"] and token == peer["token"] and timeout <= 2
        posts.append(body)
        return trials.answer("sender", body)

    def read(offered):
        assert offered == {m.engine: {"backends": ["cuda"]}}
        return row

    def check(choice, d, backend, *, timed, cancel):
        assert d is row and choice == m and backend == "cuda"
        checks.append(cancel)
        return dict(seconds=4 if timed else None, load=2, ram=1000, graphics=None, workload="private")

    monkeypatch.setattr(workers, "find", lambda wid: peer if wid == "desktop" else None)
    monkeypatch.setattr(workers, "_checked", lambda url: ["https://checked"] if url == peer["url"] else [])
    monkeypatch.setattr(workers, "_post", post)
    monkeypatch.setattr(model_devices, "worker_reading", read)
    monkeypatch.setattr(model_tests, "check", check)
    body = dict(id="a" * 32, job=m.job, model=m.model, revision=m.revision, backend="cuda", timed=True)
    yield SimpleNamespace(
        m=m, d=client, row=row, worker=receiver, trials=trials, peer=peer, posts=posts, checks=checks, body=body
    )
    trials.stop()
    for _ in range(200):
        if not trials.busy():
            return
        time.sleep(0.005)
    pytest.fail("Trial did not stop.")


def run(pair, *, timed=True, cancel=None):
    return paired_trial.run(pair.m, pair.d, "cuda", timed=timed, cancel=cancel or threading.Event())


@pytest.mark.parametrize("timed", [False, True])
def test_uses_current_install_on_destination_and_only_sends_reviewed_fields(pair, timed):
    pair.d.update(at=0, installed={})  # still waiting for approval at the time of the original reading
    result = run(pair, timed=timed)
    key = pair.posts[0]["id"]
    assert pair.posts[0] == dict(pair.body, id=key, timed=timed)
    assert pair.posts[1:] and all(p == {"action": "poll", "id": key} for p in pair.posts[1:])
    assert len(pair.checks) == 1
    assert result == dict(
        seconds=4 if timed else None, load=2, ram=1000, graphics=None, workload="Rushes tested 10 seconds of English speech."
    )


def test_retry_after_losing_the_start_reply_runs_once(pair, monkeypatch):
    post = workers._post

    def lost(*args, **kwargs):
        reply = post(*args, **kwargs)
        if len(pair.posts) == 1:
            raise workers.NoAnswer("private")
        return reply

    monkeypatch.setattr(workers, "_post", lost)
    assert run(pair)["seconds"] == 4
    assert pair.posts[0] == pair.posts[1] and len(pair.checks) == 1


def test_the_worker_route_requires_the_pair_and_local_network(pair, monkeypatch):
    w = pair.worker
    w.token, w.allow_ips, w.trials = "worker", set(), pair.trials
    w.pairing.check = lambda credential: "sender" if credential == "pair" else None
    w.pairing.unknown = lambda _: True
    monkeypatch.setattr(lan, "private", lambda address: address == "local")
    monkeypatch.setattr(worker, "_SharedServer", lambda addr, handler: SimpleNamespace(handler=handler, trust=Mock()))
    handler = worker.make_server(w, "", 0).handler

    def send(credential, address="local"):
        h = handler.__new__(handler)
        data = json.dumps(pair.body).encode()
        h.path, h.command, h.client_address = "/v1/model-test", "POST", (address, 0)
        h.connection, h.rfile, h._json = Mock(), io.BytesIO(data), Mock()
        h.headers = {"Content-Length": str(len(data)), "Authorization": "Bearer " + credential}
        h.do_POST()
        return h._json.call_args.args

    assert send("unknown")[0] == 401
    assert send("worker")[0] == send("pair", "outside")[0] == 403
    assert not pair.checks
    assert send("pair") == (200, {"id": pair.body["id"], "state": "testing"})


@pytest.mark.parametrize("error,count", [(workers.NoAnswer, 3), (workers.PairError, 1)])
def test_refusal_and_reconnect_are_bounded_and_do_not_relay_text(pair, monkeypatch, error, count):
    def unavailable(url, path, body, *args, **kwargs):
        pair.posts.append(body)
        raise error("private")

    monkeypatch.setattr(workers, "_post", unavailable)
    with pytest.raises(RushesError) as err:
        run(pair)
    assert "private" not in str(err.value)
    assert len([p for p in pair.posts if "job" in p]) == count
    if error == workers.NoAnswer:
        assert pair.posts[-1]["action"] == "cancel"
    else:
        assert len(pair.posts) == 1


@pytest.mark.parametrize(
    "change",
    [
        dict(backend="cpu"),
        dict(revision="old"),
        dict(job="align"),
        dict(timed=1),
        dict(url="private"),
        dict(files=[]),
        dict(command="private"),
        dict(path="private"),
    ],
)
def test_only_the_fixed_current_request_is_accepted(pair, change):
    with pytest.raises(ValueError):
        pair.trials.answer("sender", pair.body | change)
    assert not pair.checks


@pytest.mark.parametrize("key,value", [("at", 0), ("installed", {}), ("versions", {}), ("engines", {}), ("ram", 1)])
def test_destination_requires_a_fresh_compatible_installed_offer(pair, key, value):
    pair.row[key] = value
    with pytest.raises(RushesError):
        run(pair)
    assert not pair.checks


def test_an_old_settings_digest_cannot_be_reused(pair):
    pair.row["threads"] += 1
    with pytest.raises(RushesError):
        run(pair)
    assert len(pair.checks) == 1


@pytest.mark.parametrize("change", [dict(load=-1), dict(seconds=float("nan")), dict(workload="private"), dict(ram=True)])
def test_rejects_extra_or_malformed_peer_results(pair, monkeypatch, change):
    post = workers._post

    def changed(*args, **kwargs):
        reply = post(*args, **kwargs)
        if reply["state"] == "done":
            reply["result"].update(change)
        return reply

    monkeypatch.setattr(workers, "_post", changed)
    with pytest.raises(RushesError):
        run(pair)


def test_no_connection_when_guarded_or_switched_off(pair, monkeypatch):
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    with pytest.raises(RushesError):
        run(pair)
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    for change in [dict(sharing=False), dict(pin=""), dict(token=""), dict(off=["cuda"])]:
        monkeypatch.setattr(workers, "find", lambda wid, change=change: pair.peer | change)
        with pytest.raises(RushesError):
            run(pair)
    assert not pair.posts


def test_a_busy_or_unshared_worker_cannot_start(pair):
    for changes in [dict(lan_only=False), dict(_closed=True), dict(running=1), dict(active={"one": True})]:
        with pytest.raises(ValueError):
            paired_trial.Trials(SimpleNamespace(**(vars(pair.worker) | changes))).answer("sender", pair.body)
    with pytest.raises(ValueError):
        pair.trials.answer("removed", pair.body)
    pair.worker.busy_check = lambda: "local edit"
    with pytest.raises(RushesError, match="busy"):
        run(pair)
    assert not pair.checks


@pytest.mark.parametrize("reason", ["cancel", "forgotten", "shutdown", "disconnect"])
def test_the_owner_can_stop_a_check_and_a_lost_connection_expires(pair, monkeypatch, reason):
    started, ended, cancel = threading.Event(), threading.Event(), threading.Event()

    def gate(*args, cancel, **kwargs):
        started.set()
        if cancel.wait(2):
            ended.set()
        raise InterruptedError

    monkeypatch.setattr(model_tests, "check", gate)
    post = workers._post

    def stop(*args, **kwargs):
        reply = post(*args, **kwargs)
        if len(pair.posts) > 1:
            return reply
        assert started.wait(1)
        key = reply["id"]
        assert pair.trials.owner() == "sender"
        with pytest.raises(ValueError):
            pair.trials.answer("other", dict(action="cancel", id=key))
        with pytest.raises(ValueError):
            pair.trials.answer("sender", dict(pair.body, id="b" * 32))
        pair.trials.stop("other")
        assert pair.trials.busy() and not ended.is_set()
        if reason == "cancel":
            cancel.set()
        elif reason == "disconnect":
            monkeypatch.setattr(paired_trial, "_LEASE", 0)
            pair.trials.owner()
        else:
            pair.trials.stop("sender" if reason == "forgotten" else None)
        return reply

    monkeypatch.setattr(workers, "_post", stop)
    with pytest.raises(RushesError, match="cancelled"):
        run(pair, cancel=cancel)
    assert ended.wait(1)
    if reason == "cancel":
        assert pair.posts[-1]["action"] == "cancel"
