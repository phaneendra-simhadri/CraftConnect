import base64
import hashlib
import hmac
from urllib.parse import urlparse
from xml.sax.saxutils import escape

import httpx

from .config import settings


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


def twiml(messages: list[str]) -> str:
    text = "\n\n".join(m for m in messages if m)
    body = f"<Message>{escape(text)}</Message>" if text else ""
    return f"<?xml version='1.0' encoding='UTF-8'?><Response>{body}</Response>"


def send_whatsapp(to: str, body: str) -> bool:
    if not settings.twilio_enabled or not settings.twilio_whatsapp_from:
        return False
    try:
        url = (
            "https://api.twilio.com/2010-04-01/Accounts/"
            f"{settings.twilio_account_sid}/Messages.json"
        )
        response = httpx.post(
            url,
            auth=(settings.twilio_account_sid, settings.twilio_auth_token),
            data={"From": settings.twilio_whatsapp_from, "To": to, "Body": body},
            timeout=20,
        )
        return response.status_code < 300
    except Exception:
        return False
