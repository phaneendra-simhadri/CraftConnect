import secrets
import time
import uuid

from .ledger import Ledger


class Session:
    """One maker's conversation.

    `id` is private: whoever holds it can act as the maker. Buyers only ever see `product_id`.
    """

    def __init__(self, phone: str | None = None):
        self.id = secrets.token_urlsafe(16)
        self.phone = phone
        self.language_name = "English"
        self.orders: list[dict] = []
        self.created = time.time()
        self.stage = "idle"
        self.new_listing()

    def new_listing(self) -> None:
        """Forget everything about the previous piece. Its orders stay with the maker."""
        self.product_id = uuid.uuid4().hex[:12]
        self.ledger = Ledger()
        self.q_index = 0
        self.pending_facts: list[dict] = []
        self.audit = None
        self.published = False
        self.photo = None
        self.price = None
        self.qa: list[dict] = []


class SessionStore:
    def __init__(self):
        self._sessions: dict[str, Session] = {}

    def _add(self, session: Session) -> Session:
        self._sessions[session.id] = session
        return session

    def find(self, sid: str | None) -> Session | None:
        return self._sessions.get(sid or "")

    def get(self, sid: str | None = None) -> Session:
        """The session with this id, or a new one. A caller can never choose the new id."""
        return self.find(sid) or self._add(Session())

    def for_phone(self, phone: str) -> Session:
        for session in self._sessions.values():
            if session.phone == phone:
                return session
        return self._add(Session(phone))

    def product(self, product_id: str | None) -> Session | None:
        """The session behind a published product."""
        for session in self._sessions.values():
            if session.product_id == product_id and session.published and session.audit:
                return session
        return None

    def remove(self, sid: str) -> None:
        self._sessions.pop(sid, None)

    def all(self) -> list[Session]:
        return list(self._sessions.values())


store = SessionStore()
