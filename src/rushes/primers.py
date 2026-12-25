"""The hints Rushes gives the speech recogniser, and how to tell when it writes them back.

Every window of a recording is heard after one of these texts (``rushes.stages.transcribe``). Over an engine, wind or a
crowd with nobody speaking, a recogniser often writes the hint itself: "So, uh, we use the, uh, data" over a rocket's
engines. That is a strong sign that nobody said it, much stronger than a word's length or a line that comes again: real
voices in noise get words of no length too, and people chant.

Invariants:
- A sentence is written back only when all of it is: every word lies in a run of the hint. Test: tests/test_primers.py::test_a_sentence_with_words_of_its_own_is_not_the_hint
- It may break off while it begins its last phrase again. Test: tests/test_primers.py::test_a_hint_that_breaks_off_in_the_middle_is_still_the_hint
- A few words of a hint can be said by anybody and prove nothing. Test: tests/test_primers.py::test_a_few_words_prove_nothing

A leaf: ``rushes.trims`` only.
"""

from __future__ import annotations

from .trims import is_filler, norm

# Disfluent initial prompts: a recogniser primed with fillers writes them down instead of dropping them and stretching
# the neighbouring words over them (OpenAI's prompting guide; measured on whisper.cpp large-v3-turbo: 0 -> 11 fillers
# on the README demo take). Sounds only; words with meaning are never primed.
VERBATIM_PROMPTS = {
    "en": "So, uh, we, um, we use the, uh, data, and, um, it's, uh, it's basically, uh, the same.",
    "de": "Also, äh, wir, ähm, wir nehmen die, äh, Daten, und, ähm, das ist, äh, das ist eigentlich, äh, dasselbe.",
    "fr": "Alors, euh, on, euh, on prend les, euh, données, et, euh, c'est, euh, c'est en fait, euh, pareil.",
    "es": "Entonces, eh, nosotros, em, usamos los, eh, datos, y, em, es, eh, es básicamente, eh, lo mismo.",
    "it": "Allora, ehm, noi, eh, usiamo i, ehm, dati, e, eh, è, ehm, è praticamente, eh, uguale.",
    "pt": "Então, hum, a gente, é, usa os, hum, dados, e, ahn, é, hum, é basicamente, hum, o mesmo.",
    "nl": "Dus, eh, we, ehm, we gebruiken de, eh, data, en, ehm, het is, eh, het is eigenlijk, eh, hetzelfde.",
}
# Clean initial prompts, for a run without a verbatim one. Whisper writes each 30 s window in the style of the text
# before it; with none it picks one, so a window could come back without capitals and full stops beside one with them
# (one endless sentence for the plan, the cut, the captions and Shorts). Greetings only: nothing a take is about.
STYLE_PROMPTS = {
    "en": "Hello, and welcome. Today we're here, and I'll show you what we do.",
    "de": "Hallo und willkommen. Heute sind wir hier, und ich zeige euch, was wir machen.",
    "fr": "Bonjour, et bienvenue. Aujourd'hui, nous sommes ici, et je vous montre ce que nous faisons.",
    "es": "Hola, y bienvenidos. Hoy estamos aquí, y os enseño lo que hacemos.",
    "it": "Ciao, e benvenuti. Oggi siamo qui, e vi mostro quello che facciamo.",
    "pt": "Olá, e bem-vindos. Hoje estamos aqui, e vou mostrar o que fazemos.",
    "nl": "Hallo, en welkom. Vandaag zijn we hier, en ik laat zien wat we doen.",
}

NO_LENGTH_S = 0.06  # nobody says a word in less; made-up ones have 0 to 0.02 s, but so have real ones in noise
NO_LENGTH_SHARE = 0.8
RUN_WORDS = 3  # fewer words of the hint in a row are anybody's words
LEAST_WORDS = 8  # of the hint in all, before anything is proof. "Hello, and welcome. Today we're here" has 6
SAID_AGAIN = 4  # times one phrase of four words or more, and never a greeting: people say those again and again
RUN_SHORT = 7  # with words of no length, the longest run needs this many

Run = tuple[str, ...]


def primers(lang: str) -> list[str]:
    """The hints a recording in ``lang`` may have been heard with (none when the language is found by the recogniser)."""
    code = lang.split("-")[0].lower()
    return [table[code] for table in (VERBATIM_PROMPTS, STYLE_PROMPTS) if code in table]


def _tokens(words: list[str], lang: str) -> list[str]:
    """The words without hesitations, and one of each that is said twice in a row ("we, um, we use")."""
    out: list[str] = []
    for w in words:
        n = norm(w)
        if n and not is_filler(w, lang) and (not out or out[-1] != n):
            out.append(n)
    return out


def _runs(said: list[str], hint: list[str]) -> list[Run] | None:
    """``said`` as runs of ``hint``, the longest first at every place; None when a part of it is not from there.
    It may break off while it says its last run again ("we use the data, we use")."""
    out: list[Run] = []
    i = 0
    while i < len(said):
        most = 0
        for k in range(len(hint)):
            n = 0
            while i + n < len(said) and k + n < len(hint) and said[i + n] == hint[k + n]:
                n += 1
            most = max(most, n)
        if most < RUN_WORDS and not (out and out[-1][: len(said) - i] == tuple(said[i:])):
            return None
        out.append(tuple(said[i : i + most]))
        i += most
    return out or None


def written_back(sentences: list[list[dict]], lang: str) -> set[int]:
    """The places in ``sentences`` (each the words of one, in the order they come) that are surely the hint written back.
    Neighbours count together, each on condition that all of it is from the hint: at least ``LEAST_WORDS`` words of it, and
    a long run, or words of no length, or one phrase over and over."""
    out: set[int] = set()
    for text in primers(lang):
        hint = _tokens(text.split(), lang)
        said = [_tokens([str(w["w"]) for w in ws], lang) for ws in sentences]
        own = [bool(_runs(t, hint)) for t in said]
        k = 0
        while k < len(said):
            if not own[k]:
                k += 1
                continue
            end = k
            while end < len(said) and own[end]:
                end += 1
            if _proof(said[k:end], [w for ws in sentences[k:end] for w in ws], hint, text in VERBATIM_PROMPTS.values()):
                out |= set(range(k, end))
            k = end
    return out


def _proof(said: list[list[str]], words: list[dict], hint: list[str], phrases: bool) -> bool:
    joined = [t for s in said for t in s]
    if len(joined) < LEAST_WORDS:
        return False
    runs = _runs(joined, hint) or [r for s in said for r in _runs(s, hint) or []]
    longest = max(len(r) for r in runs)
    again = most = 1
    for a, b in zip(runs, runs[1:]):
        again = again + 1 if a == b and len(a) > RUN_WORDS else 1
        most = max(most, again)
    short = sum(w["t1"] - w["t0"] <= NO_LENGTH_S for w in words)
    return (
        longest >= LEAST_WORDS
        or (phrases and most >= SAID_AGAIN)
        or (longest >= RUN_SHORT and short >= NO_LENGTH_SHARE * len(words))
    )
