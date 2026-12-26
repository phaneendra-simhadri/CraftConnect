"""HTTP routes.

Maker routes need the private session id, sent in the body or the X-Session-Id header.
Buyer routes use the public product id, which gives no access to the maker's side.
"""

from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Header, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import agent, buyer, interview, openai_client, transport
from .config import settings
from .sessions import store

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"

# An uploaded file is served back from this site, so it must be a type a browser cannot run.
PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/heic", "image/heif"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

app = FastAPI(title="Craft Connect")
app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")


def _absolute(request: Request, path: str) -> str:
    if not path:
        return ""
    if settings.public_base_url:
        return f"{settings.public_base_url}{path}"
    return str(request.base_url).rstrip("/") + path


def _respond(request: Request, session, reply: dict) -> dict:
    listing = reply["listing"]
    return {
        "session_id": session.id,
        "product_id": session.product_id,
        "messages": reply["messages"],
        "quick_replies": reply["quick_replies"],
        "listing": listing,
        "stage": reply["stage"],
        "buyer_url": _absolute(request, listing["buyer_path"] if listing else ""),
        "mock_llm": not settings.llm_enabled,
    }


def _refuse(session, status: int, error: str, message: str) -> JSONResponse:
    """An error the chat window can also show as a message."""
    body = {"error": error, "session_id": session.id, "messages": [message], "stage": session.stage}
    return JSONResponse(body, status_code=status)


async def _json(request: Request) -> dict:
    try:
        payload = await request.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _media_url(session) -> str | None:
    return f"/media/{quote(session.product_id)}" if session.photo else None


def _session_colour(session) -> str:
    return next((f["text"] for f in session.ledger.to_facts() if f["type"] == "colour"), "")


# ---- Pages ----


@app.get("/")
def index():
    return FileResponse(str(FRONTEND / "index.html"))


@app.get("/buyer/{product_id}")
def buyer_page(product_id: str):
    return FileResponse(str(FRONTEND / "buyer.html"))


@app.get("/shop")
def shop():
    return FileResponse(str(FRONTEND / "shop.html"))


@app.get("/shop/{product_id}")
def shop_product(product_id: str):
    return FileResponse(str(FRONTEND / "product.html"))


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "llm_enabled": settings.llm_enabled,
        "twilio_enabled": settings.twilio_enabled,
    }


# ---- Maker ----


