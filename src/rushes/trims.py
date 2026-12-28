"""Word-level trims: fillers, immediate repeats and false starts found in the transcript, removed inside sentences.

Rules first, deterministic. ``detect`` finds candidates in the word list, ``annotate`` gives each a stable anchor and
decision id and applies the profile and the edits file's vetoes, ``refine`` places the cut points in the quiet between
words (from an energy envelope, not from the transcript's times, which mark letter onsets), and ``apply`` subtracts the
removed spans from the cut's pieces while keeping every kept piece at least ``min_piece`` long.

Every candidate is a review decision (``work/trims.json``): its anchor is take time in integer milliseconds of the words
it removes (``trim:<rush>:<ms0>-<ms1>``), which is also the review pack's key for it (``rushes review-pack``,
``trim:<at least 10 hex digits of sha256(canonical JSON [rush, ms0, ms1])>``). Either the anchor or the pack id in
``edits.json`` ``keep_trims`` keeps the words.
"""

from __future__ import annotations

import math
import re
from collections.abc import Set
from functools import partial

import numpy as np

from . import edges
from .decision_id import decision_key, digest, ms

KINDS = ("filler", "repeat", "false_start")
ALIGN_LANGS = ("en",)  # languages the word aligner (rushes.align) has a model for: trims are cut only on aligned times
# ctx.model_notices entry: this run already said why word-level trims stay in (transcribe, so cut does not repeat it)
UNALIGNED_TOLD = "notice:word-trims-unaligned"

# Pure filler sounds per language, letters collapsed ("ummm" -> "um"). Words with meaning ("like", "you know",
# "basically") are not here: a profile adds them with cut.filler_words when a speaker leans on them.
_LEX = {
    "en": {"uh", "um", "uhm", "er", "erm", "ah", "eh", "hm", "m", "mhm", "uhuh"},
    "de": {"äh", "ähm", "öh", "öhm", "ehm", "hm", "m", "eh"},
    "fr": {"euh", "heu", "hum", "hm", "m", "eh"},
    "es": {"eh", "em", "ehm", "hm", "m", "mm"},
    "it": {"eh", "ehm", "em", "hm", "m"},
    "pt": {"hum", "ahn", "hã", "eh", "hm", "m"},
    "nl": {"eh", "ehm", "uh", "uhm", "hm", "m"},
    "sv": {"eh", "ehm", "uh", "uhm", "öh", "öhm", "hm", "m"},  # "er" is a word
}
# Grammatical doubles that are not stutters ("what it is is", "I had had enough").
_DOUBLES = {
    "en": set(
        """had that is very really so no yes bye ha now many far long well much more never ever way big right yeah okay ok
        please wait""".split()
    )
}
# English function words: shared ones are no evidence of a restart, and one after "so so" makes the double a stutter.
# (Kept here, not imported from rushes.phrases, so the cut stage's code fingerprint stays its own.)
FUNCTION_WORDS = frozenset(
    """a an the this that these those some any each every no all both other such
    i me my we us our you your he him his she her it its they them their one who what which when where how
    and or but nor so yet if then than because as of to in on at by for with from into about over after before
    is am are was were be been being have has had do does did will would shall should can could may might must not
    there here just very really also too""".split()
)
# Discourse markers whose double is a stutter when the sentence goes on with a function word ("and so so these are"),
# but a real word otherwise ("it was so-so", "so so good" is left alone).
_MARKER_DOUBLES = {"en": {"so", "well", "now"}}
# English contractions, expanded so a restart matches its abandoned run ("we are seeing ... we're seeing").
_CONTRACT = {"can't": ["can", "not"], "won't": ["will", "not"], "shan't": ["shall", "not"], "let's": ["let", "us"]}
_SUFFIX = (("n't", ["not"]), ("'re", ["are"]), ("'ve", ["have"]), ("'ll", ["will"]), ("'m", ["am"]), ("'d", ["would"]))
_S_IS = {"it", "that", "there", "what", "here", "he", "she", "who", "where", "how", "this", "everything", "nothing"}
_BREAK = re.compile(r"[,;:\-–—…]$|\.\.\.$")
_CUT_OFF = re.compile(r"\W*([^\W\d_]+)-[,.…]*")  # "New-": the recogniser's mark for a word the speaker broke off
# What the hyphen of a whole word looks like when the recogniser puts a space after it ("T- shirt", "Vor- und Nachteile").
# These hold in every language, whatever language the take is said to be in: a real word is worth more than a stumble.
_JOINERS = frozenset("and or to und oder bis bzw sowie en och eller og till til et ou".split())
_WHOLE_FRONTS = frozenset(  # prefixes, and first halves that stand before a hyphen
    """anti auto bi bio co contra counter cyber de dis e eco electro ex extra hyper infra inter intra macro mega meta micro
    mid mini mis mono multi neo non para per poly post pre pro pseudo quasi re retro self semi socio sub super tele trans tri
    ultra il im in ir un uni vice all cross ever far full half high ill light long low much near open part short so well
    mother father brother sister son daughter grand great left right north south east west
    ab an auf aus be bei durch ein ent er fort ge gegen haupt her hin hinter innen miss mit nach neben nicht ober quer
    rück selbst teil über um unter ver vor weg wieder zer zu zurück zwischen halb viel voll hoch
    après arrière avant demi mi sous sur grands petit petits belle beau
    ante casi entre sobre pré pós recém além aquém sotto sovra
    voor op af uit aan bij door mee na niet tegen toe
    för efter fram före icke mellan upp ut mot""".split()
)
# The first halves among them that are words themselves, and more of these: they stand before a hyphen even when an "uh" follows.
_FIRST_HALVES = frozenset(
    """self well high low long short light near open part full half great mother father brother sister son daughter north south east
    west left right old end house car play back front side top bottom home work time life year day night week world land sea
    sky space water air ice snow rain wind sun heat fire oil gas fuel power energy solar carbon cost price data user customer
    child kid family state city country book web net word line key touch hand foot eye face head heart body mind school
    computer machine software video audio photo battery large small big wide deep fast slow hard soft real good best better
    young free single double triple middle upper lower inner outer close hot cold wet dry clean dark bright rich poor
    haupt nord süd ost west groß klein lang kurz alt neu gut haus stadt land zeit arbeit""".split()
)
# What follows a piece that is no word alone when an "uh" comes between: "co- uh, founder", "Wi- uh, Fi".
_AFTER_UH = {
    front: frozenset(rest.split())
    for front, rest in {
        "co": "founder founders owner owners author authors worker workers pilot host", "anti": "war", "ex": "wife husband president",
        "e": "mail mails commerce book bike auto", "t": "shirt shirts", "x": "ray rays", "u": "bahn", "s": "bahn",
        "wi": "fi", "sci": "fi", "coca": "cola", "jean": "pierre paul", "anne": "marie", "rolls": "royce", "baden": "württemberg",
        "new": "york zealand jersey orleans mexico hampshire delhi england haven age wave",
    }.items()
}  # fmt: skip
# A word written apart before one that begins like it. Any other such piece is that word broken off ("t- team", "re- result").
# With a capital: only so written ("D- Day", but "one d- day").
_DOUBLED = {
    front: frozenset(rest.split())
    for front, rest in {
        "t": "test tests", "e": "economy edition editions", "d": "dimer dimers", "D": "day dur", "C": "class clamp clamps",
        "S": "series serie shape shaped", "H": "hour", "T": "träger", "no": "nonsense", "co": "counsel conspirator conspirators",
        "re": "record records recorded recording release releases released read reading render rendered",
        "pre": "press pregnancy premiere", "post": "postmodern",
    }.items()
}  # fmt: skip
# Without one of these a sentence can say the opposite. They hold in every language, like the lists above.
_NEGATIONS = frozenset(
    """not no never none nobody nothing nowhere neither nor without cannot hardly barely scarcely dont cant wont
    nicht nichts nie nimmer niemals niemand niemandem niemanden kaum keinerlei nirgendwo kein keine keinen keinem keiner keines nirgends ohne weder
    pas guère personne nul nulle jamais rien sans aucun aucune nunca jamás nada nadie sin tampoco ningún ninguno ninguna non mai niente nulla nessun nessuno nessuna né neanche nemmeno senza
    não nem ninguém nenhum nenhuma sem niet niets nooit geen zonder nergens niks inte ej icke aldrig ingen inget inga ingenting varken utan""".split()
)
# ... but in English these are half a word: "inte- interesting"
_ENGLISH_STARTS = frozenset("inte pas sin mai sem non nor nul".split())
_BEFORE_A_LETTER = frozenset("a an the my his her got get gets getting and or with of".split())  # "got an A- at school"
_UNITS = frozenset("h hr min sec s ms m km cm mm kg g mg l ml kb mb gb tb w kw kwh v hz khz mhz ghz mph kmh ft lb oz".split())
# Without the ones that are articles as well ("un", "een").
_NUMBER_WORDS = frozenset(
    """zero one two three four five six seven eight nine ten eleven twelve twenty thirty forty fifty sixty seventy eighty ninety
    hundred thousand first second third
    null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf zwanzig dreißig dreissig vierzig fünfzig sechzig
    siebzig achtzig neunzig hundert tausend
    deux trois quatre cinq sept huit neuf dix vingt trente quarante cinquante soixante cent mille
    dos tres cuatro cinco seis siete ocho nueve diez veinte treinta cuarenta cincuenta sesenta setenta ochenta noventa ciento
    due tre quattro cinque sei sette otto nove dieci venti trenta quaranta cinquanta sessanta settanta ottanta novanta cento
    dois três quatro sete oito nove dez vinte trinta quarenta cinquenta sessenta oitenta
    twee drie vijf zes zeven negen tien twintig dertig veertig vijftig zestig zeventig tachtig negentig honderd duizend
    två fyra fem sex sju åtta nio tio tjugo trettio fyrtio femtio sextio sjuttio åttio nittio hundra tusen""".split()
)
# Per language: articles, the small words a clause is made of, and the words a new sentence starts on. Only these say that a
# speaker began again; without them the words stay.
_ARTICLES = {
    "en": "a an the my your our his her its their",
    "de": "ein eine einen einem einer eines der die das den dem des",
    "fr": "un une le la les des du",
    "es": "un una el la los las",
    "it": "un una uno il lo la i gli le",
    "pt": "um uma o a os as",
    "nl": "een de het",
    "sv": "en ett den det",
}
_SMALL = {
    "de": "es er sie wir ich ihr ist sind war waren hat haben wird in im am an auf von vom zu zum zur mit für bei nur auch",
    "fr": "ce c il elle on nous vous ils elles est sont était a ont à au aux de en dans sur pour avec par",
    "es": "es son era fue está están ha han en de del a al con por para",
    "it": "è sono era ha hanno in di del della a al con per da nel",
    "pt": "é são era foi está em de do da no na ao com por para",
    "nl": "het hij zij ze we wij is zijn was waren heeft in op van naar met voor bij",
    "sv": "det är var har i på av till med för",
}
_STARTERS = {
    "en": "it he she we they you this that these those there here a an the so what",
    "de": "es er sie wir ich ihr das der die dies diese dieser dieses hier da ein eine so",
    "fr": "ce c il elle on nous vous ils elles le la les un une ici",
    "es": "es el la los las un una esto este esta aquí",
    "it": "è il lo la i gli le un una questo questa qui",
    "pt": "é o a os as um uma isso este esta aqui",
    "nl": "het hij zij ze we wij dit dat de een er hier",
    "sv": "det den han hon vi de detta här en ett",
}
# Beginnings that are a word, a name or a short form in none of these languages. A list of what is no word, not of the words:
# one that is missing here leaves a stumble in, one missing there would lose a word.
_JUDGED = frozenset("en de fr es it pt nl sv".split())
_PIECES = frozenset(
    """fi fo gu ku ly qu ry wi wy zy bü fü gü kü lü mü rü wü
    bl br ch cl cr fl fr gl kl kn kr pl sc sh shr sk sl sm sn sp spl spr squ st str sw th thr tr tw wh wr
    sch schl schm schn schr schw scr""".split()
)
_COMPOUND_LINKS = frozenset("to by in for and after".split())  # "day- to- day", "step- by- step"
_BROKEN_REACH = 4  # words after a broken-off one in which it has to be said whole
_AGAIN_REACH = 6  # the same when every word before it is said again as well
BREAK_PAUSE = 0.15  # s: a pause this long before a restart counts as a break
TAIL = 0.08  # s kept after a kept word's last letter onset (CTC spike), at least
HEAD = 0.03  # s kept before a kept word's first letter onset, at least
RELEASE_S = 0.2  # sound this soon after a kept word's last letter is its release (a decay, a stop's burst): kept


