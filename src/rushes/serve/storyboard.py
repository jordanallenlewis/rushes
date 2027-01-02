"""The storyboard over HTTP (#849): the board, its edits, and the light copies, stills and voice the page plays.

Making a storyboard is one child process (``rushes storyboard make``), because it runs models and may be stopped. An
edit never starts one: it is checked against the board and appended to the take's edit log inside this process.

Invariants:
- Storyboard cleanup runs until the group is stopped. Test: tests/test_serve_storyboard.py::test_shutdown_finishes_storyboard_cleanup
- A new table is saved only with its picture. Test: tests/test_numbers_storyboard.py::test_a_table_is_private_until_show_it
- An edit that is refused leaves the log as it was, byte for byte. Test: tests/test_serve_storyboard.py::test_a_refused_edit_changes_nothing
- An edit is accepted while a run holds the take and its edits.json. Test: tests/test_serve_storyboard.py::test_an_edit_during_a_run_is_accepted
- Every version of the proposal a page was given is kept, so an edit always finds the parts it was made on. Test: tests/test_serve_storyboard.py::test_a_better_version_never_moves_what_was_edited
- Only files of a light copy folder are served, opened without following a link. Test: tests/test_serve_storyboard.py::test_only_light_copies_are_served
- The player and the displayed words follow the saved voice. Test: tests/test_storyboard_voice.py::test_saved_voice_replaces_cached_playback_and_words
- The player and stills share the recording's grade with the live edit. Test: tests/test_sdr.py::test_storyboard_brightness_matches_the_render
- A drawing shows the version that made it, even after an update. Test: tests/test_serve_plugin_choices.py::test_result_version
- An update or withdrawal refreshes choices on an open board. Test: tests/test_serve_plugin_choices.py::test_refresh_on_update
- Page previews show only the chosen area. Test: tests/test_storyboard_pages.py::test_the_storyboard_preview_shows_only_the_chosen_area
- A language correction belongs to one recording and never changes a fixed profile. Test: tests/test_serve_storyboard.py::test_read_again_in_one_language
- A saved language is shown and used on a fresh read until it is corrected. Test: tests/test_serve_storyboard.py::test_saved_language
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import (
    edit_history,
    edit_log,
    hearing,
    languages,
    origin,
    pages,
    plugin_catalogue,
    plugin_preferences,
    procs,
    sdr,
    speech_model,
    util,
)
from ..broll import INSERT_DEFAULTS
from ..cache import atomic_write, file_lock, read_text_shared, rush_hashes
from ..contract import RushesError
from ..decision_id import digest, rev_of
from ..footage import sources
from ..scenes.numbers import T
from ..storyboard import approve, drawn, edits, films, in_time, large_type, numbers, offers, plugins, read, strategy
from ..storyboard import pages as named
from ..storyboard.as_made import as_made
from ..update_catalogue import folder as updates_folder
from ..util import jsonable, log, now
from . import guard

if TYPE_CHECKING:
    from ..storyboard.steer import Table

KEY = re.compile(r"[0-9a-f]{20}-r\d{1,4}")
PART = re.compile(r"light/\d{3}\.(?:mp4|webm)|voice24\.wav|picture\.(?:png|jpe?g|webp)")
REV = re.compile(r"[0-9a-f]{8}")
STILL_WIDTH = 480
YEARS = -1  # no piece of a clip is missing, only a look for a year counter in it
KEEP_BOARDS = 40
LIBRARY_MOST = 60  # clips of the style's folder
OPS_MOST = 20
SAY_MOST = 200
SHOT = ("address", "day", "title", "look", "kind", "width", "height", "area", "line", "from", "sharp")
FOUND_PIECES = 60  # half an hour of a found film
FOUND = "found footage"
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


# ----------------------------------------------------------------------------------------------------------- the board
class Boards:
    """What the page needs, per take and profile. Documents are kept in memory by content; everything else is read again."""

    def __init__(self) -> None:
        self._docs: dict[str, tuple[tuple, dict, str]] = {}  # path -> (stat, document, rev)
        self._library: dict[tuple[str, str], dict[str, str]] = {}  # (take, profile) -> clip name -> light copy folder
        self._busy: set[tuple[str, str]] = set()
        self._todo: dict[tuple[str, str], list[tuple[Path, set[int]]]] = {}
        self._tried: set[tuple] = set()  # files that were prepared, or could not be: not tried with every poll
        self._length: dict[tuple, float | None] = {}  # (path, size, time) -> seconds; None: it does not open
        self.films = films.Films()
        self.large = large_type.Maker()
        self._lock = threading.Lock()

    def _doc(self, path: Path) -> tuple[dict, str] | None:
        """A proposal and its rev: what it says, without how long it took to make."""
        from ..artifacts import read_artifact  # noqa: PLC0415

        try:
            st = path.stat()
            ident = (st.st_mtime_ns, st.st_size, st.st_ino)
            if (hit := self._docs.get(str(path))) and hit[0] == ident:
                return hit[1], hit[2]
            doc = read_artifact(path, "storyboard")
        except (OSError, ValueError, RushesError):
            return None
        shown = {k: v for k, v in doc.items() if k != "made"}
        # A language correction matters even if the transcript's letters did not change.
        if spoken := doc["made"].get("languages"):
            shown["languages"] = spoken
        rev = rev_of(shown)
        if len(self._docs) > 200:
            self._docs.clear()
        self._docs[str(path)] = (ident, doc, rev)
        return doc, rev

    def newest(self, run: Path) -> tuple[dict, str] | None:
        """The newest proposal; kept beside it under its rev the first time it is seen."""
        folder = run / "work" / "storyboard"
        got = self._doc(folder / "proposal.json")
        if got is None:
            return None
        kept = folder / "boards" / f"{got[1]}.json"
        if not kept.is_file():
            with atomic_write(kept) as tmp:
                tmp.write_text(json.dumps(got[0], ensure_ascii=False), encoding="utf-8")
            self._prune(kept.parent, run.parent.parent)
        return got

    @staticmethod
    def _prune(folder: Path, take: Path) -> None:
        old = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)[:-KEEP_BOARDS]
        if not old:
            return
        try:
            used = read_text_shared(take / edit_log.LOG)
        except OSError:
            used = ""
        for p in old:
            if p.stem not in used:
                p.unlink(missing_ok=True)

    def board(
        self, run: Path, prof: str, entries: dict, rev: str | None = None, *, read_only: bool = False, take: Path | None = None,
        profile: Any = None,
    ) -> tuple[dict, str, str] | None:  # fmt: skip
        """(document, its rev, the newest rev): the version asked for, else the one the person works on, else the newest.
        ``take``: its clips are fitted to the words of their parts as they are now (``in_time.fitted``); who only reads the
        words of a storyboard leaves it out. ``profile``: what no step can make with these settings is changed or left out, and
        said (``as_made``): what is shown for approval, and what is compared with one."""
        new = self._doc(run / "work/storyboard/proposal.json") if read_only else self.newest(run)
        if new is None:
            return None
        want = rev or (entries.get(f"storyboard/{prof}") or {}).get("rev")
        doc, shown = new
        if want and want != new[1] and REV.fullmatch(want):
            if got := self._doc(run / "work" / "storyboard" / "boards" / f"{want}.json"):
                doc, shown = got[0], want
        doc = edits.pictured(doc, entries)
        if take is not None:
            files = self.files(take, prof)
            said = self.said(take, doc, shown, files)
            doc = in_time.fitted(doc, entries, said)
            if profile is not None:
                profile, asked = approve.settings(take, run, profile), approve.asked_of(doc, entries, said)
                length = partial(self._length_of, take, run, profile, files)
                doc = as_made(doc, entries, said, profile, length, _first(doc, files), take) | {"asked": asked}
        return doc, shown, new[1]

    def runs_on(self, run: Path) -> bool:
        """Whether a clip runs on into the next part (``run_on``) in one of the storyboards kept here."""
        kept = [run / "work/storyboard/proposal.json", *(run / "work/storyboard/boards").glob("*.json")]
        docs = (got[0] for p in kept if (got := self._doc(p)) is not None)
        return any((b.get("seen") or {}).get("runs_on") for doc in docs for b in doc["beats"])

    # -- the material behind it
    def files(self, take: Path, prof: str) -> dict[str, dict]:
        """File name -> ``{key, kind, width, height, fps, duration, light: [bool], voice, words}`` for every recording that
        was looked at, and the profile's own clips that have a light copy."""
        brought = sources.files(take)
        recordings = read.recordings(take)
        found = [*recordings, *brought]
        rushes = take / "_rushes"
        keys = {}
        if found and (rushes / read.LOOK_DIR).is_dir():
            for p, file_hash in zip(found, rush_hashes(found, rushes / "hashes.json")):
                keys[p.name] = hearing.look_key(file_hash, recordings.get(p, {}).get("audio_track"))
        out = {}
        for name, key in {**self._library.get((str(take), prof), {}), **keys}.items():
            folder = rushes / read.LOOK_DIR / key
            row = read._load(folder / "file.json")
            if row is None or folder.is_symlink():
                continue
            if source := recordings.get(take / name):
                read.check_voice(row, source)
            pieces = len(read.pieces_of(row)) if row.get("kind") == "video" else 0
            out[name] = {
                "key": key, "kind": row["kind"], "duration": row["duration"], "width": row.get("width"), "height": row.get("height"),
                "fps": read.copy_fps(row["fps"]) if row.get("fps") else None, "voice": (folder / "voice24.wav").is_file(),
                "light": [(folder / "light" / f"{k:03d}.json").is_file() for k in range(pieces)],
            }  # fmt: skip
            if row.get("fps") and row["fps"] != out[name]["fps"]:
                out[name]["source_fps"] = row["fps"]
            if (run := in_time.kept_counter(folder)) is not None:
                out[name] |= {"looked": True, **({"run": run} if run else {})}
            if path := next((p for p in brought if p.name == name), None):
                out[name]["found"] = True  # footage of a public library (rushes.footage)
                if doc := sources.read(path):
                    terms = doc["licence"]
                    out[name]["source"] = {
                        "maker": sources.name(doc), "terms": terms["label"], "url": terms["url"], "page": doc["page"],
                        "credit": terms["credit"],
                    }  # fmt: skip
        return out

    def recall(self, take: Path, run: Path, prof: Any) -> None:
        """Find the light copies of the style's clips that were made before this process started, by the hashes kept then."""
        if prof is None:
            return
        spot, rushes = (str(take), prof.name), take / "_rushes"
        known = self._library.get(spot, {})
        there = {n: p for n, (p, whose) in self._there(take, run, prof).items() if whose == "the style" and n not in known}
        if not there:
            return
        try:
            kept = json.loads(read_text_shared(rushes / "hashes.json"))
        except (OSError, ValueError):
            return
        for name, p in there.items():
            hit = kept.get(str(p.resolve())) if isinstance(kept, dict) else None
            st = p.stat()
            if hit and hit.get("id") == [st.st_size, st.st_mtime_ns, st.st_ino]:
                self._library.setdefault(spot, {})[name] = f"{hit['hash'][:20]}-r{read.RECIPE}"

    @staticmethod
    def words(take: Path, files: dict[str, dict]) -> dict[str, list[dict]]:
        """File -> its words as last heard."""
        out = {}
        for name, row in files.items():
            got = hearing.newest(take / "_rushes" / read.LOOK_DIR / row["key"])
            out[name] = got["words"] if got else []
        return out

    @staticmethod
    def edges_ident(take: Path, doc: dict, files: dict[str, dict]) -> list:
        """What changes when the edges of these recordings are measured anew for the style of this storyboard."""
        tag, look = doc["made"].get("edges"), take / "_rushes" / read.LOOK_DIR
        found = [p for r in files.values() for p in (look / r["key"]).glob(f"edges-*-{tag}.json")] if tag else []
        return [tag, *sorted([p.parent.name, p.name, p.stat().st_mtime_ns] for p in found)]

    def said(self, take: Path, doc: dict, rev: str, files: dict[str, dict]) -> dict[str, dict]:
        key, tag = f"said:{take}:{rev}", doc["made"].get("edges")
        ident = (sorted((n, r["key"], r["voice"]) for n, r in files.items()), self.edges_ident(take, doc, files))
        if (hit := self._docs.get(key)) and hit[0] == ident:
            return hit[1]
        heard = self.words(take, files)
        look = take / "_rushes" / read.LOOK_DIR
        got = edits.words_of(doc, heard, {n: read.edges_kept(look / files[n]["key"], ws, tag) for n, ws in heard.items() if ws})
        self._docs[key] = (ident, got, rev)
        return got

    @staticmethod
    def _there(take: Path, run: Path, prof: Any) -> dict[str, tuple[Path, str]]:
        """Name -> (path, whose) of every file that can be laid over a part: the take's own, what was found for it with a
        source, and the style's folder."""
        from ..pipeline import Ctx  # noqa: PLC0415
        from ..stages.ingest import library_videos  # noqa: PLC0415

        out = {p.name: (p, "this take") for p in read.material(take) if p.suffix.lower() not in read.AUDIO_EXT}
        for p in sources.files(take):
            if sources.read(p) is not None:
                out.setdefault(p.name, (p, FOUND))
        if prof is not None:
            ctx = Ctx(take=take, outdir=run / "work" / "storyboard", profile=prof)
            for p in library_videos(ctx)[:LIBRARY_MOST]:
                out.setdefault(p.name, (p, "the style"))
        return {n: (take / pages.FOLDER / n, "a page") for n in pages.shots(take)} | out

    def pictures(self, take: Path, run: Path, prof: Any, files: dict[str, dict]) -> list[dict]:
        """Every picture there is, whether somebody looked at it yet or not: ``{file, kind, seconds, of}``, ``shows`` for
        footage of a public library, whose source says it, and as ``fit`` what decides which part of a clip shows and whether
        the speaker stays over it, if anything (``in_time.ways``)."""
        there = self._there(take, run, prof)
        out = [
            {"file": n, "kind": "still" if r["kind"] == "still" else "clip", "seconds": r["duration"], "of": "this take"}
            for n, r in files.items()
            if r["kind"] in ("still", "video") and there.get(n, (None, "this take"))[1] == "this take"
        ]
        known = {r["file"] for r in out}
        for name, (path, whose) in there.items():
            if name in known:
                continue
            still = path.suffix.lower() in read.STILL_EXT
            doc = sources.read(path) if whose == FOUND else None
            seconds = 0.0 if still else sources.seconds(path, doc) if doc else self._seconds(path)
            if seconds is not None:
                row = {"file": name, "kind": "still" if still else "clip", "seconds": seconds, "of": whose}
                out.append(row | ({"shows": doc["title"]} if doc else {}))
        for row in out:
            known = files.get(row["file"]) or {}
            row |= in_time.ways(row["file"], prof, known.get("run")) | ({"looked": True} if known.get("looked") else {})
        return out

    def _length_of(self, take: Path, run: Path, prof: Any, files: dict[str, dict], name: str) -> float | None:
        if name in files:
            return files[name]["duration"]
        path, _ = self._there(take, run, prof).get(name, (None, ""))
        return self._seconds(path) if path else None

    def _seconds(self, path: Path) -> float | None:
        from ..media import format_duration, probe  # noqa: PLC0415

        key = _ident(path)
        if key not in self._length:
            try:
                self._length[key] = round(format_duration(probe(path), path), 1)
            except Exception as e:  # noqa: BLE001 - one bad file is no reason to stop
                log(f"storyboard: {path.name} does not open ({type(e).__name__})")
                self._length[key] = None
        return self._length[key]

    def prepare(
        self, take: Path, run: Path, prof: Any, wanted: set[str], files: dict[str, dict], plays: dict[str, set[int]] | None = None
    ) -> None:
        """Light copies of pictures the board shows or offers and nobody looked at yet, made once in the background, and the
        years in them read (``in_time.counter``).
        ``plays``: file -> the half minutes of it that are shown; without it the first. Any second of a found clip can be
        shown, so it gets a light copy of each half minute."""
        found = {p.name for p in sources.files(take)}
        missing: dict[str, set[int]] = {}
        for n in wanted:
            need = set(range(FOUND_PIECES)) if n in found else (plays or {}).get(n) or {0}
            light = files.get(n, {}).get("light")
            if n not in files:
                missing[n] = need
            elif light and (lacks := {k for k in need if k < len(light) and not light[k]}):
                missing[n] = lacks
            elif files[n].get("kind") == "video" and not files[n].get("looked"):
                missing[n] = {YEARS}
        there = self._there(take, run, prof) if missing else {}
        spot = (str(take), prof.name if prof is not None else "")
        with self._lock:
            todo = [(there[n][0], ks) for n, ks in sorted(missing.items()) if n in there]
            todo = [(p, left) for p, ks in todo if (left := {k for k in ks if (spot, _ident(p), k) not in self._tried})]
            if not todo:
                return
            self._tried |= {(spot, _ident(p), k) for p, ks in todo for k in ks}
            row = self._todo.setdefault(spot, [])
            row += todo
            row.sort(key=lambda t: t[1] == {YEARS})  # a picture that cannot be shown yet comes before the years in one that can
            if spot in self._busy:
                return
            self._busy.add(spot)
        threading.Thread(target=self._prepare, args=(take, spot), daemon=True).start()

    def _prepare(self, take: Path, spot: tuple[str, str]) -> None:
        rushes = take / "_rushes"
        while True:
            with self._lock:
                if not self._todo.get(spot):
                    self._busy.discard(spot)
                    return
                p, wanted = self._todo[spot].pop(0)
            try:
                if p.parent == take / pages.FOLDER:
                    shot = pages.shot_of(p)
                    if not shot:
                        continue
                    left, top, right, bottom = pages.crop_box(shot["area"], shot["width"], shot["height"])
                    key = f"{digest([_ident(p), shot['area']])[:20]}-r{read.RECIPE}"
                    folder = rushes / read.LOOK_DIR / key
                    row = {
                        "name": p.name,
                        "kind": "still",
                        "duration": 0.0,
                        "dir": str(folder),
                        "width": right - left,
                        "height": bottom - top,
                        "page": True,
                    }
                    read._store(folder / "file.json", row)
                else:
                    source = read.recordings(take).get(p, {}) if p.parent == take else {}
                    row = read.look_at_file(p, take, rushes / "hashes.json", rushes / read.LOOK_DIR, source.get("audio_track"))
                if row["kind"] == "video":
                    pieces = read.pieces_of(row)
                    for k in sorted(k for k in wanted if 0 <= k < len(pieces)):
                        read.light_copy(row, pieces[k], 2)
                    in_time.counter(p, Path(row["dir"]), float(row["duration"]))  # does it run through years?
                if p.parent not in (take, sources.folder(take)) and row["kind"] in ("video", "still"):
                    self._library.setdefault(spot, {})[p.name] = Path(row["dir"]).name
            except Exception as e:  # noqa: BLE001 - the page shows the still and says that the picture is on its way
                log(f"storyboard: {p.name} could not be prepared ({type(e).__name__}: {e})")


