"""Decides what a drafted listing may say.

A model splits the draft into claims and proposes a verdict for each. `grounding` then checks every
accepted claim against the confirmed facts, so a wrong verdict cannot let an invented claim through
on its own. Anything removed is replaced by the maker's own words where there are any.
"""

import re

from . import grounding, openai_client

CARE_FALLBACK = "Care for this piece is not yet confirmed - ask the maker."
CULTURAL_FALLBACK = (
    "This pattern holds significance in the maker's community; its detailed meaning "
    "is not documented here."
)

FIELD_ORDER = openai_client.LISTING_FIELDS
ALLOWED_STATUS = {"supported", "unsupported", "cultural_unverified"}
STRICT = {"materials", "material", "care"}
FIELD_FACTS = {
    "story": ("provenance", "identity"),
    "materials": ("material",),
    "care": ("care",),
    "production": ("process", "making_time", "delivery"),
    "variations": ("variation",),
    "cultural_note": ("cultural",),
    "photo_note": ("photo",),
}


def _normalize_status(status: str) -> str:
    status = (status or "").strip().lower()
    return status if status in ALLOWED_STATUS else "unsupported"


def enforce(claims: list[dict], ledger_facts: list[dict]) -> list[dict]:
    ledger_types = {f["type"] for f in ledger_facts}
    for claim in claims:
        claim["type"] = (claim.get("type") or "general").strip().lower()
        claim["status"] = _normalize_status(claim.get("status"))
        strict = claim.get("field") in STRICT or claim["type"] in STRICT

        if claim["status"] == "supported":
            if reason := grounding.problem(claim.get("claim", ""), ledger_facts, strict):
                claim.update(status="unsupported", replacement="", reason=reason)
        elif grounding.problem(claim.get("replacement", ""), ledger_facts, strict):
            claim["replacement"] = ""  # the model's safer wording must be true as well

        if claim["type"] == "care":
            if "care" not in ledger_types:
                claim.update(status="unsupported", replacement=CARE_FALLBACK)
            elif claim["status"] != "supported":
                claim["replacement"] = ""
        elif claim["type"] == "cultural":
            if "cultural" not in ledger_types:
                claim.update(status="cultural_unverified", replacement=CULTURAL_FALLBACK)
            elif claim["status"] != "supported":
                claim["replacement"] = ""

        supported = claim["status"] == "supported"
        claim["evidence"] = grounding.best_evidence(claim.get("claim", ""), ledger_facts) if supported else ""
    return claims


def _facts_text(ledger_facts: list[dict], types: tuple) -> str:
    texts = [f["text"].strip() for kind in types for f in ledger_facts if f["type"] == kind]
    return " ".join(t if t.endswith((".", "!", "?")) else t + "." for t in texts)


def _tidy_title(text: str) -> str:
    text = re.sub(r"(?i)^(it's|it is|this is)\s+(an?\s+|the\s+)?", "", (text or "").strip()).strip(" .")
    return text[:1].upper() + text[1:]


def safe_title(title: str, ledger_facts: list[dict]) -> str:
    title = _tidy_title(title)
    if title and not grounding.problem(title.lower(), ledger_facts, strict=True):
        return title
    identity = next((f["text"] for f in ledger_facts if f["type"] == "identity"), "")
    return _tidy_title(identity) or "Handmade piece"


def reassemble(draft: dict, claims: list[dict], ledger_facts: list[dict]) -> dict:
    grouped: dict[str, list[str]] = {}
    for claim in claims:
        field = claim.get("field")
        if field not in FIELD_ORDER:
            field = "story"
        kept = claim.get("claim" if claim["status"] == "supported" else "replacement", "").strip()
        if kept and kept not in grouped.setdefault(field, []):
            grouped[field].append(kept)

    safe = {}
    for field in FIELD_ORDER:
        text = " ".join(grouped.get(field, [])).strip()
        safe[field] = text or _facts_text(ledger_facts, FIELD_FACTS.get(field, ()))
    safe["title"] = safe_title(draft.get("title", ""), ledger_facts)
    return safe


def audit(draft: dict, ledger_facts: list[dict], claims: list[dict] | None = None) -> dict:
    if claims is None:
        claims = openai_client.audit_listing(draft, ledger_facts)
    claims = enforce(claims, ledger_facts)
    safe = reassemble(draft, claims, ledger_facts)
    safe["care"] = safe["care"] or CARE_FALLBACK
    safe["cultural_note"] = safe["cultural_note"] or CULTURAL_FALLBACK

    removed = [
        c
        for c in claims
        if c["status"] != "supported" and c["type"] != "neutral" and c.get("field") != "title"
    ]
    drafted = (draft.get("title") or "").strip()
    if drafted and _tidy_title(drafted) != safe["title"]:
        removed.insert(0, {"field": "title", "claim": drafted, "type": "title", "status": "unsupported"})
    return {
        "draft": draft,
        "safe": safe,
        "claims": claims,
        "removed": removed,
    }
