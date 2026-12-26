from urllib.parse import quote

from . import draft as draft_module
from . import buyer, guard, interview, openai_client
from .sessions import Session

INTRO = (
    "Hi! I turn your craft knowledge into a buyer-ready listing where nothing is invented. "
    "Every claim stays traceable to you."
)

PRICE_HELP = "I need one price in rupees, such as *1200* or *1200.50*."

SAMPLE_FACTS = [
    {"type": "identity", "text": "Handwoven indigo shawl"},
    {"type": "colour", "text": "Indigo blue and off-white"},
    {"type": "material", "text": "Handspun cotton with natural indigo dye"},
    {"type": "making_time", "text": "About two weeks per piece"},
    {"type": "delivery", "text": "Made to order; ships in about 3-4 weeks"},
    {"type": "care", "text": "Hand wash cold, dry in shade, never machine wash"},
    {"type": "process", "text": "Handwoven on a pit loom"},
    {"type": "variation", "text": "Dye shade and weave texture vary slightly"},
    {"type": "photo", "text": "The photo shows the exact piece the buyer receives; it is one of a kind"},
    {"type": "cultural", "text": "A family motif; the meaning is not documented here"},
    {"type": "price", "text": "1200"},
]



def placeholder_photo(name: str, colour: str) -> bytes:
    return (
        "<svg xmlns='http://www.w3.org/2000/svg' width='600' height='450'>"
        f"<rect width='600' height='450' fill='{colour}'/>"
        "<text x='300' y='235' font-family='sans-serif' font-size='34' fill='#fff' "
        f"text-anchor='middle'>{name}</text></svg>"
    ).encode()


SAMPLE_PHOTO = placeholder_photo("Indigo Shawl", "#284b8c")


def _reply(messages, quick_replies=None, listing=None, stage=None, buyer_path=None):
    if isinstance(messages, str):
        messages = [messages]
    return {
        "messages": messages,
        "quick_replies": quick_replies or [],
        "listing": listing,
        "stage": stage,
        "buyer_path": buyer_path,
    }


def _current_question(session: Session) -> dict:
    return interview.QUESTIONS[session.q_index]


def _ask_question(session: Session):
    question = _current_question(session)
    session.stage = "interview"
    return _reply(question["question"], question["quick_replies"], stage=session.stage)


def _bullets(facts: list[dict]) -> str:
    return "\n".join(f"- {f['text']}" for f in facts)


def _read_back(facts: list[dict]) -> str:
    lines = _bullets(facts)
    if facts[0]["type"] == "price" and (price := _price_of(facts)):
        lines += f"\nThe shop will show \u20b9{openai_client.format_price(price)}."
    return f"{lines}\n\nIs that correct?"


def _price_of(facts: list[dict]):
    return openai_client.parse_price(" ".join(f["text"] for f in facts))


def _ask_confirm(session: Session):
    question = _current_question(session)
    message = f"Got it. I'll record this as *{question['key']}*:\n{_read_back(session.pending_facts)}"
    session.stage = "confirm"
    return _reply(
        message,
        ["Yes", "No, let me fix it"],
        stage=session.stage,
    )


def _extract(question: dict, text: str) -> list[dict]:
    facts = openai_client.extract_facts(question["key"], question["question"], text)
    return facts or [{"type": question["key"], "text": text}]


def _take_answer(session: Session, text: str):
    """Read an interview answer back to the maker. It is not a fact yet."""
    session.pending_facts = _extract(_current_question(session), text)
    if _current_question(session)["key"] == "price" and _price_of(session.pending_facts) is None:
        session.pending_facts = []
        session.stage = "interview"
        return _reply(PRICE_HELP + " You can also reply *Skip*.", ["Skip"], stage=session.stage)
    return _ask_confirm(session)


def _commit_pending(session: Session) -> list[dict]:
    """Store what the maker confirmed, in place of anything said about it before."""
    facts, session.pending_facts = session.pending_facts, []
    if not facts:
        return []
    topic = facts[0]["type"]
    if topic == "price":
        session.listing.price = _price_of(facts)
    return session.listing.ledger.replace(topic, facts, source_turn=session.q_index)


def _ask_correction(session: Session, note: str = ""):
    """Ask for whatever a correction still needs: the part, the new details, or a yes."""
    session.stage = "correct"
    change = session.pending_facts
    topic = change[0]["type"] if change else ""
    if not topic:
        message = f"Which part should I change: {', '.join(interview.PARTS)}? Reply *Cancel* to keep everything."
        choices = [name.capitalize() for name in interview.PARTS] + ["Cancel"]
    elif not change[0]["text"]:
        message, choices = f"What is correct for *{interview.PART_NAMES[topic]}*?", ["Cancel"]
    else:
        old = session.listing.ledger.by_type(topic)
        message = f"I'll change *{interview.PART_NAMES[topic]}*"
        message += f" from:\n{_bullets(old)}\nto:" if old else " to:"
        message += f"\n{_read_back(change)}"
        choices = ["Yes", "No, let me fix it", "Cancel"]
    return _reply(f"{note} {message}".strip(), choices, stage=session.stage)


