"""HTTP routes.

Maker routes need the private session id, sent in the body or the X-Session-Id header.
Buyer routes use the public product id, which gives no access to the maker's side.
"""

import asyncio
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Header, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import agent, buyer, interview, openai_client, transport
from .config import settings
from .demo_data import add_demo_products
from .limits import RateLimiter
from .sessions import store

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"

# An uploaded file is served back from this site, so it must be a type a browser cannot run.
PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/heic", "image/heif"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
WEBHOOK_SECONDS = 10  # Twilio gives up after 15

app = FastAPI(title="Craft Connect")
app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")
limiter = RateLimiter()
_late_replies: set[asyncio.Task] = set()  # keeps them alive until they are sent

if settings.demo_data:
    add_demo_products()


@app.middleware("http")
async def limit_requests(request: Request, call_next):
    # Only writes cost anything: they may call a model, message a maker or store a file.
    # Requests signed by Twilio come from one address, and Twilio has its own limits.
    signed = settings.twilio_enabled and request.url.path == "/webhook/twilio"
    if request.method == "POST" and not signed:
        visitor = request.client.host if request.client else "unknown"
        if not limiter.allow(visitor, settings.rate_limit_per_minute, settings.rate_limit_total_per_minute):
            body = {"error": "too many requests", "messages": ["Too many messages. Please wait a minute and try again."]}
            return JSONResponse(body, status_code=429, headers={"Retry-After": "60"})
    return await call_next(request)


async def _run(session, work, *args):
    """Do one maker's work off the event loop, in order, and save the result.

    Model calls take seconds. On the event loop, one of them would stop the site for everybody.
    """

    def locked():
        with session.lock:
            result = work(session, *args)
            store.save(session)
            return result

    return await run_in_threadpool(locked)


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
        "product_id": session.listing.product_id,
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


def _summary(listing) -> dict:
    """What the shop shows about a product before it is opened."""
    path = quote(listing.product_id)
    return {
        "id": listing.product_id,
        "title": listing.audit["safe"]["title"],
        "colour": next((f["text"] for f in listing.ledger.to_facts() if f["type"] == "colour"), ""),
        "price": listing.price,
        "photo_url": f"/media/{path}" if listing.photo else None,
        "path": f"/shop/{path}",
    }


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
    return _respond(request, session, await _run(session, agent.handle_message, str(payload.get("message") or "")))


@app.post("/api/sample")
async def sample(request: Request):
    session = store.get((await _json(request)).get("session_id"))
    return _respond(request, session, await _run(session, agent.load_sample))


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
    text = await run_in_threadpool(openai_client.transcribe, data, audio.filename or "audio.webm")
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
    reply = await _run(session, agent.handle_message, text)
    return {**_respond(request, session, reply), "transcript": text}


@app.post("/api/photo")
async def photo(request: Request, session_id: str = Form(""), image: UploadFile = File(...)):
    session = store.get(session_id)
    if image.content_type not in PHOTO_TYPES:
        return _refuse(session, 415, "not a photo", "Please send a photo as JPEG, PNG, WebP, GIF or HEIC.")
    data = await image.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return _refuse(session, 413, "too large", "That photo is too large. Please send one under 10 MB.")
    return _respond(request, session, await _run(session, agent.handle_photo, data, image.content_type))


@app.get("/api/seller/questions")
def seller_questions(x_session_id: str = Header("")):
    session = store.find(x_session_id)
    pending = buyer.pending_questions(session) if session else []
    return {
        "questions": [
            {
                "question_id": q["id"],
                "question": q["question"],
                "earlier": q.get("earlier", ""),
                "title": item.audit["safe"]["title"],
            }
            for item, q in pending
        ]
    }


@app.post("/api/seller/answer")
async def seller_answer(request: Request):
    payload = await _json(request)
    session = store.find(payload.get("session_id"))
    answer = str(payload.get("answer") or "")
    entry = await _run(session, buyer.answer_oldest_question, answer) if session else None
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
    found = store.product(product_id)
    if not found:
        return JSONResponse({"error": "not ready"}, status_code=404)
    item = found[1]
    return {
        **_summary(item),
        "product_id": item.product_id,
        "safe": item.audit["safe"],
        "removed": item.audit["removed"],
        "claims": item.audit["claims"],
        "facts": item.ledger.all(),
        "published": item.published,
    }