def _ident(path: Path) -> tuple:
    try:
        st = path.stat()
        return str(path), st.st_size, st.st_mtime_ns
    except OSError:
        return str(path), None, None


def _shown(seen: dict) -> list[dict]:
    return [seen, *seen.get("more", []), *(seen[k] for k in ("otherwise", "until_then") if k in seen)]


def _log_stamp(take: Path, run: Path) -> list:
    out = []
    for path in (take / edit_log.LOG, take / "edits.json", run / approve.FILE, run / "work/storyboard" / large_type.FILE):
        try:
            st = path.stat()
            out.append([st.st_mtime_ns, st.st_size])
        except OSError:
            out.append(None)
    return out


Font = Callable[[str, bool, str], str]


def speech_profile(take: Path, profile: Any) -> Any:
    """Use a per-take speech setting, if any, under the same rules as a run."""
    if (take / "edits.json").is_file() or (take / edit_log.LOG).is_file():
        key = "transcribe.language"
        if (value := edit_log.snapshot(take).get(f"profile/{key}")) is not None:
            from ..profiles import with_take_values  # noqa: PLC0415

            return with_take_values(profile, {key: value}, "edits.json")
    return profile


def _saved_language(doc: dict, said: dict) -> dict:
    """Older boards stored one speech setting. Keep this addition out of the saved proposal and its revision."""
    made = doc["made"]
    choice = made.get("style", {}).get("transcribe.language")
    if "languages" in made or not (languages.tag(choice) or choice == "auto"):
        return doc
    speech = {
        b["at"]["file"]: languages.decision(choice)
        for b in [*doc["beats"], *doc["left_out"]]
        if b["heard"]["text"] or said[b["id"]]["words"]
    }
    return {**doc, "made": {**made, "languages": speech}}