@app.post("/api/chat")
async def chat(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid json"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"error": "invalid payload"}, status_code=400)
    session = store.get(payload.get("session_id"))
    return _respond(request, session, agent.handle_message(session, payload.get("message", "")))


@app.post("/api/sample")
async def sample(request: Request):
    session = store.get((await _json(request)).get("session_id"))
    return _respond(request, session, agent.load_sample(session))


@app.post("/api/reset")
async def reset(request: Request):
    store.remove((await _json(request)).get("session_id"))
    return {"reset": True}


@app.post("/api/voice")
async def voice(request: Request, session_id: str = Form(""), audio: UploadFile = File(...)):
    session = store.get(session_id)
    data = await audio.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return _refuse(session, 413, "too large", "That voice note is too long. Please send one under 10 MB.")
    text = openai_client.transcribe(data, audio.filename or "audio.webm")
    if not text:
        reply = {
            "messages": [
                "I could not read that voice note. Please type your answer, or set "
                "OPENAI_API_KEY to enable transcription."
            ],
            "quick_replies": [],
            "listing": None,
            "stage": session.stage,
        }
        return {**_respond(request, session, reply), "transcript": ""}
    return {**_respond(request, session, agent.handle_message(session, text)), "transcript": text}


@app.post("/api/photo")
async def photo(request: Request, session_id: str = Form(""), image: UploadFile = File(...)):
    session = store.get(session_id)
    if image.content_type not in PHOTO_TYPES:
        return _refuse(session, 415, "not a photo", "Please send a photo as JPEG, PNG, WebP, GIF or HEIC.")
    data = await image.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return _refuse(session, 413, "too large", "That photo is too large. Please send one under 10 MB.")
    session.photo = {"bytes": data, "content_type": image.content_type}
    return _respond(request, session, agent.handle_photo(session))


@app.get("/api/seller/questions")
def seller_questions(x_session_id: str = Header("")):
    session = store.find(x_session_id)
    pending = buyer.pending_questions(session) if session else []
    return {"questions": [{"question_id": q["id"], "question": q["question"]} for q in pending]}


@app.post("/api/seller/answer")
async def seller_answer(request: Request):
    payload = await _json(request)
    session = store.find(payload.get("session_id"))
    entry = buyer.answer_oldest_question(session, payload.get("answer", "")) if session else None
    if not entry:
        return JSONResponse({"error": "no pending question"}, status_code=404)
    return {"ok": True, "question": entry["question"], "answer": entry["answer"]}


@app.get("/api/orders")
def orders(x_session_id: str = Header("")):
    session = store.find(x_session_id)
    return {"orders": session.orders if session else []}


# ---- Buyer ----


@app.get("/api/listing/{product_id}")
def listing(product_id: str):
    session = store.product(product_id)
    if not session:
        return JSONResponse({"error": "not ready"}, status_code=404)
    return {
        "product_id": session.product_id,
        "safe": session.audit["safe"],
        "removed": session.audit["removed"],
        "claims": session.audit["claims"],
        "facts": session.ledger.all(),
        "published": session.published,
        "photo_url": _media_url(session),
        "price": session.price,
    }


@app.get("/api/catalog")
def catalog():
    return {
        "products": [
            {
                "id": session.product_id,
                "title": session.audit["safe"]["title"],
                "colour": _session_colour(session),
                "price": session.price,
                "photo_url": _media_url(session),
                "path": f"/shop/{quote(session.product_id)}",
            }
            for session in store.all()
            if session.published and session.audit
        ]
    }


@app.post("/api/buyer/ask")
async def buyer_ask(request: Request):
    payload = await _json(request)
    session = store.product(payload.get("product_id"))
    if not session:
        return JSONResponse({"error": "unknown product"}, status_code=404)
    question = str(payload.get("question") or "").strip()
    if not question:
        return JSONResponse({"error": "empty question"}, status_code=400)
    entry = buyer.ask_buyer_question(session, question, payload.get("buyer_id"))
    return {
        "status": entry["status"],
        "answer": entry["answer"],
        "question_id": entry["id"],
        "seller_notified": entry["status"] == "pending",
    }


@app.get("/api/buyer/thread/{product_id}")
def buyer_thread(product_id: str):
    session = store.product(product_id)
    public = ("id", "question", "answer", "status", "created")
    return {"qa": [{key: entry[key] for key in public} for entry in session.qa] if session else []}


@app.post("/api/buyer/order")
async def buyer_order(request: Request):
    payload = await _json(request)
    session = store.product(payload.get("product_id"))
    if not session:
        return JSONResponse({"error": "unknown product"}, status_code=404)
    return buyer.create_order(session, payload)


@app.get("/media/{product_id}")
def media(product_id: str):
    session = store.product(product_id)
    if not session or not session.photo:
        return Response(status_code=404)
    return Response(
        content=session.photo["bytes"],
        media_type=session.photo["content_type"],
        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"},
    )


# ---- WhatsApp ----


def _twiml(messages: list[str]) -> Response:
    return Response(content=transport.twiml(messages), media_type="application/xml")


@app.post("/webhook/twilio")
async def twilio_webhook(request: Request):
    form = dict((await request.form()).items())
    host_url = f"https://{request.headers.get('host', '')}"
    if settings.twilio_enabled:
        bases = [settings.public_base_url, host_url, str(request.base_url).rstrip("/")]
        urls = [base + "/webhook/twilio" for base in bases if base]
        if not transport.signature_is_valid(urls, form, request.headers.get("X-Twilio-Signature", "")):
            return Response(status_code=403)

    session = store.for_phone(transport.normalize_number(form.get("From", "")))
    text = (form.get("Body", "") or "").strip()
    got_photo = False
    for index in range(int(form.get("NumMedia", "0") or "0")):
        content_type = form.get(f"MediaContentType{index}", "") or ""
        try:
            data = await transport.download_media(form.get(f"MediaUrl{index}", ""))
        except Exception:
            continue
        if content_type in PHOTO_TYPES:
            session.photo = {"bytes": data, "content_type": content_type}
            got_photo = True
        elif content_type.startswith("audio") or content_type in ("video/ogg", "application/ogg"):
            text = openai_client.transcribe(data, "audio.ogg") or text

    if got_photo and (session.stage == "photo" or not text):
        return _twiml(agent.handle_photo(session)["messages"])

    if (
        session.published
        and buyer.pending_questions(session)
        and not interview.is_publish(text)
        and not interview.is_new_listing(text)
        and buyer.answer_oldest_question(session, text)
    ):
        return _twiml(["Thanks - that has been sent to the buyer and added to the knowledge base."])

    reply = agent.handle_message(session, text)
    messages = list(reply["messages"])
    if reply["buyer_path"]:
        messages.append(f"Buyer page: {settings.public_base_url or host_url}{reply['buyer_path']}")
    return _twiml(messages)
