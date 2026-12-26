#!/usr/bin/env python3
"""Compare two sets of thumbnails of the same recordings without knowing which is which.

    thumb_blind.py sheets OUT --key KEY.json name=RUN_A,RUN_B ...   one sheet per recording: set 1 and set 2 in a random order,
                                                                    as a list of videos shows them and larger
    thumb_blind.py tally KEY.json votes.json [votes2.json ...]      how often each run won

``RUN_A`` and ``RUN_B`` are run folders (``<take>/_rushes/<profile>``). Whoever judges sees the sheets, never the key. A vote file
is ``{"name": "1", "other": "2", "third": "tie"}``. Everything stays on this computer.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw

FEED, LARGE, GAP = 168, 560, 16


def pictures(run: Path) -> list[Image.Image]:
    files = sorted((run / "out").glob("thumbnail_*.jpg"))
    if not files:
        raise SystemExit(f"no thumbnails in {run / 'out'}")
    return [Image.open(path).convert("RGB") for path in files]


def sheet(sets: list[list[Image.Image]], title: str) -> Image.Image:
    """The two sets under each other: small as in a list on a dark and a light page, then large."""
    many = max(len(row) for row in sets)
    tall = lambda width: round(width * 9 / 16)  # noqa: E731
    block = 34 + 2 * (tall(FEED) + GAP) + tall(LARGE) + 2 * GAP
    page = Image.new("RGB", (many * (LARGE + GAP) + GAP, 30 + 2 * block), (15, 15, 15))
    draw = ImageDraw.Draw(page)
    draw.text((GAP, 8), title, fill=(230, 230, 230), font_size=18)
    for index, row in enumerate(sets):
        top = 30 + index * block
        draw.text((GAP, top + 8), f"SET {index + 1}", fill=(255, 255, 255), font_size=20)
        light = top + 34 + tall(FEED) + GAP
        draw.rectangle((0, light - GAP // 2, page.width, light + tall(FEED) + GAP // 2), fill=(250, 250, 250))
        for place, image in enumerate(row):
            for y in (top + 34, light):
                page.paste(image.resize((FEED, tall(FEED)), Image.Resampling.LANCZOS), (GAP + place * (FEED + GAP), y))
            large = image.resize((LARGE, tall(LARGE)), Image.Resampling.LANCZOS)
            page.paste(large, (GAP + place * (LARGE + GAP), light + tall(FEED) + GAP))
    return page


def make(out: Path, key: Path, pairs: list[str], seed: int | None) -> None:
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    order: dict[str, list[str]] = {}
    for pair in pairs:
        name, _, runs = pair.partition("=")
        both = [Path(run) for run in runs.split(",")]
        if len(both) != 2:
            raise SystemExit(f"write name=RUN_A,RUN_B, not {pair}")
        letters = ["a", "b"]
        rng.shuffle(letters)
        order[name] = letters
        meta = both[0] / "out" / "meta.json"
        said = json.loads(meta.read_text(encoding="utf-8"))["snippet"]["title"] if meta.is_file() else name
        sheet([pictures(both["ab".index(letter)]) for letter in letters], f"Title of the video: {said}").save(out / f"{name}.png")
    key.write_text(json.dumps(order, indent=2) + "\n", encoding="utf-8")
    print(f"{len(order)} sheets in {out}, the key in {key}")


def tally(key: Path, votes: list[Path]) -> dict[str, int]:
    order = json.loads(key.read_text(encoding="utf-8"))
    won = {"a": 0, "b": 0, "tie": 0}
    for path in votes:
        for name, vote in json.loads(path.read_text(encoding="utf-8")).items():
            result = order[name][int(vote) - 1] if str(vote) in ("1", "2") else "tie"
            won[result] += 1
            print(f"{path.stem:12} {name:12} {result}")
    print(json.dumps(won))
    return won


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="do", required=True)
    one = sub.add_parser("sheets")
    one.add_argument("out", type=Path)
    one.add_argument("--key", type=Path, required=True)
    one.add_argument("--seed", type=int)
    one.add_argument("pairs", nargs="+")
    two = sub.add_parser("tally")
    two.add_argument("key", type=Path)
    two.add_argument("votes", type=Path, nargs="+")
    args = parser.parse_args(argv)
    if args.do == "sheets":
        make(args.out, args.key, args.pairs, args.seed)
    else:
        tally(args.key, args.votes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
