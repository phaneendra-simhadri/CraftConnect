import base64
import hashlib
import hmac
import logging
from urllib.parse import urlparse
from xml.sax.saxutils import escape

import httpx

from .config import settings


MAX_LENGTH = 1500  # Twilio's limit is 1600

log = logging.getLogger("uvicorn.error")


def normalize_number(raw: str) -> str:
    return (raw or "").strip().lower()


def signature_is_valid(urls: list[str], form: dict, signature: str) -> bool:
    """Twilio signs the exact webhook URL and the form with the account's auth token.

    Behind a proxy or tunnel the server cannot be sure which URL Twilio called, so it may offer
    several. That is safe: nobody can sign any of them without the token.
    """
    fields = "".join(key + str(form[key]) for key in sorted(form))
    for url in urls:
        digest = hmac.new(settings.twilio_auth_token.encode(), (url + fields).encode(), hashlib.sha1)
        expected = base64.b64encode(digest.digest())
        if hmac.compare_digest(expected, signature.encode()):
            return True
    return False


async def download_media(url: str) -> bytes:
    """Fetch a WhatsApp attachment, sending the account's credentials to Twilio and nobody else."""
    target = urlparse(url)
    host = target.hostname or ""
    if target.scheme != "https" or not (host == "twilio.com" or host.endswith(".twilio.com")):
        raise ValueError("not a Twilio media URL")
    auth = (settings.twilio_account_sid, settings.twilio_auth_token) if settings.twilio_enabled else None
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(url, auth=auth, follow_redirects=True)
        response.raise_for_status()
        return response.content


def split_text(text: str, limit: int = MAX_LENGTH) -> list[str]:
    """Twilio refuses longer messages, so cut between lines or words."""
    parts = []
    while len(text) > limit:
        cut = max(text.rfind("\n", 0, limit), text.rfind(" ", 0, limit) if "\n" not in text[:limit] else 0)
        cut = cut if cut > 0 else limit
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    return [part for part in [*parts, text] if part]


def twiml(messages: list[str]) -> str:
    text = "\n\n".join(m for m in messages if m)
    body = "".join(f"<Message>{escape(part)}</Message>" for part in split_text(text))
    return f"<?xml version='1.0' encoding='UTF-8'?><Response>{body}</Response>"


def send_whatsapp(to: str, body: str) -> bool:
    if not settings.twilio_enabled or not settings.twilio_whatsapp_from:
        return False
    try:
        url = (
            "https://api.twilio.com/2010-04-01/Accounts/"
            f"{settings.twilio_account_sid}/Messages.json"
        )
        for part in split_text(body):
            httpx.post(
                url,
                auth=(settings.twilio_account_sid, settings.twilio_auth_token),
                data={"From": settings.twilio_whatsapp_from, "To": to, "Body": part},
                timeout=20,
            ).raise_for_status()
        return True
    except Exception as exc:
        log.warning("WhatsApp message not sent (%s).", type(exc).__name__)
        return False
