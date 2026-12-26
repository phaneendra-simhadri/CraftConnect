"""What the maker's words do: corrections, prices, skipping and publishing."""

import threading
import time

import pytest

from backend import agent, buyer, interview, openai_client
from backend.sessions import SessionStore, store


def say(client, sid, message):
    return client.post("/api/chat", json={"session_id": sid, "message": message}).json()


def ask(client, product_id, question):
    return client.post("/api/buyer/ask", json={"product_id": product_id, "question": question}).json()


def facts(sid, topic):
    return [f["text"] for f in store.find(sid).listing.ledger.by_type(topic)]


def text_of(reply):
    return "\n".join(reply["messages"])


# ---- corrections ----


def test_a_correction_replaces_the_old_fact_after_a_yes(client, maker):
    sid, product = maker["session_id"], maker["product_id"]
    old = agent.SAMPLE_FACTS[4]["text"]
    reply = say(client, sid, "It ships in one week")
    assert reply["stage"] == "correct" and old in text_of(reply) and "one week" in text_of(reply)
    assert facts(sid, "delivery") == [old]  # nothing is stored yet

    say(client, sid, "Yes")
    assert facts(sid, "delivery") == ["It ships in one week."]
    production = client.get(f"/api/listing/{product}").json()["safe"]["production"]
    assert "one week" in production and "3-4 weeks" not in production


def test_buyers_no_longer_hear_the_old_fact(client, maker):
    sid, product = maker["session_id"], maker["product_id"]
    question = "When will it be delivered?"
    assert "3-4 weeks" in ask(client, product, question)["answer"]
    ask(client, product, "Can you make it in pink?")
    client.post("/api/seller/answer", json={"session_id": sid, "answer": "Yes, pink is possible."})

    say(client, sid, "delivery: ships in one week")
    say(client, sid, "yes")
    assert ask(client, product, question)["answer"] == "Ships in one week."
    thread = client.get(f"/api/buyer/thread/{product}").json()["qa"]
    assert [item["answer"] for item in thread] == ["Ships in one week.", "Yes, pink is possible.", "Ships in one week."]


def test_a_reworded_answer_is_refreshed_too(client, maker):
    listing = store.find(maker["session_id"]).listing
    listing.qa.append({"question": "Slow?", "answer": "It arrives in 4 weeks.", "status": "answered"})
    old = [f["text"] for f in listing.ledger.replace("delivery", [{"type": "delivery", "text": "Ships in one week."}])]
    buyer.refresh_answers(store.find(maker["session_id"]), listing, "delivery", old, "Ships in one week.")
    assert listing.qa[0]["answer"] == "Ships in one week."


def test_the_maker_is_asked_again_about_an_outdated_reply(client, maker):
    sid, product = maker["session_id"], maker["product_id"]
    replies = {"Can you send it faster?": "Yes, delivery in five days.", "Can you make it in pink?": "Yes, in two weeks."}
    for question, reply in replies.items():
        ask(client, product, question)
        client.post("/api/seller/answer", json={"session_id": sid, "answer": reply})
    ask(client, product, "Can you send it faster?")  # repeats the maker's reply

    say(client, sid, "delivery: ships in one week")
    say(client, sid, "yes")
    waiting = client.get("/api/seller/questions", headers={"X-Session-Id": sid}).json()["questions"]
    assert [(q["question"], q["earlier"]) for q in waiting] == [("Can you send it faster?", replies["Can you send it faster?"])]
    assert not any("five days" in f["text"] for f in store.find(sid).listing.ledger.all())
    answers = [item["answer"] for item in client.get(f"/api/buyer/thread/{product}").json()["qa"]]
    assert answers == ["", "Yes, in two weeks.", "Ships in one week."]  # the reply about pink is not touched

    client.post("/api/seller/answer", json={"session_id": sid, "answer": "Yes, in four days for a small fee."})
    assert ask(client, product, "Could you send it faster please?")["answer"] == "Yes, in four days for a small fee."


