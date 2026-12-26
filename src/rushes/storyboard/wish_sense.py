"""What a sentence is that asks for no change by itself: it wants something to stay, or it is a reason or a remark, or it is
not understood.

Every sentence of a request is read alone and is one of four (``wish_words.read``): a clear request, a reason or remark, one
that keeps or takes back something, or not understood. Only one that keeps or takes back can stop a clear request beside it. So
the words here are few and plain: a sentence that is not surely about staying is a remark or not understood, and stops nothing.

``senses`` gives the kinds: ``stay`` ("the city must be in it", "we can't lose him"), ``need`` ("I need the city"), ``praise``
("everybody loves the city": a remark, and stops nothing, but a part that is praised is no first choice), ``remark`` ("they are boring", "thanks") and ``""`` for what is not understood.

Invariants:
- A refusal to put something back never brings it back. Test: tests/test_storyboard_wish_rules.py::test_a_refusal_cannot_restore_a_part
- A reason or a remark is never taken for a wish that something stays. Test: tests/test_storyboard_wish_words.py::test_a_reason_keeps_nothing
- What says that something has to stay is never taken for a remark. Test: tests/test_storyboard_wish_words.py::test_what_has_to_stay
"""

from __future__ import annotations

import re

_LONG = [(re.compile(p), x) for p, x in (
    (r"’", "'"), (r"[“„\"«][^“”„\"«»]*[”\"»]", "this-one"), (r"\bdont\b", "do not"), (r"\bcannot\b", "can not"), (r"\bcan't\b", "can not"), (r"\bwon't\b", "will not"),
    (r"\bain't\b", "is not"), (r"n't\b", " not"), (r"\bi'm\b", "i am"), (r"'re\b", " are"), (r"'ve\b", " have"), (r"'ll\b", " will"), (r"\b(i|we|you|they|he|she|it)'d\b", r"\1 would"),
    (r"\b(it|that|this|there|here|what|who|he|she|everything|one|bit|part)'s\b", r"\1 is"),
    (r"\b(?:really|very|absolutely|definitely|simply|truly|certainly|just|quite|so|still|also|always|honestly|totally|completely|actually|pretty|rather|kind of|sort of|a bit|a little|ever|even)\b(?= \w)", ""),
)]  # fmt: skip


def plain(text: str) -> str:
    """Small letters, long forms and no words that only stress: "It's really a must" is "it is a must"."""
    text = text.lower()
    for shape, word in _LONG:
        text = shape.sub(word, text)
    text = " ".join(text.split()).strip(" ,;:.!?-–—()…")
    return re.sub(r"^(?:(?:thanks?(?: you)?|ok|okay|yes|yeah|well|oh|hm+|and|now)\b[, .]+)+(?=\S)", "", text)


_IT = r"(?:it|them|him|her|this|that|these|those|both|this-one|all of (?:it|them|this))"
_THE = rf"(?:{_IT}\b|(?:the|my|our|his|their|your|every|all|parts?|number|#|\d+)\b|\#)"
_IN = (
    r"(?:in(?: (?:it|this|there|here|the (?:final |finished )?(?:video|film|movie|story|cut|edit|version|mix)))?|there|somewhere)"
)
_GONE = r"(?:go|goes|going|gone|cuts?|remove[ds]?|drop(?:s|ped)?|lost|loses?|losing|touch(?:ed|es)?|delete[ds]?|skip(?:s|ped)?|forget|forgotten|left out|leave out|leave|taken out|taken away|take out|throw(?:n)? (?:out|away)|missing|missed|sacrificed?|disappear|vanish)"
_HAS_TO = r"(?:must|should|shall|has to|have to|has got to|have got to|needs? to|ought to|got to|will|may|can|could|is to|are to|wants? .+ to|(?:would )?like .+ to|love .+ to)"
# after "stay": "the city stays in", but not "it should stay interesting"
_SO = r"(?=$|,|;| in(?=$|,| (?:it|this|here|there|too|please|though|of course|at all|no matter|because|since|for|the (?:final |finished )?(?:video|film|movie|story|cut|edit|version|mix))\b)| (?:as|there|here|put|too|untouched|please|of course|no matter|whatever|whatsoever|because|since|where|and|but|for sure|at|with us|the way)\b)"

