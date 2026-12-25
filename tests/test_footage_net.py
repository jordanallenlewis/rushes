"""The way out to the libraries (#1100): which addresses, how much and how long. No test here opens a connection."""

import email.message
import time

import pytest

from rushes import cards
from rushes.footage import net

HOSTS = ("api.example.org", ".files.example.org")


class Answer:
    def __init__(self, status=200, body=(), **head):
        self.status, self.body = status, list(body)
        self.headers = email.message.Message()
        for k, v in head.items():
            self.headers[k.replace("_", "-")] = str(v)

    def read1(self, _):
        return self.body.pop(0) if self.body else b""


@pytest.fixture
def line(monkeypatch):
    """Answers in order, and the hosts that were connected to."""
    answers, asked = [], []

    class Conn:
        sock = None

        def __init__(self, host):
            self.host = host

        def request(self, method, path, headers):
            asked.append((method, self.host, path, headers))

        def getresponse(self):
            return answers.pop(0)

        def close(self):
            pass

    monkeypatch.setattr(net, "_connect", lambda host, end, owner: Conn(host))
    return answers, asked


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.org/x",
        "https://api.example.org:8443/x",
        "https://me:pw@api.example.org/x",
        "https://api.example.org.evil.test/x",
        "https://files.example.org/x",
        "https://127.0.0.1/x",
        "https://[::1]/x",
        "https://192.0.2.1/x",
        "file:///etc/passwd",
        "https://api.example.org/a\r\nHost: b",
        "https://[bad/x",
        "",
    ],
)
def test_only_the_hosts_of_the_library(url, line):
    answers, asked = line
    with pytest.raises(net.Refused):
        net.read(url, HOSTS)
    answers.append(Answer(302, Location=url or "https://other.test/"))  # the same behind a redirect
    asked.clear()
    if url not in ("", "file:///etc/passwd"):
        with pytest.raises(net.Refused):
            net.read("https://api.example.org/start", HOSTS)
        assert [a[1] for a in asked] == ["api.example.org"]


def test_a_redirect_inside_the_library_is_followed(line):
    answers, asked = line
    answers += [Answer(302, Location="https://a1.files.example.org/film%20one.mp4?x=1"), Answer(200, [b"ab", b"c"])]
    assert net.read("https://api.example.org/get", HOSTS) == b"abc"
    method, host, path, head = asked[-1]
    assert (method, host, path) == ("GET", "a1.files.example.org", "/film%20one.mp4?x=1")
    assert set(head) == {"User-Agent", "Accept-Encoding"} and head["User-Agent"].startswith("rushes/")
    answers += [Answer(302, Location="https://api.example.org/again") for _ in range(9)]
    with pytest.raises(net.Refused, match="place to place"):
        net.read("https://api.example.org/get", HOSTS)


@pytest.mark.parametrize("address", ["10.0.0.8", "127.0.0.1", "169.254.169.254", "100.64.0.1"])  # scrub:allow
def test_never_a_private_address(address, monkeypatch):
    opened = []
    monkeypatch.setattr(net, "_proxy", lambda host: None)
    monkeypatch.setattr(cards, "_resolve_with_deadline", lambda *a, **k: [(2, 1, 6, "", (address, 443))])
    monkeypatch.setattr(cards, "_open_pinned_socket", lambda *a, **k: opened.append(a))
    with pytest.raises(net.Refused, match="not a public one"):
        net.read("https://api.example.org/x", HOSTS)
    assert not opened


def test_the_connection_goes_to_the_address_that_was_checked(monkeypatch):
    targets = []
    monkeypatch.setattr(net, "_proxy", lambda host: None)
    monkeypatch.setattr(cards, "_resolve_with_deadline", lambda *a, **k: [(2, 1, 6, "", ("93.184.215.14", 443))])

    def pinned(target, **_):
        targets.append((target.host, target.address))
        raise OSError("no network in tests")

    monkeypatch.setattr(cards, "_open_pinned_socket", pinned)
    with pytest.raises(net.Refused, match="not reachable"):
        net.read("https://api.example.org/x", HOSTS)
    assert targets == [("api.example.org", "93.184.215.14")]


