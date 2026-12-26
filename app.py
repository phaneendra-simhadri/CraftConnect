#!/usr/bin/env python3
"""Start Craft Connect with one command.

    python app.py           local, opens the browser
    python app.py --live    also opens a public HTTPS tunnel for WhatsApp

Missing packages are installed first. Without OPENAI_API_KEY the app runs offline
with a deterministic mock.
"""

import importlib
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser

DEPENDENCIES = [
    ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn[standard]"),
    ("openai", "openai"),
    ("dotenv", "python-dotenv"),
    ("pydantic", "pydantic"),
    ("multipart", "python-multipart"),
    ("httpx", "httpx"),
]


def _ensure_dependencies():
    missing = []
    for module, package in DEPENDENCIES:
        try:
            importlib.import_module(module)
        except ImportError:
            missing.append(package)
    if missing:
        print(f"Installing missing packages: {', '.join(missing)}")
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])


_ensure_dependencies()

from backend.config import settings  # noqa: E402
from backend.main import app  # noqa: E402

_tunnel_proc = None


def _find_cloudflared():
    from shutil import which

    found = which("cloudflared")
    if found:
        return found
    candidates = [
        r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
        r"C:\Program Files\cloudflared\cloudflared.exe",
        os.path.expanduser(r"~\cloudflared\cloudflared.exe"),
        "/usr/local/bin/cloudflared",
        "/usr/bin/cloudflared",
        "/opt/homebrew/bin/cloudflared",
    ]
    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    return None


def _start_cloudflared(port):
    exe = _find_cloudflared()
    if not exe:
        return None
    proc = subprocess.Popen(
        [exe, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    deadline = time.time() + 40
    for line in proc.stdout:
        match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
        if match:
            return match.group(0), proc
        if time.time() > deadline:
            break
    proc.terminate()
    return None


def _start_pyngrok(port):
    try:
        importlib.import_module("pyngrok")
    except ImportError:
        print("Installing pyngrok for the public tunnel...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyngrok"])
    from pyngrok import conf, ngrok

    token = os.getenv("NGROK_AUTHTOKEN", "").strip()
    if token:
        conf.get_default().auth_token = token
    tunnel = ngrok.connect(port, "http")
    public_url = tunnel.public_url
    if public_url.startswith("http://"):
        public_url = "https://" + public_url[len("http://"):]
    return public_url.rstrip("/")


def start_tunnel(port):
    global _tunnel_proc
    result = _start_cloudflared(port)
    if result:
        url, proc = result
        _tunnel_proc = proc
    else:
        url = _start_pyngrok(port)
    settings.public_base_url = url
    return url


def main():
    import uvicorn

    live = "--live" in sys.argv or os.getenv("LIVE", "").strip().lower() in {"1", "true", "yes"}
    host = "0.0.0.0" if live else os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    local_url = f"http://127.0.0.1:{port}"

    print("=" * 66)
    print("  Craft Connect")
    print(f"  Open:  {local_url}")
    print(f"  Mode:  {'OpenAI (' + settings.openai_model + ')' if settings.llm_enabled else 'offline mock (set OPENAI_API_KEY for real AI)'}")

    public_url = settings.public_base_url
    if live:
        try:
            public_url = start_tunnel(port)
            print(f"  Public: {public_url}")
            print("")
            print("  WhatsApp (Twilio sandbox):")
            print("   1. Twilio Console > Messaging > Try it out > Send a WhatsApp message")
            print("   2. Join the sandbox from your phone with the code Twilio shows")
            print(f"   3. Set the inbound webhook (POST) to: {public_url}/webhook/twilio")
            print("   4. Message the sandbox - photos and voice notes work")
        except Exception as exc:
            print(f"  Tunnel failed: {exc}")
            print("  Fix it one of these ways, then re-run:")
            print("    a) Set NGROK_AUTHTOKEN in .env  (free: https://dashboard.ngrok.com/get-started/your-authtoken)")
            print("    b) Install cloudflared (winget install --id Cloudflare.cloudflared) - no account needed")
            print("    c) Run your own tunnel, then set PUBLIC_BASE_URL=https://... and restart")
            print("  The app is still running locally; WhatsApp just needs the public URL.")
    print("=" * 66)

    if os.getenv("NO_BROWSER", "").strip().lower() not in {"1", "true", "yes"}:
        threading.Timer(1.8, lambda: webbrowser.open(local_url)).start()
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