def test_an_answer_about_pink_is_not_reused_for_red(client, maker):
    sid, product = maker["session_id"], maker["product_id"]
    ask(client, product, "Can you make it in pink?")
    client.post("/api/seller/answer", json={"session_id": sid, "answer": "Yes, pink is possible."})
    assert ask(client, product, "Could you make this in pink, please?")["answer"] == "Yes, pink is possible."
    assert ask(client, product, "Can you make it in red?")["status"] == "pending"


def test_one_answer_reaches_everybody_who_asked(client, maker):
    sid, product = maker["session_id"], maker["product_id"]
    for question in ("Can you make it in pink?", "Could you make it in pink please?", "Can you make it in red?"):
        ask(client, product, question)
    client.post("/api/seller/answer", json={"session_id": sid, "answer": "Yes, pink is possible."})
    thread = client.get(f"/api/buyer/thread/{product}").json()["qa"]
    assert [item["status"] for item in thread] == ["answered", "answered", "pending"]


def test_fix_something_asks_for_the_part(client, maker):
    sid = maker["session_id"]
    before = store.find(sid).listing.ledger.all()
    assert "Which part" in text_of(say(client, sid, "Fix something"))
    assert "What is correct for *colour*" in text_of(say(client, sid, "Colour"))
    say(client, sid, "Deep red")
    assert store.find(sid).listing.ledger.all() == before
    say(client, sid, "Yes")
    assert facts(sid, "colour") == ["Deep red."]


def test_an_unclear_correction_is_not_guessed(client, maker):
    sid = maker["session_id"]
    assert "Which part" in text_of(say(client, sid, "It is deep red"))
    assert "deep red" in text_of(say(client, sid, "Colour"))
    assert "Which part" in text_of(say(client, sid, "No, let me fix it"))
    assert "Nothing was changed" in text_of(say(client, sid, "Cancel"))
    assert facts(sid, "colour") == [agent.SAMPLE_FACTS[1]["text"]]
    assert store.find(sid).stage == "review"


def test_a_second_try_replaces_the_first(client, maker):
    sid = maker["session_id"]
    say(client, sid, "It ships in one week")
    say(client, sid, "No, two weeks")
    say(client, sid, "Yes")
    assert facts(sid, "delivery") == ["Two weeks."]


def test_a_reload_or_publish_does_not_lose_a_correction(client, maker):
    sid = maker["session_id"]
    say(client, sid, "It ships in one week")
    assert "one week" in text_of(say(client, sid, "hi"))
    assert "finish this change" in text_of(say(client, sid, "publish"))
    say(client, sid, "Yes")
    assert facts(sid, "delivery") == ["It ships in one week."]


def test_a_corrected_price_reaches_the_shop(client, maker):
    sid, product = maker["session_id"], maker["product_id"]
    assert "one price" in text_of(say(client, sid, "The price is 900 to 1000"))
    assert "\u20b9950.50" in text_of(say(client, sid, "950.50"))
    say(client, sid, "Yes")
    prices = {p["id"]: p["price"] for p in client.get("/api/catalog").json()["products"]}
    assert prices[product] == 950.5


def test_on_whatsapp_a_correction_is_not_sent_to_a_waiting_buyer(client):
    phone = "whatsapp:+910000000077"
    session = store.for_phone(phone)
    agent.load_sample(session)
    session.listing.published = True

    def whatsapp(text):
        return client.post("/webhook/twilio", data={"From": phone, "Body": text, "NumMedia": "0"}).text

    ask(client, session.listing.product_id, "Can you make it in pink?")
    for message in ("Fix something", "Delivery", "One week", "Yes"):
        whatsapp(message)
    assert facts(session.id, "delivery") == ["One week."]
    assert session.listing.qa[0]["status"] == "pending"
    whatsapp("It will be ready in two weeks")  # an answer, although it contains "ready"
    assert session.listing.qa[0]["answer"] == "It will be ready in two weeks"


@pytest.mark.parametrize("text, part", [
    ("It ships in 5 days", "delivery"),
    ("Dry clean only", "care"),
    ("making time: ten days", "making_time"),
    ("Color: red", "colour"),
    ("\u20b91500", "price"),
    ("Delivery takes a week and it costs 900", ""),  # two parts: ask
    ("It is lovely", ""),
])
def test_finding_the_part(text, part):
    assert interview.find_part(text)[0] == part


