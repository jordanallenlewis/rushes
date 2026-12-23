"""Layer-1 contract of the cards family (DESIGN 8.3): Playwright launches, isolates and captures as
components/registry.yaml states, and the browser defaults Rushes replaces are those of the locked Playwright."""

from __future__ import annotations

import ast
import importlib.metadata
import importlib.util
import re
from pathlib import Path

import pytest

from rushes import cards, cards_browser, contracts

CONTRACT = contracts.invocation("playwright")
ROOT = Path(__file__).resolve().parents[2]
TIMEOUT = 7000


def locked_version() -> str:
    return re.search(r'name = "playwright"\nversion = "([^"]+)"', (ROOT / "uv.lock").read_text()).group(1)


def expected(key: str) -> dict:
    return {k: TIMEOUT if v == "$timeout_ms" else v for k, v in CONTRACT[key].items()}


class Recorder:
    """A browser, context or page that records every call made on it."""

    context = None  # a page's own context: the worker guards it too when there is one

    def __init__(self, calls: list, name: str):
        self.calls, self.name = calls, name

    def __getattr__(self, method):
        def call(*args, **kw):
            self.calls.append((self.name, method, args, kw))
            if method in ("new_context", "new_page"):
                return Recorder(self.calls, "context" if method == "new_context" else "page")
            return {} if method == "evaluate" else None

        return call


@pytest.fixture(params=["web", "local"])
def capture(request, monkeypatch, tmp_path):
    """Runs one capture (a web page, then a local card) with a recorder in place of the browser; returns the calls."""
    calls: list = []

    class Chromium:
        def launch(self, **kw):
            calls.append(("chromium", "launch", (), kw))
            return Recorder(calls, "browser")

    class Manager:
        def start(self):
            return type("Playwright", (), {"chromium": Chromium(), "stop": lambda self: None})()

    monkeypatch.setattr(cards_browser, "_playwright_manager", Manager)
    monkeypatch.setattr(cards_browser.importlib.metadata, "version", lambda _name: locked_version())
    monkeypatch.delenv("_RUSHES_CARDS_NETWORK_NAMESPACE", raising=False)
    ask = {"image": str(tmp_path / "c.png"), "phrase": "a phrase", "timeout_ms": TIMEOUT}
    if request.param == "web":
        cards_browser._capture(ask | {"url": "https://example.org/a"})  # noqa: SLF001
    else:
        html = tmp_path / "card.html"
        html.write_text("<p>a phrase</p>")
        cards_browser._capture_local(ask | {"html": str(html)})  # noqa: SLF001
    return calls


def of(calls: list, name: str, method: str) -> list[tuple]:
    return [(a, kw) for n, m, a, kw in calls if (n, m) == (name, method)]


def one(calls: list, name: str, method: str) -> tuple:
    (found,) = of(calls, name, method)
    return found


def test_the_launch_honours_the_contract(capture):
    _args, kw = one(capture, "chromium", "launch")
    assert contracts.kwarg_mismatches(kw, expected("launch")) == []
    switches = kw["args"]
    rest = [a for a in switches if not a.startswith(("--disable-features=", "--proxy-server="))]
    assert rest == CONTRACT["args"]
    (proxy,) = [a for a in switches if a.startswith("--proxy-server=")]
    assert proxy.startswith("--proxy-server=http://127.0.0.1:")
    (disabled,) = [a for a in switches if a.startswith("--disable-features=")]
    assert set(kw["ignore_default_args"][0].partition("=")[2].split(",")) < set(disabled.partition("=")[2].split(","))


def test_the_context_page_and_screenshot_honour_the_contract(capture):
    for name, method, key in (
        ("browser", "new_context", "context"),
        ("page", "goto", "goto"),
        ("page", "screenshot", "screenshot"),
    ):
        _args, kw = one(capture, name, method)
        want = expected(key)
        assert contracts.kwarg_mismatches(kw, want) == []
        for option in want:
            assert contracts.kwarg_mismatches({k: v for k, v in kw.items() if k != option}, want), f"dropping {option} passed"
            assert contracts.kwarg_mismatches(kw | {option: "other"}, want), f"changing {option} passed"
    for method in ("route", "route_web_socket"):
        assert [a[0] for a, _kw in of(capture, "page", method)] == [CONTRACT["routes"]]


def test_the_replaced_defaults_are_those_of_the_locked_playwright():
    """A version bump must come with its default list: otherwise every capture outside a network namespace refuses."""
    minor = tuple(int(x) for x in locked_version().split(".")[:2])
    assert cards._PLAYWRIGHT_DEFAULTS_MINOR == minor  # noqa: SLF001


def test_the_installed_playwright_has_those_defaults_and_takes_those_options():
    """Skipped where the optional package is absent or is another minor. Its files are read, never imported: the
    cards code promises that only the worker process loads Playwright (tests/test_cards.py)."""
    spec = importlib.util.find_spec("playwright")
    if spec is None or importlib.metadata.version("playwright").split(".")[:2] != locked_version().split(".")[:2]:
        pytest.skip("the locked Playwright minor is not installed")
    package = Path(spec.origin).parent
    bundle = (package / "driver" / "package" / "lib" / "coreBundle.js").read_text()
    listed = bundle.split("disabledFeatures = [", 1)[1].split("].filter(Boolean)", 1)[0]
    assert tuple(re.findall(r'^\s*"(\w+)",?$', listed, re.M)) == cards._PLAYWRIGHT_DISABLED_BROWSER_FEATURES  # noqa: SLF001
    api = ast.parse((package / "sync_api" / "_generated.py").read_text())
    accepted = {
        f"{cls.name}.{method.name}": {a.arg for a in [*method.args.args, *method.args.kwonlyargs]}
        for cls in api.body
        if isinstance(cls, ast.ClassDef)
        for method in cls.body
        if isinstance(method, ast.FunctionDef)
    }
    for method, names in (
        ("BrowserType.launch", [*CONTRACT["launch"], "args", "ignore_default_args"]),
        ("Browser.new_context", CONTRACT["context"]),
        ("Page.goto", CONTRACT["goto"]),
        ("Page.screenshot", [*CONTRACT["screenshot"], "path"]),
    ):
        assert set(names) <= accepted[method], method