def _propose_change(session: Session, topic: str, text: str):
    question = next(q for q in interview.QUESTIONS if q["key"] == topic)
    session.pending_facts = _extract(question, text)
    if topic == "price" and _price_of(session.pending_facts) is None:
        session.pending_facts = [{"type": topic, "text": ""}]
        return _ask_correction(session, PRICE_HELP)
    return _ask_correction(session)


def _correct(session: Session, text: str, likely: str = ""):
    """The maker changes a finished listing. Like any answer, it counts only after a yes."""
    topic, detail = interview.find_part(text)
    if topic or likely:
        return _propose_change(session, topic or likely, detail)
    session.pending_facts = [{"type": "", "text": detail}]
    return _ask_correction(session)


def _continue_correction(session: Session, text: str):
    change = session.pending_facts[0] if session.pending_facts else {"type": "", "text": ""}
    topic, detail = change["type"], change["text"]
    if interview.is_cancel(text) or openai_client.is_non_answer(text):
        session.pending_facts = []
        session.stage = "review"
        return _show_listing(session, "Nothing was changed.")
    if topic and detail and interview.is_confirm(text):
        new = " ".join(f["text"] for f in session.pending_facts)
        old = [f["text"] for f in _commit_pending(session)]
        buyer.refresh_answers(session, session.listing, topic, old, new)
        return _listing_reply(session, prefix="Updated with your correction.")
    if interview.is_publish(text):
        if detail:
            return _ask_correction(session, "Please finish this change first.")
        session.pending_facts = []
        session.stage = "review"
        return _handle_english(session, text)
    if interview.is_fix(text):
        session.pending_facts = []
        return _ask_correction(session)
    if topic and not detail:
        return _propose_change(session, topic, text)
    if part := interview.named_part(text):
        if topic or not detail:
            session.pending_facts = [{"type": part, "text": ""}]
            return _ask_correction(session)
        return _propose_change(session, part, detail)
    return _correct(session, text, likely=topic)


def _ask_photo(session: Session, message: str):
    session.stage = "photo"
    return _reply(message, stage=session.stage)


def _advance(session: Session):
    session.q_index += 1
    if session.q_index >= len(interview.QUESTIONS):
        if not session.listing.photo:
            return _ask_photo(
                session,
                "Last step: send me a *photo* of this exact piece so I can put it on your shop page "
                "(tap the camera icon here, or send the image on WhatsApp).",
            )
        return _listing_reply(session, prefix="All facts confirmed.")
    return _ask_question(session)


def _run_audit(session: Session):
    facts = session.listing.ledger.to_facts()
    draft = draft_module.generate_listing(facts)
    session.listing.audit = guard.audit(draft, facts)
    return session.listing.audit


def _listing_payload(session: Session):
    audit = session.listing.audit
    return {
        "safe": audit["safe"],
        "removed": audit["removed"],
        "claims": audit["claims"],
        "published": session.listing.published,
        "buyer_path": f"/buyer/{quote(session.listing.product_id)}",
    }


def _next_steps(session: Session) -> list[str]:
    return ["Fix something", "Start a new listing" if session.listing.published else "Publish"]


def _show_listing(session: Session, message: str):
    return _reply(message, _next_steps(session), _listing_payload(session), session.stage)


def _listing_reply(session: Session, prefix: str = ""):
    audit = _run_audit(session)
    safe = audit["safe"]
    removed = audit["removed"]
    lines = [prefix] if prefix else []
    lines.append("Here is your buyer-ready listing, every claim traced to you:\n")
    lines.append(f"*{safe.get('title') or 'Your piece'}*\n")
    labels = [
        ("story", "Story"),
        ("materials", "Materials"),
        ("care", "Care"),
        ("production", "Production time"),
        ("variations", "Natural variations"),
        ("cultural_note", "Cultural note"),
        ("photo_note", "The exact piece"),
    ]
    for field, label in labels:
        value = safe.get(field)
        if value:
            lines.append(f"*{label}:* {value}")
    if safe.get("buyer_faq"):
        lines.append(f"*Buyer FAQ:* {safe['buyer_faq']}")
    if removed:
        lines.append(
            f"\nI flagged or removed {len(removed)} claim(s) I could not verify against your facts:"
        )
        for claim in removed:
            lines.append(f"- ({claim['type']}) {claim['claim']}")
    if session.listing.published:
        lines.append("\nThe shop page shows this now.")
    else:
        lines.append("\nReply *Publish* to create the buyer link, or send a correction.")
    session.stage = "review"
    return _reply(
        lines,
        _next_steps(session),
        listing=_listing_payload(session),
        stage=session.stage,
    )