def _caption_fonts(doc: dict, said: dict, font: Font, frame: dict, tall: bool) -> tuple[dict, dict]:
    """Register only faces that draw the actual words. Give the player the same face used to fit each line."""
    import unicodedata  # noqa: PLC0415

    from .. import caption_fonts, caption_lines, fonts  # noqa: PLC0415
    from ..captions_place import font_file, text_measurer  # noqa: PLC0415

    speech = doc["made"].get("languages", {})
    texts: dict[str, list[str]] = {}
    for b in [*doc["beats"], *doc["left_out"]]:
        name = b["at"]["file"]
        if name in speech and languages.base(speech[name].get("confirmed")) != "en":
            texts.setdefault(name, []).extend(w[0] for w in said[b["id"]]["words"])
    styles, fits = {}, {}
    size = 0.046 if tall else 0.064
    aspect = (frame.get("width") or 1920) / (frame.get("height") or 1080)
    room = aspect * (0.80 if tall else 0.68)
    most = edits.CAPTION_CHARS_TALL if tall else edits.CAPTION_CHARS
    for name, tokens in texts.items():
        tag, text = speech[name].get("confirmed") or "", "".join(tokens)
        pack = caption_fonts.pack_for(tag, text)
        styles[name] = {"key": "", "pack": pack, "lang": tag, "rtl": pack == "noto-ar" or languages.base(tag) == "ar"}
        folder = caption_fonts.installed(pack)
        if pack and not folder:
            continue
        family, directory = caption_fonts.FAMILIES.get(pack, "Inter"), str(folder or "")
        face = font_file(family, True, directory)
        letters = {c for c in text if not c.isspace() and unicodedata.category(c) != "Cf"}
        if not face or not caption_fonts.covers(Path(face), letters, pack):
            continue
        measure = text_measurer(family, True, directory)
        if measure:
            height = fonts.cell(Path(face)) * size * 1000
            fits[name] = lambda s, measure=measure, height=height: (
                caption_lines.length(s) <= most and measure(s, height) <= room * 1000
            )
            styles[name]["key"] = font(family, True, directory)
    return styles, fits