# what people keep that is in no video: "I need to keep my job"
_IDIOM_KEPT = r"people|job|costs?|change|voice|eyes?|mind|attention|audience|viewers?|interest|promise|word|peace|track|time|distance|cool|calm|balance|spirits?|hopes?|budget"
KEPT_ELSEWHERE = re.compile(rf"keep (?:(?:the|my|our|his|her|their|your|an|a) )?(?:\w+ )?(?:{_IDIOM_KEPT})\b", re.I)

_ELSEWHERE = re.compile(  # it is good, and not for this video
    r"\b(?:another|other|different|separate|next|later|its own|second|new|follow-up|sequel|longer) (?:video|film|movie|time|day|one|story|project|place|occasion|episode|clip|cut|version)\b|"
    r"\b(?:elsewhere|some ?day|for later|for another|on its own|used? (?:it|them|that|this) (?:later|before|already))\b|\b(?:keep|save|put) (?:it|them|him|her|this|that) (?:for|in) (?:the|my|our) (?!(?:whole |final |finished )?(?:video|film|movie|story|cut|edit|version|beginning|start|end|middle)\b)|\b(?:keep|save|need|want|use) \S+(?: \S+)? for (?:later|another|a|my|the next|some)\b"
)
_STAYS = re.compile(
    rf"(?<!nobody )(?<!no one )\b(?:stays?|remains?|survives?|be kept|is kept|are kept){_SO}|"
    rf"\b{_HAS_TO} (?!not\b|never\b)(?:\w+ )?(?:be|appear|feature|come|make it|get) (?:kept|included|left (?:in|alone)|shown|seen|heard|{_IN})(?=$|,| )|"
    rf"(?<!not )(?<!never )\b(?:want|need|like|love|have|see|leave|must|should)\b(?!.*\b(?:less|no|fewer|not|out)\b).*\b(?:in (?:it|there|the (?:final )?(?:video|film|movie|story|cut)))$|"
    rf"\bis there for a reason\b|\bmake it into\b|\b(?:has|have|deserves?|needs?|earned|keeps?) (?:a|its|his|her|their) (?:place|spot)\b|(?<!not )\bbelongs? (?:in|here|there|to (?:it|the))\b|"
    rf"\b(?:neither|nobody|no one|no circumstances|nothing)\b.*\b{_GONE}\b|\b(?:cut|remove|drop|leave out|lose|skip|take out|delete)\b (?:anything|whatever)(?: you (?:want|like))?,? (?:but|except)\b|"
    rf"\b(?:hands off|untouchable|untouched|sacred|non-negotiable|off limits|leave {_THE}.* alone)\b|"
    r"^put (?:it|them|him|her) back\b|^show (?:it|them|him|her) \w+|"
    # what somebody would miss, or asks to keep
    rf"(?<!not )\b(?<!no one )(?<!nobody )would (?:\w+ )?miss {_THE}|(?<!not )\bwould (?:\w+ )?(?:hate|be (?:sorry|sad|a (?:shame|pity)|lost))\b.*?(?:\b{_GONE}\b|\bout\b|\bwithout\b)|\bwould kill\b|\bpromised?\b.*\bin (?:it|there|the (?:video|film))$|"
    rf"(?<!not )(?<!never )\b(?:keep|protect|preserve|hold on to|hang on to|spare) (?!{_IT}\b(?! all\b|{_SO})){_THE}(?!.*\b(?:short|shorter|simple|light|lively|moving|going|under|below|quiet|calm|brief|out|away|up|tight|in mind|down|low|high|minutes?|seconds?|repeat\w*|talking|saying|coming|asking|video|film|length|pace|energy|tone|flow|{_IDIOM_KEPT})\b)|"
    r"\b(?:want|like|love|hope|rather|need|wish|have) to keep$"
)
_NEGATIVE_STAY = re.compile(
    rf"(?:(?:please|we|i|you) )?(?:can|could|do|should|must|will|would) (?:not|never) "
    rf"(?:(?:want to )?(?:{_GONE}|do without) (?:anything|{_THE}[^,]*)|(?:leave|take|cut) anything out|want {_THE}[^,]* to {_GONE})|"
    rf".+? (?:must|should|shall|may|can|could|ought|do|is|are|to|would|will) (?:not|never) (?:to )?(?:be |get )?"
    rf"(?:{_GONE}|up for discussion|negotiable|optional)(?: anywhere| though| please)?|"
    rf"not a (?:word|second|bit|line|moment) .+ {_GONE}|(?:but |and |just |only )*not {_THE}.*"
)
_NEEDED = re.compile(
    r"^(?!.*\b(?:not|never|nobody|no one|hardly|who)\b.*\b(?:need|want)).*\b(?:need|needs|want|wants)(?: to (?:see|have|hear|show))? (?:it|them|him|her|this|that|these|those|both)(?=$|,| (?:in|there|because|too|as well|so much|badly|all)\b)(?!.* (?:shorte\w+|by)\b)|"
    rf"^(?!.*\b(?:not|never|nobody|no one|hardly|who)\b.*\b(?:need|want)).*\b(?:need|needs|want|wants)(?: to (?:see|have|hear|show))? (?!(?:it|them|him|her|this|that|these|those|both)\b){_THE}(?!.* (?:to|short|shorter|shortened|longer|less|fewer|more|gone|out|different|louder|quieter|faster|slower|better|smaller|way|minutes?|seconds?|time|by|done|ready|finished|today|tomorrow|soon|now)\b)|"
    r"\b(?:is|are|am|be|as) (?:the only thing |all |both )?(?:a must(?:-have)?|must-haves?|needed|required|essential|necessary|indispensable|mandatory|obligatory|vital|crucial)\b(?! (?:to|that|for \w+ to|if)\b)|"
    rf"\b(?:no|nothing|not|empty|pointless|falls apart|lost)\b(?: \w+)? without {_THE}|^without {_THE}.*\b(?:nothing|no (?:video|film|story|point)|pointless|empty|falls apart|makes no sense|does not (?:work|make sense))\b"
)
_AGAINST = re.compile(
    r"\b(?:boring|bores?|dull|weak(?:est)?|dry|flat|dragg?(?:s|ing|y)?|repeat\w*|repetiti\w+|redundan\w+|duplicate|twice|again and again|already (?:said|covered|know\w*|told|heard)|same (?:thing|story|as|point|idea)|confus\w+|distract\w*|unnecessary|irrelevant|unimportant|pointless|useless|superfluous|unclear|"
    r"off[- ]topic|beside the point|side (?:note|story|issue)|detour|digress\w*|old news|outdated|out of date|no longer|no sense|wrong|incorrect|false|not true|bad|badly|worst|worse|poor|terrible|awful|horrible|ugly|embarrass\w*|awkward|private|personal|sensitive|secret|confidential|"
    r"hates?|dislikes?|annoy\w*|tired|sick of|fed up|wastes?|tedious|silly|stupid|cheesy|lame|noisy|mumbl\w+|blurry|shaky|hard to (?:follow|hear|understand)|slow\w*|lengthy|long-winded|rambl\w+|mess\w*|clutter\w*|fill?er|enough|"
    r"nothing (?:to do with|new|happens|interesting)|add(?:s|ed)? (?:nothing|little)|leads nowhere|go(?:es)? nowhere|goes? on (?:forever|too long|and on)|takes? (?:too|a lot|ages|forever)|loses? (?:people|viewers|me|the|momentum|focus)|kills? the|spoils?|ruins?|breaks? the|interrupts?|hurts?|"
    r"(?:better|fine|good|stronger|works?|well|shorter|clearer|nicer) without|without (?:it|them|him|her|that)|do without|less (?:important|interesting|relevant)|could be cut|can go|not (?:\w+ )?(?:need\w*|necessary|important|essential|crucial|relevant|interest\w*|good|great|funny|special|strong|work|matter|fit|belong|help|like|love|enjoy|want|care|add|mind|miss|think|get|see|part of|go with|make (?:any )?sense|about|the (?:point|topic|best|heart|core)|my favou?rite|worth|useful|convinc\w+|a (?:must|good|great)|new|true|clear|right)|"
    r"never (?:\w+ )?(?:liked?|loved?|worked|cared|mattered|wanted|needed)|(?:nobody|no one|none|hardly any\w*|few|no viewer|who) (?:\w+ )?(?:cares?|needs?|likes?|loves?|wants?|watch\w*|understands?|knows?|asked|gets?|will|would|remembers?))\b|"
    r"\btoo (?!important|good|precious|valuable|beautiful|dear)\w+|\b(?:is|are|was|were|feels?|gets?|seems?) (?:far |much |way )?(?:long|old|sad|off|out|short|loud|quiet|empty|thin|over)\b"
)
_LOVED = re.compile(
    rf"\b(?:important\w*|matters?|counts?|loves?|loved|adores?|enjoys?|(?<!would )(?<!looks )(?<!sounds )(?<!feels )likes? {_THE}(?! (?:video|film|story|rest|idea|plan|result))|favou?rites?|gold(?:en)?|precious|priceless|great|good|nice|best|strong(?:est)?|fond|attached|proud|wonderful|beautiful\w*|lovely|gorgeous|brilliant|fantastic|perfect|excellent|amazing|awesome|"
    r"special|unmatched|unique|worth|means? (?:a lot|the world|so much|everything|much)|heart|core|soul|backbone|highlight|(?:what|why|reason) .*(?:about|we made|he|she|people|care)|the (?:whole )?(?:point|reason|key)|insists? on (?!it\b|that\b|this\b)|funny|hilarious|touching|moving|interesting|fascinating|gripping|magic\w*|"
    r"key|explains? (?:a lot|so much|everything|it all)|life's work|care about|dear to|charm\w*|gem|works (?:well|best|great))\b"
)
# "that would be great", "it is important that ...": this is about the request, not about a part
_OF_THE_PLAN = re.compile(
    r"^(?:that|this) (?:is|was|would be|will be|sounds|looks|works|should be|should do)(?: \w+)?(?: (?:great|good|perfect|fine|nice|ok|okay|lovely|wonderful|better|best|it|all|enough|easier|helpful|awesome|amazing))(?: (?:for (?:now|today|me|us)|thanks?|already|then|of you))?$|"
    r"^it (?:is|would be|will be|works|looks|gets) (?:\w+ )?(?:better|best|good|great|nice|important|easier|fine|enough|perfect|stronger|clearer|lovely)(?: \w+)? (?:that|to|if|when|like|this way|that way|now|then|for (?:me|us|him|her|them|people|viewers) to)\b|"
    r"^(?:great|good|perfect|nice|lovely|excellent|well done|good (?:job|work)|nice (?:job|work)|looks? (?:good|great)|sounds good|good luck)$|\b(?:great|good|nice|best) (?:job|work|start|idea|way|day|luck|weekend|if|to)\b"
)
_COURTESY = re.compile(
    r"\b(?:thanks?|thank you|thx|cheers|sorry|hope\w*|let me know|ready|finished|deadline|today|tomorrow|tonight|this week|next week|asap|soon|school|homework|project|my (?:boss|client|teacher|team)|meeting|upload\w*|post(?:ed|ing)?|publish\w*|youtube|show it|see it|watch it|"
    r"(?:that|this) is (?:all|it)|i (?:am|was) (?:not )?(?:happy|tired|new)|as (?:discussed|agreed)|you (?:can|will)|make sure it|help\w*|we have to|time|people|viewers|audience|everybody|everyone)\b"
)
_REASON = re.compile(
    r"^(?:because|since|as|that is why|the reason is|after all|so (?:that )?(?:it|we|people|the)|to (?:save|win|gain|make|get|keep))\b"
)
_NOT = re.compile(r"\b(?:not|no|never|nobody|nothing|none|hardly|without|barely|neither|less|only|instead of)\b")
# how it should be, and not that it should stay: "it should stay interesting"
_SHOULD_BE = re.compile(
    rf"\b(?:{_HAS_TO}|to) (?:be|stay|remain|get|feel|become|look|sound|run|keep) (?:more |less |a |an )?\w+(?: \w+)?$"
)
_CLAUSES = re.compile(
    r"\s*(?:,|;|\bbut\b|\bhowever\b|\band\b|\bwhile\b|\bthough\b|\byet\b|\bbecause\b|\bsince\b)\s+(?:(?:but|and|yet|then)\s+)?",
    re.I,
)


