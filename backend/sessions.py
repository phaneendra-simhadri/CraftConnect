"""Makers, their listings, and the SQLite file that keeps them across restarts.

Everything is held in memory and written through on each change, which suits one server process.
"""

import json
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from .config import settings
from .ledger import Ledger

ABANDONED_AFTER = 30 * 24 * 3600


class Listing:
    """One piece. Buyers only ever see `product_id`."""

    SAVED = ("product_id", "audit", "published", "price", "qa")

    def __init__(self):
        self.product_id = uuid.uuid4().hex[:12]
        self.ledger = Ledger()
        self.audit = None
        self.published = False
        self.price = None
        self.qa: list[dict] = []
        self.photo: dict | None = None
        self.photo_saved = True

    def set_photo(self, data: bytes, content_type: str) -> None:
        self.photo = {"bytes": data, "content_type": content_type}
        self.photo_saved = False

    def to_dict(self) -> dict:
        return {key: getattr(self, key) for key in self.SAVED} | {"facts": self.ledger.all()}

    @classmethod
    def from_dict(cls, data: dict) -> "Listing":
        listing = cls()
        for key in cls.SAVED:
            setattr(listing, key, data[key])
        listing.ledger = Ledger(data["facts"])
        return listing


class Session:
    """One maker's conversation. `id` is private: whoever holds it can act as the maker."""

    SAVED = ("id", "phone", "language_name", "orders", "created", "stage", "q_index", "pending_facts")

    def __init__(self, phone: str | None = None):
        self.id = secrets.token_urlsafe(16)
        self.phone = phone
        self.language_name = "English"
        self.orders: list[dict] = []
        self.created = time.time()
        self.stage = "idle"
        self.q_index = 0
        self.pending_facts: list[dict] = []
        self.listings = [Listing()]
        self.lock = threading.RLock()  # one message at a time per maker

    @property
    def listing(self) -> Listing:
        """The piece being worked on."""
        return self.listings[-1]

    def new_listing(self) -> None:
        """Start on another piece. Published ones stay in the shop; an unfinished one is dropped."""
        self.listings = [item for item in self.listings if item.published] + [Listing()]
        self.q_index = 0
        self.pending_facts = []

    def to_dict(self) -> dict:
        state = {key: getattr(self, key) for key in self.SAVED}
        return state | {"listings": [item.to_dict() for item in self.listings]}

    @classmethod
    def from_dict(cls, data: dict) -> "Session":
        session = cls()
        for key in cls.SAVED:
            setattr(session, key, data[key])
        session.listings = [Listing.from_dict(item) for item in data["listings"]]
        return session


class SessionStore:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, updated REAL NOT NULL, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS photos (
                product_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, content_type TEXT NOT NULL, bytes BLOB NOT NULL
            );
            """
        )
        self._sessions: dict[str, Session] = {}
        self._load()

    def _load(self) -> None:
        photos = {row[0]: row[1:] for row in self._db.execute("SELECT product_id, bytes, content_type FROM photos")}
        for updated, state in self._db.execute("SELECT updated, state FROM sessions").fetchall():
            session = Session.from_dict(json.loads(state))
            unused = not session.orders and not any(item.published for item in session.listings)
            if unused and time.time() - updated > ABANDONED_AFTER:
                self.remove(session.id)
                continue
            for listing in session.listings:
                if listing.product_id in photos:
                    listing.set_photo(*photos[listing.product_id])
                    listing.photo_saved = True
            self._sessions[session.id] = session

    def save(self, session: Session) -> None:
        with self._lock, self._db:
            if session.id not in self._sessions:
                return  # removed while a request was still running
            self._db.execute(
                "INSERT OR REPLACE INTO sessions VALUES (?, ?, ?)",
                (session.id, time.time(), json.dumps(session.to_dict())),
            )
            for listing in session.listings:
                if listing.photo and not listing.photo_saved:
                    row = (listing.product_id, session.id, listing.photo["content_type"], listing.photo["bytes"])
                    self._db.execute("INSERT OR REPLACE INTO photos VALUES (?, ?, ?, ?)", row)
                    listing.photo_saved = True
            kept = [listing.product_id for listing in session.listings]
            marks = ",".join("?" * len(kept))
            self._db.execute(
                f"DELETE FROM photos WHERE session_id = ? AND product_id NOT IN ({marks})", (session.id, *kept)
            )

    def _add(self, session: Session) -> Session:
        self._sessions[session.id] = session
        return session

    def find(self, sid: str | None) -> Session | None:
        return self._sessions.get(sid) if isinstance(sid, str) else None

    def get(self, sid: str | None = None) -> Session:
        """The session with this id, or a new one. A caller can never choose the new id."""
        with self._lock:
            return self.find(sid) or self._add(Session())

    def for_phone(self, phone: str) -> Session:
        with self._lock:
            for session in self._sessions.values():
                if session.phone == phone:
                    return session
            return self._add(Session(phone))

    def products(self) -> list[tuple[Session, Listing]]:
        """Everything in the shop, oldest first."""
        with self._lock:
            return [(s, item) for s in self._sessions.values() for item in s.listings if item.published and item.audit]

    def product(self, product_id: str | None) -> tuple[Session, Listing] | None:
        return next((pair for pair in self.products() if pair[1].product_id == product_id), None)

    def remove(self, sid: str | None) -> None:
        with self._lock, self._db:
            self._sessions.pop(sid, None)
            self._db.execute("DELETE FROM sessions WHERE id = ?", (sid,))
            self._db.execute("DELETE FROM photos WHERE session_id = ?", (sid,))

    def close(self) -> None:
        self._db.close()


store = SessionStore(settings.database_path)
