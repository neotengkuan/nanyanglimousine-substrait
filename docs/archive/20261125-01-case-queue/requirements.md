# Requirements — 20261125-01 case queue

Derived from `request.md`. Nothing here adds scope; where the request left a choice,
the choice is written down and justified in **Notes** so it can be vetoed.

## Goal

Give staff one queue that answers "who needs a person right now?" — every chat message,
acknowledgement, scheduled check and manually logged contact that needs a human appears
as a case, ordered RED → AMBER → GREEN, newest first, and can be worked to Resolved
without leaving the page. The existing booking flow, chat reply and dispatch board keep
working exactly as they do today.

## Done looks like

Each item is testable; `plan-audit.md` traces every one to a plan step.

- **DL1 — Case record.** A `cases` table exists (Flyway migration) with: origin
  (`chat`, `ack`, `check`, `whatsapp`, `email`, `phone`), contact, message, booking
  reference (nullable), Jev intent, urgency, mood, send_now, light (`RED`/`AMBER`/`GREEN`),
  reason, status (`new` / `in_progress` / `resolved`), created and updated times.
- **DL2 — Queue page.** `/admin/cases` is reachable from the site, is behind the existing
  `ADMIN_PASSCODE` (same gate and stored passcode as `/admin`), and renders every field
  above for each case.
- **DL3 — Ordering.** The list is RED first, then AMBER, then GREEN; within a light the
  newest case is first. Changing a case's status does not reorder it, but moves it out of
  the default view (see Notes N3).
- **DL4 — Status change.** Staff can set a case to New, In progress or Resolved from the
  page; the change persists and `updated_at` moves. Resolving records `resolved_at`.
- **DL5 — Shared triage rules.** Triage in the app runs the *same code* as
  `scripts/limo_jev.py`: the four questions, the thresholds, `classify()` and the Jev
  call are imported, not copied. There is exactly one copy of the rules in the repo.
- **DL6 — Triage failure is a case, not an error — except on chat.** If
  `TYPESAFE_API_KEY` is unset or the Jev call fails, an acknowledgement's feedback and a
  New case form entry are still saved, as AMBER with reason exactly `triage unavailable`,
  and the surrounding action (ack save, form save) still succeeds. **Origin `chat` is the
  exception: when triage is unavailable, no case is created and nothing is stored** — the
  chat reply is unaffected and the message simply isn't queued. A check never calls Jev
  — its light is RED by construction and its reason is the rule — so the fallback cannot
  arise there; only origins `ack` and the New case form use it.
- **DL7 — Chat triage.** Every user message sent to `/api/chat` is triaged. The triage
  runs after the reply is produced, changes neither the reply body nor the response
  status, and a triage failure never turns into a chat error or a 5xx.
- **DL8 — Only triaged, actionable chat messages are stored.** An AMBER or RED chat
  message whose triage *succeeded* is saved as a case linked to that conversation
  (conversation id + transcript position); a GREEN message writes no row, and a message
  whose triage was unavailable writes no row either (DL6).
- **DL9 — Acknowledgement links.** Every booking has two independent links, one for the
  driver and one for the passenger, each with its own long random token
  (≥ 32 bytes of entropy), valid until 2 hours after pickup. The link opens a page that
  shows only that booking (no other booking, no list, no customer contact details), with
  an "I acknowledge" button and an optional feedback box. The driver's page carries a
  second button, "I've arrived at the pickup point", shown from 30 minutes before pickup
  (DL12, N14).
- **DL10 — Acknowledgement records.** Submitting records the acknowledgement and its
  timestamp for that role; the driver's "arrived" acknowledgement records its own,
  separate timestamp. The page then says what was recorded, and a later visit shows the
  recorded time(s) rather than a second form. Past pickup + 2 hours the page refuses
  with a clear "link expired" message and records nothing.
- **DL11 — Feedback triage.** Non-empty feedback on an acknowledgement is triaged with
  the same rules; AMBER or RED creates a case (origin `ack`, linked to the booking,
  contact and role shown); GREEN and empty feedback store no case.