# it asks for something, whatever else it says: "make it less boring", "the ending should be less dull"
_ORDERS = re.compile(
    r"^(?:please |just |maybe |perhaps |then |also |(?:can|could|would|will) (?:you|we) (?:please )?|let us |try to |only |do not |never )*(?:make|cut|remove|leave|take|drop|skip|delete|trim|shorten|add|show|use|fix|turn|change|tell|give|put|let|try|get|mute|"
    r"move|bring|start|end|open|begin|finish|close|swap|replace|find|pick|choose|speed|slow|focus|talk|include|keep|avoid|do|be|stop|lose|raise|lower|play|set|write|colou?r|zoom|blur|mix|split|merge|explain|check|look for|less|more|fewer)\b(?! it (?:is|was)\b)|"
    r"\b(?:should|must|shall|needs? to|has to|have to|ought to) (?!know|understand|see|say|admit)\w+|\bplease\b"
)


NEGATION = re.compile(r"\b(?:not|never|dont|cannot|no (?:need|reason|point))\b|n['’]t\b", re.I)


_REASON_TO_CUT = re.compile(
    rf"(?:(?:we|i|they|you) (?:do not|never) (?:think (?:we|i|they|you) )?(?:need|have|want) to|(?:there is )?no (?:need|reason) to) "
    rf"(?:keep|show|include|use) {_IT}(?: in(?: the (?:video|film))?)?|"
    rf"(?:.+ )?keep {_THE}.* (?:private|confidential|secret|a secret|between us|to (?:myself|ourselves))"
)