def test_size_and_time_have_limits(line, monkeypatch, tmp_path):
    answers, _ = line
    url, dst = "https://api.example.org/film", tmp_path / "film"
    answers.append(Answer(200, [b"x" * 60, b"x" * 60]))
    with pytest.raises(net.Refused, match="larger"):
        net.download(url, HOSTS, dst, most=100, seconds=5)
    answers.append(Answer(200, [b"x"], Content_Length=10**12))
    with pytest.raises(net.Refused, match="larger"):
        net.download(url, HOSTS, dst, most=100, seconds=5)
    answers.append(Answer(200, [b"x"], Content_Length=5))
    with pytest.raises(net.Refused, match="whole"):
        net.download(url, HOSTS, dst, most=100, seconds=5)

    class Slow(Answer):
        def read1(self, _):
            time.sleep(0.05)
            return b"x"

    answers.append(Slow())
    with pytest.raises(net.Refused, match="too long"):
        net.download(url, HOSTS, dst, most=10**6, seconds=0.2)
    assert not dst.exists()


def test_a_file_is_counted_and_can_be_stopped(line, tmp_path):
    answers, _ = line
    url, seen = "https://api.example.org/film", []
    answers.append(Answer(200, [b"ab", b"c"], Content_Length=3))
    got = net.download(url, HOSTS, tmp_path / "a", most=10, seconds=5, tell=lambda *x: seen.append(x))
    assert got["bytes"] == 3 and got["sha256"].startswith("ba7816bf") and got["sha1"].startswith("a9993e36")
    assert seen == [(2, 3), (3, 3)]
    answers.append(Answer(200, [b"ab", b"c"]))
    with pytest.raises(net.Stopped):
        net.download(url, HOSTS, tmp_path / "b", most=10, seconds=5, stop=lambda: True)
    assert not (tmp_path / "b").exists()


@pytest.mark.parametrize(("status", "say"), [(429, "busy"), (503, "busy"), (404, "error"), (500, "error")])
def test_an_error_is_said_in_words(line, status, say):
    line[0].append(Answer(status))
    with pytest.raises(net.Refused, match=say):
        net.read_json("https://api.example.org/x", HOSTS)


def test_an_answer_that_is_no_json(line):
    line[0].append(Answer(200, [b"<html>"]))
    with pytest.raises(net.Refused, match="cannot read"):
        net.read_json("https://api.example.org/x", HOSTS)


def test_a_proxy_is_asked_for_the_host_only(monkeypatch):
    monkeypatch.setattr("urllib.request.getproxies", lambda: {"https": "http://me:pw@proxy.example.org:3128"})
    monkeypatch.setattr("urllib.request.proxy_bypass", lambda host: False)
    conn = net._connect("api.example.org", time.monotonic() + 5, None)
    assert (conn.host, conn.port, conn._tunnel_host, conn._tunnel_port) == (
        "proxy.example.org",
        3128,
        b"api.example.org",
        443,
    ) or (conn._tunnel_host == "api.example.org")
    assert conn._tunnel_headers["Proxy-Authorization"].startswith("Basic ")


def test_no_redirect_is_followed_after_a_stop(monkeypatch, tmp_path):
    asked, stopped = [], []

    class Answer:
        status, headers = 302, {"Location": "/next"}

    class Line:
        sock = None

        def request(self, how, path, headers):
            asked.append(path)
            stopped.append(1)

        def getresponse(self):
            return Answer()

        def close(self):
            pass

    monkeypatch.setattr(net, "_connect", lambda *a: Line())
    stop = lambda: bool(stopped)  # noqa: E731
    hosts = ("example.org",)
    for call in (
        lambda: net.download("https://example.org/0", hosts, tmp_path / "f", most=10, seconds=5, stop=stop),
        lambda: net.read("https://example.org/0", hosts, stop=stop),
        lambda: net.read_json("https://example.org/0", hosts, stop=stop),
    ):
        asked.clear()
        stopped.clear()
        with pytest.raises(net.Stopped):
            call()
        assert asked == ["/0"]