def start(session: Session):
    session.new_listing()
    session.stage = "interview"
    return _reply(
        [
            INTRO,
            "I'll always ask a few required questions "
            + ", ".join(interview.REQUIRED_KEYS)
            + " - then a couple of optional ones.",
            _current_question(session)["question"],
        ],
        _current_question(session)["quick_replies"],
        stage=session.stage,
    )


def resume(session: Session):
    """Say where the conversation stands, without changing anything."""
    if session.stage == "interview":
        return _ask_question(session)
    if session.stage == "confirm" and session.pending_facts:
        return _ask_confirm(session)
    if session.stage == "photo":
        return _ask_photo(session, "Welcome back. Please send a *photo* of this piece to finish your listing.")
    if session.stage == "correct":
        return _ask_correction(session)
    if session.listing.published:
        return _show_listing(session, "Welcome back. This listing is in the shop.")
    return _show_listing(session, "Welcome back. Here is your listing.")


def _handle_english(session: Session, text: str):
    text = (text or "").strip()
    if not text:
        return _reply("Please send a message or a voice note.", stage=session.stage)

    if session.stage == "idle":
        return start(session)

    if interview.is_greeting(text):
        return resume(session)

    if interview.is_new_listing(text) and not interview.is_publish(text):
        return start(session)

    if session.stage == "photo":
        return _ask_photo(
            session,
            "Please send a *photo* of this piece - I need it before I can publish to your shop page.",
        )

    if session.stage == "confirm":
        if interview.is_confirm(text):
            _commit_pending(session)
            return _advance(session)
        if interview.is_retry(text):
            return _reply(
                "No problem - please send the correct details for this one.",
                [],
                stage="confirm",
            )
        if openai_client.is_non_answer(text):
            session.pending_facts = []
            return _advance(session)
        return _take_answer(session, text)

    if session.stage == "interview":
        if openai_client.is_bare_confirm(text):
            return _reply(_current_question(session)["question"], _current_question(session)["quick_replies"], stage="interview")
        if openai_client.is_non_answer(text):
            session.pending_facts = []
            key = _current_question(session)["key"]
            reply = _advance(session)
            reply["messages"].insert(0, f"Understood - I won't make any claim about {key}.")
            return reply
        return _take_answer(session, text)

    if session.stage == "correct":
        return _continue_correction(session, text)

    if session.stage == "review":
        if interview.is_publish(text):
            if not session.listing.photo:
                return _ask_photo(
                    session, "I still need a *photo* of this piece before publishing. Please send it now."
                )
            session.listing.published = True
            return _reply(
                [
                    "Published. Share this buyer page - it answers care, the exact piece, "
                    "why it takes longer, and natural variations, all from your confirmed facts.",
                ],
                _next_steps(session),
                listing=_listing_payload(session),
                stage=session.stage,
                buyer_path=f"/buyer/{quote(session.listing.product_id)}",
            )
        if interview.is_fix(text):
            session.pending_facts = []
            return _ask_correction(session)
        return _correct(session, text)

    return start(session)


def load_sample(session: Session):
    session.new_listing()
    session.listing.ledger.add_many(SAMPLE_FACTS)
    session.listing.set_photo(SAMPLE_PHOTO, "image/svg+xml")
    session.q_index = len(interview.QUESTIONS)
    session.listing.price = openai_client.parse_price(
        next((f["text"] for f in SAMPLE_FACTS if f["type"] == "price"), "")
    )
    return _listing_reply(
        session, prefix=f"Sample maker: {len(SAMPLE_FACTS)} confirmed facts loaded."
    )


def handle_photo(session: Session, data: bytes, content_type: str):
    session.listing.set_photo(data, content_type)
    if session.stage == "photo":
        return _listing_reply(session, prefix="Photo received. Here is your listing.")
    message = "Got your photo - I'll show this exact photo on the buyer page."
    if session.stage == "interview" and _current_question(session)["key"] == "photo":
        session.pending_facts = [
            {"type": "photo", "text": "The attached photo shows the exact piece the buyer will receive."}
        ]
        session.stage = "confirm"
        return _reply(message + " Is that correct?", ["Yes", "No, let me fix it"], stage=session.stage)
    listing = _listing_payload(session) if session.listing.audit else None
    return _reply(message, listing=listing, stage=session.stage)


def handle_message(session: Session, text: str):
    original = (text or "").strip()
    if original:
        english, language = openai_client.translate_to_english(original)
        if language and language.lower() != "english":
            session.language_name = language
        if english:
            text = english
    reply = _handle_english(session, text)
    language = session.language_name
    if language and language.lower() != "english":
        reply["messages"] = [
            openai_client.translate_from_english(message, language) for message in reply["messages"]
        ]
    return reply
