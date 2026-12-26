"""With real keys: the model is called over HTTP, and WhatsApp's limits are respected.

`FakeModel` speaks the OpenAI protocol. It invents claims and approves all of them.
"""

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend import agent, interview, openai_client, prompts, transport
from backend.config import settings
from backend.sessions import store

PHONE = "whatsapp:+910000000055"
INVENTED = {
    "title": "Royal Silk Shawl",
    "story": "Woven by an award-winning artisan in Kashmir.",
    "care": "Machine wash cold.",
    "production": "Ships in two days.",
}


def answer(system: str, user: str) -> dict:
    if system == prompts.EXTRACT_SYSTEM:
        text = re.search(r"Artisan answer: (.*)", user)[1]
        return {"facts": [{"type": "general", "text": text}]}
    if system == prompts.DRAFT_SYSTEM:
        return INVENTED
    if system == prompts.GUARD_SYSTEM:
        claims = [{"field": f, "claim": c, "type": "general", "status": "supported"} for f, c in INVENTED.items()]
        return {"claims": claims}
    if system == prompts.KB_SYSTEM:
        return {"answerable": True, "answer": "Yes, it is certified organic."}
    return {"language": "English", "english": user}


class FakeModel(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(body)
        if self.headers["Authorization"] != "Bearer good-key":
            return self.send(401, {"error": {"message": "wrong key"}})
        if "response_format" in body and not self.server.json_mode:
            return self.send(400, {"error": {"message": "no JSON mode"}})
        content = json.dumps(answer(*(m["content"] for m in body["messages"])))
        message = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}
        self.send(200, {"id": "1", "object": "chat.completion", "created": 0, "model": "fake", "choices": [message]})

    def send(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


def start_model(json_mode=True):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
    server.calls, server.json_mode = [], json_mode
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def model(monkeypatch):
    server = start_model()
    monkeypatch.setattr(settings, "use_mock_llm", False)
    monkeypatch.setattr(settings, "openai_api_key", "good-key")
    monkeypatch.setattr(settings, "openai_base_url", f"http://127.0.0.1:{server.server_port}/v1")
    yield server
    server.shutdown()
    server.server_close()


def interview_and_publish(client):
    def say(text):
        return client.post("/api/chat", json={"session_id": sid, "message": text}).json()

    sid = client.post("/api/chat", json={"message": "hi"}).json()["session_id"]
    for question in interview.QUESTIONS:
        say(question["quick_replies"][0])
        say("Yes")
    files = {"image": ("x.png", b"\x89PNG", "image/png")}
    client.post("/api/photo", data={"session_id": sid}, files=files)
    return say("Publish")


@pytest.mark.parametrize("json_mode", [True, False])
def test_with_a_key_the_real_model_is_used_and_still_checked(client, model, json_mode, caplog):
    model.json_mode = json_mode
    assert client.get("/api/health").json()["llm_enabled"] is True
    published = interview_and_publish(client)
    listing = client.get(f"/api/listing/{published['product_id']}").json()
    page = json.dumps(listing["safe"])
    assert "Hand wash cold" in page and not any(claim in page for claim in INVENTED.values())
    assert prompts.GUARD_SYSTEM in [call["messages"][0]["content"] for call in model.calls]

    question = {"product_id": published["product_id"], "question": "Does it have a certificate?"}
    assert client.post("/api/buyer/ask", json=question).json()["status"] == "pending"
    assert "Model call failed" not in caplog.text


def test_a_failing_model_adds_nothing_and_is_logged(client, model, monkeypatch, caplog):
    monkeypatch.setattr(settings, "openai_api_key", "wrong-key")
    published = interview_and_publish(client)
    assert published["listing"]["published"] and published["listing"]["removed"] == []
    assert "machine washable" not in openai_client.draft_listing(agent.SAMPLE_FACTS)["care"]
    assert "AuthenticationError" in caplog.text and "wrong-key" not in caplog.text


# ---- WhatsApp ----


@pytest.fixture
def sent(monkeypatch):
    messages = []
    monkeypatch.setattr(transport, "send_whatsapp", lambda to, body: messages.append((to, body)) or True)
    return messages


def whatsapp(client, text):
    return client.post("/webhook/twilio", data={"From": PHONE, "Body": text, "NumMedia": "0"}).text


def test_a_slow_reply_is_sent_as_its_own_message(client, sent, monkeypatch):
    monkeypatch.setattr("backend.main.WEBHOOK_SECONDS", 0.05)
    start = agent.start
    monkeypatch.setattr(agent, "start", lambda session: time.sleep(0.3) or start(session))
    store.for_phone(PHONE).stage = "idle"
    with client:
        assert "<Message>" not in whatsapp(client, "hi")
        until = time.time() + 5
        while not sent and time.time() < until:
            time.sleep(0.02)
    assert sent[0][0] == PHONE and "What is this piece called" in sent[0][1]


def test_long_messages_are_split():
    text = "\n".join(["A line of the listing."] * 200)
    parts = transport.split_text(text)
    assert max(map(len, parts)) <= transport.MAX_LENGTH and "\n".join(parts) == text
    assert transport.twiml([text]).count("<Message>") == len(parts) > 1
    assert [len(p) for p in transport.split_text("x" * 3200)] == [1500, 1500, 200]
    assert transport.split_text("") == []


def test_hello_is_not_an_answer_to_a_buyer(client, sent):
    session = store.for_phone(PHONE)
    agent.load_sample(session)
    session.listing.published = True
    body = {"product_id": session.listing.product_id, "question": "Can you make it in pink?"}
    client.post("/api/buyer/ask", json=body)
    assert "pink" in sent[0][1]
    assert "Can you make it in pink?" in whatsapp(client, "Hello")
    assert session.listing.qa[0]["status"] == "pending"
    whatsapp(client, "Yes, pink is possible")
    assert session.listing.qa[0]["answer"] == "Yes, pink is possible"
