import re

QUESTIONS = [
    {
        "key": "identity",
        "required": True,
        "question": "Let's build your listing. What is this piece called, and what is it?",
        "quick_replies": ["It's a handwoven shawl"],
    },
    {
        "key": "colour",
        "required": True,
        "question": "What colour(s) is it? Describe the main colours.",
        "quick_replies": ["Indigo blue and off-white"],
    },
    {
        "key": "material",
        "required": True,
        "question": "What is it made from? Tell me the materials and dyes.",
        "quick_replies": ["Handspun cotton with natural indigo dye"],
    },
    {
        "key": "making_time",
        "required": True,
        "question": "Roughly how long does one piece take to make?",
        "quick_replies": ["About two weeks per piece"],
    },
    {
        "key": "delivery",
        "required": True,
        "question": "After an order, roughly how long until it is delivered?",
        "quick_replies": ["Made to order; ships in about 3-4 weeks"],
    },
    {
        "key": "care",
        "required": True,
        "question": "How should a buyer care for it? Say exactly what is safe (and unsafe).",
        "quick_replies": ["Hand wash cold, dry in shade, never machine wash"],
    },
    {
        "key": "process",
        "required": False,
        "question": "How is it made, step by step?",
        "quick_replies": ["Handwoven on a pit loom"],
    },
    {
        "key": "variation",
        "required": False,
        "question": "What naturally varies from piece to piece?",
        "quick_replies": ["Dye shade and weave texture vary slightly"],
    },
    {
        "key": "photo",
        "required": True,
        "question": "Is the photo the exact piece the buyer receives? Is it one of a kind?",
        "quick_replies": ["Yes, the photo is the exact piece and it's one of a kind"],
    },
    {
        "key": "cultural",
        "required": True,
        "question": "Does the pattern have a cultural meaning? Share only what is truly known.",
        "quick_replies": ["It is a family motif; I won't describe meaning I can't confirm"],
    },
    {
        "key": "price",
        "required": True,
        "question": "What is the price of this piece?",
        "quick_replies": ["1200"],
    },
]

REQUIRED_KEYS = [q["key"] for q in QUESTIONS if q.get("required")]
OPTIONAL_KEYS = [q["key"] for q in QUESTIONS if not q.get("required")]

YES_WORDS = {"yes", "y", "yeah", "yep", "confirm", "confirmed", "ok", "okay", "sure"}
CONFIRM_WORDS = YES_WORDS | {"correct", "right"}
DENY_WORDS = {"no", "n", "nope", "not", "wrong", "incorrect", "edit", "change", "but"}
PUBLISH_WORDS = {"publish", "done", "finish", "share", "ready"}
WAIT_WORDS = {"no", "not", "dont", "never", "cant", "cannot", "wait", "yet", "later"}
# Words that add nothing to a short reply: "yes that is all correct", "I am done now".
FILLER_WORDS = set(
    "a all am and are can good i im is it its lets link listing looks my now of page please so thank thanks "
    "that thats the there this to we you".split()
)
RETRY_PHRASES = {
    "no",
    "n",
    "nope",
    "wrong",
    "incorrect",
    "edit",
    "change",
    "no, let me fix it",
    "let me fix it",
    "fix it",
}
FIX_PHRASES = RETRY_PHRASES | {"fix", "fix something", "correction", "change something"}
NEW_LISTING_PHRASES = {"new listing", "start over", "restart", "start a new listing", "new piece", "another listing"}

# The parts of a listing a maker can correct, by the name shown to them.
PARTS = {
    "name": "identity",
    "colour": "colour",
    "material": "material",
    "making time": "making_time",
    "delivery": "delivery",
    "care": "care",
    "process": "process",
    "variation": "variation",
    "photo": "photo",
    "meaning": "cultural",
    "price": "price",
}
PART_NAMES = {key: name for name, key in PARTS.items()}
_PART_WORDS = {
    key: set(words.split())
    for key, words in {
        "identity": "name named called title",
        "colour": "colour colours color colors coloured colored",
        "material": "material materials fabric cotton silk wool linen jute clay brass bamboo dye dyes dyed",
        "making_time": "make makes making",
        "delivery": "ship ships shipped shipping deliver delivers delivered delivery arrive arrives arrival "
                    "dispatch dispatched courier",
        "care": "care wash washed washing washable clean cleaned cleaning dry iron ironed soak soap bleach wipe rinse",
        "process": "process woven weave weaving handwoven loom carved cast fired wheel stitched printed",
        "variation": "vary varies variation variations differ differs",
        "photo": "photo picture",
        "cultural": "meaning motif pattern symbol symbolises tradition traditional",
        "price": "price priced cost costs rupees rupee rs inr",
    }.items()
}


def normalize(text: str) -> str:
    return (text or "").replace("\u2019", "'").strip().lower()


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z]+", normalize(text).replace("'", ""))


def is_confirm(text: str) -> bool:
    """A plain yes. "The correct price is 1500" is a new answer, not a yes to the old one."""
    words = _words(text)
    if not words or set(words) & DENY_WORDS:
        return False
    return words[0] in YES_WORDS or (
        bool(set(words) & CONFIRM_WORDS) and set(words) <= CONFIRM_WORDS | FILLER_WORDS
    )


def is_greeting(text: str) -> bool:
    return normalize(text).strip(".! ") in {"hi", "hello", "hey", "namaste"}


def is_publish(text: str) -> bool:
    """"Publish" or "I am done", but not "ready in two weeks" or "don't publish yet"."""
    words = set(_words(text))
    if words & WAIT_WORDS:
        return False
    return "publish" in words or (
        bool(words & PUBLISH_WORDS) and words <= PUBLISH_WORDS | CONFIRM_WORDS | FILLER_WORDS
    )


def is_retry(text: str) -> bool:
    return normalize(text).rstrip(".! ") in RETRY_PHRASES


def is_fix(text: str) -> bool:
    return normalize(text).rstrip(".! ") in FIX_PHRASES


def is_cancel(text: str) -> bool:
    return normalize(text).rstrip(".! ") in {"cancel", "never mind", "nevermind", "stop"}


def is_new_listing(text: str) -> bool:
    norm = normalize(text).rstrip(".! ")
    if norm in {"new", "start", "again", "restart"}:
        return True
    return any(phrase in norm for phrase in NEW_LISTING_PHRASES)


def named_part(text: str) -> str:
    """The part a maker picked by name, or ""."""
    return PARTS.get(" ".join(_words(text)).replace("color", "colour"), "")


def mentions(part: str, text: str) -> bool:
    return bool(_PART_WORDS[part] & set(_words(text)))


def find_part(text: str) -> tuple[str, str]:
    """Which part a correction is about, and its text. The part is "" unless exactly one fits."""
    text = re.sub(r"(?i)^\s*(no|nope|sorry|actually)\s*,\s*", "", text)
    label, colon, rest = text.partition(":")
    if colon and rest.strip() and named_part(label):
        return named_part(label), rest.strip()
    words = set(_words(text)) | ({"rs"} if "\u20b9" in text else set())
    found = [key for key, part_words in _PART_WORDS.items() if words & part_words]
    return (found[0] if len(found) == 1 else ""), text