def view(
    boards: Boards, take: Path, run: Path, prof: str, dirs: list[str], making: dict | None, rev: str | None, stamp: str,
    font: Font | None = None,
) -> dict:  # fmt: skip
    """The answer of ``GET /storyboard``; ``{"same": true}`` when nothing changed since the page's ``stamp``."""
    new = boards.newest(run) if run.is_dir() else None
    if new is None:
        # a storyboard of another Rushes version, or a damaged one: it can be made again, the edits stay in the log
        there = (run / "work" / "storyboard" / "proposal.json").is_file()
        problem = "This storyboard was made by another version of Rushes and cannot be opened here." if there else ""
        brief = str(edit_log.snapshot(take).get("brief") or "") if (take / edit_log.LOG).is_file() else ""
        more = (
            {"recordings": sum(p.suffix.lower() not in read.STILL_EXT for p in read.material(take))}
            if (making or {}).get("needs")
            else {}
        )
        return {"state": "none", "stamp": "", "making": making, "problem": problem, **({"brief": brief} if brief else {}), **more}
    p = _profile(prof, dirs)
    boards.recall(take, run, p)
    files = boards.files(take, prof)
    _colours(run, p, files)
    painted = boards.films.done
    tables = numbers.stamp(take)
    measured = boards.edges_ident(take, new[0], files)
    have = boards.pictures(take, run, p, files)
    if font and (new[0]["made"].get("languages") or "style" in new[0]["made"]):
        from .. import caption_fonts, models  # noqa: PLC0415

        # A downloaded font changes the preview without another read of the recording.
        measured.append([_ident(models.models_dir() / pack) for pack in caption_fonts.FAMILIES])
    language = p.get("transcribe.language") if p is not None else None
    taste = [p.get("plugins.allow"), _ident(p.path)] if p else []
    changes = [_ident(run / "work/graphics.json"), _ident(plugin_preferences._path()), taste]
    if any(b.get("plugin_offer") or b.get("plugin_request") for b in new[0]["beats"]):
        changes += [_ident(util.user_data_dir() / "plugins" / name / "tested.json") for name in plugin_catalogue.JOBS]
        changes += [_ident(updates_folder() / name) for name in ("active.json", "catalogue.json")]
    style = rev_of(jsonable([have, p.section("broll") if p is not None else None, language, changes]))
    now_ = rev_of([new[1], rev, _log_stamp(take, run), files, painted, measured, style, tables])
    if stamp == now_:
        return {"same": True, "stamp": now_, "making": making}
    history = edit_log.load(take) if (take / edit_log.LOG).exists() or (take / "edits.json").exists() else {}
    history = history or {"start": {}, "operations": []}
    entries = edit_log.add_up(**history)["entries"]
    fixed = language != "auto" or entries.get("profile/transcribe.language", "auto") != "auto"
    doc, shown, newest = boards.board(run, prof, entries, rev, take=take, profile=p)  # type: ignore[misc]
    said = boards.said(take, doc, shown, files)
    offered = offers.find(doc, entries, said, p, have)
    plays: dict[str, set[int]] = {}
    for s in [*(s for b in doc["beats"] for s in _shown(b["seen"]) if s.get("file")), *offered]:
        a = float(s.get("from") or 0.0)
        plays.setdefault(s["file"], set()).update(
            range(int(a // read.PIECE_S), int((a + float(s.get("hold") or 0.0)) // read.PIECE_S) + 1)
        )
    boards.prepare(take, run, p, set(plays), files, plays)
    large, said = boards.large.view(take, run, p, doc, said, entries, files)
    doc = _saved_language(doc, said)
    non_english = any(languages.base(s.get("confirmed")) != "en" for s in doc["made"].get("languages", {}).values())
    captions = p is None or drawn.visible_captions(p, entries) is not None
    first = _first(doc, files)
    frame = _frame(p, entries, first)
    tall = frame["height"] > frame["width"] if frame else _tall(doc, files)
    styles, fits = _caption_fonts(doc, said, font, frame or first, tall) if captions and font and non_english else ({}, {})
    approval = approve.state(run, doc, entries, said)
    changed = {part["id"] for part in approval.get("changes", [])}
    return {
        "state": "ready",
        "stamp": rev_of(
            [new[1], rev, _log_stamp(take, run), files, painted, measured, style, tables]
        ),  # the first look at edits.json may have made the log
        "making": making,
        "rev": shown,
        "newest": newest,
        "board": doc,
        "language_fixed": fixed,
        "words": said,
        **({"type": large} if large else {}),
        "captions": edits.captions_of(doc, said, tall=tall, fits=fits, fps=float(first.get("fps") or 30)) if captions else {},
        **({"caption_fonts": styles} if styles else {}),
        "scenes": drawn.scenes_of(doc, said, entries, p, _first(doc, files), boards.films.on(take, p), take),
        "numbers": {"tables": numbers.tables(take), "parts": numbers.view(doc, entries, take)},
        **({"frame": frame} if frame else {}),
        "files": files,
        "pictures": have,
        "speaker": speaker_over(run, p),
        "offers": offered,
        "plugins": plugins.visible(doc, entries, run / "work"),
        "plugin_results": {
            k: result
            for k, result in plugin_results(run).items()
            if k not in changed and entries.get(f"beats/{k}/plugin", {}).get("decision") == "use"
        },
        "pages": {
            "offers": named.suggest(doc, entries, said, p, take),
            "can": pages.reachable(),
            "shots": {n: {k: x[k] for k in SHOT} for n, x in pages.shots(take).items() if n in plays},
        },
        "log": history,
        "approval": approval,
        "strategy": strategy.view(doc, said, history, p),
    }


def plugin_results(run: Path) -> dict:
    from ..artifacts import read_artifact  # noqa: PLC0415

    path = run / "work/graphics.json"
    if path.is_file() and not path.is_symlink():
        with contextlib.suppress(OSError, ValueError, RushesError):
            doc = read_artifact(path, "graphics")
            receipts = {c["ask"]: c["receipt"] for c in doc.get("cues", []) if c.get("ask") and c.get("receipt")}
            results = {}
            for row in doc.get("plugins", []):
                receipt = receipts.get(row["ask"])
                if receipt and receipt.get("id") == row["used"] and receipt.get("version"):
                    row = {**row, "version": receipt["version"]}
                results[row["ask"].removesuffix("/plugin")] = row
            return results
    return {}


def plugin_still(boards: Boards, take: Path, run: Path, prof: str, beat: str) -> bytes:
    """The current part's text and colours, after an explicit choice. Never take a request or file name from the URL."""
    from ..storyboard.plugin_draw import still  # noqa: PLC0415

    entries = edit_log.snapshot(take)
    current = boards.board(run, prof, entries, take=take)
    if current:
        for part in current[0]["beats"]:
            if part["id"] == beat and (choice := plugins.chosen(part, entries)):
                return still(choice, run / "work")
    raise RushesError("usage", "Choose the plugin on this part before previewing it.")


def _colours(run: Path, profile: Any, files: dict[str, dict]) -> None:
    """The same grade as Live, over the ordinary colours of the shared light copies. The picture step may
    finish while the storyboard is open, so the curves travel with the files in the page's stamp."""
    from ..artifacts import read_artifact  # noqa: PLC0415
    from ..stages.picture import load_plan  # noqa: PLC0415
    from .preview_colour import colour_chain, grade  # noqa: PLC0415

    if profile is None or not (run / "work/picture.json").is_file():
        return
    try:
        plan = load_plan(run / "work/picture.json", profile)
        ing = read_artifact(run / "work/ingest.json", "ingest")
    except (OSError, RushesError, ValueError):
        return
    for role, filters in (("main", "pre"), ("cam", "cam_pre")):
        if not ing.get(role) or not plan.get(filters):
            continue
        names = [c["file"] for c in ing.get("clips") or []] if role == "main" else []
        for name in names or [(ing.get("originals") or {}).get(role, Path(ing[role]).name)]:
            if name in files and (colour := grade(colour_chain(plan[filters]))):
                files[name]["colour"] = colour


def speaker_over(run: Path, prof: Any) -> bool:
    """Whether the speaker can stay over a clip in this video: the style puts them there, and no second camera already
    shows them all the time (then a clip has no say in it)."""
    if prof is None or not prof.get("camoverlay.enabled", False):
        return False
    try:
        return not json.loads(read_text_shared(run / "work" / "ingest.json")).get("cam")
    except (OSError, ValueError, AttributeError):
        return True


def _frame(p: Any, entries: dict, first: dict) -> dict | None:
    """The shape the video gets: what was chosen for it, else the style's. None: it is that of its recording."""
    size = [entries.get(f"profile/render.{k}") or (p.get(f"render.{k}") if p is not None else 0) for k in ("width", "height")]
    seen = [first.get("width") or 0, first.get("height") or 0]
    if not all(size) or not all(seen) or _lies(*size) == _lies(*seen):
        return None
    return {"width": int(size[0]), "height": int(size[1])}


def _lies(width: float, height: float) -> int:
    """1: wide, -1: upright, 0: square or nearly."""
    return (width > height * 1.1) - (height > width * 1.1)


def _tall(doc: dict, files: dict[str, dict]) -> bool:
    """Whether the sketch is upright: its first part's recording is."""
    first = _first(doc, files)
    return (first.get("height") or 0) > (first.get("width") or 0)


def _first(doc: dict, files: dict[str, dict]) -> dict:
    return (files.get(doc["beats"][0]["at"]["file"]) if doc["beats"] else None) or {}


def _profile(prof: str, dirs: list[str]) -> Any:
    from ..profiles import ProfileError, load  # noqa: PLC0415

    try:
        return load(prof, dirs)
    except ProfileError:
        return None


def decide(take: Path, run: Path, prof: str, body: dict, dirs: list[str] | None = None) -> dict:
    """The person approves exactly what the page shows (``seen``), or takes the approval back."""
    if body.get("withdraw") is True and set(body) <= {"withdraw", "profile"}:
        approve.withdraw(run, take, prof)
        return {"approved": False}
    seen = body.get("seen")
    if not isinstance(seen, str) or not REV.fullmatch(seen) or set(body) - {"seen", "profile"}:
        raise RushesError("usage", "This is not a version of the storyboard.", fix="Reload the page and look at it again.")
    got = approve.approve(take, run, prof, seen=seen, profile=_profile(prof, dirs or []))
    return {"approved": True, "at": got["at"], "parts": len(got["parts"])}


# ------------------------------------------------------------------------------------------------------------- an edit
def playable(boards: Boards, take: Path, run: Path, prof: str) -> Any:
    """The check of a step in the history: whatever it takes back, the storyboard can still be played."""

    def check(state: dict, history: dict) -> None:
        if (got := boards.board(run, prof, state["entries"], take=take)) is not None:
            doc, rev, _ = got
            edits.check_result(doc, boards.said(take, doc, rev, boards.files(take, prof)), state["entries"])

    return check


def _styles(entries: dict) -> list[str]:
    return [k.partition("/")[2] for k in sorted(entries) if k.startswith("storyboard/")]


def _seen_now(beat: dict, prof: Any) -> Any:
    """The pictures over a part, without who placed them and why, and with what the style says about the speaker where nobody
    decided it; else what the part shows instead, as a shot that is needed."""
    seen, rows = beat.get("seen") or {"kind": "speaker"}, offers.pictures(beat)
    for s in rows if prof is not None else []:
        fit = in_time.facts(s["file"], prof, None, (s.get("start") or {}).get("word", ""), s.get("insert", ""))
        s["layout"] = s.get("layout") or fit.get("layout") or INSERT_DEFAULTS["layout"]
    return [{k: v for k, v in s.items() if k not in ("placed", "why", "shows")} for s in rows] or {
        k: seen.get(k) for k in ("kind", "say", "shot", "start")
    }


class _Once(Boards):
    """The boards of one answer: what is known of the files is read once."""

    def __init__(self) -> None:
        super().__init__()
        self._read: dict[tuple[Path, str], dict[str, dict]] = {}

    def files(self, take: Path, prof: str) -> dict[str, dict]:
        if (take, prof) not in self._read:
            self._read[take, prof] = super().files(take, prof)
        return self._read[take, prof]


class Showing:
    """What the storyboards of a take show with other edits, for ``edit_history.compare``."""

    def __init__(self, take: Path, history: dict, dirs: list[str]):
        self.take, self.history, self.dirs, self.boards = take, history, dirs, _Once()
        self._profiles: dict[str, Any] = {}
        self._notes: set[str] | None = None

    def _docs(self, entries: dict) -> Iterator[tuple[str, dict, str]]:
        for prof in _styles(entries):
            run = self.take / "_rushes" / prof
            if guard.safe_name(prof) and (got := self.boards.board(run, prof, entries, read_only=True, take=self.take)):
                yield prof, got[0], got[1]

    def state(self, entries: dict) -> dict | None:
        """Style -> its title, its parts in order, each with what plays of it, its camera and what it shows, and the same of
        the parts that are left out. None where one of the storyboards the edits were made on cannot be opened: then nothing
        can be said."""
        out = {}
        for prof, doc, rev in self._docs(entries):
            said = self.boards.said(self.take, doc, rev, self.boards.files(self.take, prof))
            beats, now_ = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}, edits.resolve(doc, said, entries)
            if prof not in self._profiles:
                self._profiles[prof] = _profile(prof, self.dirs)
            rows = [
                [r["id"], r["t0"], r["t1"], r.get("camera") or (beats[r["id"]].get("camera") or {}).get("kind"),
                 _seen_now(beats[r["id"]], self._profiles[prof])]
                for r in now_["parts"]
            ]  # fmt: skip
            keep = {r["id"] for r in now_["parts"] if r["keep"]}
            out[prof] = [now_["title"], [r for r in rows if r[0] in keep], sorted(r for r in rows if r[0] not in keep)]
        return out if out and len(out) == len(_styles(entries)) else None

    def own_note(self, entry: str) -> bool:
        """Whether this is what Rushes writes when somebody takes a picture off a part (``offers.taken_off``)."""
        if self._notes is None:
            rows = [c for r in self.history["operations"] for c in r.get("set", [])]
            laid = [c["to"]["seen"] for c in rows if c["entry"].endswith("/seen") and c.get("to")]
            parts, files = set(), {s["file"] for x in laid for s in offers.pictures({"seen": x})}
            for change in [c for c in rows if c["entry"].startswith("storyboard/") and c.get("to")]:
                for _, doc, _ in self._docs({change["entry"]: change["to"]}):
                    both = [*doc["beats"], *doc["left_out"]]
                    parts |= {b["id"] for b in both}
                    files |= {s["file"] for b in both for s in offers.pictures(b)}
            self._notes = {offers.off_entry(f, part) for f in files for part in parts}
        return entry in self._notes


def _and_so(doc: dict, history: dict, row: dict, said: dict[str, dict], clips: dict[str, dict] | None) -> list[dict]:
    """What an edit writes down besides itself: what fits the clips of a part it shortens or lays pictures on to the words
    again (``in_time.follow``), and a picture it takes off is remembered (``offers.taken_off``)."""
    n = history["operations"].index(row)
    was, now_ = (edit_log.add_up(history["start"], history["operations"][:k])["entries"] for k in (n, n + 1))
    more = in_time.follow(doc, was, now_, said, lambda: clips, believe=True) if clips is not None else []
    left = {"left": True}
    return [*more, *({"entry": e, "to": left} for e in offers.taken_off(doc, was, now_))]


def edit(
    boards: Boards,
    take: Path,
    run: Path,
    prof: str,
    body: dict,
    dirs: list[str] | None = None,
    profile: Any = None,
    *,
    expected: Table | None = None,
    plugin_owner: bool = True,
) -> dict:
    """Append the page's operations, all or none. The answer holds every operation the page does not know yet. ``dirs``: where
    profiles are; without them the clips were fitted to the words before (``steer.change``)."""
    given, seen = body.get("operations"), body.get("seen", 0)
    if not isinstance(given, list) or not 1 <= len(given) <= OPS_MOST or not isinstance(seen, int) or seen < 0:
        raise RushesError("usage", "send one or more edits", fix='{"operations": [{"op": "id", "set": [...]}], "seen": 0}')
    rows = [_operation(x) for x in given]
    if dirs is not None:
        _only_ours(rows)

    def plugin_change(row: dict) -> bool:
        return isinstance(row.get("set"), list) and any(
            isinstance(c, dict) and str(c.get("entry", "")).endswith("/plugin") for c in row["set"]
        )

    if any(map(plugin_change, rows)):
        if not plugin_owner or origin.at_page() != origin.PERSON:
            raise RushesError("usage", "Choose plugins at the computer running Rushes.")
        original = edit_log.snapshot(take)
        latest = boards.board(run, prof, original, take=take)
        if not latest:
            raise RushesError("usage", "Make the storyboard first.")
        for row in filter(plugin_change, rows):
            plugins.stamp(latest[0], original, row, run / "work")
    # which parts play and in what order says something about a clip only where one runs on into the next part
    about = re.compile(
        r"beats/[^/]+/(?:start|end|seen)|storyboard/.+" + (r"|beats/[^/]+/keep|order/.+" if boards.runs_on(run) else "")
    )
    touch = [r for r in rows if any(about.fullmatch(str(c.get("entry"))) for c in r.get("set") or [] if isinstance(c, dict))]
    clips: dict[str, dict] | None = None
    if touch and dirs is not None:  # before the log is locked: looking for the style's clips reads the log as well
        p = _profile(prof, dirs)
        boards.recall(take, run, p)
        clips = {r["file"]: r for r in boards.pictures(take, run, p, boards.files(take, prof))}

    def check(state: dict, history: dict) -> None:
        if expected is not None:
            # Check the old version before this edit pins it, under the log lock.
            current = boards.board(run, prof, expected.entries)
            if (
                not current
                or current[1] != expected.rev
                or history["operations"][: -len(rows)] != expected.history["operations"]
                or history["start"] != expected.history["start"]
            ):
                raise RushesError("usage", "The storyboard changed. Check the part numbers and try again.")
        entries = state["entries"]
        got = boards.board(run, prof, entries, take=take)
        if got is None:
            raise RushesError("usage", "There is no storyboard here yet.", fix="Make the storyboard first.")
        doc, rev, _ = got
        files = boards.files(take, prof)
        said = boards.said(take, doc, rev, files)
        by_op = {r["op"]: r for r in history["operations"]}
        sent = {r["op"] for r in rows}
        off = edit_history.out_of_force([r for r in history["operations"] if r["op"] not in sent])
        for row in rows:
            if plugin_change(row):
                if (
                    rev != latest[1]
                    or original != edit_log.add_up(history["start"], history["operations"][: -len(rows)])["entries"]
                ):
                    raise RushesError("usage", "The storyboard changed. Review the suggestion again.")
            edits.check(doc, said, row)
            if "set" in row and (needs := {*row.get("needs", []), *edits.leans(entries, row["set"])}):
                row["needs"] = sorted(needs)
            # one that is undone already only stays so (`edit_history.put_back`)
            if any(by_op[k]["by"] == "file" and k not in off for k in edit_log.undoes(row) if k in by_op):
                raise RushesError("usage", "This was changed outside the storyboard.", fix="Change it back where it was made.")
            for change in row.get("set", []):
                want = (change.get("to") or {}).get("rev") if change["entry"].startswith("storyboard/") else None
                if want and not (REV.fullmatch(want) and (run / "work/storyboard/boards" / f"{want}.json").is_file()):
                    raise RushesError("usage", "This version of the storyboard is not kept any more.", fix="Reload the page.")
        for row in touch:
            more = {c["entry"]: c for c in _and_so(doc, history, row, said, clips)}
            row["set"] = [*(c for c in row["set"] if c["entry"] not in more), *more.values()]
        entries = edit_log.add_up(**history)["entries"] if touch else entries
        edits.check_result(doc, said, entries)

        changed = {c["entry"] for row in rows for c in row.get("set", []) if c["entry"].startswith("scenes/") and "to" in c}
        if changed:
            p = profile or _profile(prof, dirs or [])
            kept = {r["id"] for r in edits.resolve(doc, said, entries)["parts"] if r["keep"]}
            for beat in doc["beats"] + doc["left_out"]:
                if beat["id"] not in kept:
                    continue
                for entry, _ in numbers.of_part(entries, beat):
                    if entry in changed:
                        numbers.drawn(take, doc, said, entries, entry, p, _first(doc, files))
        if table:
            charts = [entries[key]["scene"]["data"] for key in changed if key in entries]
            if not any(d["file"] == table.name and d.get("sha256") == table.sha256 for d in charts):
                raise RushesError("usage", "The table does not match the picture you saw.", fix="Look at the picture again.")
            T.keep(take, table.name, T.contents(take, table.name))

    with _table(take, body.get("table")) as table:
        _, history, _ = edit_log.write(take, rows, check)
    return {"operations": history["operations"][seen:], "total": len(history["operations"])}


@contextmanager
def _table(take: Path, new: Any) -> Iterator[T.Table | None]:
    if new is None:
        yield None
        return
    if (
        not isinstance(new, dict)
        or set(new) - {"name", "text", "base64"}
        or not all(isinstance(v, str) for v in new.values())
        or ("text" in new) == ("base64" in new)
    ):
        raise RushesError("usage", "This is not a table.", fix="Choose a file or paste a table.")
    name = new.get("name", "")
    try:
        if "base64" in new:
            raw = base64.b64decode(new["base64"], validate=True)
        elif name:
            raw = new["text"].encode("utf-8")
        else:
            name, raw = T.paste(new["text"])
    except ValueError:
        raise RushesError("usage", "This is not a table.", fix="Choose a file or paste a table.") from None
    try:
        with T.preview(take, name, raw) as table:
            yield table
    except T.BadTable as e:
        raise RushesError("usage", f"{e}.", fix="Choose another file, or correct this one.") from None


def try_numbers(take: Path, run: Path, prof: str, body: dict, dirs: list[str]) -> dict:
    """What a picture would look like. A new table travels with each try and is saved only with the edit."""
    from ..storyboard import steer  # noqa: PLC0415

    known = {"profile", "part", "file", "text", "data", "word", "until", "table", "entry", "decimal", "letters"}
    if set(body) - known or not all(
        isinstance(body.get(k, ""), str) for k in ("part", "file", "text", "word", "until", "entry", "decimal", "letters")
    ):
        raise RushesError("usage", "This is not a request for numbers.", fix="Reload the page and try again.")
    try:
        json.dumps(body, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:  # half of a letter, which no file can hold
        raise RushesError("usage", "There is a damaged letter in this text.", fix="Type it again.") from None
    out: dict[str, Any] = {}
    with _table(take, body.get("table")) as table:
        if table:
            out["file"] = table.name
        if "part" in body and ("text" in body or "data" in body):
            p = _profile(prof, dirs)
            if p is None:
                raise RushesError("profile_invalid", "The taste of this project cannot be read.", fix="Choose another taste.")
            if not isinstance(body.get("data", {}), dict) or len(body.get("text", "")) > steer.WORDS_MOST:
                raise RushesError("usage", "This is not a request for numbers.", fix="Reload the page and try again.")
            t = steer.Table(take, run, p, read_only=True)
            c = {k: v for k, v in body.items() if k in ("file", "text", "data", "word", "until", "entry", "decimal", "letters")}
            with origin.acting(origin.at_page()):
                out |= steer.plan_numbers(t, c, t.part(body["part"]))
        return out | {"tables": numbers.tables(take)}


def _only_ours(rows: list[dict]) -> None:
    """What fits the clips of a part to its words is worked out here: a page's own idea of it is left out."""
    ours = lambda c: isinstance(c, dict) and edit_log.AUTOMATIC.fullmatch(str(c.get("entry")))  # noqa: E731
    for row in rows:
        if isinstance(row.get("set"), list) and any(map(ours, row["set"])):
            row["set"] = [c for c in row["set"] if not ours(c)]
            if not row["set"]:
                raise RushesError("usage", "This change does not belong to the storyboard.", fix="Nothing was changed.")


def _operation(x: Any) -> dict:
    """What the page sent, with who and when from here."""
    if not isinstance(x, dict) or set(x) - {"op", "say", "set", "needs", "undo"} or not NAME.fullmatch(str(x.get("op", ""))):
        raise RushesError("usage", "This edit is not one the storyboard knows.", fix="Reload the page and try again.")
    if "say" in x and (not isinstance(x["say"], str) or len(x["say"]) > SAY_MOST):
        raise RushesError("usage", "The description of the edit is too long.", fix=f"Use at most {SAY_MOST} characters.")
    return {
        "schema": edit_log.SCHEMA,
        "op": x["op"],
        "by": origin.at_page(),
        "at": now(),
        **{k: v for k, v in x.items() if k != "op"},
    }


# ------------------------------------------------------------------------------------------------------ a page to show
def open_page(take: Path, prof: str, dirs: list[str], body: dict) -> dict:
    """The page at an address the person gave, as it can be looked at and chosen from (``rushes.pages.look``); ``page``:
    one that was opened before, by its id."""
    if isinstance(body.get("page"), str) and set(body) <= {"page", "profile"}:
        return _open(pages.need(take, body["page"]), _size(prof, dirs))
    address, look = body.get("address"), body.get("look", "dark")
    if not isinstance(address, str) or set(body) - {"address", "look", "fresh", "profile"} or look not in pages.LOOKS:
        raise RushesError("usage", "This is not the address of a web page.", fix="Paste it as the browser shows it.")
    size = _size(prof, dirs)
    return _open(pages.look(take, address[:4000], look=look, size=size, fresh=body.get("fresh") is True), size)


def own_page(take: Path, prof: str, dirs: list[str], picture: bytes, address: str, look: str) -> dict:
    size = _size(prof, dirs)
    return _open(pages.own(take, picture, address=address[:4000], look=look if look in pages.LOOKS else "dark"), size)


def cut_page(take: Path, prof: str, dirs: list[str], body: dict) -> dict:
    """The picture of the chosen part, for ``beats/<id>/seen``: ``{file, kind, seconds, of, address, day, ...}``."""
    key, area, line = body.get("page"), body.get("area"), body.get("line")
    fine = isinstance(key, str) and (area is None or isinstance(area, list)) and (line is None or type(line) is int)
    if not fine or set(body) - {"page", "area", "line", "profile"}:
        raise RushesError("usage", "This is no part of a page.", fix="Open the page again and choose a part.")
    got = pages.take_shot(take, str(key), _size(prof, dirs), area=area, line=line)
    return {"file": got["file"], "kind": "still", "seconds": 0.0, "of": "a page", **{k: got[k] for k in SHOT}}


def _size(prof: str, dirs: list[str]) -> tuple[int, int]:
    p = _profile(prof, dirs)
    return named.size_of(p) if p is not None else (1920, 1080)


def _open(doc: dict, size: tuple[int, int]) -> dict:
    """What the page needs to draw the choice: with every line the part around it, so that both choose the same."""
    lines = [{**x, "area": pages.area_of(doc, size, line=k)} for k, x in enumerate(doc["lines"])]
    return {
        **doc,
        "lines": lines,
        "frame": list(pages.frame_of(doc, size)),
        "size": list(size),
        "zoom": pages.MOST_ZOOM,
        "area": pages.area_of(doc, size),
    }


# --------------------------------------------------------------------------------------------------------------- media
def still(take: Path, key: str, at: float) -> bytes:
    """A small JPEG of a recording at ``at`` seconds, from its light copy unless the copy skips frames."""
    rel = f"_rushes/{read.LOOK_DIR}/{key}"
    with os.fdopen(guard.open_beneath(take, f"{rel}/file.json"), "rb") as f:  # Refused: no such folder, or a link
        row = json.loads(f.read(1 << 20))
    n = frame = 0
    original = row["kind"] == "still"
    rate = 1.0
    if not original:
        if not row.get("fps"):
            raise guard.Refused(key)
        rate = row["fps"]
        original = rate != read.copy_fps(rate)
        if not original:
            n = min(int(at // read.PIECE_S), len(read.pieces_of(row)) - 1)
        frame = int((at - n * read.PIECE_S) * rate + 1e-6)
    dst = take / rel / "stills" / f"frame-{n}-{frame}.jpg"
    try:
        with os.fdopen(guard.open_beneath(take, f"{rel}/stills/{dst.name}"), "rb") as f:
            return f.read(4 << 20)
    except guard.Refused:
        pass
    guard.confine(take, rel)
    crop = ""
    if original:
        src = (
            None
            if row.get("page")
            else next((p for p in [*read.material(take), *sources.files(take)] if p.name == row["name"]), None)
        )
        if src is None and row["kind"] == "still":
            src = pages.file_of(take, row["name"])
            if src is None or not (shot := pages.shot_of(src)):
                raise guard.Refused(key)
            x, y, right, bottom = pages.crop_box(shot["area"], shot["width"], shot["height"])
            crop = f"crop={right - x}:{bottom - y}:{x}:{y}:exact=1,"
        if src is None or src.is_symlink():
            raise guard.Refused(key)
    else:
        os.close(guard.open_beneath(take, f"{rel}/light/{n:03d}.mp4"))
        src = take / rel / "light" / f"{n:03d}.mp4"
    seek = ["-ss", f"{frame / rate:.6f}"] if frame else []
    cmd = [*seek, "-i", str(src)]
    dst.parent.mkdir(exist_ok=True)
    with atomic_write(dst) as tmp:
        scale = f"{crop}scale={STILL_WIDTH}:{STILL_WIDTH}:force_original_aspect_ratio=decrease"
        scale += f"{plain}{sdr.JPEG}" if (plain := sdr.then(src)) else ""
        full = ["ffmpeg", "-v", "error", "-nostdin", "-y", *cmd, "-frames:v", "1", "-vf", scale, "-f", "mjpeg", str(tmp)]
        done = subprocess.run(full, capture_output=True, check=False, timeout=30)
        if done.returncode or not tmp.stat().st_size:
            raise guard.Refused(key)
        data = tmp.read_bytes()
    return data


# ------------------------------------------------------------------------------------------------------------- making
@dataclass
class Making:
    proc: subprocess.Popen | None = None  # None: something has to be there before it can start
    cleanup: threading.Thread | None = None
    waits: dict | None = None  # how far that is (``speech_model.Fetch.view``)
    give_up: Callable[[], None] | None = None
    needs: str = ""  # what it ended without: "speech-model"
    silent: bool = False  # the person said that nobody speaks
    started: float = field(default_factory=time.time)
    step: str = "files"
    files: list[dict] = field(default_factory=list)
    improved: int = 0
    problems: list[str] = field(default_factory=list)
    error: str = ""
    stopped: bool = False
    over: bool = False

    def view(self) -> dict:
        state = "running" if not self.over else "stopped" if self.stopped else "failed" if self.error else "done"
        return {
            "state": state, "step": self.step, "started": round(self.started, 2), "files": self.files, "improved": self.improved,
            "problems": self.problems, "error": self.error,
            **({"waits": self.waits} if self.waits else {}), **({"needs": self.needs} if self.needs else {}),
        }  # fmt: skip

    def hear(self, ev: dict) -> None:
        step = ev.get("step")
        row = next((f for f in self.files if f["name"] == ev.get("file")), None)
        if step == "file":
            self.files.append(
                {"name": ev["file"], "kind": ev["kind_of"], "duration": ev["duration"], "words": None, "pictures": False}
            )
        elif step == "words" and row:
            row["words"] = ev["words"]
        elif step == "pictures" and row:
            row["pictures"] = True
        elif step == "problem":
            self.problems.append(str(ev["message"]))
        elif step == "improved":
            self.improved += 1
        if step in ("file", "words", "copy", "pictures"):
            self.step = "reading" if self.step == "files" else self.step
        elif step in ("read", "sketch", "story", "done"):
            self.step = "sketch-pictures" if step == "sketch" and not ev.get("complete") else step


HEARD = "Rushes hears somebody speak in it. To know what is said, it needs the speech model or your own transcript."


def choose_language(take: Path, run: Path, profile: Any, choice: Any) -> None:
    """Remember one recording's language. The supplied file name is only ever a key in the map."""
    if profile.get("transcribe.language") != "auto":
        raise RushesError("usage", "This taste sets the language.", fix="Set transcribe.language to auto in the taste first.")
    name, code = (choice.get("file"), choice.get("code")) if isinstance(choice, dict) else (None, None)
    recordings = [p.name for p in read.material(take) if not p.is_symlink() and p.suffix.lower() not in read.STILL_EXT]
    if not (
        isinstance(name, str)
        and isinstance(code, str)
        and set(choice) == {"file", "code"}
        and (code == "auto" or (len(code) <= 35 and languages.tag(code)))
        and name in recordings
    ):
        raise RushesError("usage", "Choose a recording and a language.", fix="Reload the storyboard and choose again.")
    path = take / "_rushes" / "languages.json"
    lock = path.with_suffix(".lock")
    if any(p.is_symlink() for p in (path.parent, path, lock)):
        raise RushesError("usage", "The language file or its folder is a link.", fix="Remove the link first.")
    path.parent.mkdir(exist_ok=True)
    with file_lock(lock):
        choices = languages.choices(take)
        if not path.exists():
            # Move a legacy project-wide setting to the other files on the first correction.
            saved = languages.saved(profile, take, run)
            if tag := languages.tag(saved.get("transcribe.language")):
                choices = dict.fromkeys(recordings, tag)
        if code == "auto":
            choices.pop(name, None)
        else:
            choices[name] = code
        with atomic_write(path) as tmp:
            tmp.write_text(json.dumps(choices, ensure_ascii=False), encoding="utf-8")


class Makers:
    """The storyboards being made by this server, one per take and profile."""

    def __init__(self, cwd: Path):
        self.cwd = cwd
        self.prefix = [sys.executable, "-P", "-m", "rushes"]  # tests put a stand-in here
        self._all: dict[tuple[str, str], Making] = {}
        self._lock = threading.Lock()

    def view(self, take: str, prof: str) -> dict | None:
        got = self._all.get((take, prof))
        return got.view() if got else None

    def count_going(self) -> int:
        with self._lock:
            return sum(not made.over for made in self._all.values())

    def going(self) -> dict[str, str]:
        """Take -> the profile whose storyboard is being made, or waits for something to begin."""
        with self._lock:
            return {take: prof for (take, prof), m in self._all.items() if not m.over and not m.stopped}

    def waiting(self) -> int:
        """How many storyboards wait for something before they can begin."""
        with self._lock:
            return sum(m.proc is None and not m.over and not m.stopped for m in self._all.values())

    def start(
        self, take: str, prof: str, flags: list[str], first: Callable[[Making], None] | None = None,
        give_up: Callable[[], None] | None = None, silent: bool = False,
        prepare: Callable[[], None] | None = None,
    ) -> dict:  # fmt: skip
        """``first``: what must be there before it can begin, waited for on a thread of its own; it raises when it
        cannot be had. ``give_up`` ends that wait."""
        argv = [*self.prefix, "storyboard", "make", take, "--profile", prof, *flags, "--json", "--events", "-"]
        with self._lock:
            if prepare:
                if any(t == take and not m.over for (t, _), m in self._all.items()):
                    raise RushesError(
                        "usage", "Rushes is still reading this project.", fix="Wait until it finishes and try again."
                    )
                prepare()
            if (old := self._all.get((take, prof))) and not old.over:
                return old.view()  # pressed twice: the same one
            made = Making(give_up=give_up, silent=silent)
            if first is None:
                made.proc = self._launch(argv)
            else:
                made.step = "speech-model"
            self._all[(take, prof)] = made
        threading.Thread(target=self._go, args=(made, argv, first), daemon=True).start()
        return made.view()

    def _launch(self, argv: list[str]) -> subprocess.Popen:
        proc = subprocess.Popen(  # noqa: S603 (our own CLI, argv built from validated fields)
            argv, cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=os.name == "posix", creationflags=procs.start_flags(),
        )  # fmt: skip
        procs.put_in_job(proc)  # Windows: Stop, and the end of this server, end it with every program it started
        return proc

    def _go(self, made: Making, argv: list[str], first: Callable[[Making], None] | None) -> None:
        if first is not None:
            try:
                first(made)
                with self._lock:  # Stop either comes before the program or finds it
                    if not made.stopped:
                        made.step, made.waits, made.proc = "files", None, self._launch(argv)
            except Exception as e:  # noqa: BLE001 - whatever it was, the page is told and may try again
                if not made.stopped:
                    made.error = e.message if isinstance(e, RushesError) else "Rushes could not start the storyboard."
                    made.needs = "speech-model" if made.waits else ""
                    log(f"storyboard: not started ({type(e).__name__})")
            if made.proc is None:
                made.over = True
                return
        self._follow(made)

    @staticmethod
    def _follow(made: Making) -> None:
        envelope: dict = {}
        assert made.proc is not None
        for line in made.proc.stdout or ():
            try:
                ev = json.loads(line)
                if ev.get("type") == "storyboard":
                    made.hear(ev)
                elif "ok" in ev:
                    envelope = ev
            except (ValueError, KeyError, AttributeError):
                continue
        code = made.proc.wait()
        procs.close_job(made.proc)
        if code and not made.stopped:
            error = envelope.get("error") or {}
            made.error = str(error.get("message") or "Rushes stopped before the storyboard was finished.")
            made.needs = "speech-model" if error.get("reason") == speech_model.REASON else ""
            if made.needs and made.silent:
                made.error = HEARD
        made.over = True

    def stop(self, take: str, prof: str) -> dict | None:
        made = self._all.get((take, prof))
        if made and not made.over:
            with self._lock:
                made.stopped = True
                proc = made.proc
            if proc is None:
                if made.give_up:
                    made.give_up()
                return made.view()
            self._signal(made, signal.SIGTERM)  # it ends its programs itself, and knows then why they ended
            cleanup = threading.Thread(target=self._end, args=(proc,), daemon=False)
            try:
                cleanup.start()
                made.cleanup = cleanup
            except RuntimeError:  # the system has no thread left
                self._end(proc)
        return made.view() if made else None

    @staticmethod
    def _end(proc: subprocess.Popen, grace_s: float = 3.0) -> None:
        """What is left of a stopped one goes: itself when it hangs, and programs it did not end."""
        if os.name != "posix":
            return  # its job ended with everything in it
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(grace_s)
        with contextlib.suppress(ProcessLookupError, PermissionError):  # nothing is left
            os.killpg(proc.pid, signal.SIGKILL)

    @staticmethod
    def _signal(made: Making, sig: int) -> None:
        if made.proc is None:
            return
        try:
            if os.name == "posix" and made.proc.poll() is None:
                os.kill(made.proc.pid, sig)
            elif (job := getattr(made.proc, "_rushes_job", None)) is not None:
                procs.terminate_job(job)
            elif made.proc.poll() is None:
                made.proc.terminate()
        except ProcessLookupError:
            pass

    def shutdown(self) -> None:
        active = self._all.copy()
        for take, prof in active:
            self.stop(take, prof)
        for made in active.values():
            if made.cleanup:
                made.cleanup.join()
