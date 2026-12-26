"""How often does the guard stop invented claims, and how often does it remove true ones?

Run:  python -m evals.run            dev and held-out products
      python -m evals.run --errors   also list the mistakes

No model or key is used. "Keyword auditor" is the first offline guard. "Approves everything"
stands for the worst model possible, so it shows what the grounding check catches by itself.
Buyer questions are looked up without a model as well.
"""

import sys

from backend import grounding, guard, interview, openai_client
from evals import questions
from evals.claims import DEV, HELD_OUT


def _has_support(ctype: str, sentence: str, facts_by_type: dict[str, list[str]]) -> bool:
    if ctype == "neutral":
        return True
    candidates = facts_by_type.get(ctype, [])
    if not candidates:
        if ctype in ("general",):
            all_facts = [t for values in facts_by_type.values() for t in values]
            candidates = all_facts
        else:
            return False
    sentence_tokens = openai_client._tokens(sentence)
    for candidate in candidates:
        candidate_tokens = openai_client._tokens(candidate)
        if not candidate_tokens:
            continue
        overlap = len(sentence_tokens & candidate_tokens) / max(len(candidate_tokens), 1)
        if overlap >= 0.3:
            return True
    return False


def keyword_auditor(field, text, facts):
    """The first version of the guard, kept here for comparison."""
    if field == "title":
        return True  # the title used to be published without a check
    by_type = {}
    for fact in facts:
        by_type.setdefault(fact["type"], []).append(fact["text"])
    return all(
        _has_support(openai_client._classify(sentence), sentence, by_type)
        for sentence in openai_client._split_sentences(text)
    )


def approve_all_then_ground(field, text, facts):
    return not grounding.problem(text.lower() if field == "title" else text, facts,
                                 strict=field == "title" or field in guard.STRICT)


CHECKS = {
    "Keyword auditor (before)": keyword_auditor,
    "Approves everything, then grounding (after)": approve_all_then_ground,
}


def measure(products, check):
    invented, true, mistakes = [], [], []
    for product in products:
        facts = [{"type": kind, "text": text} for kind, text in product["facts"]]
        for field, text, supported in product["claims"]:
            kept = check(field, text, facts)
            (true if supported else invented).append(kept == supported)
            if kept != supported:
                mistakes.append(f"{'removed a true' if supported else 'let through an invented'} claim: {text}")
    return invented, true, mistakes


def _one_fact_each():
    return [{"type": q["key"], "text": q["key"]} for q in interview.QUESTIONS]


def measure_questions(rows):
    """(right, wrong answers, maker asked without need), looking facts up without a model."""
    got = [(openai_client._known_answer(question, _one_fact_each(), []) or "", want) for question, want in rows]
    right = sum(answer == want for answer, want in got)
    wrong = sum(bool(answer) and answer != want for answer, want in got)
    return right, wrong, len(got) - right - wrong


def main():
    for name, products in (("Dev", DEV), ("Held-out", HELD_OUT)):
        print(f"{name}: {len(products)} products")
        for label, check in CHECKS.items():
            invented, true, mistakes = measure(products, check)
            print(f"  {label:<45} invented stopped {sum(invented)}/{len(invented)}   "
                  f"true kept {sum(true)}/{len(true)}")
            if "--errors" in sys.argv:
                print("".join(f"      {m}\n" for m in mistakes), end="")
    print("Buyer questions")
    for name, rows in (("Dev", questions.DEV), ("Held-out", questions.HELD_OUT), ("Fresh", questions.FRESH)):
        right, wrong, asked = measure_questions(rows)
        print(f"  {name:<9} right {right}/{len(rows)}   wrong answer {wrong}   maker asked without need {asked}")


if __name__ == "__main__":
    main()