- **DL12 — Acknowledgement check.** One check run raises one RED case per at-risk
  booking, no duplicates, from two independent windows:
  - **within 60 minutes before pickup**, missing the driver's or the passenger's
    acknowledgement → one case;
  - **within 15 minutes before pickup**, missing the driver's *arrival* acknowledgement
    → one case (the driver has not confirmed "arrived at pickup point"). This is its own
    rule with its own acknowledgement, not a restatement of the first: a driver can be
    booked and confirmed for the trip and still not be standing at the pickup point.

  Pickup times that have already passed are not covered by either rule. Cancelled and
  completed bookings are ignored. Re-running the check while a case is open does not add
  another; a resolved case is not resurrected inside the same window.
- **DL13 — Check scheduling.** Substrait has no scheduled jobs (see Notes N1), so the
  check runs when `/admin/cases` opens, every 5 minutes while the page stays open, and
  when staff press **Run check now**; all paths use the same code and the page states
  when it last ran. (With the page closed, nothing runs — N1.)
- **DL14 — WhatsApp driver button.** Each case with a booking shows a WhatsApp button
  that opens `wa.me` for the driver with reference, pickup time, pickup place and the
  driver's acknowledgement link already in the message box. Nothing is sent by the app;
  staff press Send in WhatsApp. If no driver phone is known, the button is visibly
  disabled and says what is missing.
- **DL15 — New case form.** `/admin/cases` has a "New case" form (origin, contact,
  message) that saves and triages like any other case, including the DL6 fallback.
- **DL16 — Retention.** Resolved cases are deleted 90 days after they were resolved, by
  a sweep that runs with the queue page and the check; the sweep is reported in the
  page's "last run" line.
- **DL17 — (stretch) RED email.** When a RED case is created, an email goes to
  `OWNER_EMAIL` over Gmail SMTP with `GMAIL_APP_PASSWORD`. The case is created whatever
  happens; a send failure is shown on that case. With the two env vars unset, no send is
  attempted and the case is marked accordingly — the rest of the product is unaffected.

## Out of scope

Exactly as requested, plus the mechanical consequences:

- Sending WhatsApp messages automatically (the button opens WhatsApp; the human sends).
- Reading real WhatsApp or email inboxes (manual cases only).
- Logins for customers or drivers (the ack link is the only credential for that page).
- Changing how bookings are created or sent (no changes to quote, pricing, the booking
  form's fields or the chat's booking path; a new optional booking field is staff-only —
  see Notes N5).
- Anything on AWS.
- Not requested, therefore not built: inbound WhatsApp/email webhooks, case assignment
  or owner per case, notification preferences, case history/audit trail, SLA timers,
  an unread badge on the dispatch board, translation of case text.

## Notes

**N1 — No scheduler.** The Substrait manifest supports `database` and four backing
services (`redis`, `kafka`, `qdrant`, `object-storage`); it has no scheduled-job or cron
facility, and the deploy contract runs a single app container. So the request's fallback
applies: the check runs on `/admin/cases` open and on **Run check now**. No `redis` is
declared just to build a scheduler — that would be new infrastructure with no durability
guarantee anyway. Consequence: a 5-minute cadence cannot be promised; while nobody has
the page open, no check runs. Documented on the page itself ("last check … ago").

**N2 — Reuse means import.** `scripts/limo_jev.py` stays the single source of the rules.
The backend imports it (`limo_jev.ask_jev`, `limo_jev.classify`, `build_state`); the
Dockerfile copies that one file into the image (`COPY scripts/limo_jev.py ./`), and local
tests add `scripts/` to `sys.path`. A guard test fails if a threshold constant (3.5,
1.5, 0.70, 0.80, 0.30) is re-declared anywhere in `backend/`. The only change to the
script is one optional `timeout=` parameter on `ask_jev`, because the form and the ack
page cannot wait the CLI's 2 × 60 s worst case; defaults are unchanged.

**N3 — Resolved cases.** The three statuses are kept exactly as requested. A page that
shows every case ever resolved would bury the live queue, so the default view is open
cases (New + In progress) with tabs `Open / All / New / In progress / Resolved`; the
RED→AMBER→GREEN, newest-first order applies inside every tab. **Flagged for approval** —
if "lists cases" was meant to include Resolved in the default view, the default tab is a
one-line change.

