"""Buyer questions and orders.

A question is answered from the maker's confirmed facts and earlier answers. Anything else goes
to the maker, whose reply becomes a confirmed fact, so the next buyer is answered at once.
"""

import time
import uuid

from . import grounding, openai_client, transport


def refresh_answers(listing, old: list[str], new: str) -> None:
    """After a correction, no automatic answer may still repeat what the maker took back."""
    facts = listing.ledger.to_facts()
    kept = {entry["answer"] for entry in listing.qa if "answered" in entry}  # written by the maker
    for entry in listing.qa:
        answer = entry["answer"]
        if answer and answer not in kept and (answer in old or grounding.problem(answer, facts)):
            entry["answer"] = new


def ask_buyer_question(session, listing, question: str, buyer_id: str | None) -> dict:
    answer = openai_client.kb_answer(question, listing.ledger.to_facts(), listing.qa)
    entry = {
        "id": uuid.uuid4().hex[:10],
        "question": question.strip(),
        "answer": answer or "",
        "status": "answered" if answer else "pending",
        "buyer_id": buyer_id or "guest",
        "created": time.time(),
    }
    listing.qa.append(entry)
    if not answer and session.phone:
        transport.send_whatsapp(
            session.phone,
            f"A buyer asked about '{listing.audit['safe']['title']}':\n\"{entry['question']}\"\n\n"
            "Reply with the answer (text or voice note).",
        )
    return entry


def pending_questions(session) -> list[tuple]:
    """(listing, question) pairs the maker still has to answer, oldest first."""
    pairs = [(item, entry) for item in session.listings for entry in item.qa if entry["status"] == "pending"]
    return sorted(pairs, key=lambda pair: pair[1]["created"])


def answer_oldest_question(session, text: str) -> dict | None:
    pending = pending_questions(session)
    answer = (text or "").strip()
    if not pending or not answer:
        return None
    listing, entry = pending[0]
    answer, _language = openai_client.translate_to_english(answer)
    facts = openai_client.extract_facts("buyer_question", entry["question"], answer)
    listing.ledger.add_many(facts or [{"type": "general", "text": answer}])
    entry.update(answer=answer, status="answered", answered=time.time())
    return entry


def create_order(session, listing, payload: dict) -> dict:
    title = listing.audit["safe"]["title"]
    try:
        quantity = max(1, int(payload.get("quantity") or 1))
    except (TypeError, ValueError):
        quantity = 1

    def text(key: str) -> str:
        return str(payload.get(key) or "").strip()

    order = {
        "id": uuid.uuid4().hex[:10],
        "product_id": listing.product_id,
        "title": title,
        "name": text("name") or "A buyer",
        "contact": text("contact"),
        "note": text("note"),
        "quantity": quantity,
        "price": listing.price,
        "status": "placed",
        "created": time.time(),
    }
    session.orders.append(order)
    notified = False
    if session.phone:
        lines = [f"New order for '{title}'", f"Quantity: {quantity}"]
        if listing.price:
            lines.append(f"Price: {openai_client.format_price(listing.price)}")
        lines.append(f"Buyer: {order['name']}")
        if order["contact"]:
            lines.append(f"Contact: {order['contact']}")
        if order["note"]:
            lines.append(f"Note: {order['note']}")
        notified = transport.send_whatsapp(session.phone, "\n".join(lines))
    return {"order_id": order["id"], "status": "placed", "seller_notified": notified}
