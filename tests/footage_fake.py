"""Stand-ins for the public libraries (rushes.footage): their answers, and the files behind them, without a network."""

import hashlib
import json
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from rushes.footage import find, net

ANSWERS = json.loads((Path(__file__).parent / "data/footage/answers.json").read_text(encoding="utf-8"))
CAPTIONS = "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nHello there\n\n00:00:06.000 --> 00:00:08.000\nThe glacier is here\n"


class Web:
    """Answers as the libraries do, and remembers what it was asked."""

    def __init__(self, film: Path | None = None):
        self.asked: list[str] = []
        self.film = film
        self.down: set[str] = set()  # hosts that do not answer

    def json(self, url: str, hosts: tuple[str, ...], **_):
        host = net.checked(url, hosts).hostname
        self.asked.append(url)
        if host in self.down:
            raise net.Refused("The library is not reachable.")
        space, old = ANSWERS["nasa"], ANSWERS["prelinger"]
        if host == "images-api.nasa.gov":
            return space["search"]
        if host == "images-assets.nasa.gov":
            return space["facts"] if url.endswith("metadata.json") else space["files"]
        if host == "commons.wikimedia.org":
            return ANSWERS["commons"]
        return old["search"] if "advancedsearch" in url else old["item"]

    def download(self, url, hosts, dst, *, most, seconds, tell=None, stop=None):
        net.checked(url, hosts)
        self.asked.append(url)
        if stop is not None and stop():
            raise net.Stopped
        data = self.film.read_bytes()
        dst.write_bytes(data)
        if tell is not None:
            tell(len(data), len(data))
        return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "sha1": hashlib.sha1(data).hexdigest()}  # noqa: S324

    def read(self, url, hosts, **_):
        net.checked(url, hosts)
        self.asked.append(url)
        return CAPTIONS.encode()

    def searches(self) -> list[str]:
        return [u for u in self.asked if urlsplit(u).path in ("/search", "/w/api.php", "/advancedsearch.php")]


def stand_in(monkeypatch, film: Path | None = None) -> Web:
    from rushes.footage import fetch

    web = Web(film)
    monkeypatch.setattr(net, "read_json", web.json)
    monkeypatch.setattr(net, "read", web.read)
    monkeypatch.setattr(fetch, "download", web.download)
    return web


def make_film(
    path: Path, seconds: float = 10.0, *more: str, size: str = "320x180", codec: tuple[str, ...] = ("-c:v", "libx264")
) -> Path:
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=s={size}:r=25:d={seconds}"]
    subprocess.run([*cmd, *more, "-pix_fmt", "yuv420p", *codec, str(path)], check=True)
    return path


def results(take: Path, run: Path, prof, words="glacier", kind="video") -> dict[str, dict]:
    """The answers of a search by title."""
    return {r["title"]: r for r in find.find(take, run, prof, words, kind)["results"]}
