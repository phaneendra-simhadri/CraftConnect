"""Which confirmed fact answers a buyer's question, decided without a model.

One word is not enough: "how much is it" asks for the price, "how much does it weigh" does not. A
fact is used only when the form of the question fits it. Otherwise a model or the maker answers.
"""

import re

from . import grounding

_HOW_LONG = r"\b(how (long|many (hours|days|weeks|months))|days|weeks|time)\b"
_TIME = _HOW_LONG + r"|\b(when|how (soon|fast|quickly))\b"

# The maker never gives a fact about these, although such questions share words with facts.
_ONLY_THE_MAKER = re.compile(
    r"\b(who|whose|where|been|lasts?|lasting|fades?|bleeds?|shrinks?|weighs?|weight|refunds?|returns?|money back|"
    r"free|discounts?)\b"
)
# (topic, patterns that must all be found), first match wins
_RULES = [
    ("care", (r"\b(wash\w*|clean\w*|launder\w*|iron\w*|bleach\w*|dry|care|look after)\b",)),
    ("photo", (r"\b(photo\w*|pictures?|image)\b|\bexact (piece|item|one)\b",)),
    ("delivery", (_TIME, r"\b(deliver\w*|arriv\w*|ship\w*|dispatch\w*|courier|reach|receive|get it)\b")),
    ("price", (r"\b(price\w*|costs?|expensive|cheap)\b|\bhow much (is|are|for)\b", r"^(?!.*\b(deliver|ship))")),
    ("making_time", (_HOW_LONG, r"\b(mak(e|es|ing)|made|weav\w*|woven|craft\w*|produc\w*|finish\w*|takes?)\b")),
    ("process", (
        r"\bhow (is|was|are|were|do|does|did)\b.*\b(made|makes?|woven|weave|built|produced|crafted|created)\b|"
        r"\b(process|technique|method|handmade|handwoven|machine[- ]made)\b",
    )),
    ("material", (
        r"\bmade (of|from|with|using|out of)\b|\b(materials?|fabric|fibre|fiber|yarn|cotton|silk|wool|linen|leather|"
        r"clay|brass|wood|bamboo|dyes?|dyed|plastic|synthetic)\b",
    )),
    ("variation", (r"\b(var(y|ies|iations?)|differ\w*|identical|same|unique|one of a kind|alike)\b",)),
    ("colour", (r"\b(colou?rs?|shades?)\b",)),
    ("cultural", (r"\b(meanings?|means?|symbol\w*|significance|traditions?|traditional|heritage|cultur\w*|motif)\b",)),
]
_RULES = [(topic, [re.compile(p) for p in patterns]) for topic, patterns in _RULES]

_POLITE = re.compile(r"\b(can|could|would|will) you (please )?(tell me|say|explain|confirm|let me know)\b")
_REQUEST = re.compile(
    r"(?<!when )\b(can|could|would|will) you\b|^(hi|hello|hey|and|so|\W)*do you\b|\bcustom|\bavailable in\b|\bcome in\b|"
    r"\b(other|different|another|more) (colou?rs?|sizes?|designs?)\b"
)
_FILLER = set(
    "a an and are at can could did do does for from hello hey hi i in is it its me my of on one or our please so "
    "that the these this those to us was we will would you your".split()
)


def _plain(question: str) -> str:
    text = (question or "").lower().replace("\u2019", "'").replace("'s", " is")
    return _POLITE.sub("", text).strip()


def is_request(question: str) -> bool:
    """ "Can you make it in red?": only the maker can promise something."""
    return bool(_REQUEST.search(_plain(question)))


def topic_of(question: str) -> str:
    """The kind of fact that answers this question, or ""."""
    text = _plain(question)
    if is_request(question) or _ONLY_THE_MAKER.search(text):
        return ""
    return next((topic for topic, patterns in _RULES if all(p.search(text) for p in patterns)), "")


def _key(question: str) -> frozenset:
    words = re.findall(r"[a-z0-9]+", _plain(question))
    return frozenset(grounding.stem(w) for w in words if w not in _FILLER) or frozenset(words)


def same_question(one: str, other: str) -> bool:
    """The same words apart from filler. An answer about pink must not be reused for red."""
    return _key(one) == _key(other)
