# Triage script and staff case queue

Detailed notes on two parts of the booking app, written on 25 November 2026 and kept as
they were. The overview of the whole app is in the main `README.md`.

Since this was written, outgoing email moved from Gmail only to any mail server
(`MAIL_SMTP_HOST`, `MAIL_SMTP_PORT`, `MAIL_SMTP_USER`, `MAIL_SMTP_PASSWORD`; Gmail is the
fallback), and acknowledgement links now close 7 days after pickup.

## `scripts/limo_jev.py` — customer message triage

Asks TypeSafe's Jev four typed questions about one customer message (chat, WhatsApp
or email) in a single request — `intent`, `urgency`, `mood` and `send_now` — then
turns the answers into a traffic light for the dispatcher. Standard library only;
the API key is read from `TYPESAFE_API_KEY` and never stored in the repo.

### Traffic-light rules

| Light | When | What happens |
| --- | --- | --- |
| **RED** | urgency ≥ 3.5, or mood ≥ 1.5, or intent is `complaint` | staff now |
| **AMBER** | urgency confidence < 0.70 while urgency ≥ 2.5 | staff check |
| | intent confidence < 0.70 while `p(complaint)` ≥ 0.25 | staff check |
| | `send_now` in 0.30–0.80 **and** a booking draft exists | staff check |
| | `send_now` ≥ 0.80 **but no draft** | staff check |
| **GREEN** | everything else | chatbot can handle |

Confidence of answers that don't drive an action is ignored: mood is never gated,
urgency only once it is high enough to change what staff do, and intent only when
the message could still be a complaint. A Noul answer carries no confidence, so
`send_now` is never confidence-gated.

**Send a booking only when `send_now` ≥ 0.80 AND a complete booking draft exists.**
With no draft there is nothing to send, so an unsettled `send_now` is GREEN and the
chatbot keeps collecting details, worded by intent (`answer the fare question`,
`log the lost item for staff follow-up`, `update the booking details`, `check
dispatch and tell the customer where the driver is`, or `continue collecting details`).

### Test results

Last run against the live API, 2026-11-24 — full output in
`results/jev_triage_2026-11-24.txt`:

**8 GREEN, 1 AMBER, 2 RED** of 11 English and Chinese messages.

- The 2 RED are the stranded passenger (`driver_status`, urgency 4.0) and the late
  driver with a threat to complain (`complaint`, urgency 4.0 + mood 2.0).
- The 1 AMBER is a lone `发送` with nothing drafted: the customer says send, but there
  is no booking to send.
- Both drafted confirmations (`Yes please send it`, `发送`) go GREEN and send.

### Running it

The key is typed at a hidden prompt, so it never appears in the terminal, your shell
history, or a file:

```sh
read -rs -p "TypeSafe key: " TYPESAFE_API_KEY && export TYPESAFE_API_KEY && echo
python3 scripts/limo_jev.py                            # the 11 built-in tests
python3 scripts/limo_jev.py --message "发送"            # one message
python3 scripts/limo_jev.py --message "发送" --draft    # one message, draft ready
```

All question wording and thresholds sit at the top of `scripts/limo_jev.py` for
review.
## The staff case queue (`/admin/cases`)

One page for everything that needs a person, RED first. Behind the same
`ADMIN_PASSCODE` as the dispatch board (unlocking one unlocks the other).

### What creates a case

| Origin | Created when | Stored if triage is unavailable? |
| --- | --- | --- |
| `chat` | a `/chat` message triages AMBER or RED | **no** — nothing is stored |
| `ack` | feedback on an acknowledgement link triages AMBER or RED | yes, as AMBER |
| `check` | a booking is about to need a person (below) | n/a — never calls Jev |
| `whatsapp` / `email` / `phone` | staff logs it with "New case" | yes, as AMBER |

Chat triage runs **alongside** the reply, and now shapes it in one narrow case. The Jev
call is blocking (`urllib`), so it always runs in a threadpool — never on the event loop;
`tests/test_chat_latency.py` starts a real server to prove it, and to prove the turn costs
about `max(jev, chat)` rather than their sum.