def norm(w: str) -> str:
    """Lower case, letters and apostrophes only."""
    return re.sub(r"[^\w']", "", w.lower()).strip("'")


def _collapse(s: str) -> str:
    return re.sub(r"(.)\1+", r"\1", s)


def tokens(w: str, lang: str = "en") -> list[str]:
    """A word's normalized tokens, English contractions expanded ("we're" -> ["we", "are"]); other languages: one token."""
    n = norm(w)
    if not n or (lang or "en").split("-")[0].lower() != "en" or "'" not in n:
        return [n] if n else []
    if n in _CONTRACT:
        return list(_CONTRACT[n])
    for suf, rest in _SUFFIX:
        if n.endswith(suf) and len(n) > len(suf):
            return [n[: -len(suf)], *rest]
    if n.endswith("'s") and n[:-2] in _S_IS:
        return [n[:-2], "is"]
    return [n]


def heard_by_both(found: list[dict], words: list[dict], approved: set[int]) -> None:
    """A broken-off start (``detect``) that reaches back over words the approved storyboard shows takes only the words
    after them: what is shown is said, and what is broken off after it still goes. ``restart_t0``: where it began before
    that, so an entry of ``keep_trims`` made for all of it still names it."""
    for t in found:
        shown = [k for k in range(t["w0"], t["w1"] + 1) if k in approved]
        if t.get("broken") and shown and shown[-1] < t["w1"]:
            t.update(_cand(words, t["reason"], shown[-1] + 1, t["w1"]), restart_t0=t["t0"])


def unseen(found: list[dict], words: list[dict], shown: set[int], lang: str, extra: list[str] | None) -> list[dict]:
    """``found`` (``detect`` with ``unsure``) without the broken-off starts that could be whole words, where the storyboard
    shows the word or a person brought its sentence back (``shown``)."""
    sure = broken_words(words, lang, extra or ())
    return [t for t in found if not t.get("broken") or t["w1"] in sure or t["w1"] not in shown]


def is_filler(word: str, lang: str = "en", extra: tuple[str, ...] | list[str] = ()) -> bool:
    n = norm(word)
    if not n:
        return False
    lex = _LEX.get((lang or "en").split("-")[0].lower(), _LEX["en"])
    return _collapse(n) in lex or n in {norm(x) for x in extra}


def detect(
    words: list[dict],
    lang: str = "en",
    *,
    fillers: bool = True,
    repeats: bool = True,
    false_starts: bool = True,
    extra_fillers: tuple[str, ...] | list[str] = (),
    include_lists: bool = False,
    max_fs_words: int = 5,
    max_restart_words: int = 8,
    sent_of: dict[int, int] | None = None,
    unsure: bool = False,
) -> list[dict]:
    """Candidates in word order: ``{reason, w0, w1, t0, t1, words}`` (word indices are positions in ``words``).

    A false start is a short abandoned run followed by a restart that repeats its first 1-3 words, and the run must end
    on a break (comma or dash, a pause of ``BREAK_PAUSE``, or a filler). With one restarted word the run is at most two
    words ("it's the, it's basically"). A repeat is the same word (or phrase) twice in a row ("the the"). A run of
    filler words is one candidate. Nothing crosses a sentence boundary when ``sent_of`` (word index -> sentence) is given.

    A restart needs no break when the evidence is in the words: an abandoned run of at most ``max_restart_words`` words,
    restarted with the same first 2 or more words (contractions expanded: "we are seeing" = "we're seeing"), whose content words
    come back just after the restart ("we are seeing the impacts of those, we're seeing those impacts"). Such a restart
    may cross a sentence end the speaker ran straight through (under ``BREAK_PAUSE`` between the words): there the
    recogniser's full stop is a guess, not a pause ("...impacts of those. We're seeing those impacts"). Parallel
    phrases with new content ("we're seeing heat waves, we're seeing floods") are not restarts. A discourse marker
    doubled before a function word ("and so so these are") is a repeat; "so-so" elsewhere is a word.

    Speech that repeats on purpose stays: emphasis of any length ("very, very, very"), "again and again and again", a
    list with different content ("we saw heat, we saw rain", reported only with ``include_lists``), and
    "the year before, and the year before that" (``_parallel``). A word the speaker broke off ("New- uh, Washington",
    "cli- climate") is a false start of its own, and so is a broken-off start with the words that led into it ("a fi- It's
    the fifth", ``broken_words``; ``broken`` is set on it). ``unsure``: also where the piece could be a whole word ("the car- It carries").
    """
    lng = (lang or "en").split("-")[0].lower()
    fil = [is_filler(w["w"], lang, extra_fillers) for w in words]
    content = [k for k in range(len(words)) if not fil[k]]
    nw = [norm(w["w"]) for w in words]
    same_sent = (lambda a, b: sent_of.get(a) == sent_of.get(b)) if sent_of else (lambda a, b: True)  # noqa: E731
    run_on = _run_on(words, sent_of)
    doubles = _DOUBLES.get(lng, set())
    found: list[dict] = []
    covered: set[int] = set()
    listed_until = 0  # report a parallel phrase once, even when shorter prefixes also match
    search = max(max_fs_words, max_restart_words) if include_lists else max_fs_words

    def brk(prev: int, nxt: int) -> bool:
        if _BREAK.search(words[prev]["w"]):
            return True
        if words[nxt]["t0"] - words[prev]["t1"] >= BREAK_PAUSE:
            return True
        return any(fil[k] for k in range(prev + 1, nxt))

    a = 0
    while a < len(content):
        best = None
        on = a + 1  # where the search goes on when nothing is found here
        for k in (3, 2, 1):
            for L in range(k, search + 1):
                j = a + L
                if j + k > len(content):
                    break
                ia, ij = content[a], content[j]
                if not same_sent(ia, content[j + k - 1]):
                    break
                if [nw[content[a + m]] for m in range(k)] != [nw[content[j + m]] for m in range(k)]:
                    continue
                if not all(nw[content[a + m]] for m in range(k)):
                    continue
                said = [nw[x] for x in content[a : j + k]]
                if len(set(said)) == 1 and (said[0] in doubles or re.fullmatch(r"\d", said[0])):
                    # the same word over and over: emphasis or digits read out, unless the words around it say otherwise
                    if L > 1 or not (
                        _marker_stutter(nw, content, j, lng, same_sent) or _auxiliary_stutter(words, content, j, lng, same_sent)
                    ):
                        continue
                if L == 2 and k == 1 and said[1] in _COMPOUND_LINKS and words[ia]["w"].endswith("-"):
                    continue  # "day- to- day"
                if L == k:  # the same word(s) twice in a row
                    if L > max_fs_words:
                        continue
                    if k == 2 and said[1] == "and" and j + k < len(content) and nw[content[j + k]] == said[0]:
                        on = j + k  # "again and again and again"
                        break
                    kind = "repeat"
                else:
                    if not brk(content[j - 1], ij):
                        continue
                    if _parallel(said[:L], nw[content[j + L]] if j + L < len(content) else ""):
                        continue
                    tail = content[a + k : j]
                    after = content[j + k : j + L + 2]
                    if _new_content(words, nw, tail, after, same_sent):
                        if include_lists and a >= listed_until:
                            found.append({**_cand(words, "false_start", ia, content[j - 1]), "why": "parallel_list"})
                            listed_until = j
                        break
                    if L > max_fs_words or (k == 1 and (L > 2 or (said[1] == "and" and said[0] not in FUNCTION_WORDS))):
                        continue
                    kind = "false_start"
                best = (kind, ia, content[j - 1], j)
                break
            if best or on > a + 1:
                break
        if best:
            kind, w0, w1, j = best
            if (kind == "repeat" and repeats) or (kind == "false_start" and false_starts):
                found.append(_cand(words, kind, w0, w1))
                covered.update(range(w0, w1 + 1))
            a = j  # go on from the restart
            continue
        a = on
    if false_starts:
        for w0, w1 in _broken_starts(words, nw, covered, same_sent, max_fs_words, lang, extra_fillers, unsure):
            found.append({**_cand(words, "false_start", w0, w1), "broken": True})
            covered.update(range(w0, w1 + 1))
        for w0, w1 in _restarts(words, nw, content, covered, lang, max_restart_words, run_on):
            original = w0
            w0 = _with_opener(w0, w1, nw, fil, covered, sent_of)
            candidate = _cand(words, "false_start", w0, w1)
            if w0 != original:
                candidate["restart_t0"] = float(words[original]["t0"])
            found.append(candidate)
            covered.update(range(w0, w1 + 1))
    if fillers:
        k = 0
        while k < len(words):
            if fil[k] and k not in covered:
                e = k
                while e + 1 < len(words) and fil[e + 1] and e + 1 not in covered and same_sent(k, e + 1):
                    e += 1
                found.append(_cand(words, "filler", k, e))
                k = e + 1
            else:
                k += 1
    found.sort(key=lambda t: t["w0"])
    return found


