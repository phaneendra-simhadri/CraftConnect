import os

os.environ["USE_MOCK_LLM"] = "true"  # before backend.config is imported: tests never call a model
os.environ["DATABASE_PATH"] = ":memory:"
os.environ["RATE_LIMIT_PER_MINUTE"] = os.environ["RATE_LIMIT_TOTAL_PER_MINUTE"] = "0"
os.environ["DEMO_DATA"] = "false"
for name in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "PUBLIC_BASE_URL"):
    os.environ[name] = ""

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.main import app  # noqa: E402


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def maker(client):
    """A maker with one published product: {"session_id": private, "product_id": public}."""
    reply = client.post("/api/sample", json={}).json()
    published = client.post("/api/chat", json={"session_id": reply["session_id"], "message": "publish"}).json()
    assert published["listing"]["published"]
    return published
