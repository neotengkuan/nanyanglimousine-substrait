# Nanyang Limousine booking and dispatch app

The back office of [Nanyang Limousine](https://nanyanglimousine.com), a chauffeured limousine
service in Singapore. Customers book on the website, by AI (artificial intelligence) chat or by
voice. Every booking lands here: staff confirm it and assign a driver, the app sends the
passenger and driver their emails and ready-to-send WhatsApp messages, tracks who has
acknowledged the trip, raises an alert when a pickup is at risk, and keeps Microsoft Power
Automate in step in both directions.

Built by [Neo Teng Kuan](https://github.com/neotengkuan), owner of Nanyang Limousine, with Claude as the coding assistant. It
started on the Substrait platform during the NTU PaCE data science course and now runs on
Amazon Web Services (AWS).

## Try it yourself

These pages are open to anyone:

| Link | What you can try |
|---|---|
| [nanyanglimousine.com](https://nanyanglimousine.com) | The main website. Open the AI chat (bottom right) and ask for a fare, a cross-border trip to Malaysia or a booking, in English or Mandarin. The **Voice** box (middle of the left edge) lets you choose a voice; "Fast voice (Gemini realtime)" fills the booking form as you speak. |
| [book.nanyanglimousine.com](https://book.nanyanglimousine.com) | This app: the fleet, an instant fare estimate and the booking form. |
| [book.nanyanglimousine.com/chat](https://book.nanyanglimousine.com/chat) | This app's own AI booking chat. |
| [book.nanyanglimousine.com/cross-border](https://book.nanyanglimousine.com/cross-border) | Cross-border trips to Malaysia. |
| [book.nanyanglimousine.com/track](https://book.nanyanglimousine.com/track) | Track a booking by its reference (NL-…) or the website chat's booking ID (LBS-…). |
| [AI booking assistant on AWS](https://ogxitxutu2.execute-api.us-east-1.amazonaws.com/?chat=open) | The AWS version of the chatbot (AWS Lambda), with its own price engine. |
| [github.com/neotengkuan/jev-triage](https://github.com/neotengkuan/jev-triage) | The triage crew's code: two AI agents that draft replies to customers' messages after a booking. |

Please don't send bookings you don't mean: they reach real staff.

**Staff only** (behind a passcode or login): the dispatch board (`/admin`), the case queue
(`/admin/cases`), the driver register (`/admin/drivers`), the Results page (`/admin/results`)
and the triage crew at crew.nanyanglimousine.com. Passengers and drivers reach their own trip
through private links (`/ack/…`, `/offer/…`, `/driver/…`) that only work with the token in the
link.

## How it fits together

```mermaid
flowchart LR
    C([Customer]) --> W["nanyanglimousine.com<br/>WordPress, PHP AI chat and voice"]
    C --> B["book.nanyanglimousine.com<br/>this app"]
    W -- "every booking" --> B
    W -- "every booking" --> PA["Microsoft Power Automate<br/>and Dataverse"]
    W -- "booking copy" --> L["AWS chatbot<br/>Lambda and DynamoDB"]
    B -- "dispatch changes" --> PA
    PA -- "Power App changes" --> B
    B -- "acknowledgement copies" --> L
    B -- "drafts for customer messages" --> T["Triage crew<br/>crew.nanyanglimousine.com"]
    T -- "live fares" --> L
    B -- "email and WhatsApp" --> P([Passenger and driver])
```

The website (WordPress on DreamHost) is where customers book. This app is where staff run
the trip. Power Automate runs a second back office in parallel, and the two stay in step: a
save on the dispatch board updates Dataverse, and a change in the Power App reaches the
dispatch board. A late or empty echo from Dataverse never moves a booking backwards or
wipes a driver.

## What it does

**For passengers**
- Booking form with the fleet and an instant fare estimate; cross-border trips to Malaysia.
- Emails at each step, each with a WhatsApp twin that staff send with one press: booking
  received, booking confirmed (driver to follow), your driver (name, phone, car plate),
  reminders before pickup, the driver's arrival, and a rating after the trip.
- A private booking page to acknowledge the trip, update their details, and ask for help, with
  a red **urgent** button that goes straight to staff.
- Meet & Greet: the passenger is told the driver will hold a name placard.

**For drivers**
- A driver register with each driver's own preferences (gender, smoking, car and so on).
- Job offers in rounds to the drivers who fit the booking; the first to accept gets the job.
- The job email with an acknowledgement link, an "I've arrived" button from 30 minutes before
  pickup, and a printable Meet & Greet placard with the passenger's name.

**For staff**
- **Dispatch board:** confirm, assign the driver and car plate, start the trip, complete it;
  see whether each email was sent, failed (with the reason) or not sent, and resend it.
  Driver details typed but not yet saved go with the status change, so they are never left
  behind.
- **Case queue:** everything that needs a person, RED first. Cases come from chat messages,
  feedback, staff and an automatic check every 5 minutes (no driver, not confirmed, not
  acknowledged, no arrival), with WhatsApp buttons for the driver and passenger.
- **Triage:** customer messages are sorted by Jev (from TypeSafe) into RED (staff now), AMBER
  (staff check) or GREEN (the chatbot can handle it); messages from a booking page get a
  reply drafted by the triage crew.
- **Results page:** measured from real bookings, with test bookings left out.

## Under the hood

| Part | Technology |
|---|---|
| Backend | Python, FastAPI (25 modules in `backend/`) |
| Frontend | React with Vite (`frontend/`) |
| Database | MySQL; every change to its tables is a Flyway migration in `backend/resources/db/migration/` |
| AI | OpenRouter for the booking chat, Jev (TypeSafe) for triage, the AWS chatbot's price engine for fares |
| Email | any SMTP (Simple Mail Transfer Protocol) mail server, chosen in the server's settings |
| Hosting | AWS Lightsail server running Docker Compose, with Caddy in front for HTTPS (secure web) |
| Updates | the server checks GitHub every 5 minutes and rebuilds itself when `main` changes (`deploy/aws/sync.sh`) |

**Tests:** 569 automatic tests (`backend/tests/`). They run without any real AI service,
email server or Power Automate: stand-ins answer in their place, so the tests check the app's
own logic.

```sh
cd backend && python -m pytest tests -q
```

**Secrets:** none are in this repository. Keys, tokens and passwords live only in the
server's settings and are entered at a hidden prompt (`deploy/aws/set_one.sh`). Customer data
never leaves the server's database; the bookings in the tests are made up.

## In this repository

| Path | What it holds |
|---|---|
| `backend/` | the API (application programming interface), the checks, emails, WhatsApp texts, offers and the sync with Power Automate |
| `frontend/` | the website pages: booking, chat, tracking, dispatch board, case queue, drivers, results |
| `deploy/aws/` | how the AWS server is set up and kept up to date ([README-aws.md](deploy/aws/README-aws.md), [README-three-way.md](deploy/aws/README-three-way.md)) |
| `scripts/limo_jev.py` | the Jev triage script the app uses |
| `docs/triage-and-case-queue.md` | detailed notes on triage, the case queue, acknowledgement links and reminders |
| `knowledge.json` | the business facts and prices the booking chat answers from |
| `CLAUDE.md` | instructions for the coding assistant, including the original Substrait deployment |
