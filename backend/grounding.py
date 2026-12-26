"""Checks a claim against the maker's confirmed facts, without asking a model.

The model that audits a listing can be wrong, so its "supported" is only a proposal. Here a claim
passes when everything checkable in it also appears in the facts:

* numbers and durations, with delivery times compared only to delivery facts;
* names in the middle of a sentence, such as places;
* words that promise something (materials, care, methods, origin, awards, meaning), with the same
  yes or no: "never machine wash" does not support "machine wash".

In strict mode every word that carries meaning must be in the facts. Titles, materials and care use
it, because one wrong word there misleads a buyer. Elsewhere, wording outside the list is allowed.
"""

import re

_IRREGULAR = {
    "dyed": "dye", "dyes": "dye", "dyeing": "dye", "dried": "dry", "dries": "dry",
    "woven": "weave", "wove": "weave", "weaving": "weave", "weaver": "weave",
    "spun": "spin", "made": "make", "fibre": "fiber", "coloured": "color", "colour": "color",
    "colours": "color", "carved": "carve", "threw": "throw", "thrown": "throw", "children": "child",
    "women": "woman", "men": "man", "gilded": "gold", "golden": "gold", "wooden": "wood",
    "woollen": "wool", "silken": "silk", "kept": "keep", "different": "differ", "variation": "vary",
    "variations": "vary", "shown": "show", "arrival": "arrive", "delivery": "deliver", "deliveries": "deliver",
}
_SUFFIXES = ("ability", "able", "ings", "ing", "ers", "ied", "ies", "ed", "es", "er", "ly", "s")


def stem(word: str) -> str:
    word = _IRREGULAR.get(word, word)
    stripped = True
    while stripped:  # "delivered", "deliver" and "delivers" must all end up the same
        stripped = False
        for suffix in _SUFFIXES:
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                word = word[: -len(suffix)] + ("y" if suffix in ("ied", "ies") else "")
                stripped = True
                break
    if len(word) > 4 and word[-1] == word[-2] and word[-1] not in "ls":
        word = word[:-1]
    return re.sub(r"is$", "iz", word[:-1] if word.endswith("e") and len(word) > 3 else word)


def _stems(words: str) -> frozenset:
    return frozenset(stem(w) for w in words.split())


