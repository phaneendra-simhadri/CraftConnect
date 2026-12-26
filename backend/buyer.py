"""Buyer questions and orders.

A question is answered from the maker's confirmed facts and earlier answers. Anything else goes
to the maker, whose reply becomes a confirmed fact, so the next buyer is answered at once.
"""

import time
import uuid

from . import openai_client, transport


def ask_buyer_question(session, question: str, buyer_id: str | None) -> dict:
    answer = openai_client.kb_answer(question, session.ledger.to_facts(), session.qa)
    entry = {
        "id": uuid.uuid4().hex[:10],
        "question": question.strip(),
        "answer": answer or "",
        "status": "answered" if answer else "pending",
        "buyer_id": buyer_id or "guest",
        "created": time.time(),
    }
    session.qa.append(entry)
    if not answer and session.phone:
        transport.send_whatsapp(
            session.phone,
            f"A buyer asked about '{session.audit['safe']['title']}':\n\"{entry['question']}\"\n\n"
            "Reply with the answer (text or voice note).",
        )
    return entry


def pending_questions(session) -> list[dict]:
    return [entry for entry in session.qa if entry["status"] == "pending"]


def answer_oldest_question(session, text: str) -> dict | None:
    pending = pending_questions(session)
    answer = (text or "").strip()
    if not pending or not answer:
        return None
    entry = pending[0]
    answer, _language = openai_client.translate_to_english(answer)
    facts = openai_client.extract_facts("buyer_question", entry["question"], answer)
    session.ledger.add_many(facts or [{"type": "general", "text": answer}])
    entry.update(answer=answer, status="answered", answered=time.time())
    return entry


def create_order(session, payload: dict) -> dict:
    title = session.audit["safe"]["title"]
    try:
        quantity = max(1, int(payload.get("quantity") or 1))
    except (TypeError, ValueError):
        quantity = 1

    def text(key: str) -> str:
        return str(payload.get(key) or "").strip()

    order = {
        "id": uuid.uuid4().hex[:10],
        "product_id": session.product_id,
        "title": title,
        "name": text("name") or "A buyer",
        "contact": text("contact"),
        "note": text("note"),
        "quantity": quantity,
        "price": session.price,
        "status": "placed",
        "created": time.time(),
    }
    session.orders.append(order)
    notified = False
    if session.phone:
        lines = [f"New order for '{title}'", f"Quantity: {quantity}"]
        if session.price:
            lines.append(f"Price: {session.price}")
        lines.append(f"Buyer: {order['name']}")
        if order["contact"]:
            lines.append(f"Contact: {order['contact']}")
        if order["note"]:
            lines.append(f"Note: {order['note']}")
        notified = transport.send_whatsapp(session.phone, "\n".join(lines))
    return {"order_id": order["id"], "status": "placed", "seller_notified": notified}