def _kind(said: str) -> str:
    if _REASON_TO_CUT.fullmatch(said) or re.fullmatch(
        r"never mind .+|do not forget (?:it|that|this)(?: this time| again)?", said
    ):
        return "remark"
    kind = _says(said)
    return "" if kind == "remark" and _ORDERS.search(said) and not _REASON.match(said) else kind


# words of staying that ask for nothing to stay: "I know you like it", "no reason to keep it", "I'd love that", "keep it up"
_NO_WISH = re.compile(
    r"^(?:the )?(?:rest|others?)\b|^everything else\b|^(?:no|without) (?:doubt|a doubt|any doubt|problem|worries|rush|hurry|reason|need|point|way|sense|idea|offen[cs]e|question|matter|kidding)\b|\b(?:no|not any) (?:reason|need|point|sense) (?:to|in|for)\b|"
    r"\byou (?:\w+ )?(?:like|love|want|enjoy|need|prefer)\b|\b(?:\w+) would (?:\w+ )?(?:love|like|appreciate|prefer|enjoy) (?:that|this|it)\b(?! (?:to stay|in|back))|"
    r"^(?:that|this) (?:would|will|could|might)\b|^(?:that|this) is (?:\w+ )?(?:important|essential|crucial|vital|necessary|needed|a must|key)(?: (?:to|for) (?:me|us|him|her|them))?$|"
    r"\byour favou?rite\b|\bknows? (?:that )?(?:it|they|he|she|this|that)\b|^(?:do not|never) forget(?: (?:it|that|this)\b.*)?$|^keep it up\b|^keep up\b|\b(?:should|must|could|would) (?:not|never) have\b|"
    r"\b(?:stays?|remains?|keep \S+|put \S+ back) (?:if|unless|until|when|or)\b"
)
# "anything but the snow can go"
_ALL_BUT = re.compile(
    r"^(?:anything|everything|all|whatever)(?: else)?(?: in it)? (?:but|except(?: for)?|other than|apart from|besides) (.+?) (?:can|may|could|should|must|has to|have to|is to) (?:go|be (?:cut|removed|dropped|left out|taken out))$"
)


