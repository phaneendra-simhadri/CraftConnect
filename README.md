# Craft Connect

[![CI](https://github.com/phaneendra-simhadri/CraftConnect/actions/workflows/ci.yml/badge.svg)](https://github.com/phaneendra-simhadri/CraftConnect/actions/workflows/ci.yml)

Craft Connect turns a short chat conversation with an artisan into a shop-ready product listing where every claim is traceable to the maker. It was built for an overnight hackathon.

The problem it addresses: an AI listing writer will happily invent care instructions, production times, or the meaning behind a traditional pattern. For handmade goods that is often simply wrong, and for heritage crafts it can misrepresent a community's work. Craft Connect flips the order. The maker is interviewed first, every answer is stored as a confirmed fact, and the generated listing is only allowed to use those facts.

<img src="docs/guard.png" width="380" alt="A listing built from the maker's facts, with three invented claims blocked underneath">

**FastAPI · SQLite · OpenAI-compatible LLMs · Twilio WhatsApp · Docker · GitHub Actions**

## How it works

**Maker side**

1. The bot interviews the artisan through a WhatsApp-style chat. Compulsory questions cover identity, material, making time, delivery time, care, whether the photo shows the exact item, cultural meaning, and price. Process and natural variation are optional.
2. Each answer is extracted into a fact and read back for a one-tap confirmation. Only confirmed facts enter the Claim Ledger. A later correction is read back too, and it replaces the old fact on the page and in earlier automatic answers.
3. An LLM drafts a complete listing. This step is allowed to be persuasive, which is exactly where invented claims appear.
4. The guard splits the draft into atomic claims and checks each one against the ledger: supported claims are kept with their evidence, unsupported care or process claims are stripped, and invented cultural meaning is blocked outright.
5. The maker gets a buyer page that answers the questions buyers actually ask, using confirmed facts only.

**Buyer side**

6. Buyers open the storefront, browse published products, and open one.
7. A question typed by the buyer is looked up in the product's knowledge base of confirmed facts and previous answers.
8. A hit returns an instant answer. A miss is escalated to the maker over WhatsApp.
9. The maker replies with text or a voice note, which is turned into a fact, added to the knowledge base, and shown to the buyer.
10. The buyer can order from the product page. The order stores the price and contact details, and the maker is notified.

```
Maker (WhatsApp) -> FastAPI /webhook (or simulator) -> agent.py
                                                       | interview -> ledger
                                                       | draft (LLM)
                                                       | guard (audit + repair)
                                                       v
                                           product page /shop/{id}

Buyer -> ask -> knowledge base -- hit  --> instant answer
                               \-- miss --> escalate on WhatsApp -> maker reply
                                             -> new fact -> answer buyer
```

## Run it

```powershell
python app.py
```

This installs any missing packages, starts the server, and opens the browser. It runs fully offline with a deterministic mock, and the mock deliberately inserts plausible-but-invented claims so you can watch the guard remove them without an API key.

Optional environment variables: `PORT` (default 8000), `HOST` (default `127.0.0.1`), and `NO_BROWSER=1` to skip launching the browser.

To use a real model, copy `.env.example` to `.env`, set `OPENAI_API_KEY`, and restart.

### Tests

```powershell
pip install -r requirements-dev.txt
python -m pytest               # guard, chat, privacy, saved data, limits and real keys
python -m scripts.smoke_test   # the whole flow, maker to buyer
python -m evals.run --errors   # measure the guard
python -m scripts.demo         # one interview in the terminal
```

### Host a free demo

`render.yaml` describes a free [Render](https://render.com) service: choose **New > Blueprint** and pick this repository. It runs offline with three invented products, so it needs no key and costs nothing. The free plan sleeps when idle and has no disk, so whatever visitors add is lost on a restart.

With Docker on your own machine:

```powershell
docker build -t craftconnect .
docker run -p 8000:8000 -e DEMO_DATA=true -v craftconnect:/app/data craftconnect
```

## Going live

The same code runs the demo and the real service. Only the settings differ:

| Setting | Needed for | Value |
|---|---|---|
| `OPENAI_API_KEY` | A real model | A key from OpenAI or any service with the same API |
| `USE_MOCK_LLM` | A real model | `false`. The Render demo sets it to `true`, which ignores the key |
| `OPENAI_BASE_URL`, `OPENAI_MODEL` | Another service than OpenAI | See `.env.example` for Groq |
| `OPENAI_TRANSCRIBE_MODEL` or `GROQ_API_KEY` | Voice notes | Whisper, if the chat service has no speech model |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` | WhatsApp | From the Twilio console |
| `TWILIO_WHATSAPP_FROM` | WhatsApp | `whatsapp:+...`, the sandbox number or your own approved sender |
| `PUBLIC_BASE_URL` | WhatsApp | The public https address, without a slash at the end |
| `DEMO_DATA` | A shop without samples | `false` |

It also needs a disk at `/app/data` that the container's `app` user can write to. Without one, every restart empties the shop. Run a single instance, because the data lives in one SQLite file. `/api/health` shows whether the model and WhatsApp are switched on, and a failed model call is written to the log.

### WhatsApp (Twilio)

The artisan side runs over WhatsApp and the buyer side is a plain web link, so the buyer never needs WhatsApp.

1. Create a Twilio account and open **Messaging > Try out WhatsApp**. Send the join code from your phone to the number Twilio provides.
2. Set the values above, in `.env` on your own machine or in the host's settings.
3. On your own machine, start with a public tunnel. The address is printed, and `cloudflared` is preferred over ngrok:

   ```powershell
   python app.py --live
   ```

4. In the **Try out WhatsApp** settings, set the inbound message webhook to `https://<your-address>/webhook/twilio` (POST), and save.
5. Message the number as the maker, then reply `Publish` to get the buyer link to share.

Each phone number has its own session. Once the Twilio credentials are set, the webhook accepts only requests signed by Twilio. A reply that takes longer than ten seconds is sent as a separate message, and long texts are split.

The sandbox reaches only numbers that have joined. Real makers need a WhatsApp sender approved through Twilio. WhatsApp also allows free text only within 24 hours of the maker's last message. After that, a notice about a buyer's question needs an approved template, which this app does not have yet. The question waits, and the maker sees it when they next say hello.

### Before real customers

Not built yet: maker login, a review step before a listing is public, payments, backups and message templates.

## Project layout

```
app.py                 one-command launcher, with an optional public tunnel
backend/
  main.py              FastAPI routes: maker, storefront, buyer Q&A, orders, Twilio webhook
  agent.py             interview -> draft -> guard -> reply, plus translation
  interview.py         compulsory and optional questions, reply keywords
  questions.py         which fact answers a buyer's question
  ledger.py            the confirmed-facts Claim Ledger
  draft.py             listing generation
  guard.py             decides which claims a listing may keep
  grounding.py         checks a claim against the facts without a model
  buyer.py             knowledge-base Q&A, seller escalation, orders
  openai_client.py     OpenAI wrapper, offline mock, KB answering, translation
  prompts.py           extraction, drafting, guard, KB and translation prompts
  transport.py         Twilio signatures, media, TwiML, WhatsApp send
  sessions.py          makers and listings, saved in SQLite
  limits.py            requests allowed per minute
  demo_data.py         three invented products for a public demo
frontend/
  index.html           WhatsApp-style simulator
  app.js               chat logic, quick replies, voice, seller Q&A, order polling
  buyer.html           buyer page with provenance
  shop.html            storefront listing all published products
  product.html         product detail with Q&A and a Buy now button
tests/                 guard, chat, privacy, saved data, limits and real keys
evals/                 labelled claims and the measurement below
scripts/               demo and smoke tests
docs/                  architecture document, regenerated by scripts/make_docs.py
```

## How the guard works

1. **A model proposes.** It splits the draft into claims and marks each one supported or not.
2. **Code decides.** `grounding.py` checks every accepted claim against the confirmed facts. Numbers, durations, place names and words that promise something (materials, care, awards, meaning) must appear in the facts, with the same yes or no: "never machine wash" does not support "machine wash". Titles, materials and care are stricter: every meaningful word must be in the facts.
3. **Removed text is replaced by the maker's own words.** If there are none, unknown care becomes "Care for this piece is not yet confirmed - ask the maker."

Answers to buyers go through the same check. An answer the facts do not support is not sent, and the maker is asked instead.

### Does it work?

`evals/claims.py` has 89 hand-labelled claims about five invented products. The rules were written using two of the products. These are the results on the other three:

| Guard | Invented claims stopped | True claims kept |
|---|---:|---:|
| First version, offline keyword check | 21 of 28 | 20 of 25 |
| **Grounding check, with a model that approves everything** | **27 of 28** | **25 of 25** |

This is a small set written by the project itself, and no real model was involved. It shows what the check catches when the model is always wrong, not how often a real listing is right.

Buyer questions are matched to facts by rules as well. `evals/questions.py` has 24 questions written after the rules were finished:

| Lookup | Right | Wrong answer | Maker asked without need |
|---|---:|---:|---:|
| First version, single words | 15 | 5 | 4 |
| **Form of the question** | **21** | **0** | **3** |

## Who can see what

- A maker's session id is private. Buyers only see a separate product id, which cannot read orders, answer questions or delete a listing.
- A maker's phone number never appears in a link.
- Each visitor may send 60 messages a minute, and everybody together 600 (`RATE_LIMIT_PER_MINUTE`, `RATE_LIMIT_TOTAL_PER_MINUTE`).
- Listings, orders and buyers' contact details are saved in `data/`, which Git ignores.
- Uploads must be photos under 10 MB, and are served so that a browser cannot run them.

## Limitations

- In the story and other free text, the check knows a list of promising words. An invented claim that uses none of them can pass: "Every purchase plants a tree" is the one it missed.
- The check compares words, not meaning, so an honest paraphrase can be removed. The maker's own words are shown instead.
- There are no maker accounts. A maker on the web is recognised by their browser, so clearing its data loses access to their listings.
- It runs as one server process. Several would need a shared database such as Postgres.