def _run_on(words: list[dict], sent_of: dict[int, int] | None):  # noqa: ANN202
    """``same(a, b)``: no sentence end the speaker paused at (``BREAK_PAUSE`` or more) lies between words ``a`` and
    ``b``. A sentence end with no pause is the recogniser's punctuation; only a content restart (``_restarts``) crosses
    it, never a single-word repeat or a break-marked false start."""
    if not sent_of:
        return lambda a, b: True
    part, n = [0] * len(words), 0
    for k in range(1, len(words)):
        if sent_of.get(k) != sent_of.get(k - 1) and float(words[k]["t0"]) - float(words[k - 1]["t1"]) >= BREAK_PAUSE:
            n += 1
        part[k] = n
    return lambda a, b: part[a] == part[b]


def _marker_stutter(nw: list[str], content: list[int], j: int, lng: str, same_sent) -> bool:  # noqa: ANN001
    """The double at ``content[j-1], content[j]`` is a marker ("so", "well", "now") followed, in the same sentence, by a
    function word: a stutter ("and so so these are"), not the word "so-so"."""
    if nw[content[j]] not in _MARKER_DOUBLES.get(lng, set()) or j + 1 >= len(content):
        return False
    nxt = content[j + 1]
    return same_sent(content[j], nxt) and nw[nxt] in FUNCTION_WORDS


def _auxiliary_stutter(words: list[dict], content: list[int], j: int, lng: str, same_sent) -> bool:  # noqa: ANN001
    """The double at ``content[j-1], content[j]`` is a broken-off progressive ("the probe is, is sitting"), not the
    grammatical "what it is, is sitting"."""
    if lng != "en" or j + 1 >= len(content):
        return False
    a, b, verb = content[j - 1], content[j], content[j + 1]
    return (
        words[a]["w"].lower() == "is,"
        and words[b]["w"].lower() == "is"
        and norm(words[verb]["w"]).endswith("ing")
        and words[b]["t0"] - words[a]["t1"] <= 0.3
        and same_sent(a, verb)
        and not any(norm(words[k]["w"]) == "what" and same_sent(k, a) for k in range(a))
    )


def _parallel(run: list[str], after: str) -> bool:
    """``run`` is an item that comes back to point further away: "and the year before, and the year before that"."""
    return run[0] == "and" and run[-1] in {"before", "after"} and after in {"that", "it"}


def _new_content(words: list[dict], nw: list[str], tail: list[int], after: list[int], same_sent) -> bool:
    """A break alone cannot discard a distinct item. Stop at the next clause, even if a later item repeats it. A phrase
    that trails off on a function word ("we can use the, we can build the model") was abandoned: only a number or a name
    in it counts as an item."""
    trails_off = bool(tail) and nw[tail[-1]] in FUNCTION_WORDS
    repeated = set()
    for i in after:
        if not same_sent(tail[0], i):
            break
        repeated.add(nw[i])
        if _BREAK.search(words[i]["w"]):
            break
    for i in tail:
        if nw[i] in repeated:
            continue
        if nw[i] == "one" or words[i]["w"][:1].isupper() or any(c.isdigit() for c in nw[i]):
            return True
        # A singular corrected to its irregular plural still refers to the same thing.
        if not trails_off and nw[i] not in FUNCTION_WORDS and not (nw[i] == "person" and "people" in repeated):
            return True
    return False


def _piece(written: str) -> str:
    """The letters before the hyphen of a broken-off word as they are written, "" for any other word."""
    m = _CUT_OFF.fullmatch(written)
    return m.group(1) if m else ""


def _half_a_word(words: list[dict], nw: list[str], k: int, *, unsure: bool = False) -> bool:
    """Word ``k`` ends on a hyphen and can only be half a word. A prefix ("co-"), a first half ("well-"), a number word
    ("twenty-") or a single letter ("C-", "the radius is r-") is a word of its own. ``unsure``: a second witness did not
    hear it, so only numbers and units stay."""
    before = words[k - 1]["w"] if k else ""
    if nw[k] != norm(before) and (nw[k - 1 : k] and nw[k - 1] in _NUMBER_WORDS or re.search(r"\d\W*$|[^\W\d_]-$", before)):
        return False  # a unit ("24 h-") or the end of a longer word ("wi- fi-")
    if _name_end(nw, k):
        return False
    return nw[k] not in _NUMBER_WORDS and (unsure or (len(nw[k]) > 1 and nw[k] not in _WHOLE_FRONTS))


def _no_word(written: str, lang: str) -> bool:
    """A piece that can only be half a word ("fi-", "sch-"). One with a capital may be a name or an abbreviation ("Jo-",
    "EU-"), except where nobody could say it as one ("Sch-")."""
    piece = _piece(written)
    if (lang or "en").split("-")[0].lower() not in _JUDGED or piece.lower() not in _PIECES:
        return False
    return piece.islower() or (len(piece) > 2 and piece[1:].islower())


def _shared_half(words: list[dict], nw: list[str], k: int, nxt: int) -> bool:
    """ "pre- and post-war", "U- und Straßenbahn": the piece ``k`` shares the second half of the word after the "and"."""
    beyond = words[nxt + 1]["w"] if nxt + 1 < len(words) else ""
    return nw[nxt] in {"and", "or", "to"} or (
        nw[nxt] in _JOINERS and _piece(words[k]["w"])[:1].isupper() and (beyond[:1].isupper() or "-" in beyond)
    )


def _written_apart(words: list[dict], nw: list[str], k: int, nxt: int) -> bool:
    """The piece ``k`` before a word that begins like it is a word of its own: a known form ("t- test", ``_DOUBLED``), a
    grade or another letter ("an A- at school"), "sci- fi- fiction", or "U- und Straßenbahn"."""
    piece, before = _piece(words[k]["w"]), nw[k - 1] if k else ""
    if nw[nxt] in _JOINERS:
        return _shared_half(words, nw, k, nxt)
    if nw[nxt] in _DOUBLED.get(piece, ()) or nw[nxt] in _DOUBLED.get(nw[k], ()):
        return True
    if nw[k] == "fi" and _name_end(nw, k):
        return True
    return (
        len(piece) == 1
        and piece.isupper()
        and piece != "I"
        and nw[nxt] in FUNCTION_WORDS | {"during"}
        and before in _BEFORE_A_LETTER
    )


def _name_end(nw: list[str], k: int) -> bool:
    """ "sci fi-", "wi fi-": the piece ``k`` ends a name of two words."""
    return nw[k] == "fi" and k > 0 and nw[k - 1] in {"sci", "wi", "hi", "lo", "semper"}


def _first_half(words: list[dict], nw: list[str], k: int, nxt: int) -> bool:
    """The piece ``k`` before an "uh" is a word, or the first half of the one after it: "well- uh, known", "Wi- uh, Fi",
    "forty- uh, two". Any other one ("pro- uh, plan") was broken off."""
    if _counts(words, nw, k, nxt) or nw[k] in _FIRST_HALVES or nw[nxt] in _AFTER_UH.get(nw[k], ()):
        return True
    piece, before = _piece(words[k]["w"]), nw[k - 1] if k else ""
    if sum(c.isupper() for c in piece) > 1:  # "AI- uh, powered"
        return True
    if nw[nxt] in _STARTS_CLAUSE:
        return False
    grade = len(piece) == 1 and piece.isupper() and before in _BEFORE_A_LETTER
    return piece == "I" or (grade and nw[nxt] in {"in", "at", "on", "for", "but", "because"})  # "a C- uh, in chemistry"


def _counts(words: list[dict], nw: list[str], k: int, nxt: int) -> bool:
    """The piece ``k`` is a number, a unit after one, or shares the second half of a later word: nothing says it was broken off."""
    after_number = k > 0 and re.search(r"\d\W*$", words[k - 1]["w"]) is not None
    return nw[k] in _NUMBER_WORDS or (nw[k] in _UNITS and after_number) or _shared_half(words, nw, k, nxt)


def _broken_off(words: list[dict], nw: list[str], k: int, nxt: int, unsure: bool) -> bool:
    """Word ``k`` is marked as broken off ("New-") and the speaker went on with something else: with the whole word ("cli-
    climate"), or after a filler. Broken off is the rule there; what stays is known to be a word (``_written_apart``,
    ``_first_half``). ``unsure``: a second witness did not hear the piece, so only numbers and the like stay, and a piece
    that is no known word and no negation goes in front of any word ("the vehi- car")."""
    if nw[nxt].startswith(nw[k]) and len(nw[nxt]) > len(nw[k]):
        return unsure or not _written_apart(words, nw, k, nxt)
    if nxt > k + 1:
        return not (_counts(words, nw, k, nxt) if unsure else _first_half(words, nw, k, nxt))
    known = nw[k] in _WHOLE_FRONTS | _FIRST_HALVES | _NEGATIONS or not _piece(words[k]["w"])[1:].islower()
    return unsure and not known and _half_a_word(words, nw, k) and not _counts(words, nw, k, nxt)


def _clause_front(words: list[dict], nw: list[str], first: int, a: int) -> bool:
    """The words ``first`` to ``a`` - 1 are an English clause that stops before it says anything ("And this is"): a
    subject, then only forms of "be" and the like. "This is for you" says something."""
    if any(re.search(r"\W$", words[x]["w"]) for x in range(first, a)):
        return False
    k = first
    while k < a and nw[k] in OPENERS:
        k += 1
    if k < a and nw[k].split("'")[0] not in _SUBJECTS:
        return False
    return k < a and all(nw[x] in _BEGUN for x in range(k + 1, a))


