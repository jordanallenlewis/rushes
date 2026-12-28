"""Check automatic thumbnail text against complete sentences in the edit.

Invariants:
- A quotation keeps its qualifications and signs. Test: tests/test_thumbs_guard.py::test_only_a_whole_sentence_can_support_a_headline
- A pause alone never ends a sentence. Test: tests/test_thumbs_guard.py::test_a_pause_is_not_a_sentence_boundary
- Short statements need no verb list. Test: tests/test_thumbs_guard.py::test_short_statements_need_no_verb_list
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ..logos import SHORT
from ..phrases import needs_context, tokens

# A single full stop ends a sentence. The dots of an ellipsis do not.
_END = re.compile(r"(?<=[^.])\.(?=\s|$)|[!?](?=\s|$)")


def _ends(text: str) -> Iterable[int]:
    """Where sentences end. "Dr." and the initial in "J. Smith" end none."""
    for end in _END.finditer(text):
        word = (text[: end.start()].split() or [""])[-1].strip("\"“'(").lower()
        if end.group() != "." or not (word in SHORT or (len(word) == 1 and word.isalpha() and word != "i")):
            yield end.end()


def ends_sentence(word: str) -> bool:
    return any(True for _ in _ends(word.rstrip()))


def sentences(text: str) -> Iterable[str]:
    start = 0
    for end in _ends(text):
        yield text[start:end].strip()
        start = end
    if tail := text[start:].strip():
        yield tail


def _key(text: str) -> str:
    """Keep punctuation inside the line, and never turn a question into a statement."""
    text = " ".join(text.split()).replace("’", "'").casefold()
    return text[:-1] if text.endswith(("!", ".")) and not text.endswith("..") else text


def fault(line: str, texts: Iterable[str]) -> str | None:
    """Compare the displayed text, including articles, numbers and signs."""
    key = _key(line)
    for text in texts:
        for sentence in sentences(text):
            if _key(sentence) != key:
                continue
            words = tokens(key)
            if len(words) < 2 or needs_context(sentence):
                continue
            # Two bare words such as "winter garden" may just name a topic.
            # Allow a plural subject, an inflected predicate or a count.
            if len(words) == 2 and not (
                words[0].endswith("s") or words[1].endswith(("s", "ed")) or words[0].isdigit() or key.endswith("?")
            ):
                continue
            return None
    return "headline is a scrap of a sentence or changes its words. Copy one whole sentence."


def own_words_fault(title: str, talk: str) -> str | None:
    """A proposed title needs the same evidence as a quotation."""
    return fault(title, [talk])