_CUT_BUT = re.compile(r"\b(?:cut|remove|drop|leave out|lose|skip|take out|delete)\b (?:anything|whatever)\b.*\b(?:but|except)\b")
_STAY_BUT = re.compile(
    r"^(?:anything|everything|all)\b.*\b(?:but|except|other than|apart from)\b"
)  # the one that is named may well go


def _says(said: str) -> str:
    if _ALL_BUT.match(said) or _CUT_BUT.search(said):
        return "stay"
    if _STAY_BUT.match(said):
        return ""
    if _NO_WISH.search(said):
        return "remark"
    if _ELSEWHERE.search(said) or _OF_THE_PLAN.search(said):
        return "remark"
    if NEGATION.search(said):
        if _NEGATIVE_STAY.fullmatch(said) and not re.search(r"\b(?:if|unless|until|when|or)\b", said):
            return "stay"
    elif _STAYS.search(said):
        return "stay"
    elif _NEEDED.search(said):
        return "need"
    if _AGAINST.search(said):
        return "remark"
    if _LOVED.search(said) and not _NOT.search(said) and not _SHOULD_BE.search(said):
        return "praise"
    return "remark" if _REASON.match(said) or _COURTESY.search(said) else ""


def _both(said: str) -> bool:
    """Whether a sentence speaks for something and against something: "it is nice, but too long"."""
    return bool(_AGAINST.search(said) or _ELSEWHERE.search(said)) and bool(
        _LOVED.search(said) or _STAYS.search(said) or _NEEDED.search(said)
    )