def _broken_starts(
    words: list[dict],
    nw: list[str],
    covered: set[int],
    same_sent,  # noqa: ANN001
    most: int,
    lang: str,
    extra: tuple[str, ...] | list[str],
    unsure: bool,
) -> list[tuple[int, int]]:
    """The runs of ``broken_words`` inside one sentence. When a new sentence begins right after the run ("This is a fi-
    It's the fifth"), a front of at most ``most`` words that says nothing alone goes with it (``_clause_front``)."""
    nobody = {k for k, w in enumerate(words) if w.get("unheard")}  # the recogniser wrote it, nobody said it: nothing to cut
    broken = sorted(broken_words(words, lang, extra, unsure=unsure) - covered - nobody)
    out: list[tuple[int, int]] = []
    for k in broken:
        if out and k == out[-1][1] + 1:
            out[-1] = (out[-1][0], k)
        else:
            out.append((k, k))
    rows = []
    for a, b in out:
        if not same_sent(a, next((j for j in range(b + 1, len(words)) if not is_filler(words[j]["w"], lang, extra)), b)):
            continue
        first = a
        while first and same_sent(first - 1, a) and first - 1 not in covered and b - first < most:
            first -= 1
        begins = first == 0 or not same_sent(first - 1, a)
        at_once = nw[b + 1].startswith(nw[b])  # "This is th- The Voice": only the piece is said again
        new = not at_once and _new_sentence(words[b + 1]["w"], lang)
        rows.append((first if begins and new and b - first < most and _clause_front(words, nw, first, a) else a, b))
    return rows


def _restarts(
    words: list[dict],
    nw: list[str],
    content: list[int],
    covered: set[int],
    lang: str,
    max_words: int,
    same_sent,  # noqa: ANN001
) -> list[tuple[int, int]]:
    """Abandoned runs (word ranges) that a restart repeats with the same first 2+ tokens and whose content words come back
    right after the restart (``detect``). No break needed: the shared content is the evidence."""
    toks: list[str] = []
    owner: list[int] = []
    start: list[bool] = []
    for k in content:
        for m, t in enumerate(tokens(words[k]["w"], lang)):
            toks.append(t)
            owner.append(k)
            start.append(m == 0)
    out: list[tuple[int, int]] = []
    p = 0
    while p < len(toks):
        hit = None
        if start[p] and owner[p] not in covered and nw[owner[p]]:
            for q in range(p + 3, len(toks) - 1):
                if owner[q] - owner[p] > max_words or not same_sent(owner[p], owner[q + 1]):
                    break
                if not start[q] or toks[p : p + 2] != toks[q : q + 2]:
                    continue
                m = 2  # the whole shared prefix: what follows it on each side is what differs
                while m < q - p and q + m < len(toks) and toks[p + m] == toks[q + m] and same_sent(owner[p], owner[q + m]):
                    m += 1
                if m >= q - p or any(owner[x] in covered for x in range(p, q)):
                    break
                tail = set(toks[p + m : q]) - FUNCTION_WORDS
                after = toks[q + m : q + m + (q - p) + 2]
                if (
                    tail
                    and tail.issubset(after)
                    and not _new_content(words, nw, owner[p + m : q], owner[q + m : q + m + (q - p) + 2], same_sent)
                ):
                    hit = (owner[p], owner[q] - 1, q)
                break  # the nearest restart of this prefix decides
        if hit:
            out.append(hit[:2])
            p = hit[2]
            continue
        p += 1
    return out


OPENERS = frozenset({"and", "so", "but", "or", "well"})  # words that only lead into what follows


def _with_opener(w0: int, w1: int, nw: list[str], fil: list[bool], covered: set[int], sent_of: dict[int, int] | None) -> int:
    """The first word of an abandoned run, moved back over the words that led into it ("and" before "we are seeing the
    impacts of those.") when the run is all the rest of its sentence: left alone, that word becomes a piece of its own
    between two cuts. A sentence that keeps any other word keeps its opener too."""
    if not sent_of or sent_of.get(w1) == sent_of.get(w1 + 1):
        return w0
    first, k = w0, w0 - 1
    while k >= 0 and sent_of.get(k) == sent_of.get(w0):
        if k in covered or not (fil[k] or nw[k] in OPENERS):
            return w0
        if not fil[k]:
            first = k
        k -= 1
    return first


def _cand(words: list[dict], reason: str, w0: int, w1: int) -> dict:
    return {
        "reason": reason,
        "w0": w0,
        "w1": w1,
        "t0": float(words[w0]["t0"]),
        "t1": float(words[w1]["t1"]),
        "words": [words[k]["w"] for k in range(w0, w1 + 1)],
    }


# Why an active trim stayed in the edit although the profile removes its kind: no room, too short, no aligned times.
NO_ROOM = ("tight", "unaligned", "min_trim", "min_piece")

# The same, for a reader (the QA notice).
WHY_KEPT = {
    "tight": "there is no room for a clean cut: it runs into the words around it, and a cut would clip one that stays",
    "unaligned": "its exact place in the sound is not known, so a cut could land inside a word that stays",
    "min_trim": "the cut would be shorter than cut.min_trim",
    "min_piece": "the cut would leave a piece shorter than cut.min_piece",
}


def caption_only(
    found: list[dict],
    words: list[dict] | None = None,
    *,
    clean_repeats: bool = True,
    protected: set[int] | frozenset[int] = frozenset(),
    lang: str = "en",
) -> set[int]:
    """Hide uncut fillers and, when the profile asks for it (``captions.clean_repeats``), the first copy of an
    immediate restart that is still heard. Compare from the end so a
    chain of restarts must leave a complete copy on screen. A partial match never loses its tail."""
    candidates = [t for t in found if t["action"] == "keep" and t.get("why") in NO_ROOM]
    dropped = {k for t in candidates if t["reason"] == "filler" for k in range(t["w0"], t["w1"] + 1)}
    if not clean_repeats:
        return dropped
    if words is None:  # without the transcript only single repeats are known to match
        return dropped | {t["w0"] for t in candidates if t["reason"] == "repeat" and t["w0"] == t["w1"]}

    removed = {k for t in found if t["action"] == "cut" for k in range(t["w0"], t["w1"] + 1)}
    veto = {k for t in found if t.get("why") == "veto" for k in range(t["w0"], t["w1"] + 1)}
    blocked = protected | veto | removed
    emphasis = _DOUBLES["en"] - _MARKER_DOUBLES["en"] - {"is"}
    for t in reversed(candidates):
        if t["reason"] not in ("repeat", "false_start"):
            continue
        a, b = t["w0"], t["w1"] + 1
        if not blocked.isdisjoint(range(a, b)):
            continue
        first = [token for w in words[a:b] for token in tokens(w["w"].replace("’", "'"), lang)]
        if not first or (first[0] in emphasis and len(set(first)) == 1):
            continue
        second: list[str] = []
        for k in range(b, len(words)):
            if k in dropped:
                continue
            if k in removed or words[k].get("unheard"):
                break
            second.extend(tokens(words[k]["w"].replace("’", "'"), lang))
            if len(second) >= len(first):
                if first == second and not _parallel(first, norm(words[k + 1]["w"]) if k + 1 < len(words) else ""):
                    dropped.update(range(a, b))
                break
    return dropped


_STARTS_CLAUSE = frozenset("it its it's that's there's he she we they i you the this these those".split())
_SUBJECTS = frozenset("it this that these those there here he she we they i you".split())
_BEGUN = frozenset("is are was were am be been has have had".split())


def _words(table: dict[str, str], lang: str) -> set[str]:
    return set(table.get((lang or "en").split("-")[0].lower(), table.get("en", "")).split())


def _after(words: list[dict], k: int, lang: str, extra: tuple[str, ...] | list[str]) -> list[int]:
    """The next few words after a broken one, skipping hesitations."""
    reach = range(k + 1, min(k + 1 + 2 * _AGAIN_REACH, len(words)))
    return [j for j in reach if not is_filler(words[j]["w"], lang, extra)][:_AGAIN_REACH]


def _english_start(piece: str, lang: str) -> bool:
    return lang.split("-")[0].lower() == "en" and piece in _ENGLISH_STARTS


def uncertain_no(words: list[dict], k: int, lang: str, extra: tuple[str, ...] | list[str]) -> bool:
    """A shared start alone cannot tell a stutter from a real "no" in "no- notice"."""
    if _piece(words[k]["w"]).lower() != "no" or not lang.lower().startswith("en"):
        return False
    after = _after(words, k, lang, extra)
    if not after:
        return False
    following = norm(words[after[0]]["w"])
    if following == "no" or not following.startswith("no") or following in _NEGATIONS:
        return False
    travel = {"go", "going", "went", "drive", "driving", "drove", "head", "headed", "walk", "walked", "flew", "travelled"}
    ends = after[0] == len(words) - 1 or words[after[0]]["w"].endswith((".", "!", "?", "…"))
    return not (ends and following in {"north", "northward", "northwards"} and k and norm(words[k - 1]["w"]) in travel)


