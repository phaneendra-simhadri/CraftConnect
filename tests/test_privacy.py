"""A buyer, or a stranger with a product link, must never reach the maker's side."""

import base64
import hashlib
import hmac

import pytest

from backend.config import settings
from backend.sessions import store

PHONE = "whatsapp:+910000000000"


def order(client, maker):
    body = {"product_id": maker["product_id"], "name": "Test Buyer", "contact": "+910000000001"}
    assert client.post("/api/buyer/order", json=body).status_code == 200


def ask(client, maker, question="Can you make it in bright pink?"):
    body = {"product_id": maker["product_id"], "question": question, "buyer_id": "private-buyer"}
    return client.post("/api/buyer/ask", json=body).json()


def test_only_the_maker_reads_orders(client, maker):
    order(client, maker)
    as_maker = client.get("/api/orders", headers={"X-Session-Id": maker["session_id"]}).json()["orders"]
    assert [o["contact"] for o in as_maker] == ["+910000000001"]
    for stranger in ("", maker["product_id"], "made-up"):
        assert client.get("/api/orders", headers={"X-Session-Id": stranger}).json()["orders"] == []


def test_another_maker_sees_neither_orders_nor_questions(client, maker):
    order(client, maker)
    ask(client, maker)
    other = {"X-Session-Id": client.post("/api/sample", json={}).json()["session_id"]}
    assert client.get("/api/orders", headers=other).json()["orders"] == []
    assert client.get("/api/seller/questions", headers=other).json()["questions"] == []


def test_a_product_id_cannot_answer_or_delete(client, maker):
    ask(client, maker)
    body = {"session_id": maker["product_id"], "answer": "Free gold thread included"}
    assert client.post("/api/seller/answer", json=body).status_code == 404
    client.post("/api/reset", json={"session_id": maker["product_id"]})
    assert client.get(f"/api/listing/{maker['product_id']}").status_code == 200


def test_buyer_responses_never_contain_the_session_id(client, maker):
    ask(client, maker)
    product = maker["product_id"]
    for url in (f"/api/listing/{product}", "/api/catalog", f"/api/buyer/thread/{product}"):
        text = client.get(url).text
        assert maker["session_id"] not in text
        assert "private-buyer" not in text


def test_unpublished_listings_are_hidden(client):
    draft = client.post("/api/sample", json={}).json()
    assert client.get(f"/api/listing/{draft['product_id']}").status_code == 404
    assert client.get(f"/media/{draft['product_id']}").status_code == 404


def test_nobody_can_choose_a_session_id(client):
    client.post("/webhook/twilio", data={"From": PHONE, "Body": "hi", "NumMedia": "0"})
    reply = client.post("/api/chat", json={"session_id": PHONE, "message": "hi"}).json()
    assert reply["session_id"] != PHONE
    assert store.find(reply["session_id"]).phone is None


def test_a_phone_number_never_appears_in_a_link(client, maker):
    session = store.find(maker["session_id"])
    session.phone = PHONE
    assert "910000000000" not in client.get("/api/catalog").text
    assert "910000000000" not in client.get(f"/api/listing/{maker['product_id']}").text


def test_uploads_must_be_photos(client, maker):
    def upload(content, content_type):
        files = {"image": ("x", content, content_type)}
        return client.post("/api/photo", data={"session_id": maker["session_id"]}, files=files)

    for bad in ("text/html", "image/svg+xml"):
        assert upload(b"<script>alert(1)</script>", bad).status_code == 415
    assert upload(b"0" * (10 * 1024 * 1024 + 1), "image/png").status_code == 413
    assert upload(b"\x89PNG", "image/png").status_code == 200
    served = client.get(f"/media/{maker['product_id']}")
    assert served.headers["x-content-type-options"] == "nosniff"


def test_a_new_listing_does_not_inherit_the_old_one(client, maker):
    order(client, maker)
    ask(client, maker)
    body = {"session_id": maker["session_id"], "message": "Start a new listing"}
    fresh = client.post("/api/chat", json=body).json()
    assert fresh["product_id"] != maker["product_id"]
    assert client.get(f"/api/listing/{maker['product_id']}").status_code == 404
    assert store.find(maker["session_id"]).qa == []
    headers = {"X-Session-Id": maker["session_id"]}
    assert len(client.get("/api/orders", headers=headers).json()["orders"]) == 1


@pytest.fixture
def twilio(monkeypatch):
    monkeypatch.setattr(settings, "twilio_account_sid", "AC-test")
    monkeypatch.setattr(settings, "twilio_auth_token", "test-token")
    monkeypatch.setattr(settings, "public_base_url", "https://shop.example")


def signed(form, url="https://shop.example/webhook/twilio"):
    text = url + "".join(k + form[k] for k in sorted(form))
    return base64.b64encode(hmac.new(b"test-token", text.encode(), hashlib.sha1).digest()).decode()


def test_the_webhook_accepts_only_twilio(client, twilio):
    form = {"From": PHONE, "Body": "hi", "NumMedia": "0"}
    assert client.post("/webhook/twilio", data=form).status_code == 403
    assert client.post("/webhook/twilio", data=form, headers={"X-Twilio-Signature": "bad"}).status_code == 403
    headers = {"X-Twilio-Signature": signed(form)}
    assert client.post("/webhook/twilio", data=form, headers=headers).status_code == 200
    changed = {**form, "Body": "publish"}
    assert client.post("/webhook/twilio", data=changed, headers=headers).status_code == 403


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/api/orders", "https://evil.example/a.jpg",
    "https://twilio.com.evil.example/a.jpg", "http://api.twilio.com/a.jpg", "",
])
def test_media_is_only_fetched_from_twilio(url):
    import asyncio

    from backend import transport

    with pytest.raises(ValueError):
        asyncio.run(transport.download_media(url))