# ---- prices ----


@pytest.mark.parametrize("text, price", [
    ("1200", 1200),
    ("Rs. 1,200/-", 1200),
    ("Rs 1,200.50", 1200.5),
    ("1200.00 rupees.", 1200),
    ("\u20b91,20,000", 120000),
    ("1.5k", 1500),
    ("2 lakh", 200000),
    ("1200 to 1500", None),
    ("1200-1500", None),
    ("1.200", None),
    ("ask me", None),
    ("0", None),
    ("", None),
])
def test_prices(text, price):
    assert openai_client.parse_price(text) == price


@pytest.mark.parametrize("price, shown", [(1200, "1200"), (1200.5, "1200.50"), (120000.25, "120000.25")])
def test_shown_prices(price, shown):
    assert openai_client.format_price(price) == shown


def test_an_unclear_price_is_asked_again(client):
    sid = say(client, None, "hi")["session_id"]
    session = store.find(sid)
    session.q_index = len(interview.QUESTIONS) - 1
    assert "one price" in text_of(say(client, sid, "1200 to 1500"))
    assert session.listing.price is None and not session.pending_facts
    say(client, sid, "Rs 1,200.50")
    say(client, sid, "The correct price is 1500")  # a new answer, not a yes to 1200.50
    say(client, sid, "Yes, that's right")
    assert session.listing.price == 1500


# ---- short replies ----


@pytest.mark.parametrize("text, skipped", [
    ("I don't know", True),
    ("I don\u2019t know", True),
    ("Skip this one please", True),
    ("I'd like to skip this question", True),
    ("None", True),
    ("There is none.", True),
    ("n/a", True),
    ("There is none like it", False),
    ("None of my shawls use synthetic dye", False),
    ("A skip-weave pattern", False),
    ("Nonetheless it is cotton", False),
])
def test_skipping(text, skipped):
    assert openai_client.is_non_answer(text) is skipped


@pytest.mark.parametrize("text, publishes", [
    ("Publish", True),
    ("Please publish it now", True),
    ("I'm done", True),
    ("It is ready", True),
    ("It will be ready in two weeks", False),
    ("Don't publish yet", False),
    ("Not ready", False),
])
def test_publishing(text, publishes):
    assert interview.is_publish(text) is publishes


@pytest.mark.parametrize("text, confirmed", [
    ("Yes", True),
    ("Yes, the photo is the exact piece", True),
    ("That's correct", True),
    ("The correct price is 1500", False),
    ("Yes but it is silk", False),
    ("Not right", False),
])
def test_confirming(text, confirmed):
    assert interview.is_confirm(text) is confirmed


# ---- each request ----


def test_every_message_is_saved(client, tmp_path, monkeypatch):
    path = str(tmp_path / "shop.db")
    first = SessionStore(path)
    monkeypatch.setattr("backend.main.store", first)
    sid = say(client, None, "hi")["session_id"]
    say(client, sid, "Wool shawl")
    say(client, sid, "Yes")
    first.close()  # as if the server had stopped here

    second = SessionStore(path)
    saved = second.find(sid)
    assert [f["text"] for f in saved.listing.ledger.all()] == ["Wool shawl."] and saved.q_index == 1
    second.close()


def test_one_makers_messages_are_handled_in_turn(client, monkeypatch):
    sids = [say(client, None, "hi")["session_id"] for _ in range(2)]
    active, most = {}, {}
    handle = agent.handle_message

    def slow(session, text):
        active[session.id] = active.get(session.id, 0) + 1
        most[session.id] = max(most.get(session.id, 0), active[session.id])
        time.sleep(0.1)
        reply = handle(session, text)
        active[session.id] -= 1
        return reply

    monkeypatch.setattr(agent, "handle_message", slow)
    with client:
        threads = [threading.Thread(target=say, args=(client, sid, "hi")) for sid in sids for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert most == dict.fromkeys(sids, 1)