def broken_words(
    words: list[dict],
    lang: str = "en",
    extra: tuple[str, ...] | list[str] = (),
    *,
    unsure: bool = False,
    guess: bool = False,
) -> set[int]:
    """Words broken off, with what the speaker said again with them. A piece goes when the word that begins like it follows
    at once ("fi- fifth"), or when an "uh" follows and it is no word or first half of its own (``_broken_off``). Otherwise a
    similar word later on proves nothing ("a C- in chemistry", "Vor- und Nachteile von Vorschlägen"): the speaker has to go
    back first:

    * to a word before the broken one ("in the st- in the street", "a fi- a fifth"): all from that word on goes, when each
      word of it is said again, or is an article or a form of "be";
    * to a new sentence ("a fi- It's the fifth"): the broken word goes, with an article right before it.

    Going back counts for a piece that is no word at all (``_no_word``) or a completed English start ("inte- interesting").
    A recogniser writes the same hyphen for a dash, and "I love my car- It carries five" has no broken word.
    ``unsure`` takes the others too, and the known forms
    ("t- test"), for a caller that has a second witness (the approved storyboard never showed them). ``guess``: for captions
    that show each phrase once (``captions.clean_repeats``) a piece counts as half a word unless it is a known one.

    Between the new start and the whole word there are only small words or the ones said before. In doubt the words stay:
    a stumble that is heard is a blemish, a word that is lost is a fault."""
    nw = [norm(w["w"]) for w in words]
    own = _words(_ARTICLES, lang) | _words(_SMALL, lang)
    small, joiners = FUNCTION_WORDS | own, _JOINERS - own  # "en" is "and" in one language and "in" in another
    articles = _words(_ARTICLES, lang)
    out: set[int] = set()

    def again(k: int, after: list[int], n: int) -> range | None:
        """What goes when the speaker went back, or began anew, before the whole word at ``after[n]``."""
        piece = _piece(words[k]["w"])
        guessed = guess and nw[k] not in _FIRST_HALVES and piece[1:].lower() == piece[1:]
        completed = n < _BROKEN_REACH and _english_start(nw[k], lang)
        known = unsure or completed or _no_word(words[k]["w"], lang)
        if not (known or guessed):
            return None
        if not _half_a_word(words, nw, k, unsure=unsure or guessed or completed):
            return None
        between = [nw[j] for j in after[:n]]
        if between[0] in joiners:
            return None
        back = _goes_back(words, nw, k, between, articles | _BEGUN, small)
        if back is not None:
            return range(back, k + 1)
        plain = piece.islower() and len(piece) > 1 and nw[k] not in _WHOLE_FRONTS
        if n >= _BROKEN_REACH or (nw[k] in _NEGATIONS and not completed) or not (known or plain):
            return None
        if nw[k] == "st" and not unsure:  # "He lives on Main st- It is ..."
            return None
        article = k > 0 and nw[k - 1] in articles and not re.search(r"\W$", words[k - 1]["w"])
        new = _new_sentence(words[after[0]]["w"], lang)
        if not new and article and words[k]["w"].islower():  # the recogniser wrote no capital: "a fi- it's the fifth"
            subject, _, be = between[0].partition("'")
            new = subject in _SUBJECTS and (be or (between[1:] or [""])[0]) in {"s", "re", "is", "are", "was", "were"}
        return range(k - article, k + 1) if new and all(x in small or x.split("'")[0] in small for x in between) else None

    for k in range(len(words)):
        if not _CUT_OFF.fullmatch(words[k]["w"]) or uncertain_no(words, k, lang, extra):
            continue
        after = _after(words, k, lang, extra)
        if not after:
            continue
        n = next((n for n, j in enumerate(after) if nw[j].startswith(nw[k]) and nw[j] != nw[k]), None)
        if n and (gone := again(k, after, n)):
            out.update(gone)
        elif _broken_off(words, nw, k, after[0], unsure):
            out.add(k)
    return out


def lost_negations(words: list[dict], gone: Set[int], lang: str = "en", extra: tuple[str, ...] | list[str] = ()) -> set[int]:
    """Negations taken out, except a phrase said twice or a word completed. "not- nothing" still counts, as does
    "not- uh, not everyone": after a hesitation the second "not" can belong to a different thought."""

    def repeated(k: int) -> bool:
        for n in range(1, min(_AGAIN_REACH, k + 1, len(words) - k - 1) + 1):
            if k + 1 - n not in gone:
                break
            if all(norm(words[j]["w"]) == norm(words[j + n]["w"]) for j in range(k + 1 - n, k + 1)):
                return True
        return False

    out = set()
    for k in gone:
        piece = norm(_piece(words[k]["w"]))
        if piece not in _NEGATIONS or repeated(k):
            continue
        after = [norm(words[j]["w"]) for j in _after(words, k, lang, extra)[:_BROKEN_REACH]]
        if piece == "sin":  # also an English noun: only "sin- single" is a clear completion
            after = after[:1]
        if _english_start(piece, lang) and any(w != piece and w.startswith(piece) for w in after):
            continue
        if piece in {"no", "nie"} and after and after[0] != piece and after[0].startswith(piece):
            if after[0] in _NEGATIONS or (piece == "no" and lang.startswith("en") and not uncertain_no(words, k, lang, extra)):
                continue
        out.add(k)
    return out


def _new_sentence(word: str, lang: str) -> bool:
    """A word with a capital that a sentence starts on ("It's", "Das"): a name or a noun is none."""
    return word[:1].isupper() and norm(word.replace("’", "'")).split("'")[0] in _words(_STARTERS, lang)


def _goes_back(words: list[dict], nw: list[str], k: int, between: list[str], light: set[str], small: Set[str]) -> int | None:
    """The word before the broken-off word ``k`` that the speaker starts again from, None when that would lose a word:
    each word from there on is said again in ``between`` (all up to the whole word) or is a ``light`` one."""
    for p in range(k - 1, max(-1, k - 1 - _AGAIN_REACH), -1):
        if re.search(r"\W$", words[p]["w"]):
            return None  # a comma or a full stop: what is before it was finished
        if nw[p] == between[0]:
            gone = nw[p:k]
            return (
                p
                if all(x in between or x in light for x in gone)
                and all(x in small or x in gone or x.split("'")[0] in small for x in between)
                else None
            )
    return None


