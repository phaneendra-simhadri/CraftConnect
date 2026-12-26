"""Several products per maker, saved data, and limits."""

import sqlite3
import time

import pytest

from backend import agent, demo_data, limits
from backend.config import settings
from backend.sessions import ABANDONED_AFTER, SessionStore, store


def say(client, sid, message):
    return client.post("/api/chat", json={"session_id": sid, "message": message}).json()


def ask(client, product_id, question="Can you make it in bright pink?"):
    return client.post("/api/buyer/ask", json={"product_id": product_id, "question": question}).json()


def test_a_second_listing_keeps_the_first_in_the_shop(client, maker):
    sid, first = maker["session_id"], maker["product_id"]
    client.post("/api/buyer/order", json={"product_id": first, "name": "A"})
    ask(client, first)
    assert say(client, sid, "Start a new listing")["product_id"] != first
    assert client.get(f"/api/listing/{first}").status_code == 200

    client.post("/api/sample", json={"session_id": sid})
    second = say(client, sid, "publish")["product_id"]
    ids = {p["id"] for p in client.get("/api/catalog").json()["products"]}
    assert {first, second} <= ids
    assert client.get(f"/api/buyer/thread/{second}").json()["qa"] == []
    assert len(client.get("/api/orders", headers={"X-Session-Id": sid}).json()["orders"]) == 1


def test_an_answer_goes_to_the_product_it_was_asked_about(client, maker):
    sid, first = maker["session_id"], maker["product_id"]
    client.post("/api/sample", json={"session_id": sid})
    second = say(client, sid, "publish")["product_id"]
    ask(client, first)
    client.post("/api/seller/answer", json={"session_id": sid, "answer": "Yes, pink takes one extra week."})
    assert ask(client, first)["status"] == "answered"
    assert ask(client, second)["status"] == "pending"


def test_a_greeting_or_page_reload_changes_nothing(client, maker):
    before = store.find(maker["session_id"]).to_dict()
    assert say(client, maker["session_id"], "hi")["listing"]["published"]
    assert store.find(maker["session_id"]).to_dict() == before


@pytest.mark.parametrize("stage, answers", [("interview", 0), ("confirm", 1)])
def test_a_greeting_repeats_the_open_question(client, stage, answers):
    sid = say(client, None, "hi")["session_id"]
    for _ in range(answers):
        say(client, sid, "Wool shawl")
    assert say(client, sid, "hello")["stage"] == stage
    assert store.find(sid).listing.ledger.is_empty()


def test_everything_survives_a_restart(tmp_path):
    path = str(tmp_path / "shop.db")
    first = SessionStore(path)
    session = first.for_phone("whatsapp:+910000000000")
    agent.load_sample(session)
    session.listing.published = True
    session.orders.append({"id": "1"})
    first.save(session)
    first.close()

    second = SessionStore(path)
    loaded = second.find(session.id)
    assert loaded.to_dict() == session.to_dict()
    assert loaded.listing.photo == session.listing.photo
    assert second.for_phone("whatsapp:+910000000000") is loaded
    fact = loaded.listing.ledger.add("care", "Do not iron")
    assert fact["id"] == len(agent.SAMPLE_FACTS) + 1

    second.remove(session.id)
    second.close()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT (SELECT count(*) FROM sessions) + (SELECT count(*) FROM photos)").fetchone() == (0,)
    db.close()


def test_only_abandoned_drafts_are_cleaned_up(tmp_path):
    path = str(tmp_path / "shop.db")
    first = SessionStore(path)
    draft, shop = first.get(), first.get()
    agent.load_sample(draft)
    agent.load_sample(shop)
    shop.listing.published = True
    first.save(draft)
    first.save(shop)
    first._db.execute("UPDATE sessions SET updated = ?", (time.time() - ABANDONED_AFTER - 60,))
    first._db.commit()
    first.close()
    second = SessionStore(path)
    assert second.find(draft.id) is None and second.find(shop.id)
    second.close()


def test_limits(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_per_minute", 3)
    monkeypatch.setattr("backend.main.limiter", limits.RateLimiter())
    monkeypatch.setattr(limits.time, "time", lambda: 1000.0)
    codes = [client.post("/api/reset", json={}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    assert client.get("/api/catalog").status_code == 200


def test_the_total_limit_covers_all_visitors():
    limiter = limits.RateLimiter()
    assert [limiter.allow(str(i), 5, 2) for i in range(3)] == [True, True, False]


def test_demo_products_fill_only_an_empty_shop(tmp_path, monkeypatch):
    empty = SessionStore(str(tmp_path / "demo.db"))
    monkeypatch.setattr(demo_data, "store", empty)
    demo_data.add_demo_products()
    demo_data.add_demo_products()
    products = [item for _, item in empty.products()]
    assert [p.audit["safe"]["title"] for p in products] == [
        "Handwoven indigo shawl", "Terracotta water pot", "Bamboo fruit basket"
    ]
    assert all("prosperity" not in str(p.audit["safe"]) and p.price and p.photo for p in products)
    empty.close()


def test_one_slow_model_call_does_not_stop_the_site(client, maker, monkeypatch):
    import threading

    started, release = threading.Event(), threading.Event()

    def slow(*_):
        started.set()
        release.wait(10)
        return None

    with client:  # one event loop for every request, as on a real server
        monkeypatch.setattr("backend.openai_client.kb_answer", slow)
        asking = threading.Thread(target=ask, args=(client, maker["product_id"]))
        asking.start()
        assert started.wait(5)
        begin = time.perf_counter()
        assert client.get("/api/catalog").status_code == 200
        assert client.post("/api/chat", json={"message": "hi"}).status_code == 200
        elapsed = time.perf_counter() - begin
        release.set()
        asking.join()
    assert elapsed < 3