@app.get("/api/catalog")
def catalog():
    return {"products": [_summary(item) for _, item in store.products()]}


@app.post("/api/buyer/ask")
async def buyer_ask(request: Request):
    payload = await _json(request)
    found = store.product(payload.get("product_id"))
    if not found:
        return JSONResponse({"error": "unknown product"}, status_code=404)
    question = str(payload.get("question") or "").strip()[:500]
    if not question:
        return JSONResponse({"error": "empty question"}, status_code=400)
    session, item = found
    entry = await _run(session, buyer.ask_buyer_question, item, question, payload.get("buyer_id"))
    return {
        "status": entry["status"],
        "answer": entry["answer"],
        "question_id": entry["id"],
        "seller_notified": entry["status"] == "pending",
    }


@app.get("/api/buyer/thread/{product_id}")
def buyer_thread(product_id: str):
    found = store.product(product_id)
    public = ("id", "question", "answer", "status", "created")
    return {"qa": [{key: entry[key] for key in public} for entry in found[1].qa] if found else []}


@app.post("/api/buyer/order")
async def buyer_order(request: Request):
    payload = await _json(request)
    found = store.product(payload.get("product_id"))
    if not found:
        return JSONResponse({"error": "unknown product"}, status_code=404)
    session, item = found
    return await _run(session, buyer.create_order, item, payload)


@app.get("/media/{product_id}")
def media(product_id: str):
    found = store.product(product_id)
    photo = found[1].photo if found else None
    if not photo:
        return Response(status_code=404)
    return Response(
        content=photo["bytes"],
        media_type=photo["content_type"],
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
    work = asyncio.create_task(_whatsapp_reply(session, form, settings.public_base_url or host_url))
    done, _ = await asyncio.wait({work}, timeout=WEBHOOK_SECONDS)
    if done:
        return _twiml(work.result())
    # A model can take longer than Twilio waits. Answer now, and send the reply as its own message.
    late = asyncio.create_task(_send_when_ready(session.phone, work))
    _late_replies.add(late)
    late.add_done_callback(_late_replies.discard)
    return _twiml([])


async def _send_when_ready(phone: str, work: asyncio.Task) -> None:
    messages = await work
    await run_in_threadpool(transport.send_whatsapp, phone, "\n\n".join(messages))


async def _whatsapp_reply(session, form: dict, base_url: str) -> list[str]:
    text = (form.get("Body", "") or "").strip()
    photo = None
    for index in range(int(form.get("NumMedia", "0") or "0")):
        content_type = form.get(f"MediaContentType{index}", "") or ""
        try:
            data = await transport.download_media(form.get(f"MediaUrl{index}", ""))
        except Exception:
            continue
        if content_type in PHOTO_TYPES:
            photo = (data, content_type)
        elif content_type.startswith("audio") or content_type in ("video/ogg", "application/ogg"):
            text = await run_in_threadpool(openai_client.transcribe, data, "audio.ogg") or text
    messages, buyer_path = await _run(session, _whatsapp_turn, text, photo)
    return [*messages, f"Buyer page: {base_url}{buyer_path}"] if buyer_path else messages


def _whatsapp_turn(session, text: str, photo: tuple | None) -> tuple[list[str], str | None]:
    if photo:
        reply = agent.handle_photo(session, *photo)
        if not text or session.stage not in ("idle", "interview"):
            return reply["messages"], None
    waiting = buyer.pending_questions(session)
    if waiting and session.stage == "review" and interview.is_greeting(text):
        return [buyer.question_text(*waiting[0])], None  # a greeting is not the answer
    if (
        session.listing.published
        and session.stage != "correct"
        and not interview.is_fix(text)
        and not interview.is_publish(text)
        and not interview.is_new_listing(text)
        and buyer.answer_oldest_question(session, text)
    ):
        return ["Thanks - that has been sent to the buyer and added to the knowledge base."], None
    reply = agent.handle_message(session, text)
    return reply["messages"], reply["buyer_path"]