def repeated_ngrams(texts: list[str], lang: str = "en", n_min: int = 3) -> list[dict]:
    """Phrases of at least ``n_min`` tokens said twice in a row in ``texts`` (contractions expanded, case and
    punctuation ignored: "we need to, we need to") -> ``{w0, w1, words}`` of the first copy (positions in ``texts``).
    Emphasis ("very" six times) and "the year before, and the year before that" (``_parallel``) are no such phrase."""
    emphasis = _DOUBLES.get((lang or "en").split("-")[0].lower(), set())
    toks: list[str] = []
    owner: list[int] = []
    for k, w in enumerate(texts):
        for t in tokens(w, lang):
            toks.append(t)
            owner.append(k)

    def meant(i: int, n: int) -> bool:
        if len(set(toks[i : i + n])) == 1 and toks[i] in emphasis:
            return True
        return any(_parallel(toks[i + r : i + r + n], (toks[i + r + 2 * n :] or [""])[0]) for r in range(n))

    out: list[dict] = []
    i = 0
    while i < len(toks):
        hit = 0
        for n in range(max(n_min, 1), (len(toks) - i) // 2 + 1):
            if toks[i : i + n] == toks[i + n : i + 2 * n] and not meant(i, n):
                hit = n
                break
        if hit:
            w0, w1 = owner[i], owner[i + hit - 1]
            out.append({"w0": w0, "w1": w1, "words": texts[w0 : w1 + 1]})
            i += hit
            continue
        i += 1
    return out


def kept_words(items: list[dict], words: list[dict]) -> set[int]:
    """The word indices the trims ``items`` speak about. A doubled word is one finding whichever copy its trim names:
    ``_narrow_repeat`` tries the first copy, then the second, and leaves the last one it tried on record, while a
    fresh ``detect`` names the first."""
    out = {k for t in items for k in range(t["w0"], t["w1"] + 1)}
    for t in items:
        k = t["w0"]
        if t["reason"] == "repeat" and 0 < k == t["w1"] < len(words) and norm(words[k - 1]["w"]) == norm(words[k]["w"]):
            out.add(k - 1)
    return out


def leftovers(
    words: list[dict],
    lang: str = "en",
    *,
    extra_fillers: tuple[str, ...] | list[str] = (),
    max_fs_words: int = 5,
    max_restart_words: int = 8,
    allowed: set[int] | frozenset[int] = frozenset(),
    sent_of: dict[int, int] | None = None,
) -> dict[str, list[dict]]:
    """Disfluencies still in the final caption words (``{w, t0, t1}`` in output order), for the QA gates: ``fillers``,
    ``repeated`` (a phrase of 3+ words twice in a row), ``false_starts`` and ``repeats`` as ``detect`` finds them
    (single-word doubles under ``doubles``), with the transcript's sentences (``sent_of``: position -> sentence) as the
    cut read them. Anything whose words are all in ``allowed`` (positions: an edits.json ``keep_trims`` veto) is left
    out."""
    found = detect(
        words,
        lang,
        extra_fillers=extra_fillers,
        max_fs_words=max_fs_words,
        max_restart_words=max_restart_words,
        sent_of=sent_of,
    )
    found += [dict(t, reason="repeated") for t in repeated_ngrams([w["w"] for w in words], lang)]
    out: dict[str, list[dict]] = {"fillers": [], "repeated": [], "false_starts": [], "repeats": [], "doubles": []}
    for t in found:
        if all(k in allowed for k in range(t["w0"], t["w1"] + 1)):
            continue
        item = {"t": round(float(words[t["w0"]]["t0"]), 3), "words": " ".join(w["w"] for w in words[t["w0"] : t["w1"] + 1])}
        if t["reason"] == "repeat":
            out["doubles" if t["w0"] == t["w1"] else "repeats"].append(item)
        else:
            out[{"filler": "fillers", "false_start": "false_starts", "repeated": "repeated"}[t["reason"]]].append(item)
    return out


# --- anchors and ids ------------------------------------------------------------------------------------------------


def key(rush: str, t0: float, t1: float) -> list:
    """The review pack's key for a trim: rush and the removed words' span in integer ms (``review_pack.ms``)."""
    return [rush, ms(t0), ms(t1)]


def anchor(rush: str, t0: float, t1: float) -> str:
    return f"trim:{rush}:{ms(t0)}-{ms(t1)}"


def decision_id(rush: str, t0: float, t1: float) -> str:
    """The review pack's id for a trim (``review_pack.decision_key``; the pack lengthens it only on a hash clash)."""
    return decision_key("trim", key(rush, t0, t1))


def _matches(ref: str, rush: str, t0: float, t1: float) -> bool:
    """``ref`` names this trim: its anchor, or a review-pack id (``trim:<hex>``, any length the pack gave it, ``-N``
    duplicate suffix ignored) whose hex is a prefix of the key's digest."""
    if ref == anchor(rush, t0, t1):
        return True
    m = re.fullmatch(r"trim:([0-9a-f]{7,64})(?:-\d+)?", ref)
    return bool(m) and digest(key(rush, t0, t1)).startswith(m.group(1))


FRAME_SLACK = 1 / 23.976  # one frame at the slowest common rate: what snapping a cut point may move it by


def removed_slack(duration: float) -> float:
    """How much of a removed word may lie inside the kept pieces beyond half of it: two frames (the aligner squeezes a
    filler's letters into a few frames against its neighbour), never more than a quarter of the word (so a short
    stub cannot sit in a piece). The cut's validator and ``refine`` use the same rule."""
    return min(2 * FRAME_SLACK, 0.25 * duration)


def sound_span(w: dict) -> tuple[float, float]:
    """Where a word's sound is, for judging a removal: an aligned filler's gap (``gap_t0``/``gap_t1``, see
    ``rushes.align``: its letters' times are not its sound), else its times."""
    return float(w.get("gap_t0", w["t0"])), float(w.get("gap_t1", w["t1"]))


def outside_too_much(w: dict, c0: float, c1: float, extra: float = 0.0) -> bool:
    """Whether removed word ``w`` (its ``sound_span``) lies half or more (beyond ``removed_slack``) outside the
    removal ``[c0, c1]``; ``extra``: what snapping may still add to the kept side."""
    t0, t1 = sound_span(w)
    d = t1 - t0
    out = max(0.0, min(c0, t1) - t0) + max(0.0, t1 - max(c1, t0))
    return d > 0 and out + extra - removed_slack(d) >= 0.5 * d


VETO_SLACK = 0.15  # a veto still names a trim whose words moved by up to this much (same words)


def _near(t: dict, t0: float, t1: float) -> bool:
    return abs(t["t0"] - t0) <= VETO_SLACK + 1e-9 and abs(t["t1"] - t1) <= VETO_SLACK + 1e-9


def annotate(
    found: list[dict],
    rush: str,
    *,
    keep: set[str] | list[str] | None = None,
    kinds: set[str] | None = None,
    previous: list[dict] | None = None,
) -> list[str]:
    """Add ``rush``, ``anchor``, ``id``, ``action`` and ``why`` (``veto`` from edits.json, ``profile`` for a kind the
    profile keeps) -> the ``keep`` entries that name no candidate (``unmatched_vetoes``).

    A veto names a trim by its anchor or pack id. When the words moved (a new transcription), it falls back to a
    candidate of the same reason, with words in common, whose ends moved by at most ``VETO_SLACK`` from the old item
    in ``previous`` (the last trims.json: the item with that anchor or id, or the one that veto kept). Without that
    item nothing says what the entry named, so there is no fallback. A vetoed item records the entry in
    ``vetoed_by``, so later runs still resolve it."""
    for t in found:
        t["rush"] = rush
        t["anchor"] = anchor(rush, t["t0"], t["t1"])
        t["id"] = decision_id(rush, t["t0"], t["t1"])
        if t.get("why") == "parallel_list":
            t["action"] = "keep"
            continue
        t["action"], t["why"] = "cut", None
        if kinds is not None and t["reason"] not in kinds:
            t["action"], t["why"] = "keep", "profile"
    unmatched = []
    for ref in dict.fromkeys(keep or ()):  # each once, in the order given
        hits = [
            t
            for t in found
            if _matches(ref, rush, t["t0"], t["t1"]) or ("restart_t0" in t and _matches(ref, rush, t["restart_t0"], t["t1"]))
        ]
        if not hits:
            old = [
                p
                for p in previous or []
                if p.get("vetoed_by") == ref or _matches(ref, str(p.get("rush", rush)), float(p["t0"]), float(p["t1"]))
            ]
            # it named the broken-off word alone, which goes with the words before it now
            spans = [(float(p["t0"]), float(p["t1"])) for p in old]
            if (m := re.fullmatch(r"trim:([^:]+):(\d+)-(\d+)", ref)) and m.group(1) == rush:
                spans.append((int(m.group(2)) / 1000, int(m.group(3)) / 1000))
            slack = VETO_SLACK + 1e-9
            hits = [
                t
                for t in found
                if t.get("broken") and any(t["t0"] - slack <= a and b <= t["t1"] + slack and b > t["t0"] for a, b in spans)
            ]
            for p in old:
                theirs = {norm(w) for w in p.get("words") or []}
                hits += [
                    t
                    for t in found
                    if t not in hits
                    and t["reason"] == p.get("reason")
                    and theirs & {norm(w) for w in t["words"]}
                    and _near(t, float(p["t0"]), float(p["t1"]))
                ]
        if not hits:
            unmatched.append(ref)
        for t in hits:
            if t["why"] != "profile" or t.get("broken"):  # a broken-off start can go whatever the profile keeps (cut)
                t["action"], t["why"] = "keep", "veto"
            if not _matches(ref, rush, t["t0"], t["t1"]):
                t["vetoed_by"] = ref
    return unmatched


def _groups(found: list[dict]) -> list[list[dict]]:
    """Active trims whose words touch (one removal) grouped together, in word order."""
    out: list[list[dict]] = []
    for t in sorted((t for t in found if t["action"] == "cut"), key=lambda t: t["w0"]):
        if out and t["w0"] <= out[-1][-1]["w1"] + 1:
            out[-1].append(t)
        else:
            out.append([t])
    return out


def _quietest(env: np.ndarray, hop: float, lo: float, hi: float, prefer_late: bool) -> float:
    a, b = max(0, math.ceil(lo / hop)), min(len(env) - 1, math.floor(hi / hop))
    if b < a:
        return (lo + hi) / 2
    seg = env[a : b + 1]
    m = float(seg.min())
    idx = np.flatnonzero(seg <= m + 1.0)  # within 1 dB of the minimum: take the one nearest the kept speech
    k = int(idx[0] if prefer_late is False else idx[-1])
    return round((a + k) * hop, 4)


def valley(env: np.ndarray, hop: float, a: float, b: float, thr: float) -> float | None:
    """The deepest frame in ``[a, b]`` when it is quiet (at or under ``thr``): where one sound ends and the next starts.
    None when nothing between them is quiet (continuous speech)."""
    i0, i1 = max(0, math.ceil(a / hop)), min(len(env) - 1, math.floor(b / hop))
    if i1 < i0:
        return None
    k = i0 + int(np.argmin(env[i0 : i1 + 1]))
    return round(k * hop, 4) if env[k] <= thr else None


DIP_DB = 6.0  # dB: a dip this far under both words around it is where one ends and the next starts


def dip(env: np.ndarray, hop: float, last: dict, n_start: float) -> float | None:
    """In speech that runs on with no quiet frame between the removed word ``last`` and the kept word starting at
    ``n_start``: the first frame of the deepest dip between them when it lies ``DIP_DB`` under the peak of each word
    (the kept one over its first 0.1 s). There the removed word's sound ends, so a cut there keeps the kept word's
    onset whole. None when the level stays flat (nothing says where one word ends)."""
    i0, i1 = max(0, math.ceil(last["t1"] / hop)), min(len(env) - 1, math.floor(n_start / hop) - 1)
    a, b = max(0, math.floor(last["t0"] / hop)), min(len(env), math.ceil((n_start + 0.1) / hop))
    k0 = min(len(env) - 1, math.floor(n_start / hop))
    if i1 < i0 or i0 <= a or b <= k0:
        return None
    seg = env[i0 : i1 + 1]
    m = float(seg.min())
    if m > min(float(env[a:i0].max()), float(env[k0:b].max())) - DIP_DB:
        return None
    return round((i0 + int(np.flatnonzero(seg <= m + 1.0)[0])) * hop, 4)


RELEASE_DB = 10.0  # dB: a kept word's sound has ended where its level fell this far under its peak (and the filler's)
STOPS = frozenset("tdpbkgc")  # words ending on these letters may end in a closure: silence, then a burst


def dip_between(
    env: np.ndarray, hop: float, a: float, b: float, floor: float, left0: float, right1: float
) -> tuple[float, float] | None:
    """Where the sound before ``a`` has ended and the one after ``b`` has not begun -> (time, the background's level
    there), where no frame is quiet for the take (``valley``) because the background itself is louder (a lorry passes, a
    busy corner) or the pause is a short one: the deepest frame, when it lies ``RELEASE_DB`` under the peak of the sound on
    each side (from ``left0``, up to ``right1``): voice is judged against what is behind it there, not against the
    quietest street of the take. None when the level never falls that far: one sound runs into the other."""
    i0, i1 = max(0, math.ceil(a / hop)), min(len(env) - 1, math.floor(b / hop))
    p0, p1 = max(0, math.floor(left0 / hop)), min(len(env), math.ceil(right1 / hop))
    if i1 < i0 or i0 <= p0 or p1 <= i1 + 1:
        return None
    k = i0 + int(np.argmin(env[i0 : i1 + 1]))
    if k + 1 >= p1 or env[k] > min(float(env[p0 : k + 1].max()), float(env[k + 1 : p1].max())) - RELEASE_DB:
        return None
    return round(k * hop, 4), max(floor, float(env[k]))


def ends_in_closure(env: np.ndarray, hop: float, w: dict, thr: float) -> bool:
    """Whether a word that ends on a stop ("at", "back") is already silent (at or under ``thr``) for ``DIP_FRAMES`` just
    before its last letter: the closure is its ending, and the burst after it is where the next sound starts."""
    if (norm(w["w"]) or " ")[-1] not in STOPS:
        return False
    i1 = min(len(env), math.floor(w["t1"] / hop + 1e-6))
    i0 = max(0, math.ceil(w["t0"] / hop), i1 - 2 * edges.DIP_FRAMES)
    quiet = env[i0:i1] <= thr
    n = edges.DIP_FRAMES
    return any(bool(quiet[k : k + n].all()) for k in range(len(quiet) - n + 1))


ISLAND_MAX = 1.0  # s: a longer stretch of sound is more than a filler


def filler_island(env: np.ndarray, hop: float, p_end: float, n_start: float) -> tuple[float, float] | None:
    """The one stretch of sound between two kept words, with quiet (``DIP_FRAMES`` or more) on both sides of it. A
    filler the aligner could not place is still known to lie between its neighbours; when they are placed and it stands
    alone in the quiet, its sound says where it is. None: no quiet on a side, or more sound than a filler makes."""
    thr = edges.speech_relative_floor(env) + edges.VOICED_DB
    i0, i1 = max(0, math.ceil(p_end / hop)), min(len(env), math.floor(n_start / hop))
    n = edges.DIP_FRAMES
    quiet = [k for k in range(i0, i1 - n + 1) if bool(np.all(env[k : k + n] <= thr))]
    if not quiet:
        return None
    hot = np.flatnonzero(env[quiet[0] : quiet[-1] + n] > thr)
    if not len(hot):
        return None
    a, b = quiet[0] + int(hot[0]), quiet[0] + int(hot[-1]) + 1
    return (round(a * hop, 4), round(b * hop, 4)) if n <= b - a <= ISLAND_MAX / hop else None


def _release_end(env: np.ndarray, hop: float, t: float, until: float, thr: float) -> float | None:
    """The end of kept word ``t``'s release: one frame past its last sounding frame (over ``thr``) within ``RELEASE_S``
    after ``t`` and before ``until`` (the removed sound's onset). A final stop's burst after its closure ("climate"),
    or a long decay, is part of the word: a cut inside it clips the word. None when nothing sounds there."""
    i0, i1 = max(0, math.ceil(t / hop)), min(len(env) - 1, math.floor(min(until, t + RELEASE_S) / hop) - 1)
    if i1 < i0:
        return None
    hot = np.flatnonzero(env[i0 : i1 + 1] > thr)
    return round((i0 + int(hot[-1]) + 1) * hop, 4) if len(hot) else None


def refine(
    found: list[dict],
    words: list[dict],
    env: np.ndarray,
    hop: float,
    *,
    min_gap: float = 0.2,
    max_pause: float = 0.75,
    min_trim: float = 0.12,
    fps: float | None = None,
    handle: float = 0.0,
    protect_release: bool = False,
) -> None:
    """Set ``cut0``/``cut1`` of every active trim (touching trims are one removal and share them).

    Between the kept word before and the kept word after, everything is removed speech or pause. Aligned times mark
    letter onsets and the aligner squeezes fillers next to their neighbours, so the removed *sound* is found in the
    envelope instead: ``cut0`` is the quietest frame between the kept word's end (plus ``TAIL``) and the first loud
    frame of the stretch, ``cut1`` the quietest between its last loud frame and the next kept word's onset (less
    ``HEAD``); among frames within 1 dB of the quietest, the one nearest the kept speech. When there is room,
    ``min_gap / 2`` of quiet stays on each side of the join and the pause left stays under ``max_pause``. No removed
    word may stay half or more (beyond ``removed_slack``) outside its removal; with ``fps`` the cut points are put on
    frames first. No room (or a word would): ``why: tight``; a removal shorter than ``min_trim``: ``why: min_trim``. The words a removal takes out are listed in
    the EDL (``trimmed_words``), so captions never show them whatever their aligned times say.

    ``protect_release``: the kept word before the removal keeps ``TAIL`` after its last letter, unless its sound is over
    sooner: it has sunk into the background there (``dip_between``) with no burst after it (``_release_end``), or it
    ended in a stop's closure (``ends_in_closure``). A word that runs straight into the filler stays (``tight``)."""
    floor = edges.speech_relative_floor(env)
    thr = floor + edges.VOICED_DB
    loud = _loud_level(env)
    end = len(env) * hop

    ends: dict[int, float] = {}  # first removed word -> where the kept word before it may be cut (``need`` below)

    def span(w0: int, w1: int, sound: tuple[float, float] | None = None, dips: bool = False) -> tuple[str | None, float, float]:
        """``dips``: the kept word before may also end where its level falls ``RELEASE_DB``, not only in the take's quiet."""
        first, last = words[w0], words[w1]
        if sound:  # a filler the aligner could not place: where its sound is (``filler_island``)
            first = last = dict(first, t0=sound[0], t1=sound[1])
        prev = words[w0 - 1] if w0 > 0 else None
        nxt = words[w1 + 1] if w1 + 1 < len(words) else None
        # a kept filler next to the removal: its whole gap is kept (where in it its sound is, nothing says)
        p_end = sound_span(prev)[1] if prev else 0.0
        n_start = sound_span(nxt)[0] if nxt else end
        lo = p_end + TAIL if prev else max(0.0, first["t0"] - 0.5)
        hi = n_start - HEAD if nxt else min(end, last["t1"] + 0.5)
        # Where the removed sound starts and ends, and where the kept words' own sound ends and starts: each voiced run
        # is walked from the aligned time only as far as the deepest quiet frame between the two words, so a kept
        # word's decay that stays a little over the voiced level never joins the removed filler's run (which made the
        # cut land inside the kept word, or gave up as "tight").
        r_on = r_off = k_on = None
        hot_l = hot_r = loud  # over this a frame is sound: raised where the background is over the take's own level
        need = p_end + (TAIL if protect_release else -0.03)  # the kept word before keeps its sound up to here
        thr_l, q = thr, None
        if prev and (v := valley(env, hop, p_end, first["t0"], thr)) is not None:
            q = v, floor
        elif prev and dips:
            q = dip_between(env, hop, p_end, first["t0"], floor, prev["t0"], first["t0"] + 0.1)
        if q is not None:
            r_on = edges.onset_back(env, first["t0"], q[1], lo=q[0], hop=hop)
            thr_l = q[1] + edges.VOICED_DB
            hot_l = max(hot_l, thr_l)
            need = min(need, _release_end(env, hop, p_end, r_on, thr_l) or p_end)
        elif prev and ends_in_closure(env, hop, prev, thr):
            need = min(need, p_end - 0.03)
        q = None
        if nxt and (v := valley(env, hop, last["t1"], n_start, thr)) is not None:
            q = v, floor
        elif nxt and edges.local_floor(env, n_start, floor, hop) >= thr:  # the background here is over the take's level
            q = dip_between(env, hop, last["t1"], n_start, floor, last["t0"], n_start + 0.1)
        if q is not None:
            k_on = edges.onset_back(env, n_start, q[1], lo=q[0], hop=hop)
            r_off = min(edges.voice_end(env, last["t1"], q[1], hi=k_on, hop=hop), q[0])
            hot_r = max(hot_r, q[1] + edges.VOICED_DB)
        elif nxt:  # run on with no quiet: the removed word still ends where the level dips before the kept word
            r_off = dip(env, hop, last, n_start)
        ends[w0] = need
        why, c0, c1 = None, 0.0, 0.0
        if hi - lo < min_trim:  # give up the handles on kept speech before giving up a continuous restart
            lo, hi = p_end, n_start
        else:  # keep the kept words' release and onset whole when the removed sound leaves room for them
            rel = _release_end(env, hop, p_end, r_on, thr_l) if prev and r_on is not None else None
            if rel is not None and rel < r_on - 1e-9:
                lo = max(lo, rel)
            if k_on is not None and r_off < k_on - 1e-9:
                hi = min(hi, k_on)
        if hi - lo < min_trim:
            why = "tight"
        else:
            i0, i1 = max(0, math.ceil(lo / hop)), min(len(env) - 1, math.floor(hi / hop))
            on, off = (np.flatnonzero(env[i0 : max(i0, i1 + 1)] > x) for x in (hot_l, hot_r))
            a_end = (i0 + on[0]) * hop if len(on) else (lo + hi) / 2
            b_start = (i0 + off[-1] + 1) * hop if len(off) else (lo + hi) / 2
            if r_on is not None and lo < r_on < a_end:
                a_end = r_on  # the removed sound starts here, before its first loud frame
            if r_off is not None and b_start < r_off < hi:
                b_start = r_off
            a_end, b_start = max(lo, min(a_end, hi)), min(hi, max(b_start, lo))
            if prev:
                lo = max(lo, min(p_end + min_gap / 2, a_end))
                a_end = max(lo, min(a_end, p_end + max_pause / 2))
            if nxt:
                hi = min(hi, max(n_start - min_gap / 2, b_start))
                b_start = min(hi, max(b_start, n_start - max_pause / 2))
            c0 = _quietest(env, hop, lo, a_end, prefer_late=False)
            c1 = _quietest(env, hop, b_start, hi, prefer_late=True)
            extra = FRAME_SLACK  # snapping may still widen the kept pieces by a frame
            if fps:  # put the cut points on frames now (widening the removal), so snapping leaves them where they are
                s0, s1 = math.floor(c0 * fps + 1e-6) / fps, math.ceil(c1 * fps - 1e-6) / fps
                # not rounded: a frame instant rounded to 0.1 ms can sit past its frame and snap a frame further
                c0 = s0 if s0 >= lo - 1e-9 else math.ceil(c0 * fps - 1e-6) / fps
                c1 = s1 if s1 <= hi + 1e-9 else math.floor(c1 * fps + 1e-6) / fps
                extra = 0.0
            # In continuous speech, bound the voiced run at the kept neighbours. Give the
            # crossfade its handles where possible, sacrificing padding before speech.
            onset = r_on if r_on is not None else edges.onset_back(env, first["t0"], floor, lo=p_end, hop=hop)
            stop = r_off if r_off is not None else edges.voice_end(env, last["t1"], floor, hi=n_start, hop=hop)
            left = min(first["t0"] - handle, max(p_end, onset - handle))
            right = max(last["t1"] + handle, min(n_start, stop + handle))
            c0 = min(c0, math.floor(left * fps + 1e-6) / fps if fps else left)
            c1 = max(c1, math.ceil(right * fps - 1e-6) / fps if fps else right)
            # whatever the envelope says (one with no quiet in it, or quieter inside the words than around them), no
            # removed word may stay half or more outside the removal (``outside_too_much``, the validator's rule)
            # A required release wins over a trim even when the frame snap backs into continuous speech.
            if (prev and c0 < need - 1e-6) or (nxt and c1 > n_start + 0.03):
                why = "tight"
            elif any(outside_too_much(w, c0, c1, extra) for w in words[w0 : w1 + 1]):
                why = "tight"
            elif c1 - c0 < min_trim:
                why = "min_trim"
        return why, c0, c1

    for g in _groups(found):
        w0, w1 = g[0]["w0"], g[-1]["w1"]
        sound = g[0].get("sound") if len(g) == 1 else None
        for dips in (False, True):  # a cut in the take's own quiet first, then one where a word clearly falls away
            why, c0, c1 = span(w0, w1, sound, dips)
            if why == "tight" and len(g) == 1 and g[0]["reason"] == "repeat":
                why, c0, c1 = _repeat_elsewhere(g[0], words, partial(span, dips=dips), (why, c0, c1))
            if why != "tight":
                break
        for t in g:
            if why:
                t["action"], t["why"] = "keep", why
                t.pop("cut0", None), t.pop("cut1", None)
            else:
                t["cut0"], t["cut1"] = c0, c1
                before = t["w0"] if "moved" in t else w0
                t["release"] = ends[before]  # ``cut.protect_joins`` keeps it to here
                t["close"] = before > 0 and c0 < sound_span(words[before - 1])[1] + TAIL - 1e-6


REPEAT_CONNECTORS = frozenset({"and", "so", "uh", "um", "er", "ah"})


def _repeat_elsewhere(t: dict, words: list[dict], span, tight: tuple) -> tuple:  # noqa: ANN001
    """A repeat whose first copy has no clean cut (``span`` says tight): "and so, so these" glues the first "so" to
    "and". Either copy says the same, so the removal moves to one that cuts cleanly: the first copy with the
    connector before it ("and so", ``moved: connector``), else the second copy (``moved: second``). The trim keeps
    its anchor and id (a veto still names it) and records the words actually taken out. Only on aligned words."""
    w0, w1 = t["w0"], t["w1"]
    n = w1 - w0 + 1
    tries = []
    if w0 > 1 and norm(words[w0 - 1]["w"]) in REPEAT_CONNECTORS:
        tries.append(("connector", w0 - 1, w1))
    if w1 + n < len(words) and [norm(w["w"]) for w in words[w0 : w1 + 1]] == [norm(w["w"]) for w in words[w0 + n : w1 + n + 1]]:
        tries.append(("second", w0 + n, w1 + n))
    for how, a, b in tries:
        if not all(w.get("aligned", True) for w in words[a - 1 : min(len(words), b + 2)]):
            continue
        got = span(a, b)
        if got[0] is None:
            t["w0"], t["w1"], t["moved"] = a, b, how
            t["words"] = [w["w"] for w in words[a : b + 1]]
            t["t0"], t["t1"] = float(words[a]["t0"]), float(words[b]["t1"])
            return got
    return tight


def _loud_level(env: np.ndarray) -> float:
    """dB above which a frame counts as sound: 40 % of the way from the take's noise floor to its speech level."""
    if not len(env):
        return 0.0
    floor, speech = float(np.percentile(env, 10)), float(np.percentile(env, 90))
    return floor + 0.4 * (speech - floor)


def subtract(pieces: list[dict], spans: list[tuple[float, float]]) -> list[dict]:
    """Pieces minus the (sorted, disjoint) spans; each part keeps its piece's sentence ids."""
    out: list[dict] = []
    for p in pieces:
        parts = [(p["src0"], p["src1"])]
        for a, b in spans:
            nxt = []
            for x, y in parts:
                if b <= x or a >= y:
                    nxt.append((x, y))
                    continue
                if a > x:
                    nxt.append((x, a))
                if b < y:
                    nxt.append((b, y))
            parts = nxt
        out += [dict(p, src0=x, src1=y, sids=list(p["sids"])) for x, y in parts if y - x > 1e-9]
    return out


def _shortest(pieces: list[dict], words: list[dict], spans: list[tuple[float, float]]) -> float | None:
    """Length of the shortest piece with speech in it that touches a removal (None when there is none)."""
    short = [
        p["src1"] - p["src0"]
        for p in pieces
        if any(abs(b - p["src0"]) < 1e-9 or abs(a - p["src1"]) < 1e-9 for a, b in spans)
        and any(p["src0"] <= w["t0"] and w["t1"] <= p["src1"] for w in words)
    ]
    return min(short) if short else None


def _narrow_repeat(t: dict, words: list[dict], base: list[dict], spans: list[tuple[float, float]], at: int, E: dict) -> bool:
    """A repeat removal that ``min_piece`` refuses ("so" before "so these", or "and so" with its connector) falls back to the smallest removal that
    still clears the doubling: one of the two copies of the doubled word, the first, then the second. The trim then
    names that word (``moved: min_piece``). When every one of them leaves a piece under ``min_piece`` too, the one
    leaving the longest piece is still removed (``moved: min_piece_short``): a short piece is better than the same word
    twice in the edit. Returns whether the trim was narrowed (False: no aligned word with room to cut)."""
    w0, w1 = t["w0"], t["w1"]
    if (
        t["reason"] != "repeat"
        or (w1 > w0 and t.get("moved") != "connector")
        or w1 + 1 >= len(words)
        or t.get("moved") in ("min_piece", "min_piece_short")
    ):
        return False
    if norm(words[w1]["w"]) != norm(words[w1 + 1]["w"]):
        return False
    best: tuple[float, int, float, float] | None = None
    for k in (w1, w1 + 1):
        if k < 1 or k + 1 >= len(words) or not all(w.get("aligned", True) for w in words[k - 1 : k + 2]):
            continue
        c0 = (words[k - 1]["t1"] + words[k]["t0"]) / 2
        c1 = (words[k]["t1"] + words[k + 1]["t0"]) / 2
        if not (words[k - 1]["t1"] <= c0 <= words[k]["t0"] and words[k]["t1"] <= c1 <= words[k + 1]["t0"]):
            continue
        trial = list(spans)
        trial[at] = (c0, c1)
        shortest = _shortest(subtract(base, trial), words, trial)
        if shortest is None or shortest >= E["min_piece"] - 1e-9:
            best = (E["min_piece"], k, c0, c1)
            break
        if best is None or shortest > best[0]:
            best = (shortest, k, c0, c1)
    if best is None:
        return False
    shortest, k, c0, c1 = best
    t["w0"], t["w1"] = k, k
    t["moved"] = "min_piece" if shortest >= E["min_piece"] - 1e-9 else "min_piece_short"
    t["words"] = [words[k]["w"]]
    t["t0"], t["t1"] = float(words[k]["t0"]), float(words[k]["t1"])
    t["cut0"], t["cut1"] = c0, c1
    return True


def apply(
    words: list[dict],
    kept: set[int],
    sents: list[dict],
    E: dict,
    found: list[dict],
    duration: float,
    *,
    unmatched: list[str] | None = None,
    lang: str = "en",
) -> tuple[list[dict], set[int]]:
    """Sentence pieces (``cut.build_pieces``) minus the active trims -> (pieces, removed word indices). A part of a
    piece that a removal leaves shorter than ``min_piece`` with speech in it keeps the removal next to it instead
    (``why: min_piece``; the later removal goes first), so the edit never stutters."""
    from .stages.cut import build_pieces  # noqa: PLC0415

    base = build_pieces(words, kept, sents, E)
    # Include a stranded sentence opener in the restart (or the filler, where the opener alone is under min_piece and
    # would keep it in) before testing min_piece. Fillers already have their own candidate and share the span via _groups.
    for group in _groups(found):
        restart = group[0]
        i = restart["w0"] - 1
        if restart["reason"] not in ("false_start", "filler") or i < 1 or lang.split("-")[0] != "en":
            continue
        # A contrast or alternative ("but", "or") may carry the meaning of the reply.
        if words[i]["w"].lower() not in {"and", "and,", "so,"} or any(t["w0"] <= i <= t["w1"] for t in found):
            continue
        if not any(s["w0"] <= i and restart["w1"] < s["w1"] for s in sents if s["id"] in kept):
            continue
        piece = next((p for p in base if p["src0"] <= words[i]["t0"] < restart["cut0"] <= p["src1"]), None)
        if not piece or words[i - 1]["t1"] > piece["src0"] or restart["cut0"] - piece["src0"] >= 1:
            continue
        if restart["reason"] == "filler" and restart["cut0"] - piece["src0"] >= E["min_piece"] - 1e-9:
            continue
        opener = _cand(words, restart["reason"], i, i)
        missing = annotate([opener], restart["rush"], keep=unmatched)
        if unmatched:
            unmatched[:] = missing
        found.insert(found.index(restart), opener)
        if opener["action"] == "cut":
            opener["explanation"] = (
                "isolated connector under one second before a removed restart"
                if restart["reason"] == "false_start"
                else "connector too short to stand alone before a removed filler"
            )
            opener["cut0"], opener["cut1"] = piece["src0"], restart["cut1"]
    while True:
        # The connector can bridge two removals. All decisions then share the outer bounds (again after a narrowing
        # made a repeat touch its neighbour).
        for group in _groups(found):
            for t in group:
                t["cut0"], t["cut1"] = group[0]["cut0"], group[-1]["cut1"]
        groups = [g for g in _groups(found) if "cut0" in g[0]]
        spans = [(g[0]["cut0"], g[0]["cut1"]) for g in groups]
        pieces = subtract(base, spans)
        bad = None
        for p in pieces:
            if p["src1"] - p["src0"] >= E["min_piece"] - 1e-9:
                continue
            touching = [
                k
                for k, (a, b) in enumerate(spans)
                if (abs(b - p["src0"]) < 1e-9 or abs(a - p["src1"]) < 1e-9) and groups[k][0].get("moved") != "min_piece_short"
            ]  # a narrowed repeat that no word fits is removed anyway (``_narrow_repeat``)
            has_speech = any(p["src0"] <= w["t0"] and w["t1"] <= p["src1"] for w in words)
            if touching and has_speech:
                bad = max(touching, key=lambda k: (bool(groups[k][0].get("close")), k))  # a cut with room to spare stays
                break
        if bad is None:
            break
        if len(groups[bad]) == 1 and _narrow_repeat(groups[bad][0], words, base, spans, bad, E):
            continue
        for t in groups[bad]:
            t["action"], t["why"] = "keep", "min_piece"
    removed = {k for g in _groups(found) for t in g for k in range(t["w0"], t["w1"] + 1)}
    return pieces, removed


def envelope(samples: np.ndarray, rate: int, hop: float = 0.01) -> np.ndarray:
    """Samples -> RMS level in dBFS per ``hop`` (non-overlapping frames; channels averaged)."""
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    n = max(1, int(round(rate * hop)))
    frames = max(1, math.ceil(len(x) / n))
    x = np.concatenate([x, np.zeros(frames * n - len(x))]).reshape(frames, n)
    return 20 * np.log10(np.sqrt((x**2).mean(axis=1)) + 1e-9)


def envelope_file(path, hop: float = 0.01) -> np.ndarray:  # noqa: ANN001
    """``envelope`` of an audio file, read in blocks (a long take never sits in memory as float64)."""
    import soundfile as sf  # noqa: PLC0415

    info = sf.info(str(path))
    n = max(1, int(round(info.samplerate * hop)))
    parts = [envelope(b, info.samplerate, hop) for b in sf.blocks(str(path), blocksize=n * 6000, dtype="float32")]
    return np.concatenate(parts) if parts else np.zeros(0)


def score(found: list[dict], labels: list[dict], kinds: tuple[str, ...] = ("filler", "false_start", "repeat")) -> dict:
    """Precision and recall by overlap, per kind and over all kinds (``all`` ignores the kind)."""

    def span(x: dict) -> tuple[float, float]:
        return (float(x.get("cut0", x["t0"])), float(x.get("cut1", x["t1"]))) if "reason" in x else (x["t0"], x["t1"])

    def overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
        return min(a[1], b[1]) > max(a[0], b[0])

    def pr(fs: list[dict], ls: list[dict]) -> dict:
        tp = sum(1 for f in fs if any(overlaps(span(f), span(lab)) for lab in ls))
        fn = sum(1 for lab in ls if not any(overlaps(span(f), span(lab)) for f in fs))
        fp = len(fs) - tp
        return {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": round(tp / len(fs), 4) if fs else 1.0,
            "recall": round((len(ls) - fn) / len(ls), 4) if ls else 1.0,
        }

    out = {k: pr([f for f in found if f["reason"] == k], [x for x in labels if x["kind"] == k]) for k in kinds}
    out["all"] = pr(found, labels)
    return out
