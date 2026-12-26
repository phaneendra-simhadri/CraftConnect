"""Three invented products, so a public demo does not open on an empty shop (DEMO_DATA=true)."""

from . import agent, guard, openai_client
from .sessions import store

PRODUCTS = [
    ("Indigo Shawl", "#284b8c", agent.SAMPLE_FACTS),
    ("Terracotta Pot", "#a4532f", [
        {"type": "identity", "text": "Terracotta water pot"},
        {"type": "colour", "text": "Natural red-brown"},
        {"type": "material", "text": "River clay, no glaze"},
        {"type": "making_time", "text": "Five days including drying"},
        {"type": "delivery", "text": "Delivered within ten days"},
        {"type": "care", "text": "Rinse with water only; do not use soap"},
        {"type": "process", "text": "Shaped on a kick wheel and fired in a wood kiln"},
        {"type": "variation", "text": "Fire marks differ on every pot"},
        {"type": "photo", "text": "The photo is a sample; yours will look similar"},
        {"type": "price", "text": "650"},
    ]),
    ("Bamboo Basket", "#7d8b3a", [
        {"type": "identity", "text": "Bamboo fruit basket"},
        {"type": "colour", "text": "Light yellow with a green rim"},
        {"type": "material", "text": "Split bamboo and cane"},
        {"type": "making_time", "text": "One day per basket"},
        {"type": "delivery", "text": "Arrives in one week"},
        {"type": "care", "text": "Wipe with a dry cloth and keep away from water"},
        {"type": "process", "text": "Split, smoked and woven by hand"},
        {"type": "price", "text": "480"},
    ]),
]


def add_demo_products() -> None:
    """Fill an empty shop. The offline draft is used, so starting up costs no AI calls."""
    if store.products():
        return
    session = store.get()
    for name, colour, facts in PRODUCTS:
        session.new_listing()
        listing = session.listing
        listing.ledger.add_many(facts)
        confirmed = listing.ledger.to_facts()
        draft = openai_client._mock_draft(confirmed)
        listing.audit = guard.audit(draft, confirmed, openai_client._mock_audit(draft, confirmed))
        listing.price = openai_client.parse_price(facts[-1]["text"])
        listing.set_photo(agent.placeholder_photo(name, colour), "image/svg+xml")
        listing.published = True
    session.stage = "review"
    store.save(session)