def senses(text: str) -> list[tuple[str, str]]:
    """``(kind, words)`` of a sentence, or of each of its halves where one speaks for something and the other against it."""
    said = plain(text)
    pieces = [x for x in _CLAUSES.split(text) if x and x.strip()]
    if len(pieces) > 1 and _both(said):
        rows = [(kind, x) for x in pieces if (kind := _kind(plain(x)))]
        if rows:
            return rows
    return [(_kind(said), text)]


_ONE = r"it|its|he|him|his|she|her|that|this|former|latter|first|second"
_SOME = r"they|them|their|these|those|both|neither|all of (?:it|them)|each of (?:it|them)|(?:first|second|last) of (?:these|them|those)"
_SUBJECT = re.compile(
    rf"^(?:(?:and|but|because|since|as|for|well|oh|honestly|frankly|sadly|to me|for me|i think|i feel|i find|i believe|we think|although|though|so)[, ]+)*(?:({_SOME})|({_ONE}))\b(?! (?:video|film|movie|story|storyboard|cut|way|time))"
)
_OBJECT = re.compile(rf"\b(?:({_SOME})|({_ONE}))\b(?! (?:video|film|movie|story|storyboard|cut|way|time)\b)")


def points(text: str) -> tuple[str, bool]:
    """What a sentence points back to: "one" ("it", the last part that was named), "many" ("they", "both") or "", and
    whether it is the subject, so that nothing else in the sentence is what is spoken of."""
    said = plain(text)
    if re.search(r"\bit all\b|\ball of it\b", said):
        return "", False
    if m := _SUBJECT.match(said):
        return "many" if m[1] else "one", True
    m = _OBJECT.search(
        re.sub(
            r"\bin (?:it|there|this)\b|\b(?:make|let|tell|get) it\b|\bof it\b|\bit is (?:all )?about\b|\bwithout .*\bit is\b",
            " ",
            said,
        )
    )
    return ("many" if m[1] else "one") if m else "", False


_ASKS_FOR = re.compile(
    r"\b(?:must|should|shall|can|could|would|may|need|needs|want|wants|have to|has to|please|let|make|maybe|or|if|unless|when)\b"
)
_TELLS = re.compile(
    r"^(?:(?:and|but|because|since|well|oh|honestly|frankly|sadly|i think|i feel|i find|i believe|although|though|so)[, ]+)*(?:it|they|he|she|that|this|these|those|there|i|we|you|nobody|no one|everybody|everyone|people|some|most|all|the|my|our|his|her|their|a|an)\b.* "
)


def tells(text: str) -> bool:
    """Whether a sentence only tells something ("he stutters", "it was raining") and asks for nothing."""
    said = plain(text)
    if re.match(rf"(?:{_SOME}|{_ONE})\b", said):
        return "?" not in text and not re.search(r"\b(?:must|should|shall|needs?|has to|have to)\b", said)
    return len(said.split()) > 3 and bool(_TELLS.match(said)) and not _ASKS_FOR.search(said) and "?" not in text


def of_the_request(text: str) -> bool:
    """Whether a remark is a courtesy, or about the request and not about the video."""
    said = plain(text)
    return bool(_OF_THE_PLAN.search(said) or _COURTESY.search(said)) and not _AGAINST.search(said)