**Changed 2026-11-25.** Until then triage ran behind the reply and changed nothing. The
request then made the reply depend on the triage outcome, so the Jev call is now started
beside the chat model and awaited before the reply is returned. The rule that survives:
if triage is unavailable, the reply is exactly the assistant's — nothing is added, and no
case is raised.

### Asking for contact details

When a chat message raises an AMBER or RED case with **no booking reference and no phone
number**, the reply keeps the assistant's answer and appends a short apology asking for
the booking reference or the mobile number the booking was made with, and gives the office
number from `knowledge.json` (+65 9619 1711). Nothing is asked when the case already has a
reference or a number, when the message was GREEN, or when triage was unavailable.

A **later message in the same conversation** that carries a reference or a number updates
that case instead of raising a new one:

* a reference is linked only if that booking exists — a typo is ignored rather than shown
  to staff;
* a number is stored as the case's contact and, by the same rule the chat uses to
  recognise a returning customer, linked to the most recent booking made with it;
* updates only ever fill in, never clear — and a case staff have resolved is left alone.

The queue shows `Contact: none yet` on a case with no details, becoming `No contact given`
once 30 minutes have passed without any.

An **unavailable triage** (no `TYPESAFE_API_KEY`, or a failed call) is the reason for that
split. Chat stores nothing, because a message nobody could judge is not evidence that a
person is needed and a queue full of guesses is worse than an empty one. A case someone
typed in, or feedback left on a link, *is* a request to be looked at, so it is kept as
AMBER with the reason `triage unavailable`. With no key at all, every message is chat-only
and the queue stays empty; the page says so.

### The acknowledgement check

Four rules, all **before pickup**, one RED case per booking and rule (deduped by a unique
key, so re-running adds nothing):

| Rule | When | Why it exists |
| --- | --- | --- |
| **no driver assigned** | pickup in the next 60 minutes, no driver on the booking | nothing else matters if nobody is driving, and the reminder has no one to go to |
| **booking not confirmed** | pickup in the next 60 minutes, driver assigned, status still `pending` | a trip about to run that the office never confirmed |
| **missing acknowledgement** | pickup in the next 45 minutes (a 15-minute grace after the request), driver's or passenger's acknowledgement missing | nobody has said they have the trip |
| **no arrival** | pickup time reached, no "I've arrived" from the driver (a 15-minute grace after the request) | a separate fact from acknowledging, which is why it is a second button |

Only the last two email anyone, and only to people who still owe an action. "No driver"
has nobody to write to — that is the whole problem — and a pending booking is the office's
own job, not the customer's. The queue shows each case's booking status, so a
"no driver" case against a `pending` trip is visible at a glance.

**Asking and escalating are separate events.** The request goes out at T−60 or T−15; the
case opens a grace period later. A driver who is busy for ten minutes should not put a RED
case in front of staff, so nothing is flagged between T−60 and T−45 (acknowledgement) or
between T−15 and pickup (arrival). The two are decided independently — `reminders_due` for
the request, `rules_for` for the case — and the reminder's outcome is kept in
`booking_reminders` (one row per booking and kind, which is also the once-only lock) rather
than on a case that does not exist yet. When the case opens it inherits any recorded
failure.

**Running it.** Substrait has no cron in the manifest and the app is a single container,
so there are three triggers, all calling the same check:

| Trigger | Auth | Notes |
| --- | --- | --- |
| `POST /api/cases/run-check` | `X-Check-Token: <CHECK_TOKEN>` | The scheduler’s entry point — point an EventBridge rule (or any cron) at it every 5 minutes. Ignores the request body, so EventBridge’s envelope is accepted as-is. |
| opening `/admin/cases` | admin passcode | Once a minute per process. |
| **Run check now** | admin passcode | Always runs. |

The scheduler endpoint answers **503** until `CHECK_TOKEN` is set, and **401** for a wrong
or missing token; the comparison is constant-time. It never uses the admin passcode — a
passcode is for people, a token is for a machine.

The queue shows two different times and they answer different questions:

