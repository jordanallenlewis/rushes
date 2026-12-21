import re
from pathlib import Path

from rushes.util import norm_words, vhash


def test_norm_words_keeps_apostrophes_and_digits():
    assert norm_words("Hello, World's 2nd take!") == ["hello", "world's", "2nd", "take"]


def test_norm_words_without_words():
    assert norm_words("") == []
    assert norm_words("...?!") == []


def test_vhash_is_stable_and_lowercase_hex():
    value = {"take": 2, "title": "Hello"}
    digest = vhash(value)
    assert re.fullmatch(r"[0-9a-f]{16}", digest)
    assert vhash(value) == digest


def test_vhash_ignores_key_order_but_detects_value_changes():
    digest = vhash({"take": 2, "title": "Hello"})
    assert vhash({"title": "Hello", "take": 2}) == digest
    assert vhash({"take": 3, "title": "Hello"}) != digest


def test_vhash_accepts_paths():
    path = Path("clips") / "take.mp4"
    assert vhash(path) == vhash(str(path))
