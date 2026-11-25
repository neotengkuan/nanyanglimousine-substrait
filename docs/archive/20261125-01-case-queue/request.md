# Request 20261125-01 — Case queue for staff

**Received:** 2026-11-25
**Workflow:** software-factory (request → requirements → plan → plan audit → approval → build → archive)
**Status:** awaiting approval. No code has been written.

## The request, as given

> Staff need one place to see every message or booking that needs a person, most
> urgent first, including missed acknowledgements before pickup.

### Requirements

A case table: origin (chat, ack, check, whatsapp, email, phone), contact, message,
booking reference if any, Jev's intent, urgency, mood, send_now, light (RED/AMBER/GREEN)
and reason, status (New, In progress, Resolved), created and updated times.

Triage uses the same questions and rules as `scripts/limo_jev.py`, reusing its code. If
the Jev call fails or `TYPESAFE_API_KEY` isn't set, save the case as AMBER with reason
"triage unavailable".

`/admin/cases`, behind the existing admin passcode, lists cases RED first, then AMBER,
then GREEN, newest first within each, and staff can change the status.

Every `/chat` message is triaged without delaying or changing the chat's normal reply.
Only AMBER or RED messages are saved, as a case linked to the conversation. GREEN
messages are never stored.

Each booking gets separate acknowledgement links for the driver and the passenger, each
with a long random token, valid until 2 hours after pickup. The link opens a page showing
only that booking, with an "I acknowledge" button and an optional feedback box.
Submitting records the acknowledgement and its time; feedback is triaged and creates a
case if AMBER or RED.

An acknowledgement check creates one RED case (no duplicates) for bookings within 60
minutes of pickup missing either acknowledgement, and within 15 minutes missing the
driver's arrival acknowledgement. Run it every 5 minutes if Substrait supports scheduled
jobs, otherwise whenever `/admin/cases` opens, and add a "Run check now" button.

Each case with a booking shows a "WhatsApp driver" button: a `wa.me` link with the
reference, pickup time, place and the driver's acknowledgement link prefilled. Staff
press Send themselves.

A "New case" form on `/admin/cases`: origin, contact and message; saving triages it like
any other.

Resolved cases are deleted after 90 days.

Stretch, only if everything else passes: email the owner when a RED case is created,
using Gmail SMTP with secrets `OWNER_EMAIL` and `GMAIL_APP_PASSWORD`. If sending fails,
still create the case and show the failure on it.

### Out of scope, as given

- Sending WhatsApp messages automatically
- Reading real WhatsApp or email inboxes
- Logins for customers or drivers
- Changing how bookings are created or sent
- Anything on AWS

### Operating constraints given with the request

- Keep all work under `docs/requests/20261125-01-case-queue/` as `request.md`,
  `requirements.md`, `plan.md`, `plan-audit.md`; move it to `docs/archive/` when done.
- `plan.md` steps are small, each with tests, in this order: case table and queue page;
  chat triage; acknowledgement links; acknowledgement check; WhatsApp button; New case
  form; email (stretch).
- `plan-audit.md` is a sceptical senior-engineer review that every "done looks like" item
  is covered.
- Stop and show the plan; no code until approved.
- Secrets come only from environment variables; never ask the user for a key.

## Amendments after plan review (2026-11-25)

Decisions on `plan-audit.md`:

- **D1** (no scheduler) — accepted: check on page open, every 5 minutes while open, and
  the button.
- **D3** (default tab) — accepted: Open, with All/Resolved tabs.
- **D4** (`driver_phone`) — accepted.
- **D2 — overruled.** The 15-minute rule is **before pickup** and is a separate
  acknowledgement: the driver confirms "arrived at pickup point" on the driver's link
  page (second button, shown from 30 minutes before pickup). The check raises one RED
  case for a booking within 15 minutes before pickup with no driver "arrived"
  acknowledgement.

Change to triage fallback:

- **Origin `chat`:** if triage is unavailable (`TYPESAFE_API_KEY` unset or the Jev call
  fails), create no case and store nothing. The AMBER "triage unavailable" fallback
  applies only to acknowledgement feedback and the New case form (the check never calls
  Jev).

Process: commit and push to `main` after each green step.