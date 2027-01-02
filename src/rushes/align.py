"""CTC forced alignment: put the recogniser's words on the audio, frame-exact (20 ms).

Whisper's word times can drift by a second on unscripted speech, and they stretch neighbouring words over the fillers
it drops. A character CTC model (wav2vec2-base-960h, Apache-2.0, the model WhisperX uses for English) run on
onnxruntime gives per-frame letter probabilities; a Viterbi pass over them (numpy) forces the known words onto the
audio. A word's ``t0`` is its first letter's spike, ``t1`` one frame after its last letter's spike: letter *onsets*, so
a word's tail and a filler's vowel lie a little outside them (``rushes.trims`` cuts in the quiet between words, not
at these times). The recogniser's own times stay in ``asr_t0``/``asr_t1``.

Long takes are aligned in chunks of up to ``CHUNK_S`` seconds of words, each searched in a window ``MARGIN_S`` wider
than the recogniser's times on both sides and never before the previous chunk's last committed frame. A chunk's tail
(``TAIL_S``) is aligned again with the next chunk (``_commit_end``); a chunk that fails is split and retried
(``_split``); words that never align keep the recogniser's timing (``_fit``), and ``quality`` measures the result.

The Viterbi always finds *a* path, even for words the audio does not hold. Each chunk is scored (``chunk_ok``): the
mean log-probability of its letters at their spikes, and the share of spikes the model gives at least 0.5. Below
either threshold the chunk keeps the recogniser's times and its words say ``aligned: false``; every word of an aligned
chunk says ``aligned: true``. Measured on the README demo take: right words score -0.24 to -0.78 (91-94 % of spikes
>= 0.5); shuffled, foreign or time-reversed words -5.5 to -8.6 (26-46 %); words shifted 8 s off their audio -3.8 to
-4.1 (60-67 %). Fillers alone score low (the model was trained on read speech without them), so a single word's score
is not used, only its chunk's.

The recogniser also *adds* words now and then (whisper repeats a phrase at a segment edge: "and it But it turns out"
for "and it turns out"). In an aligned chunk, a run of words that fail their local score is tried without 1 to
``MAX_UNHEARD`` consecutive words of it (``_unheard``): the rest must then align surely, the audio between the words
around the gap must hold no argmax letters, and the candidate's own recogniser interval must have neither sub-argmax
letter emissions nor energy above the take's noise floor. Only then is it marked ``unheard: true``. A misheard or
low-SNR word is not hidden: its speech evidence vetoes the flag. Flagged candidates remain in canonical words and
sentences to protect the cut; captions may omit them.
A broken-off word ("fi-" before "fifth") that has neither letters nor room in the sound is marked too (``_not_said``).
A filler is never dropped and its tokens explain no letter (the model never learnt fillers: a path may park them on
real speech). On a reviewed long interview this marks the two deliberately added words and nothing else; on its
verbatim transcript it marks none. Kept on purpose: a one-letter "a" the audio
holds, and words a filler's path sat on.
"""

from __future__ import annotations

import functools
import importlib.util
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import numpy as np

from .phrases import is_function
from .trims import ALIGN_LANGS

MODEL_ID = "wav2vec2-base-960h-onnx"
LANGS = ALIGN_LANGS
RATE = 16000
HOP = 320  # samples per output frame (20 ms)
FILLER_EDGE_S = 0.1  # look either side of the forced letters for the onset or end of a word
CHUNK_S = 25.0
MARGIN_S = 2.5
MIN_MEAN_LOGP = -2.0  # a chunk's mean letter log-probability at its spikes
MIN_SURE = 0.75  # share of a chunk's spikes with probability >= 0.5
WORD_WINDOW = 2  # a word's local score: the non-filler words within this many on each side (and itself)
MIN_WORD_LOGP = -1.7  # a word's local window mean letter log-probability (demo: right >= -1.51, swapped <= -1.85)
MIN_OWN_LOGP = -6.0  # a non-filler word's own mean letter log-probability (demo: right >= -5.3, 97 % of swapped below)
TAIL_S = MARGIN_S  # a chunk's words starting this close to its end are aligned again with the next chunk's words
MIN_SPLIT_WORDS = 4  # a failed chunk is split in two and retried while each half keeps at least this many words
FLOOR_BACK_S = 1.4  # after a failed chunk the next one searches from its last recogniser end, less this (the most
# whisper drifted on the demo take)
MAX_UNHEARD = 3  # at most this many consecutive words of a failing run may be found unheard at once
MAX_GAP_LETTERS = 0  # frames whose best guess is a letter allowed where unheard words were (one is a word: "a")
MAX_UNHEARD_LETTER_P = 0.05  # above this letter probability in a word's own ASR interval, keep it (low-SNR speech)
MAX_UNHEARD_ENERGY_RATIO = 1.05  # interval must stay within 5 % of the take's quiet-frame RMS floor
ENERGY_EPS = 1e-7  # float-audio tolerance above that floor
BROKEN = re.compile(r"\W*[^\W\d_]+[-‐‑][,.…]*")  # "fi-": the recogniser's mark for a word broken off (a long dash is a pause)
FRAGMENT_ROOM_S = 0.12  # voiced time between the letters of the words around it that a broken-off word needs at least
SLACK_WORD_S = 0.12  # more, when the short word before it ("a") was itself not heard surely and its place is a guess
HELD_DB = 5.0  # a frame's bands lie this near (rms) to those of a sound that is held; the next sound is 7 dB away or more
TAIL_FRAMES = 3  # a word's sound goes on after its last letter for up to this long before a silence
ONSET = 40  # samples (2.5 ms) in which the start of a sound is looked for
VOICED_SHARE = 0.03  # a frame under this share of the take's loud frames (30 dB below) holds no word
MIN_ROOM_S = 0.02  # an unaligned word needs at least this much room between the aligned words around it
MIN_ANCHOR_S = 0.001  # a contained unheard anchor still has a positive interval
VOCAB = ["<pad>", "<s>", "</s>", "<unk>", "|", *"ETAONIHSRDLUMWCFGYPBVK", "'", *"XJQZ"]
_IDX = {c: i for i, c in enumerate(VOCAB)}
BLANK = 0
SEP = _IDX["|"]  # the word separator: like a blank, no letter (a path that cannot stay on it puts letters there)


def have_onnxruntime() -> bool:
    """The ``align`` extra (onnxruntime) is installed."""
    return importlib.util.find_spec("onnxruntime") is not None


