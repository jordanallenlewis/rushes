"""English caption data. Only use after speech has been confirmed as English.

STOP, DANGLING and PARTICLES protect phrase boundaries. OPENERS, CLAUSE_OPENERS
and PHRASE_OPENERS rank possible breaks. The smaller grammatical sets are for
case and punctuation repair. Units, numbers and opinion phrases supply emphasis.
CLEAN_REPEAT_WORDS is a separate allowlist for the optional stutter filter.
A new language starts with punctuation and pauses alone (caption_lines.groups).
"""

STOP = set(
    "and the of to my i a an in on at for with but or so that this is was it as from by be are like your our their his her".split()
)

# Words a cue must not end on (prepositions, articles, conjunctions, auxiliaries, pronoun subjects, "to"): the viewer
# reads on to the next cue for the sense. ``STOP`` stays the shorter emphasis list.
DANGLING = frozenset(
    STOP
    | set(
        "about above across after against along among around because before behind below between beyond during except "
        "into near onto over per since than through toward towards under until upon via within without "
        "if when while where which who whom whose what how though although unless whether nor yet "
        "am were been being do does did have has had having can could will would shall should may might must "
        "not he she we you they".split()
    )
)

# Verb particles: a cue never starts on one after an unpunctuated break ("finding | out").
PARTICLES = frozenset("out up off down over away along apart aside around through".split())

EMPHASIS_UNITS = {
    "%",
    "percent",
    "percentage",
    "dollar",
    "dollars",
    "second",
    "seconds",
    "minute",
    "minutes",
    "hour",
    "hours",
    "day",
    "days",
    "week",
    "weeks",
    "month",
    "months",
    "year",
    "years",
    "pixel",
    "pixels",
    "frame",
    "frames",
    "times",
    "x",
}

NUMBER_WORDS = frozenset(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million billion "
    "trillion half".split()
)

SUPERLATIVE_WORDS = {
    "best",
    "biggest",
    "fastest",
    "first",
    "greatest",
    "highest",
    "largest",
    "latest",
    "least",
    "lowest",
    "most",
    "newest",
    "only",
    "smallest",
    "strongest",
    "worst",
}

OPINION_PHRASES = (
    ("the", "problem", "is"),
    ("in", "my", "opinion"),
    ("i", "think"),
    ("i", "believe"),
    ("i", "feel"),
    ("i", "love"),
    ("i", "hate"),
)

_PREPOSITIONS = frozenset("of to in on at for with from by about across into over through under during without".split())

_AUXILIARIES = frozenset("am is are was were be been being do does did have has had can could will would should must".split())

_SUBORDINATORS = frozenset("when whenever if as because since while after before although though once until unless where".split())

_SUBJECTS = frozenset("i we you he she it they there this that these those".split())

_DETERMINERS = frozenset("a an the my your our their his her its".split())

_INTRO = frozenset("yes no well so now then first next finally however actually instead meanwhile also look okay right".split())

_JOINERS = frozenset("and but or nor".split())

# A phrase never ends on these, so a comma after one is a pause the recogniser wrote down ("the, changes").
_NEVER_LAST = frozenset("a an the my your our their".split())

# These end a phrase only before a new clause ("what we have, and"; "log in, then").
_SELDOM_LAST = _PREPOSITIONS | _AUXILIARIES

# An aside between two commas opens with one of these ("of course", "for example", "in fact", "you know", "I mean").
_ASIDES = frozenset("of for in as you i say if to by at however indeed perhaps well".split())

_CLAUSE_STARTS = _SUBORDINATORS | _SUBJECTS | _INTRO | _AUXILIARIES | _DETERMINERS | frozenset("and but or nor yet let's".split())

# Names that are also everyday words: a capital on one is never taken for a slip.
_NAME_OR_WORD = frozenset("may march august will mark bill rose grace hope frank jack earth sun moon".split())

# never prepositions, so, it, you or my: they can double legitimately
# ("sign in in Chrome", "what makes you you", "my my, look at that")
CLEAN_REPEAT_WORDS = frozenset("a an the and but or i we he she they our your".split())

FRACTION_WORDS = frozenset(
    "half halves third thirds quarter quarters fifth fifths sixth sixths seventh eighth eighths ninth tenth tenths "
    "hundredth thousandth millionth".split()
)

SCALE_NAMES = ("fahrenheit", "celsius", "centigrade", "kelvin")  # "degrees | Fahrenheit": the scale belongs to its unit

# Capitalised, these open a sentence even without a full stop before them: the recogniser sometimes drops it ("clear
# effects And people"). Function words only, since a name can be capitalised anywhere; never "I".
OPENERS = frozenset(
    (STOP | DANGLING | set("there then now well yes no okay this these those it's that's there's we're they're".split())) - {"i"}
)

# A clause starts at these: an unpunctuated run splits before one ("colder | and so we've") rather than at a breath
# inside the clause ("colder and so we've | already").
CLAUSE_OPENERS = frozenset("and but or so because which while although though whereas yet when where unless until".split())

# A phrase starts at these (a preposition, a subject, a relative "that"): the next best place to split a run without a
# clause opener ("those impacts | in heat waves").
PHRASE_OPENERS = frozenset(
    "about across after against around at before behind between by during for from in into on onto over since through "
    "to toward towards under upon with within without that i we they he she you we're we've they're it's".split()
)
