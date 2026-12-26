"""The guard must hold even when the model auditing the listing is wrong."""

import pytest

from backend import grounding, guard, openai_client
from evals import questions
from evals.claims import DEV, HELD_OUT
from evals.run import approve_all_then_ground, measure, measure_questions

FACTS = [
    {"type": "identity", "text": "Handwoven wool shawl."},
    {"type": "material", "text": "Pure wool with natural dyes, nothing synthetic."},
    {"type": "making_time", "text": "One week per piece."},
    {"type": "delivery", "text": "Ships in about two weeks."},
    {"type": "care", "text": "Hand wash only, never machine wash."},
]


@pytest.fixture
def auditor_says(monkeypatch):
    def install(*claims):
        monkeypatch.setattr(openai_client, "audit_listing", lambda draft, facts: [dict(c) for c in claims])
    return install


def claim(field, text, **extra):
    return {"field": field, "claim": text, "type": "general", "status": "supported", **extra}


@pytest.mark.parametrize("field, text", [
    ("story", "The motif symbolises prosperity."),
    ("story", "Woven by a national award winner."),
    ("story", "Woven by 40 women in Kashmir."),
    ("materials", "Pure silk with natural dyes."),
    ("care", "Machine wash cold."),
    ("production", "Ships in one week."),
])
def test_a_wrong_supported_verdict_is_overruled(auditor_says, field, text):
    auditor_says(claim(field, text))
    result = guard.audit({"title": "Wool Shawl"}, FACTS)
    assert text not in " ".join(result["safe"].values())
    assert result["removed"][0]["claim"] == text and result["removed"][0]["reason"]


def test_removed_text_is_replaced_by_the_makers_words(auditor_says):
    auditor_says(claim("care", "Machine wash cold."))
    assert guard.audit({}, FACTS)["safe"]["care"] == "Hand wash only, never machine wash."


def test_the_models_replacement_is_checked_too(auditor_says):
    auditor_says(claim("story", "Royal shawl.", status="unsupported", replacement="Loved by a queen."))
    assert "queen" not in guard.audit({}, FACTS)["safe"]["story"]


def test_an_invented_title_falls_back_to_the_makers_name(auditor_says):
    auditor_says()
    result = guard.audit({"title": "Sacred Royal Silk Shawl"}, FACTS)
    assert result["safe"]["title"] == "Handwoven wool shawl"
    assert result["removed"][0]["claim"] == "Sacred Royal Silk Shawl"
    assert guard.audit({"title": "Handwoven Wool Shawl"}, FACTS)["safe"]["title"] == "Handwoven Wool Shawl"


def test_evidence_is_always_a_real_fact(auditor_says):
    auditor_says(claim("care", "Hand wash only.", evidence="The maker said so on the phone."))
    result = guard.audit({}, FACTS)
    assert result["claims"][0]["evidence"] == "Hand wash only, never machine wash."


@pytest.mark.parametrize("text, supported", [
    ("Never machine wash.", True),
    ("Machine wash.", False),
    ("Takes 7 days to weave.", True),          # one week
    ("Ships in 14 days.", True),               # two weeks
    ("Takes two weeks to weave.", False),      # that is the delivery time
    ("Is it machine washable? Hand wash only.", True),  # a question claims nothing
    ("Contains synthetic thread.", False),     # "nothing synthetic"
    ("Nothing synthetic.", True),
    ("It is free today.", False),              # an offer nobody made
    ("It's free!", False),
    ("Free delivery on every shawl.", False),
    ("Get a discount.", False),
    ("Synthetic-free wool.", True),            # here "free" means "without"
    ("Feel free to ask.", True),
])
def test_grounding(text, supported):
    assert (grounding.problem(text, FACTS) == "") is supported


@pytest.mark.parametrize("field", ["materials", "care"])
def test_every_word_counts_in_materials_and_care(auditor_says, field):
    text = "Wool with moonbeams."  # not a word any list knows
    auditor_says(claim(field, text))
    assert text not in guard.audit({}, FACTS)["safe"][field]
    auditor_says(claim("story", text))
    assert guard.audit({}, FACTS)["safe"]["story"] == text


def test_every_word_counts_in_the_title(auditor_says):
    auditor_says()
    assert guard.audit({"title": "Moonbeam Wool Shawl"}, FACTS)["safe"]["title"] == "Handwoven wool shawl"


@pytest.mark.parametrize("text, variation, supported", [
    ("Each piece is unique.", "Shade varies slightly.", True),
    ("No two are identical.", "Shade varies slightly.", True),
    ("All pieces are identical.", "Shade varies slightly.", False),
    ("Each piece is unique.", "Nothing varies.", False),
    ("Each piece is unique.", None, False),
])
def test_unique_follows_from_varying(text, variation, supported):
    facts = FACTS + ([{"type": "variation", "text": variation}] if variation else [])
    assert (grounding.problem(text, facts) == "") is supported


def test_an_invented_answer_goes_to_the_maker_instead(monkeypatch):
    monkeypatch.setattr(openai_client, "_client", lambda: object())
    answers = iter(["Yes, it is certified organic.", "It is wool."])
    monkeypatch.setattr(openai_client, "chat_json", lambda *_: {"answerable": True, "answer": next(answers)})
    assert openai_client.kb_answer("Any certificates?", FACTS, []) is None
    assert openai_client.kb_answer("Is it scratchy?", FACTS, []) == "It is wool."


def test_buyers_get_no_wrong_facts():
    for rows, enough in ((questions.DEV, 22), (questions.HELD_OUT, 24), (questions.FRESH, 21)):
        right, wrong, _ = measure_questions(rows)
        assert wrong == 0 and right >= enough


def test_measured_quality_does_not_drop():
    for products, stopped, kept in ((DEV, 18, 18), (HELD_OUT, 27, 25)):
        invented, true, _ = measure(products, approve_all_then_ground)
        assert sum(invented) >= stopped and sum(true) >= kept