def readiness(registry: list[dict] | None = None) -> tuple[str, str] | None:
    """Why word alignment (and so word-level trims: fillers, repeats, false starts) cannot run on this install, as
    ``(problem, fix)`` with one command line that fixes everything missing, or None when it can. Offline: never
    fetches. The language is separate (`language_note`): it is a fact of the take, not of the install."""
    from . import models  # noqa: PLC0415

    reg = models.load() if registry is None else registry
    pip = 'pip install "rushes[align]"'
    fetch = models.fix_for([MODEL_ID], reg)
    model_ok = not model_missing(reg)
    if not have_onnxruntime():
        return "onnxruntime is not installed (the align extra)", pip if model_ok else f"{pip} && {fetch}"
    if not model_ok:
        return "model not fetched", fetch
    return None


def model_missing(registry: list[dict] | None = None) -> bool:
    """The aligner model is not fetched (offline check)."""
    from . import models  # noqa: PLC0415
    from .contract import RushesError  # noqa: PLC0415

    try:
        return models.status(models._entry(MODEL_ID, registry)) != "fetched"
    except RushesError:  # a registry without the aligner (a test's toy registry): not fetched
        return True


def language_note(lang: str) -> tuple[str, str] | None:
    """``(problem, option)`` when there is no aligner for ``lang``, so word-level trims stay in on such a take (no
    install fixes that), else None."""
    if lang in LANGS:
        return None
    return (
        f"no word aligner for language {lang!r} (only {', '.join(LANGS)} so far)",
        'set cut.fillers = "keep" (and cut.repeats, cut.false_starts) to drop this note, or give exact word times '
        "in a transcript.json sidecar",
    )


Emitter = Callable[[np.ndarray], np.ndarray]  # 16 kHz mono float samples -> (frames, len(VOCAB)) log-probabilities


_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_SCALES = ((10**9, "billion"), (10**6, "million"), (10**3, "thousand"))
_ORD = {
    "one": "first",
    "two": "second",
    "three": "third",
    "five": "fifth",
    "eight": "eighth",
    "nine": "ninth",
    "twelve": "twelfth",
}


