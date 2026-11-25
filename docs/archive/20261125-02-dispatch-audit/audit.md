# Dispatch-manager audit — 2026-11-25

A sceptical walk-through of six operational scenarios against the code, run before any of
the fixes landed. Six findings; three were fixed in the same session, three are carried to
the next sprint and are listed under **Deferred** below.

## Findings

| # | Scenario | Verdict at audit | Now |
| --- | --- | --- | --- |
| 1 | No driver assigned 60 min before pickup | **Not handled** — assignment was never consulted; the T-60 reminder could go to an empty or stale driver address | **Fixed** — `no-driver` rule + no reminder to a stale address |
| 2 | Booking still Pending near pickup | **Partly** — checked, but the unconfirmed status was invisible | **Fixed** — `not-confirmed` rule + booking status on the case |
| 3 | Cancelled / completed bookings in the check | **Handled** — excluded in the query and re-checked in `rules_for` | unchanged |
| 4 | Same incident via check, chat and feedback | **Not handled** — 4 case rows for one incident; dedupe is per source and per exact message text | **Deferred** |
| 5 | Booking time or driver changed after links sent | **Partly** — driver change left the old link live; time is not editable but unprotected | **Fixed** for the driver; time change still **Deferred** |
| 6 | Chat complaint with no contact | **Handled**, with three edge cases | **Deferred** (the caveats) |

## Fixed in this session

1. **Reassignment (#5).** Changing the driver on the board rotates the token and keeps the
   old one in `voided_ack_tokens`. The old link answers *"This trip has been reassigned"*
   (410) and can neither acknowledge nor confirm arrival. The new driver starts with no
   acknowledgement and no arrival time. The acknowledgement page names the assigned
   chauffeur. Saving the same name (even with surrounding spaces) does not rotate a link
   that was already sent.

2. **No driver assigned (#1).** At T-60 a booking with no `driver_name` raises one RED
   `no-driver` case, on its own rather than alongside the acknowledgement rule. No
   reminder is sent: with no driver there is nobody to write to, and a stale
   `driver_email` must not receive it. The rule reports the blocking problem first, so a
   pending booking with no driver reports the missing driver, not the status.

3. **Booking not confirmed (#2).** At T-60 a booking with a driver but status `pending`
   raises one RED `not-confirmed` case. No reminder — the customer is not the one who has
   to confirm it. Cases carry `booking_status` and the queue shows it, so
   *Booking Pending* is visible next to the case that is about it.

## Deferred to the next sprint

### D-1. One incident, several origins (#4)

**Problem.** One no-show produces four case rows:

```
missing-ack     check:12:missing-ack
chat            chat:conv-9:a37fcad22785b2b1
chat, reworded  chat:conv-9:e0bb26b73ce1b516
ack feedback    ack:12:passenger:0ab9753d9e37684e
```

Dedupe is per source: the check key is `(booking, rule)`, the chat key is
`(conversation, exact message text)`, feedback is `(booking, role, exact feedback)`. Two
chat messages describing the same problem in different words are two cases, and a chat
case does not link to the check case for the same booking.

**Why it wasn't fixed here.** Merging origins needs an *incident identity* the app does
not have — a decision about what counts as "the same problem" (booking + rule? booking +
time window? a staff-visible grouping?) with consequences for the queue, the case status
and the retention sweep. It is a design change, not a bug fix, and it would have widened
this session well past the three requested fixes.

**Suggested shape, for discussion.** Give `cases` an `incident_key` (booking + rule, or
booking + a coarse window), make it the unique key across origins, and add an event log
per case so the second arrival is recorded rather than dropped. The queue would show one
row with "3 reports". Do not decide this without the dispatch manager: whether a
passenger's feedback and a check result are "the same incident" is an operational
judgement.

### D-2. Pickup time changed after links were sent (#5, time half)

**Problem.** `pickup_at` is not editable through the API, so this cannot happen today
through the UI. The model does not protect against it (a DB edit, or a future field):

* links validate against the booking's **current** pickup, so a link issued for an 18:40
  pickup and a booking moved to 23:00 stays usable until 01:00 — the "2 hours after
  pickup" window silently re-anchors;
* the 30-minute arrival gate moves with it;
* the check's case key is `check:<booking>:<rule>` with **no time in it**, and `set_status`
  never clears `open_key`, so a case already resolved stays resolved even though the trip
  moved into a new window;
* the reminder stamps are not cleared, so a moved booking gets no fresh T-60 reminder.

**Why it wasn't fixed here.** Time editing does not exist yet; adding invalidation for a
mutation nobody can perform would be speculative. The fix belongs with the edit feature:
when `pickup_at` changes, rotate both tokens, clear both reminder stamps, and decide
whether the open check cases are re-raised (probably: yes, with the old ones resolved and
linked).

### D-3. Contactless chat caveats (#6)

**Problem.** Three gaps that remain after the contact-request work:

1. **No second ask.** The request is appended once. If the customer never replies, nothing
   reminds them and nothing escalates at 30 minutes beyond the queue label changing to
   *No contact given*. Staff have to notice it.
2. **No conversation id, no follow-up.** An older client that omits `conversation_id` gets
   no follow-up at all — the case keeps no reference to the conversation it came from, so
   there is nothing to update.
3. **A number that matches no booking is silent.** The case gets a contact but no booking
   reference, and nothing records that the lookup was tried and failed. Staff have to
   match it by hand without knowing that.

**Suggested shape.** A reminder task for contactless cases older than 30 minutes (a RED
bump or a second, firmer ask); make the conversation id required on `/api/chat` and
backfill nothing (old cases simply have none); record a `lookup_attempted` note on the
case, or put "no booking found for this number" in the reason.

## Method

Findings were produced by reading the code and probing the real functions — `rules_for`,
the `open_key` builders, `acks.is_expired`, `contact_for` — rather than by reasoning
alone. The multi-origin row count in #4 is the output of the actual key functions for one
incident. Where a scenario depended on the database or the deployed app, the audit says so
rather than inferring.

Two lessons recorded for the next audit:

* a browser check against a stub must serve `index.html` only for the SPA's *routes* — the
  stub here returned HTML for a missing asset, which the browser ran as JavaScript and
  which looked exactly like an application crash;
* `innerText` is not a reliable assertion for text hidden by CSS; `textContent` is.