**N4 — Chat has no "draft".** The script's `booking_draft_complete` has no equivalent in
this app: the chat creates bookings through a tool. For a chat turn, the flag is
`True` only when that turn actually created a booking; otherwise `False` (the previous
assistant message is still passed, so a bare "send" is judged in context). Result: "yes
please send it" that creates a booking is GREEN; a lone "发送" with nothing to create is
AMBER, matching the script's tests 5 and 6.

**N5 — Driver phone.** Bookings store `driver_name` only; `wa.me` needs a number. Add a
nullable `driver_phone` to bookings, editable on the existing dispatch board next to the
driver name (one input + Save, mirroring the current UX). Nothing about booking creation
changes; a booking without a number simply shows a disabled WhatsApp button.

**N6 — Conversation id.** `/api/chat` is stateless and has no conversation id, so the
chat page now generates one (`crypto.randomUUID()`) per session and sends it; "Start
over" starts a new one. The case stores it, which is what "linked to the conversation"
means here. Older callers that omit it still work; their cases carry no conversation id.
A linked booking reference is attached when the turn created a booking or the transcript
contains one (reusing `chat.reference_in_transcript`).

**N7 — Duplicate protection.** Chat retries replay the same transcript, so a chat case is
skipped when a case already exists for the same conversation + message. A check case is
deduped by booking and rule. Both use one `open_key` column with a unique index, and the
key stays for the life of the row (it is not cleared on resolve — DL12 forbids
resurrecting a resolved case in the same window). Two concurrent runs therefore cannot
both insert.

**N8 — The two windows (settled).** Both are *before* pickup: the 60-minute rule covers
an upcoming trip missing the driver's or passenger's acknowledgement; the 15-minute rule
covers an imminent trip whose driver has not pressed "arrived at pickup point" (N14).
This was raised as a decision and the user overruled the after-pickup reading, so the
15-minute rule is now its own acknowledgement and its own window, entirely before
pickup. Pickup times in the past are not covered by either rule.

**N9 — Feedback wait.** The acknowledgement is written **before** feedback is triaged, so
a slow Jev can never lose an ack. The triage then runs with a short per-attempt timeout
(8 s, ≈ 17.5 s worst case with the script's retry — N2), well inside a proxy's read
timeout; a failure still produces the DL6 AMBER case rather than an error page.

**N10 — Manual origins.** The New case form offers `whatsapp`, `email`, `phone` — the
three channels staff actually transcribe. `chat`, `ack` and `check` are set by the
system and rejected by the create endpoint, so the queue's automatic sources can't be
faked by hand.

**N11 — Retention needs a scheduler to be exact.** Without one (N1), deletion happens at
the first queue open or check after the 90th day, not at the 90th day. This is the same
trade-off the app already makes for customer-memory retention.

**N12 — Secrets.** `TYPESAFE_API_KEY`, `OWNER_EMAIL` and `GMAIL_APP_PASSWORD` are declared
in `backend/.env.example` (the latter two marked secret) and read only from the
environment. Empty key → DL6 path; empty email config → no email, no failure. No key is
ever requested from a person or written to the repo.

**N13 — Cost and latency.** Every chat message now makes one Jev request. It runs in a
background task, off the reply path; on the form and ack page it is bounded by the 8 s
per-attempt cap. With `TYPESAFE_API_KEY` unset, chat triage is unavailable and therefore
stores nothing (DL6); the queue page says so, because otherwise staff would see an empty
queue with no explanation. The form and ack feedback still produce their AMBER case, so
the missing key is visible there.

**N14 — The "arrived" acknowledgement.** The driver's link page gains a second action,
the arrival confirmation, available only from 30 minutes before pickup until the link
expires (pickup + 2 h). It is stored as its own timestamp on the driver's acknowledgement
row (`arrived_at`), so "acknowledged the trip" and "arrived at the pickup point" remain
distinct facts — a driver who acknowledges the trip is not thereby marked as arrived, and
the check needs exactly that distinction (DL12, user's D2 ruling). The passenger page has
no such button. The button is hidden (and the API refuses, 409) before T-30 min, so a
driver cannot claim arrival a day early and silence the 15-minute check.