def _below_hundred(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return _TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")


def _below_thousand(n: int) -> str:
    if n < 100:
        return _below_hundred(n)
    return _ONES[n // 100] + " hundred" + (" " + _below_hundred(n % 100) if n % 100 else "")


def _cardinal(n: int) -> str:
    if n < 1000:
        return _below_thousand(n)
    parts = []
    for size, name in _SCALES:
        if n >= size:
            parts.append(_below_thousand(n // size) + " " + name)
            n %= size
    if n:
        parts.append(_below_thousand(n))
    return " ".join(parts)


def _integer(digits: str, year: bool = True) -> str:
    n = int(digits)
    if year and len(digits) == 4 and 1100 <= n <= 2099 and n % 1000 >= 10 and n % 100 != 0:  # a year: "twenty twenty three"
        return _below_hundred(n // 100) + " " + (("oh " + _ONES[n % 100]) if n % 100 < 10 else _below_hundred(n % 100))
    return _cardinal(n)


def spell_number(word: str) -> str:
    """The words a spoken number is made of, for the aligner (the model reads letters, not digits): "2023" ->
    "twenty twenty three", "10%" -> "ten percent", "3.5" -> "three point five", "3rd" -> "third". A token without
    digits comes back unchanged."""
    if not any(c.isdigit() for c in word):
        return word
    m = re.fullmatch(r"\W*?(\d[\d,]*)(?:\.(\d+))?(%|st|nd|rd|th)?\W*", word.lower())
    if not m:
        return re.sub(r"\d+", lambda d: " " + _integer(d.group()) + " ", word).strip()
    whole = _integer(m.group(1).replace(",", ""), year="," not in m.group(1) and not m.group(2) and not m.group(3))
    if m.group(2):
        whole += " point " + " ".join(_ONES[int(c)] for c in m.group(2))
    suf = m.group(3)
    if suf == "%":
        whole += " percent"
    elif suf:
        head, _, last = whole.rpartition(" ")
        last = _ORD.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")
        whole = (head + " " if head else "") + last
    return whole


def tokens_of(word: str) -> list[int]:
    """The CTC tokens of a word; digits are spelled out first (``spell_number``), so a number is aligned like a word."""
    word = spell_number(word)
    s = "".join(c for c in unicodedata.normalize("NFKD", word.upper()) if not unicodedata.combining(c))
    return [_IDX[c] for c in s if c in _IDX and c != "|" and len(c) == 1 and (c.isalpha() or c == "'")]


def log_softmax(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    m = x.max(axis=1, keepdims=True)
    return x - m - np.log(np.exp(x - m).sum(axis=1, keepdims=True))


def ctc_align(logp: np.ndarray, tokens: list[int], blank: int = BLANK) -> list[int] | None:
    """The most likely frame (spike) of each token when every other frame is a blank or the word separator ``|``
    (the trellis WhisperX and the torchaudio tutorial use, with the separator as a second way to say "no letter"), or
    None when the frames cannot hold the tokens. Tokens never include ``|``: on a frame the model is sure is a word
    boundary the blank can be far below every letter (-15 on the reviewed take), so a trellis that may only stay on a
    blank parks letters there (a filler's, then the next word's first: "uh" got 40 ms, "that" 680 ms)."""
    T, n = logp.shape[0], len(tokens)
    if n == 0:
        return []
    if T < n:
        return None
    tk = np.asarray(tokens)
    tr = np.full((T + 1, n + 1), -np.inf)
    tr[0, 0] = 0.0
    adv = np.zeros((T + 1, n + 1), dtype=bool)
    rest = np.maximum(logp[:, blank], logp[:, SEP]) if blank == BLANK else logp[:, blank]
    for t in range(T):
        stay = tr[t] + rest[t]
        move = np.full(n + 1, -np.inf)
        move[1:] = tr[t, :-1] + logp[t, tk]
        better = move > stay
        tr[t + 1] = np.where(better, move, stay)
        adv[t + 1] = better
    if not np.isfinite(tr[T, n]):
        return None
    frames = [0] * n
    j = n
    for t in range(T, 0, -1):
        if j > 0 and adv[t, j]:
            frames[j - 1] = t - 1
            j -= 1
        if j == 0:
            break
    return frames if j == 0 else None


def _is_filler(word: str) -> bool:
    from .trims import is_filler  # noqa: PLC0415 - the filler lexicon lives with the trims

    return is_filler(word, "en")


def chunk_ok(logp: np.ndarray, frames: list[int], tokens: list[int], keep: list[bool] | None = None) -> bool:
    """Whether a forced path is believable: see the module docstring (``MIN_MEAN_LOGP``, ``MIN_SURE``). ``keep``:
    which tokens count (fillers' letters do not: the model never learnt them); all when none would."""
    if not tokens:
        return False
    v = logp[np.asarray(frames), np.asarray(tokens)]
    if keep is not None and any(keep):
        v = v[np.asarray(keep, dtype=bool)]
    return float(v.mean()) >= MIN_MEAN_LOGP and float((v >= math.log(0.5)).mean()) >= MIN_SURE


def word_ok(vals: dict[int, list[float]], words: list[dict]) -> dict[int, bool]:
    """Whether each word of an aligned chunk keeps its aligned times: its local window (``word_scores``) at least
    ``MIN_WORD_LOGP``, and, for a non-filler word, its own letters at least ``MIN_OWN_LOGP`` (a lone wrong word among
    four right ones can lift its window over the bar; its own letters cannot)."""
    local = word_scores(vals, words)
    return {
        k: local[k] >= MIN_WORD_LOGP and (_is_filler(words[k]["w"]) or float(np.mean(v)) >= MIN_OWN_LOGP) for k, v in vals.items()
    }


def _force(logp: np.ndarray, words: list[dict], idx: list[int]) -> tuple[list[int], list[int], list[int]] | None:
    """The forced path of words ``idx`` (in order) over ``logp``: (frames, tokens, owner word per token), or None."""
    toks, owner = [], []
    for k in idx:
        for t in tokens_of(words[k]["w"]):
            toks.append(t)
            owner.append(k)
    frames = ctc_align(logp, toks) if len(logp) else None
    return None if frames is None else (frames, toks, owner)


def _path_ok(logp: np.ndarray, words: list[dict], path: tuple[list[int], list[int], list[int]]) -> dict[int, bool] | None:
    """``word_ok`` per word of a forced path, or None when the path fails ``chunk_ok``."""
    frames, toks, owner = path
    if not chunk_ok(logp, frames, toks, [not _is_filler(words[k]["w"]) for k in owner]):
        return None
    vals: dict[int, list[float]] = {}
    for k, fr, t in zip(owner, frames, toks):
        vals.setdefault(k, []).append(float(logp[fr, t]))
    return word_ok(vals, words)


def _loose(letter: np.ndarray, frames: list[int], lo: int = 0, hi: int | None = None) -> int:
    """Frames in ``[lo, hi)`` whose best guess is a letter that no token of the path sits on (``frames``: the
    path's frames that explain a letter; a filler's do not, the model never learnt fillers)."""
    on = np.zeros(len(letter), dtype=bool)
    on[np.asarray(frames, dtype=int)] = True
    return int((letter & ~on)[lo:hi].sum())


def _unheard(
    logp: np.ndarray,
    words: list[dict],
    idx: list[int],
    ok: dict[int, bool],
    frame0: int = 0,
    energy: np.ndarray | None = None,
    noise_floor: float = 0.0,
) -> list[int]:
    """Words of ``idx`` the audio does not hold: for each run of words that fail ``word_ok`` (in order), the fewest
    consecutive words of it (at most ``MAX_UNHEARD``; the better chunk score on a tie) without which every other word
    of the run aligns, and no frame whose best guess is a letter is left without a token (``_loose``, at most
    ``MAX_GAP_LETTERS``), and whose own recogniser interval has no letter emission even below argmax: a misheard or
    low-SNR word leaves independent speech evidence, even one letter; an added one leaves nothing. ``frame0`` is the
    first global CTC frame in ``logp``; optional ``energy`` is per-frame RMS for the same local window."""
    letter = logp.argmax(axis=1) > 4  # a letter (or ') is the frame's best guess: not blank, <s>, </s>, <unk> or |
    runs, cur = [], []
    for k in idx:
        if not ok.get(k, True) and tokens_of(words[k]["w"]):
            cur.append(k)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)

    def spoken(path: tuple[list[int], list[int], list[int]]) -> list[int]:  # frames of the path's non-filler letters
        return [f for f, o in zip(path[0], path[2]) if not _is_filler(words[o]["w"])]

    full = _force(logp, words, idx)
    base = _loose(letter, spoken(full)) if full else 0
    for run in runs:
        best = None
        for n in range(1, min(MAX_UNHEARD, len(run)) + 1):
            for a in reversed(range(len(run) - n + 1)):  # on a tie the later words go (the recogniser's repeat)
                gone = set(run[a : a + n])
                if any(_is_filler(words[k]["w"]) for k in gone):
                    continue  # the model never learnt fillers: no letters for one proves nothing (never dropped)
                emitted = False
                for k in gone:
                    lo = max(0, math.floor(float(words[k]["t0"]) / (HOP / RATE)) - frame0)
                    hi = min(len(logp), math.ceil(float(words[k]["t1"]) / (HOP / RATE)) - frame0)
                    if hi > lo and float(np.exp(logp[lo:hi, 5:]).sum(axis=1).max()) > MAX_UNHEARD_LETTER_P:
                        emitted = True
                        break
                    if energy is not None and hi > lo:
                        quiet = noise_floor * MAX_UNHEARD_ENERGY_RATIO + ENERGY_EPS
                        if float(energy[lo:hi].max()) > quiet:
                            emitted = True
                            break
                if emitted:
                    continue  # blank/noise may win argmax throughout low-SNR speech; letter mass or audio energy counts
                rest = [k for k in idx if k not in gone]
                path = _force(logp, words, rest)
                okd = _path_ok(logp, words, path) if path else None
                # every word that aligned still does, and each other word of the run now aligns surely (most of its
                # letters at p >= 0.5: a misheard word must not pass by borrowing its neighbours' letters)
                if okd is None or not all(okd.get(k, False) for k in rest if ok.get(k, True) or k in run):
                    continue
                frames, toks, owner = path
                sure: dict[int, list[bool]] = {}
                for f, t, o in zip(frames, toks, owner):
                    sure.setdefault(o, []).append(bool(logp[f, t] >= math.log(0.5)))
                if any(np.mean(sure[k]) < MIN_SURE for k in run if k not in gone and k in sure and not _is_filler(words[k]["w"])):
                    continue
                # no letter left unexplained: none more in the chunk than the full path leaves (a forced path can
                # stretch a neighbour, or a filler, over a dropped word's letters, so the frames between the
                # neighbours alone prove nothing), and none from the word before the gap to the word after it
                said = spoken(path)
                if _loose(letter, said) > base + MAX_GAP_LETTERS:
                    continue
                spoke = [o for o in owner if not _is_filler(words[o]["w"])]  # the spoken words around the gap
                prev = max((o for o in spoke if o < min(gone)), default=None)
                nxt = min((o for o in spoke if o > max(gone)), default=None)
                lo = min(f for f, o in zip(frames, owner) if o == prev) if prev is not None else 0
                hi = max(f for f, o in zip(frames, owner) if o == nxt) + 1 if nxt is not None else len(logp)
                if _loose(letter, said, lo, hi) > MAX_GAP_LETTERS:
                    continue
                score = float(np.mean([logp[f, t] for f, t in zip(frames, toks)]))
                if best is None or score > best[0]:
                    best = (score, sorted(gone))
            if best:
                return best[1]
    return []


def _letter_runs(logp: np.ndarray) -> list[tuple[int, int, int, int]]:
    """What the letter model hears by itself: ``(first frame, last frame, letter, group)`` per letter. A letter held for
    some frames is one letter; the word separator starts a new ``group``."""
    out: list[tuple[int, int, int, int]] = []
    group = 0
    for f, k in enumerate(logp.argmax(axis=1).tolist()):
        if k == SEP:
            group += 1
        elif k > SEP and out and out[-1][1] == f - 1 and out[-1][2] == k:
            out[-1] = (out[-1][0], f, k, group)
        elif k > SEP:
            out.append((f, f, k, group))
    return out


def _check_fillers(words: list[dict], logp: np.ndarray) -> None:
    """A forced "um" can sit on a whole word. Read the letters without forcing them, including the onset
    just outside the mark but never a neighbouring word. An "uh" often gives no letters, a vowel or "are"."""
    step = HOP / RATE
    for i, w in enumerate(words):
        if not _is_filler(w["w"]):
            continue
        prev = round(words[i - 1]["t1"] / step) if i else 0
        nxt = round(words[i + 1]["t0"] / step) if i + 1 < len(words) else len(logp)
        a = max(prev, round((w["t0"] - FILLER_EDGE_S) / step))
        b = min(nxt, round((w["t1"] + FILLER_EDGE_S) / step))
        # Ignore a held letter only at the previous word's boundary. An S can start before our window.
        start = a - 1 if a and a == prev else a
        runs = [r for r in _letter_runs(logp[start:b]) if start + r[0] >= a]
        if not runs:
            continue
        letters = "".join(VOCAB[k] for _, _, k, _ in runs)
        # The model can spell a hesitation "are" or "our". An ambiguous vowel running straight into
        # the next word without a separator could be part of the phrase, as in "a new one".
        after = start + runs[-1][1] + 1
        separate = b < nxt or i + 1 == len(words) or SEP in logp[after:b].argmax(axis=1)
        vowel = separate and (re.fullmatch(r"[AEU]+", letters) or letters in {"AR", "ARE", "OUR"})
        if runs[0][3] != runs[-1][3] or not (_is_filler(letters) or vowel):
            w["word_under_filler"] = True


@functools.lru_cache(maxsize=1)
def _bands() -> np.ndarray:
    """24 triangular filters from 80 Hz to 7.6 kHz, evenly spaced as the ear hears, over a 1024-point spectrum."""
    mel = lambda f: 2595 * np.log10(1 + np.asarray(f) / 700)  # noqa: E731
    at, edge = mel(np.fft.rfftfreq(1024, 1 / RATE)), np.linspace(mel(80), mel(7600), 26)
    up, down = ((at - a) / (edge[1] - edge[0]) for a in (edge[:-2, None], edge[1:-1, None]))
    return np.clip(np.minimum(up, 1 - down), 0, None)


def _timbre(samples: np.ndarray) -> np.ndarray:
    """The sound of every frame: its level per band in dB against the frame's own mean, so loudness is left out."""
    n = len(samples) // HOP
    rows = np.asarray(samples[: n * HOP], dtype=np.float64).reshape(n, HOP)  # no overlap: the next sound stays out
    db = 10 * np.log10(np.abs(np.fft.rfft(rows * np.hanning(HOP), 1024)) ** 2 @ _bands().T + ENERGY_EPS)
    db = np.maximum(db, db.max(axis=1, keepdims=True) - 40)
    return db - db.mean(axis=1, keepdims=True)


def _held(timbre: np.ndarray, voiced: np.ndarray, start: int) -> int:
    """The frame after the last one that still sounds like ``start``, without a silence between. A letter is found where
    its sound sets in, so the two frames after it are asked too, if they sound like it themselves: else they are the
    next sound."""
    best = start + 1
    for a in range(start, min(start + 3, len(timbre))):
        away = (np.sqrt(((timbre[a:] - timbre[a]) ** 2).mean(axis=1)) > HELD_DB) | ~voiced[a : len(timbre)]
        if not voiced[start : a + 1].all() or a >= best:
            break
        best = max(best, a + (int(np.argmax(away)) if away.any() else len(away)))
    return best


def _held_until(samples: np.ndarray, voiced: np.ndarray, f: int) -> int:
    """The frame at which the sound of frame ``f`` ends (`_held`). The frames it is measured in begin where the sound sets
    in, not at a fixed edge: a frame that is half silence sounds like nothing after it."""
    blocks = np.asarray(samples[f * HOP : (f + 2) * HOP], dtype=np.float64)
    blocks = np.sqrt((blocks[: len(blocks) // ONSET * ONSET].reshape(-1, ONSET) ** 2).mean(axis=1))
    on = int(np.argmax(blocks >= 0.25 * blocks.max())) * ONSET if len(blocks) else 0
    timbre = _timbre(samples[f * HOP + on :])
    at = f + (np.arange(len(timbre)) * HOP + on + HOP // 2) // HOP
    return round(f + on / HOP + _held(timbre, voiced[np.minimum(at, len(voiced) - 1)], 0)) if len(timbre) else f + 1


def _room(words: list[dict], prev: int, gone: list[int], voiced: np.ndarray, samples: np.ndarray | None, guess: bool) -> float:
    """The voiced seconds that could hold the broken-off words ``gone``: ``voiced`` and ``samples`` from the last letter of
    the word ``prev`` up to the first letter after them. The sound of that last letter does not count for as long as it
    is held ("aaa fifth"), nor, with ``guess`` (a short word stands between them that was not heard surely), what that
    word is held for beyond ``SLACK_WORD_S``. A fragment that starts with the letter the word before ends in ("a a-")
    could be that very sound, so there all of it counts."""
    count = float(voiced[1:].sum())
    first = tokens_of(words[gone[0]]["w"])[:1]
    if samples is not None and len(samples) >= 2 * HOP:
        alike = lambda k: tokens_of(words[k]["w"])[-1:] == first  # noqa: E731
        own = 1 if alike(prev) else _held_until(samples, voiced, 0)
        n = min(len(voiced), len(samples) // HOP)
        count -= float(voiced[1:own].sum())
        if guess and not alike(gone[0] - 1):
            tail = next((f for f in range(1, n) if not voiced[f]), n)  # the last sound of ``prev`` up to a silence
            own = max(own, tail) if tail <= TAIL_FRAMES else own
            f = next((f for f in range(own, n) if voiced[f]), n)
            held = _held_until(samples, voiced, f) - f if f < n else 0  # what sounds first is that word
            count -= max(0.0, held - SLACK_WORD_S * RATE / HOP)
    return count * HOP / RATE


def _not_said(
    logp: np.ndarray,
    words: list[dict],
    idx: list[int],
    gone: list[int],
    voiced: np.ndarray,
    samples: np.ndarray | None = None,
) -> bool:
    """Whether the words ``gone`` (one or more broken-off words side by side, "fi-") are in the text but not in the sound
    (#1064). A recogniser that was asked for every "uh" also writes stumbles nobody made. Two witnesses must agree:

    - the letter model: without them every word around still finds its letters and no letter it hears is left over, in
      those words or as a word of its own between them;
    - the sound: the voiced time between the letters of the words before and after is too short for one more start of a
      word (``FRAGMENT_ROOM_S``), what the word before is held for left out (`_room`). A mumbled start that gave no
      letters still took its time, so it stays."""
    rest = [k for k in idx if k not in gone]
    without, full = _force(logp, words, rest), _force(logp, words, idx)
    if without is None or full is None or (ok := _path_ok(logp, words, without)) is None:
        return False
    at: dict[int, list[int]] = {}
    sure: dict[int, list[bool]] = {}
    for f, t, o in zip(*without):
        at.setdefault(o, []).append(f)
        sure.setdefault(o, []).append(bool(logp[f, t] >= math.log(0.5)))
    said = [k for k in at if not _is_filler(words[k]["w"])]
    before, after = [k for k in said if k < gone[0]], [k for k in said if k > gone[-1]]
    if (after and (not ok[after[0]] or np.mean(sure[after[0]]) < MIN_SURE)) or not (before or after):
        return False
    placed = lambda k: ok[k] and np.mean(sure[k]) >= 0.5  # noqa: E731
    room = FRAGMENT_ROOM_S
    if guess := bool(before and not placed(before[-1])):  # an "a" said as "uh": measure from the word before it
        before, room = before[:-1], room + SLACK_WORD_S
        if not before or not placed(before[-1]):
            return False
    lo = at[before[-1]][-1] if before else -1
    hi = at[after[0]][0] if after else len(logp)
    if before:
        between = _room(
            words, before[-1], gone, voiced[lo:hi], samples[lo * HOP : hi * HOP] if samples is not None else None, guess
        )
    else:
        between = float(voiced[:hi].sum()) * HOP / RATE
    if between >= room:
        return False
    runs = _letter_runs(logp)

    def left_over(path: tuple[list[int], list[int], list[int]]) -> list[tuple[int, int, int, int]]:
        on = {(f, t) for f, t, o in zip(*path) if not _is_filler(words[o]["w"])}
        return [run for run in runs if not any((f, run[2]) in on for f in range(run[0], run[1] + 1))]

    now = left_over(without)
    if len(now) > len(left_over(full)):
        return False
    # a group of letters that is neither word's own is a word nobody wrote down, also where a neighbour's letter was drawn
    # to it: look from the word before the one before to the word after the one after
    own: set[int] = set()
    for k in [*before[-2:], *after[:2]]:
        in_group = Counter(run[3] for f in at[k] for run in runs if run[0] <= f <= run[1])
        own |= {g for g, _n in in_group.most_common(1)}
    first = at[before[-2]][-1] if len(before) > 1 else -1
    last = at[after[1]][0] if len(after) > 1 else len(logp)
    return not any(first < run[0] and run[1] < last and run[3] not in own for run in now)


def _fragment(words: list[dict], k: int) -> bool:
    """Whether word ``k`` is written as broken off ("fi-") and is no whole word: a short everyday word before a hyphen
    ("of- big") was said, unless the word that follows begins with it ("in- into")."""
    word, toks = str(words[k]["w"]), tokens_of(words[k]["w"])
    if not BROKEN.fullmatch(word) or not toks:
        return False
    if not is_function(re.sub(r"[^\w']", "", word)):
        return True
    after = tokens_of(words[k + 1]["w"]) if k + 1 < len(words) else []
    return len(after) > len(toks) and after[: len(toks)] == toks


def _never_said(
    logp: np.ndarray, words: list[dict], idx: list[int], voiced: np.ndarray, samples: np.ndarray | None = None
) -> list[int]:
    """The broken-off words of ``idx`` that nobody said (`_not_said`): neighbours are judged together first, then alone."""
    runs: list[list[int]] = []
    for k in idx:
        if _fragment(words, k):
            if runs and runs[-1][-1] == k - 1:
                runs[-1].append(k)
            else:
                runs.append([k])
    out: list[int] = []
    for run in runs:
        for gone in [run, *([k] for k in run if len(run) > 1)]:
            if _not_said(logp, words, [k for k in idx if k not in out], gone, voiced, samples):
                out += gone
                break
    return out


def _normalize_unheard_anchors(out: list[dict], done: list[bool], fixed: list[bool]) -> None:
    """Put unheard anchors in output order before any other word is placed.

    Each anchor keeps at least the part of its original interval not protected by an earlier anchor. If it must move
    forward to clear an earlier anchor and the ordinary words between them, that marginal duration moves with it;
    thus the union of protected time never gets shorter. An anchor wholly covered by earlier anchors keeps a minimal
    positive interval at the end.
    """
    covered: list[tuple[float, float]] = []  # disjoint union of the original anchors seen so far
    prev_k = -1
    prev_t1 = 0.0
    for k, is_fixed in enumerate(fixed):
        if not is_fixed:
            continue
        original_t0 = float(out[k]["asr_t0"])
        original_t1 = max(original_t0, float(out[k]["asr_t1"]))
        overlap = sum(max(0.0, min(original_t1, b) - max(original_t0, a)) for a, b in covered)
        marginal = max(0.0, original_t1 - original_t0 - overlap)

        merged: list[tuple[float, float]] = []
        for a, b in sorted([*covered, (original_t0, original_t1)]):
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))
            else:
                merged.append((a, b))
        covered = merged

        between = k if prev_k < 0 else k - prev_k - 1
        t0 = max(original_t0, prev_t1 + between * MIN_ROOM_S)
        t1 = max(original_t1, t0 + max(marginal, MIN_ANCHOR_S))
        out[k]["t0"], out[k]["t1"] = t0, t1
        done[k] = out[k]["aligned"] = False
        prev_k, prev_t1 = k, t1


def _place_unaligned(out: list[dict], done: list[bool]) -> None:
    """Every run of words that did not align (failed chunk, low local score, no letters) sits between the aligned
    words around it, so the words keep the recogniser's order, never overlap an aligned word and never end before
    they start. Each keeps its recogniser timing in that room (``_fit``: ``placed`` says how); with less than
    ``MIN_ROOM_S`` a word, the aligned words around the run give up their places (they join the run) until there is
    room. Unheard words are normalized first as ordered fixed anchors, with
    room for every ordinary word between them and without shortening their protected union. Aligned words that
    conflict with those intervals give up their places."""
    n = len(out)
    letters = [bool(tokens_of(w["w"])) for w in out]
    had = list(done)
    fixed = [bool(w.get("unheard")) for w in out]
    _normalize_unheard_anchors(out, done, fixed)

    next_fixed_t0 = None
    next_fixed = [None] * n
    for k in range(n - 1, -1, -1):
        if fixed[k]:
            next_fixed_t0 = out[k]["t0"]
        else:
            next_fixed[k] = next_fixed_t0
    prev_fixed_t1 = None
    for k in range(n):
        if fixed[k]:
            prev_fixed_t1 = out[k]["t1"]
        elif done[k] and (
            (prev_fixed_t1 is not None and out[k]["t0"] < prev_fixed_t1)
            or (next_fixed[k] is not None and out[k]["t1"] > next_fixed[k])
        ):
            done[k] = out[k]["aligned"] = False
            out[k]["t0"], out[k]["t1"] = out[k]["asr_t0"], out[k]["asr_t1"]

    def settled(k: int) -> bool:
        return done[k] or fixed[k]

    k = 0
    while k < n:
        if settled(k):
            k += 1
            continue
        a = k
        b = k
        while b + 1 < n and not settled(b + 1):
            b += 1
        while True:
            lo = out[a - 1]["t1"] if a > 0 else 0.0
            hi = out[b + 1]["t0"] if b + 1 < n else max([lo] + [out[j]["asr_t1"] for j in range(a, b + 1)])
            need = MIN_ROOM_S * (b - a + 1)
            if b + 1 >= n:
                hi = max(hi, lo + need)
            if hi - lo >= need - 1e-9 or (a == 0 and b + 1 >= n):
                break
            grew = False
            if a > 0 and not fixed[a - 1]:  # no room: the aligned words around the run join it
                a -= 1
                done[a] = out[a]["aligned"] = False
                while a > 0 and not settled(a - 1):
                    a -= 1
                grew = True
            if b + 1 < n and not fixed[b + 1]:
                b += 1
                done[b] = out[b]["aligned"] = False
                while b + 1 < n and not settled(b + 1):
                    b += 1
                grew = True
            if not grew:
                break  # fixed recogniser intervals are never moved, even when they leave no room between them
        run = range(a, b + 1)
        placed, how = _fit(out, run, lo, hi, letters)
        for (t0, t1), j in zip(placed, run):
            out[j]["t0"], out[j]["t1"] = t0, t1
            if not letters[j]:  # a number between two words that aligned counts as aligned
                out[j]["aligned"] = 0 < j < n - 1 and had[j - 1] and had[j + 1] and done[j - 1] and done[j + 1]
            if not out[j]["aligned"]:
                out[j]["placed"] = (
                    how if how == "spread" or abs(t0 - out[j]["asr_t0"]) > 1e-6 or abs(t1 - out[j]["asr_t1"]) > 1e-6 else "asr"
                )
        k = b + 1


def _fit(out: list[dict], run: range, lo: float, hi: float, letters: list[bool]) -> tuple[list[tuple[float, float]], str]:
    """Times for an unaligned run between ``lo`` and ``hi``, from the recogniser's own: each word starts at its
    recogniser time or right after the word before it, whichever is later, and keeps its recogniser duration (at least
    ``MIN_ROOM_S`` for a word with letters); a run that then ends after ``hi`` is scaled into the room from its first
    start (from ``lo`` when even that does not fit). ``(times, how)``: how is ``shifted`` (some word moved) or
    ``spread``, the last resort when a word with letters would still get under ``MIN_ROOM_S / 2``: the room in equal
    parts, nothing of the recogniser's timing left (``quality`` counts it, qa gate ``align_coverage``)."""
    t, placed = lo, []
    for j in run:
        a0, a1 = float(out[j]["asr_t0"]), float(out[j]["asr_t1"])
        t0 = max(a0, t)
        t1 = t0 + max(a1 - a0, MIN_ROOM_S if letters[j] else 0.0)
        placed.append((t0, t1))
        t = t1
    if t > hi:  # even by one ULP: the last word would overlap the word that supplied hi
        start = placed[0][0] if hi - placed[0][0] >= MIN_ROOM_S * len(run) else lo
        f = (hi - start) / (t - start) if t > start else 0.0
        placed = [(start + (t0 - start) * f, start + (t1 - start) * f) for t0, t1 in placed]
        placed[-1] = (min(placed[-1][0], hi), hi)
    if any(t1 - t0 < MIN_ROOM_S / 2 for (t0, t1), j in zip(placed, run) if letters[j]):
        step = (hi - lo) / len(run)
        # Pin the run's outer boundaries: recomputing ``lo + step * len(run)`` can exceed ``hi`` by one ULP, making the
        # last ordinary word overlap the fixed anchor that supplied ``hi``.
        edges = [lo, *(lo + step * i for i in range(1, len(run))), hi]
        return list(zip(edges, edges[1:])), "spread"
    return placed, "shifted"


def quality(words: list[dict]) -> dict:
    """How well a transcript's words were aligned (``work/words.json``; qa gate ``align_coverage``): ``coverage``,
    the share of words with letters (unheard candidates aside) that aligned; ``unaligned_s``, the seconds those that
    did not cover (they keep recogniser times); ``spread_s``, the seconds of runs placed in equal parts with no timing
    at all (``placed: spread``). Words written before ``placed`` existed: a run of three or more unaligned words of one
    length, end to end, is such a spread."""
    spoken = [w for w in words if tokens_of(str(w["w"])) and not w.get("unheard")]
    aligned = sum(bool(w.get("aligned")) for w in spoken)
    unaligned_s = sum(max(0.0, float(w["t1"]) - float(w["t0"])) for w in spoken if not w.get("aligned"))
    if any("placed" in w for w in words):
        spread_s = sum(float(w["t1"]) - float(w["t0"]) for w in words if w.get("placed") == "spread")
    else:
        spread_s, run = 0.0, []
        for w in [*words, None]:
            d = None if w is None or w.get("aligned") or w.get("unheard") else float(w["t1"]) - float(w["t0"])
            if run and (d is None or abs(d - run[0][1]) > 1e-3 or abs(float(w["t0"]) - run[-1][0]) > 1e-3):
                if len(run) >= 3:
                    spread_s += sum(x[1] for x in run)
                run = []
            if d is not None:
                run.append((float(w["t1"]), d))
    return {
        "words": len(spoken),
        "aligned": aligned,
        "coverage": round(aligned / len(spoken), 4) if spoken else 1.0,
        "unaligned_s": round(float(unaligned_s), 3),
        "spread_s": round(float(spread_s), 3),
    }


def _spread_fillers(out: list[dict], done: list[bool]) -> None:
    """An aligned filler's spikes say nothing about where its sound is (the model never learnt fillers; the path
    squeezes their letters against a neighbour). What alignment does show is that it lies between the aligned words
    around it (a run of fillers: each gets the run's gap). The gap goes to ``gap_t0``/``gap_t1``: ``t0``/``t1``
    stay the letters' times, so a filler the cut keeps does not cover the pause around it (pause tightening, captions
    and loudness see the pause); only ``rushes.trims`` reads the gap, to find the sound of a filler it removes."""
    k = 0
    while k < len(out):
        if not (done[k] and _is_filler(out[k]["w"])):
            k += 1
            continue
        j = k
        while j + 1 < len(out) and done[j + 1] and _is_filler(out[j + 1]["w"]):
            j += 1
        if k > 0 and j + 1 < len(out) and done[k - 1] and done[j + 1]:
            lo, hi = out[k - 1]["t1"], out[j + 1]["t0"]
            n = j - k + 1
            if hi > lo:
                for i in range(n):  # each: the whole gap (which part is whose sound, nothing says)
                    out[k + i]["gap_t0"], out[k + i]["gap_t1"] = round(lo, 3), round(hi, 3)
        k = j + 1


def word_scores(vals: dict[int, list[float]], words: list[dict]) -> dict[int, float]:
    """Each aligned word's local score: the mean letter log-probability over the non-filler words within
    ``WORD_WINDOW`` of it (itself included). A filler is scored by the window around its place, never by itself."""
    nf = [k for k in sorted(vals) if not _is_filler(words[k]["w"])]
    pos = {k: i for i, k in enumerate(nf)}
    out = {}
    for k in vals:
        i = pos.get(k)
        if i is None:  # a filler: the non-filler words around it
            i = next((j for j, q in enumerate(nf) if q > k), len(nf))
            win = nf[max(0, i - WORD_WINDOW) : i + WORD_WINDOW]
        else:
            win = nf[max(0, i - WORD_WINDOW) : i + WORD_WINDOW + 1]
        v = [x for q in win for x in vals[q]]
        out[k] = float(np.mean(v)) if v else 0.0
    return out


def onnx_emitter(
    model: Path, *, window_s: float = 20.0, context_s: float = 1.0, threads: int = 0, stop: Callable[[], bool] | None = None
) -> Emitter:
    """An emitter on onnxruntime (CPU): 20 s windows with 1 s of context each side, normalised over the whole take.
    ``stop``: asked before every window; the rest is then not wanted any more."""
    from .hardware import ort_session  # noqa: PLC0415

    sess = ort_session(Path(model), ["cpu"], threads=threads)
    name = sess.get_inputs()[0].name
    step, ctx = int(window_s * RATE) // HOP * HOP, int(context_s * RATE) // HOP * HOP

    def emit(x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        total = max(1, len(x) // HOP)
        out = np.zeros((total, len(VOCAB)))
        out[:, BLANK] = 0.0
        out[:, 1:] = -30.0
        mu, sd = float(x.mean()), float(x.std()) + 1e-7  # one normalisation for the whole take: windows agree
        for s in range(0, len(x), step):
            if stop is not None and stop():
                break
            a, b = max(0, s - ctx), min(len(x), s + step + ctx)
            seg = x[a:b]
            if len(seg) < 400:
                continue
            seg = (seg - mu) / sd
            lp = log_softmax(sess.run(None, {name: seg[None]})[0][0])
            f0, dst = (s - a) // HOP, s // HOP
            n = min(step // HOP, total - dst, len(lp) - f0)
            if n > 0:
                out[dst : dst + n] = lp[f0 : f0 + n]
        return out

    return emit


def _chunks(words: list[dict]) -> list[tuple[int, int]]:
    """Word index ranges [a, b) of at most CHUNK_S seconds, split at the longest pause in the last third."""
    out, a = [], 0
    while a < len(words):
        b = a + 1
        while b < len(words) and words[b]["t1"] - words[a]["t0"] <= CHUNK_S:
            b += 1
        if b < len(words):
            lo = a + max(1, (b - a) * 2 // 3)
            gaps = [(words[k]["t0"] - words[k - 1]["t1"], k) for k in range(lo, b)]
            if gaps:
                b = max(gaps)[1]
        out.append((a, b))
        a = b
    return out


def _commit_end(words: list[dict], a: int, b: int) -> int:
    """Where a chunk ``[a, b)`` that is not the last stops committing: its tail (the words starting within ``TAIL_S``
    of its last recogniser end, always its last word, never its first) is aligned again as the head of the next
    chunk. Placed at a chunk's end a word has nothing to its right to hold it: on a reviewed take "we are seeing the
    impacts" went onto the restart after it ("we're seeing those impacts"), the next chunk could not start before
    that, failed, and the take's last 16 s were placed by the recogniser."""
    end = words[b - 1]["t1"] - TAIL_S
    return next((k for k in range(a + 1, b) if words[k]["t0"] >= end), b - 1 if b - a > 1 else b)


def _split(words: list[dict], a: int, b: int) -> int:
    """Where a failed chunk ``[a, b)`` is cut in two to be tried again: the longest pause in its middle third, each
    half keeping at least ``MIN_SPLIT_WORDS``."""
    lo, hi = a + max(MIN_SPLIT_WORDS, (b - a) // 3), b - max(MIN_SPLIT_WORDS, (b - a) // 3)
    return max((words[k]["t0"] - words[k - 1]["t1"], -abs(k - (a + b) / 2), k) for k in range(lo, hi + 1))[2]


def align_words(
    samples: np.ndarray, words: list[dict], emit: Emitter, rate: int = RATE, *, check_fillers: bool = False
) -> tuple[list[dict], int]:
    """Words ``{w, t0, t1, ...}`` (recogniser times, in the recogniser's order) -> (aligned copies in the same order,
    number of words aligned). Every copy carries ``aligned`` (bool) and the recogniser's ``asr_t0``/``asr_t1``.
    Chunks that cannot be aligned or score too low (``chunk_ok``), and words whose local window scores too low
    (``word_scores``), keep the recogniser's timing between the aligned words around them (``_fit``); words without
    letters (numbers) sit between their neighbours (aligned when both are). The order is never changed."""
    if rate != RATE:
        raise ValueError(f"alignment needs {RATE} Hz audio, got {rate}")
    if not words:
        return [], 0
    logp = emit(samples)
    return _align_python(samples, words, logp, check_fillers)


def _energy(samples: np.ndarray, frames: int) -> tuple[np.ndarray, float]:
    """Per-frame RMS and the take's quiet floor, computed by the installed NumPy for both searches."""
    energy = np.zeros(frames, dtype=np.float64)
    n_energy = min(frames, len(samples) // HOP)
    if n_energy:
        energy[:n_energy] = np.sqrt(
            np.mean(np.asarray(samples[: n_energy * HOP], dtype=np.float64).reshape(n_energy, HOP) ** 2, axis=1)
        )
    noise_floor = float(np.percentile(energy[:n_energy], 10)) if n_energy else 0.0
    return energy, noise_floor


def _align_python(samples: np.ndarray, words: list[dict], logp: np.ndarray, check_fillers: bool) -> tuple[list[dict], int]:
    fs = HOP / RATE
    T = logp.shape[0]
    energy, noise_floor = _energy(samples, T)
    n_energy = min(T, len(samples) // HOP)
    loud = float(np.percentile(energy[:n_energy], 95)) if n_energy else 0.0
    voiced = energy > max(noise_floor * MAX_UNHEARD_ENERGY_RATIO + ENERGY_EPS, VOICED_SHARE * loud)
    never: set[int] = set()  # broken-off words nobody said: they hold no place in the sound
    out = [dict(w, asr_t0=w["t0"], asr_t1=w["t1"], aligned=False) for w in words]
    done = [False] * len(out)
    floor_f = 0  # no chunk searches before the last committed word it follows
    todo = list(_chunks(words))
    start = 0  # the first word not committed yet: a chunk aligns from here (the previous chunk's tail) to its end
    pending: dict[int, tuple[int, int]] = {}  # a chunk's tail as it aligned there: kept if the next chunk fails
    while todo:
        b = todo.pop(0)[1]
        a = start
        if a >= b:
            continue
        commit = b if not todo else _commit_end(words, a, b)
        f0 = max(floor_f, math.floor((words[a]["t0"] - MARGIN_S) / fs))
        f1 = min(T, math.ceil((words[b - 1]["t1"] + MARGIN_S) / fs))
        idx = [k for k in range(a, b) if not out[k].get("unheard")]
        path = _force(logp[f0:f1], words, idx) if f1 > f0 else None
        ok = _path_ok(logp[f0:f1], words, path) if path else None
        if ok is None:
            if b - a >= 2 * MIN_SPLIT_WORDS:  # a lost stretch: try each half on its own, so it loses only itself
                m = _split(words, a, b)
                todo[0:0] = [(a, m), (m, b)]
                continue
            for k in range(a, b):  # the previous chunk's tail keeps its places there
                if k in pending:
                    p0, p1 = pending.pop(k)
                    out[k]["t0"], out[k]["t1"] = round(p0 * fs, 3), round(p1 * fs, 3)
                    done[k] = out[k]["aligned"] = True
                    floor_f = max(floor_f, p1)
            # a failed chunk: the next one never searches before this one's recogniser end (less a little)
            floor_f = max(floor_f, min(T, math.floor((words[b - 1]["t1"] - FLOOR_BACK_S) / fs)))
            start = b
            continue
        if gone := [k for k in _never_said(logp[f0:f1], words, idx, voiced[f0:f1], samples[f0 * HOP : f1 * HOP]) if k < commit]:
            rest = [k for k in idx if k not in gone]
            fewer = _force(logp[f0:f1], words, rest)
            if fewer and (still := _path_ok(logp[f0:f1], words, fewer)) is not None:
                never.update(gone)
                idx, path, ok = rest, fewer, still
        while not all(ok.values()):  # words the recogniser added (the audio holds none of their letters): drop, again
            gone = _unheard(logp[f0:f1], words, idx, ok, f0, energy[f0:f1], noise_floor)
            if not gone or max(gone) >= commit:  # the tail is judged again with the next chunk's words after it
                break
            for k in gone:
                out[k]["unheard"] = True
                done[k] = out[k]["aligned"] = False
                out[k]["t0"], out[k]["t1"] = out[k]["asr_t0"], out[k]["asr_t1"]
            idx = [k for k in idx if k not in gone]
            path = _force(logp[f0:f1], words, idx)
            ok = _path_ok(logp[f0:f1], words, path)  # _unheard checked this path passes
        frames, toks, owner = path
        spans: dict[int, list[int]] = {}
        for k, fr in zip(owner, frames):
            spans.setdefault(k, []).append(f0 + fr)
        # Places kept from an older path are valid only beside the path that made them. A word this path does not
        # hold (dropped as unheard, or beyond this chunk's end) lost its place to its neighbours: keeping it would
        # put it on frames another word now owns.
        for k in [k for k in pending if k not in spans]:
            del pending[k]
        for k, fr in spans.items():
            pending.pop(k, None)
            if not ok[k]:  # this word's neighbourhood does not hold its letters: recogniser times, placed below
                continue
            if k >= commit:
                pending[k] = (fr[0], fr[-1] + 1)
                continue
            out[k]["t0"], out[k]["t1"] = round(fr[0] * fs, 3), round((fr[-1] + 1) * fs, 3)
            done[k] = out[k]["aligned"] = True
            floor_f = max(floor_f, fr[-1] + 1)
        start = commit
    return _finish_alignment(out, done, never, logp, check_fillers)


def _finish_alignment(
    out: list[dict], done: list[bool], never: set[int], logp: np.ndarray, check_fillers: bool
) -> tuple[list[dict], int]:
    """Fit recogniser times around the search result and check the sound underneath fillers."""
    stay = [k for k in range(len(out)) if k not in never]
    heard, settled = [out[k] for k in stay], [done[k] for k in stay]
    _place_unaligned(heard, settled)
    _spread_fillers(heard, settled)
    if check_fillers:
        _check_fillers(heard, logp)
    for k in sorted(never, reverse=True):  # between its neighbours, taking no time from them
        lo = next((out[j]["t1"] for j in range(k - 1, -1, -1) if j not in never), 0.0)
        # against the word it was the start of: a sentence that opens with it does not begin in the pause before
        hi = out[k + 1]["t0"] if k + 1 < len(out) else lo + MIN_ROOM_S
        out[k].update(unheard=True, aligned=False, t0=max(lo, hi - MIN_ROOM_S), t1=max(lo, hi))
    return out, sum(settled)