* **Scheduler last ran …** — stored in `app_state`, so it survives a restart and is the
  same in every replica. This is "is the five-minute rule firing?". It says the scheduler
  is not configured when `CHECK_TOKEN` is unset.
* **This page has not run a check yet this session** — the page’s own run, in process
  memory only.

**Safe to call every five minutes.** Cases are deduped by a unique `open_key`, and each
reminder is claimed with a conditional `UPDATE … WHERE reminder_x IS NULL`: the row is the
lock, so a retry landing on the same minute as a manual click cannot both send. A quiet
interval creates nothing and sends nothing. The same pass deletes resolved cases older
than 90 days.

### Acknowledgement links

Every booking has two links, one for the driver and one for the passenger, with a 32-byte
random token. They are minted lazily the first time anyone asks (the dispatch board's
"Acknowledgement links" disclosure, a case's WhatsApp button, or the links endpoint), so
booking creation is untouched.

The page at `/ack/<token>` shows **only that booking** — reference, pickup, places,
vehicle, flight — and never the customer's name, email or phone. The token is the whole
credential; the link expires 2 hours after pickup.

The driver's page also offers **"I've arrived at the pickup point"**, from 30 minutes
before pickup (the API refuses earlier, so arrival cannot be claimed a day ahead and the
15-minute rule cannot be silenced). It names the assigned chauffeur, so the person holding
the link can see it is for them.

**Reassigning a driver voids the old link.** Changing the driver on the dispatch board
issues a new token and keeps the old one in `voided_ack_tokens`; the old driver's link says
*"This trip has been reassigned"* rather than "not valid", and can neither acknowledge nor
confirm arrival. The new driver starts with no acknowledgement and no arrival time — those
were facts about the previous driver.

Feedback is triaged **after** the acknowledgement is recorded, so a slow Jev can never
cost someone their acknowledgement; AMBER/RED feedback raises an `ack` case.

### Reminder emails

Each check rule also emails the people still missing their action:

| When | Who | What | Escalates to a case |
| --- | --- | --- | --- |
| T−60 min | driver and passenger, each their own link | "please acknowledge this pickup" | T−45 if either is still missing |
| T−15 min | driver | "please confirm you have arrived" | at pickup if still unconfirmed |

Only the side that is still outstanding is mailed — nobody who has already acknowledged
gets nagged. A reminder is sent **once**: the booking carries `reminder_ack_sent_at` and
`reminder_arrival_sent_at`, and the stamp is written when the email is *dispatched*, even
if it fails, because retrying a broken Gmail login every five minutes for an hour is the
duplicate blast the rule exists to prevent. The failure is recorded on that rule's **case**
(`reminder_state` / `reminder_error`) where staff can see it. A booking with no address on
file is not stamped, so adding the address later still gets the reminder.

### WhatsApp driver and passenger

Cases with a booking show two buttons, **WhatsApp driver** and **WhatsApp passenger**.
Each opens `wa.me` with the reference, pickup time and place and **that person's own**
acknowledgement link in the message box — **staff press Send**. The app never messages
anyone. The two links are different on purpose: a driver must not be able to acknowledge
on the passenger's behalf.

The driver's number and email come from the dispatch board (next to the driver's name);
the passenger's number is the booking's own contact number. A booking missing one shows
what is missing instead of a dead button.

### Environment variables

| Name | Needed for |
| --- | --- |
| `TYPESAFE_API_KEY` | triage (chat, ack feedback, New case). Empty ⇒ see above. |
| `GMAIL_USER` + `GMAIL_APP_PASSWORD` | **all** outgoing email: the RED-case alert and the acknowledgement reminders. Gmail **App Password**, not the account password. Both empty ⇒ nothing is sent; the case says "not configured" and a reminder is stamped without one. A failed send is shown on the case. |
| `OWNER_EMAIL` | optional: where the RED-case alert goes, if not `GMAIL_USER` itself. |
| `APP_BASE_URL` | optional: the origin used in links handed out. Defaults to the request's host, which the ingress sets. |

Secrets are read from the environment only; none is ever in the repo or the browser.