_NUMBERS = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
} | {"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "hundred": 100, "thousand": 1000, "dozen": 12}
_HOURS = {"minute": 1 / 60, "hour": 1, "day": 24, "week": 168, "month": 720, "year": 8760}

_PROMISES = _stems(
    # materials
    "cotton silk wool linen jute hemp leather suede cashmere pashmina merino mohair bamboo cane rattan "
    "wood teak rosewood mango sandalwood walnut sheesham oak pine clay terracotta ceramic porcelain "
    "stoneware brass bronze copper silver gold steel iron metal glass stone marble bone horn ivory shell "
    "bead pearl gem lac zari sequin polyester acrylic nylon synthetic viscose rayon plastic resin enamel "
    "glaze varnish lacquer lead nickel azo indigo madder turmeric natural vegetable chemical organic pure "
    "genuine real solid recycled handspun velvet satin coir wax canvas lining backing coating "
    # methods
    "loom weave spin embroider print carve cast forge hammer wheel kiln fire smoke stitch knit crochet "
    "quilt mould machine factory "
    # care and safety
    "wash dry clean iron bleach detergent soap tumble soak shade sunlight dishwasher microwave oven "
    "freezer water waterproof resistant wring steam scrub polish fade shrink stain food safe toxic "
    "hypoallergenic durable lifetime unbreakable strong "
    # meaning and age
    "symbol symbolise symbolic meaning signify represent auspicious prosperity fortune luck lucky sacred "
    "ritual blessing blessed heritage tradition traditional ancestor ancestral ancient antique vintage "
    "tribe tribal god goddess temple festival wedding bride protect evil energy fertility purity spiritual "
    "legend myth century generation royal king queen maharaja palace dynasty "
    # people, origin and praise
    "award winner certified unesco national international famous renowned celebrated master expert best "
    "finest luxury premium authentic guarantee warranty refund return eco sustainable biodegradable vegan "
    "exclusive rare limited government registered cooperative ngo charity donate family village father "
    "mother grandfather grandmother daughter son wife husband woman man child "
    # the exact piece
    "exact identical oneofakind unique sample "
    # offers
    "freeofcharge discount sale voucher coupon bonus bargain cashback giveaway"
)
# Says that something is not so, for the rest of its clause.
_NEGATORS = {"never", "not", "no", "nothing", "none", "neither", "nor", "avoid", "without", "cannot", "non", "away", "free"}

# "Free" usually means "without" ("azo-free"). In "it is free" or "free delivery" it is an offer.
_OFFERED_FREE = re.compile(
    r"(?i)(^|[.!?:;]\s*|'s\s+|\b(?:is|are|for|gets?|a|with|your|ships?|shipped|delivered|comes?|includes?|"
    r"completely|totally|absolutely)\s+)free\b(?!-)(?!\s+(?:of|from)\b(?!\s+(?:charge|cost)\b))"
    r"|()\bfree(?=\s+(?:shipping|delivery|postage|gifts?|samples?|returns?|wrapping|today|of\s+(?:charge|cost))\b)"
)

_PLAIN = _stems(
    "a an the this that these those it its is are was be been being i we you your yours my our their his "
    "her they he she and or of in on at to for from with by as so then than but also only just very each "
    "every all any some one piece item product maker artisan make handmade handcrafted hand craft create "
    "use using care please keep will would can may should must has have had do does when where which who "
    "while because if into over under after before about around made up out own through between both more "
    "most much many such like well"
) | _NEGATORS

# "Each piece varies" supports "unique" and "no two are identical", never "all are identical".
_FOLLOWS_FROM_VARYING = {(stem("unique"), True), (stem("identical"), False)}
_VARYING = {(s, True) for s in _stems("vary differ difference unique")} | {
    (s, False) for s in _stems("identical alike same")
}

_DELIVERY = _stems("ship shipping deliver delivery dispatch arrive arrival courier post")
_MAKING = _stems("make weave craft create finish produce carve print cast")


def _normalise(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", ", ")
    text = re.sub(r"(?i)\bcan't\b", "cannot", text)
    text = re.sub(r"(?i)n't\b", " not", text)
    text = _OFFERED_FREE.sub(lambda m: (m[1] or "") + "freeofcharge", text)
    text = re.sub(r"(?i)'s\b", "", text)
    text = re.sub(r"(?i)\bone[ -]of[ -]a[ -]kind\b", "oneofakind", text)
    text = re.sub(r"(?i)\bin (\w+) water\b", r"\1", text)  # "wash in cold water" is "wash cold"
    text = re.sub(r"(?i)\bno two\b", "no", text)  # "no two are alike" is not a count
    text = re.sub(r"(?i)\bfeel free\b", "feel welcome", text)
    text = re.sub(r"(?i)\bhand(?=(woven|loom|spun|made|crafted|carved|printed|painted|knit)\w*)", "hand ", text)
    return re.sub(r"(?<=\d),(?=\d)", "", text)


def _statements(text: str) -> str:
    """The text without its questions: "Is it washable?" promises nothing."""
    parts = re.split(r"(?<=[.!?])\s+|\n+", _normalise(text))
    return " ".join(re.sub(r"^\s*[QA]:\s*", "", p) for p in parts if not p.rstrip().endswith("?"))


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z]+|\d+(?:\.\d+)?", text.lower())


def _signed_stems(text: str) -> set:
    """Every word as (stem, is it said positively?)."""
    found = set()
    for clause in re.split(r"[,;:.!?()]|\bbut\b", text.lower()):
        positive = True
        words = _words(clause)
        for word, after in zip(words, [*words[1:], ""]):
            # "free of azo" is about what follows, "azo-free wool" is not
            if word in _NEGATORS and (word != "free" or after in ("of", "from")):
                positive = False
            found.add((stem(word), positive))
    # "azo-free" and "no azo" say the same thing
    for word in re.findall(r"([a-z]+)[ -]free\b", text.lower()):
        found.discard((stem(word), True))
        found.add((stem(word), False))
    return found


def _value(word: str) -> float | None:
    if word in ("a", "an"):
        return 1
    if word in _NUMBERS:
        return _NUMBERS[word]
    return float(word) if word[0].isdigit() else None


def _measures(text: str) -> tuple[set, set]:
    """Durations in hours, and every other number.

    "one week" equals "7 days", and "3-4 weeks" gives both ends. A unit without a number is kept as
    a word. "one" and "a" are usually not counts ("each one"), so only durations use them.
    """
    words, durations, used = _words(text), set(), set()
    for i, word in enumerate(words):
        hours = _HOURS.get(word.rstrip("s"))
        if hours is None:
            continue
        j, values = i - 1, []
        while j >= 0 and (words[j] in ("to", "or") or _value(words[j]) is not None):
            if _value(words[j]) is not None:
                values.append(_value(words[j]))
                used.add(j)
            j -= 1
        durations |= {round(v * hours, 2) for v in values} or {word.rstrip("s")}
    numbers = {
        _value(w)
        for i, w in enumerate(words)
        if i not in used and w not in ("a", "an", "one") and _value(w) is not None
    }
    return durations, numbers


def _names(text: str) -> set:
    return {w.lower() for w in re.findall(r"(?<=[a-z,;] )[A-Z][a-z]+", text)}


def problem(claim: str, facts: list[dict], strict: bool = False) -> str:
    """Why the facts do not support this claim, or "" when they do."""
    claim = _statements(claim)
    texts = [(f["type"], _normalise(f["text"])) for f in facts]
    said = set().union(*(_signed_stems(t) for _, t in texts))
    known = {s for s, _ in said}

    claim_stems = {stem(w) for w in _words(claim)}
    if claim_stems & _DELIVERY:
        relevant = [t for kind, t in texts if kind == "delivery" or {stem(w) for w in _words(t)} & _DELIVERY]
    elif claim_stems & _MAKING:
        relevant = [t for kind, t in texts if kind != "delivery"]
    else:
        relevant = [t for _, t in texts]
    durations, numbers = _measures(claim)
    if durations - set().union(*(_measures(t)[0] for t in relevant)):
        return "duration not confirmed"
    if extra := numbers - set().union(*(_measures(t)[1] for _, t in texts)):
        return "number not confirmed: " + ", ".join(f"{n:g}" for n in sorted(extra))
    if extra := {n for n in _names(claim) if stem(n) not in known}:
        return "name not confirmed: " + ", ".join(sorted(extra))

    varies = any(kind == "variation" and _signed_stems(t) & _VARYING for kind, t in texts)
    for word, positive in sorted(_signed_stems(claim)):
        if word in _PROMISES and (word, positive) not in said:
            if varies and (word, positive) in _FOLLOWS_FROM_VARYING:
                continue
            return f"not confirmed: {word}" if word not in known else f"the maker said the opposite: {word}"
        if strict and word not in known and word not in _PLAIN and not word[0].isdigit():
            return f"not confirmed: {word}"
    return ""


def best_evidence(claim: str, facts: list[dict]) -> str:
    """The fact that shares most with the claim, in the maker's own words."""
    words = {stem(w) for w in _words(_normalise(claim))} - _PLAIN
    scored = [(len(words & {stem(w) for w in _words(_normalise(f["text"]))}), f["text"]) for f in facts]
    score, text = max(scored, key=lambda pair: pair[0], default=(0, ""))
    return text if score else ""
