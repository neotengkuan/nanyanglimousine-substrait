# Plan audit — 20261125-01 case queue

Reviewer's pose: a sceptical senior engineer who will be on call when this ships.
Read order: `request.md` → `requirements.md` → `plan.md`, then this file against the
actual code in `backend/`, `frontend/` and the Substrait skill.

**Verdict: approved to build. D1, D3 and D4 were accepted; D2 was overruled and the plan
now implements the user's ruling (§4a). One further change — chat stores nothing when
triage is unavailable (§4b) — also lands here. ** Every
"done looks like" item traces to at least one plan step with a test. Six defects were
found in the first draft of the plan and are fixed in the copy you are reading; they are
listed under "Defects found and corrected" so you can see what changed and why. Nothing
in the plan needs a new platform capability. Two requirements are softer than they read
(N3, N11) because the platform cannot promise a 5-minute cadence; the request anticipated
that and the plan says so out loud rather than pretending.

**Revision note (after the user's rulings).** D2 is reversed in the plan: the 15-minute
rule is now *before* pickup, not after, and it checks a genuinely new fact — the driver
pressing "I've arrived at the pickup point" on the driver's link page, available from
T−30 min. The chat rule is now: triage unavailable ⇒ nothing stored, no case. Both
changes required reworking the check (4.1), the ack API and page (3.1, 3.3, 3.4, 3.5) and
the chat triage (2.2, 2.4). The traceability table and the decisions section below are
updated to match; §4a records why the user's reading is the better one.

---

## 1. Traceability — every "done looks like" item

| DL | Covered by | Test that would catch a regression |
| --- | --- | --- |
| DL1 case table | 1.1, 1.2 | migration shape test; column list asserted |
| DL2 `/admin/cases` behind passcode | 1.3, 1.4 | 401/503 tests; passcode gate shared with `/admin` |
| DL3 RED→AMBER→GREEN, newest first | 1.2, 1.4 | SQL CASE ordering asserted; browser check of order |
| DL4 status change persists | 1.3, 1.4 | PATCH test incl. 404 by read-back |
| DL5 same code as `limo_jev.py` | 2.1, 2.2 | `classify is limo_jev.classify`; threshold-literal guard |
| DL6 triage unavailable: AMBER case on ack/form, **nothing on chat** | 2.2, 2.4, 3.4, 6.1 | `available=False` asserted at each entry point; chat asserts no insert |
| DL7 chat triage off the reply path | 2.4, 2.5 | reply text identical with/without triage; AST schedule-only test |
| DL8 only triaged AMBER/RED stored, linked to conversation | 2.3, 2.4 | GREEN and unavailable write nothing; conversation id + reference stored |
| DL9 two long-token links, valid to pickup+2h, driver "arrived" button | 3.1, 3.2, 3.3, 3.5, 3.6 | token length/entropy, expiry boundary tests, `can_arrive` gating |
| DL10 ack and arrival recorded with times; no second form | 3.4, 3.5 | replay keeps original times; `already: true`; ack ≠ arrive |
| DL11 feedback triaged → case if AMBER/RED | 3.4 | GREEN/empty write no case; RED writes one |
| DL12 one RED case per rule, no duplicates, both before pickup | 4.1 | boundary table, per-rule dedupe, missing-either yields one, T−20 then T−10 yields two distinct cases |
| DL13 runs on page open + Run check now | 4.2, 4.3 | throttle test; button test; 5-minute interval |
| DL14 WhatsApp button prefilled, staff sends | 5.1–5.4 | URL body round-trip; disabled without phone |
| DL15 New case form, triaged like any other | 6.1, 6.2 | all three origins, fallback, passcode |
| DL16 resolved deleted after 90 days | 1.2, 4.2 | cutoff SQL + exactly-90-days arithmetic |
| DL17 stretch RED email, failure visible | 7.1–7.4 | fake SMTP; case exists when send fails |

No DL is uncovered. Two are covered more narrowly than a casual reading suggests —
DL13 and DL16 — and both are called out in §3.

## 2. Defects found and corrected (self-review of plan v1)

- **B1 — The latency test could not pass.** `TestClient` runs `BackgroundTasks` inline, so
  "assert the response returns in under 1 s while `ask_jev` sleeps 2 s" would fail on a
  correct implementation. Replaced with an AST test that the handler only schedules the
  task, plus a logged manual measurement (2.5).
- **B2 — "20 s cap" was really 41.5 s.** `_post` retries once with a 1.5 s sleep, so a
  `timeout=20` is 2 × 20 + 1.5. On the ack page and the New case form that is long enough
  to hit a 30 s proxy read timeout and show the customer an error *after* the ack was
  recorded. The timeout parameter is now explicitly per attempt, form/ack use `timeout=8`
  (≈ 17.5 s worst case), and chat uses 20 off the reply path (2.2, 3.4, 6.1).
- **B3 — The check's dedupe contradicted DL12.** v1 said resolving clears `open_key`, so a
  resolved case *could* be resurrected in the same window — the opposite of what DL12
  requires. `open_key` is now permanent; a second copy can only appear if a retention
  sweep deleted the row (1.2, 4.1).
- **B4 — "Each booking gets links" had no route for most bookings.** With tokens minted
  only for cases, a booking with no case had no way to be acknowledged. Added 3.6: a
  passcode-gated links endpoint plus an "Ack links" disclosure on the dispatch board, and
  lazy minting (3.2) so the demo seed works without a data migration.
- **B5 — Token provisioning inside `POST /api/bookings` contradicted "out of scope:
  changing how bookings are created".** Moved to lazy creation on read (3.2). Booking
  creation is now untouched, which is also why the slowest new code path — a Jev call,
  a 41 s retry — can never sit inside a booking.
- **B6 — An untestable assertion.** "Assert the handler has no `await`/network call by
  reading its source for `http` calls" is theatre; it would pass on any code. Replaced
  with a monkeypatched `httpx.AsyncClient.send` that raises, and a 200 response that
  proves nothing was sent (5.3).

Two smaller corrections: the WhatsApp number normaliser must strip every non-digit, not
just `+`/spaces (a `/` or `-` in a stored number would produce a broken `wa.me` link,
5.2); and the conversation id had to be added client-side because `/api/chat` is
stateless today (N6, 2.3).

## 3. Where the plan is weaker than the request sounds

**W1 — DL13 cannot be a real 5-minute cadence.** Substrait's manifest has no scheduled
jobs and the app is a single container; there is no durable timer. The plan runs the check
on page open, on the button, and on a 5-minute interval *while the page is open*. Overnight
with nobody looking, no check runs. This is exactly the fallback the request authorized
("if Substrait supports scheduled jobs, otherwise…"), but the failure mode is worth
naming: **an at-risk booking on an unattended night will not raise its case until someone
opens the queue.** If that is unacceptable, the options are a `redis`-backed worker (still
not durable across a node loss, and new infrastructure the manifest doesn't offer
natively) or an external cron hitting a secret-guarded endpoint — both outside this
request's scope. **Decision D1 below.**

**W2 — DL16 lands at the first visit after day 90, not on day 90.** Same root cause.
Deletion is a sweep at the next check/page open. Data is over-retained by days, never
under-retained. Consistent with how `purge_stale_memory` already behaves.

**W3 — RESOLVED by the user (D2 overruled).** My reading was *after* pickup; the user
ruled *before*, against a separate arrival acknowledgement. Their reading is the better
one, and my original argument was wrong on a factual point: I claimed a before-pickup
rule would be "a strict subset of the 60-minute rule and add nothing", which is only true
if arrival is the same fact as acknowledgement. It is not — a driver can have accepted
the trip and still be nowhere near the pickup point, which is exactly the thing staff
want to know in the last quarter of an hour. The plan now carries a separate `arrived_at`
on the driver's row, a second button from T−30 (N14), and two independent check rules
(4.1). See §4a for the consequences I had to reason through.

**W4 — N3's default tab.** Accepted by the user: Open is the default, with All/Resolved
one click away.

**W5 — Jev cost and latency.** One extra Jev request per chat message, per form save and
per feedback submission. Chat pays it off-thread; the other two are bounded but visible
(up to ~17 s on an unhappy network). The ack page records the acknowledgement *before*
triaging, so a slow Jev never loses an ack — that ordering is load-bearing and is tested
(3.4).

**W6 — Unset `TYPESAFE_API_KEY` no longer floods the queue.** With the user's chat rule,
an unavailable triage on chat stores nothing, so a misconfigured key produces an empty
queue rather than one case per message. The trade-off is the opposite one: **a missing
key is now silent on chat** — a RED message during an outage is simply not queued. The
form and ack feedback still raise their AMBER fallback, and the queue page says triage is
unconfigured (2.4, 6.2), so the outage is visible somewhere; but nobody should mistake
this for "chat triage is reliable". Documented for the on-call note.

## 4. Security and privacy review

- **Ack page is unauthenticated by design**, so the token *is* the credential: 32 random
  bytes, base64url, unique index, and the response excludes name, email, phone and admin
  notes. Tested (3.3). Expiry is enforced server-side at pickup + 2 h; the token is not
  rotated by use, so a leaked link works until expiry — acceptable for a driver who needs
  to forward it, and it expires within hours.
- **Comparison of tokens is a database lookup, not `compare_digest`.** That is fine here
  (a 256-bit random key; timing leaks nothing usable) and matches how references are
  already treated, but it is worth stating rather than leaving implicit.
- **The WhatsApp URL contains the driver's acknowledgement token** and is handed to the
  browser. That is the point — the driver must receive it — but it means the link is only
  as secret as the driver's WhatsApp. It expires with the booking, and staff trigger it.
  No customer token is ever put in a WhatsApp message (only the driver's), and the
  passenger link is copy-only (5.4).
- **New admin surface reuses `require_admin`**, including the 503-when-unconfigured
  behaviour. No new passcode, no new secret, nothing on `/api/cases` without the header.
- **`driver_phone` is staff-only**: excluded from `PublicBooking` and asserted so (5.1).
- **Secrets** are read only from the environment and declared in `.env.example`; nothing
  is logged (`GMAIL_APP_PASSWORD` must never reach `notify_error` — the plan stores the
  exception *message*, and the implementation must scrub the password from it; added to
  the 7.2 test below in §6).
- **No AWS**, no new backing service, no outbound network except Jev, Gmail SMTP (stretch)
  and a link the human clicks.

## 4a. The D2 override — what it changes and what I checked

The user overruled my after-pickup reading. Implementing it properly means the arrival
acknowledgement must be a *distinct fact*, and that has four consequences:

1. **A separate timestamp, not a second light.** `arrived_at` lives on the driver's
   acknowledgement row. It cannot be inferred from `acknowledged_at`: acknowledging the
   trip is not arriving at the pickup point. Tested by asserting the two are independent
   in both directions (3.4).
2. **A gate on when arrival can be claimed.** The button appears from T−30 min and the API
   refuses before then with 409. Without the gate a driver could tap "arrived" a day early
   from a link they already have, and the 15-minute check would never fire — the rule
   would be defeated by the cheapest possible action. T−30 is chosen because it is the
   first moment "arrived" is meaningful for an airport/point-to-point pickup and it leaves
   the 15-minute window intact. **This is a new product decision; flag it if 30 minutes is
   wrong, but some gate is required for the check to mean anything.**
3. **Two cases can legitimately exist for one booking.** At T−20 the booking is missing
   both acknowledgements (`missing-ack`) *and* missing arrival (`driver-arrival`). The
   user asked for "one RED case" per rule and no duplicates; the plan keys dedupe on
   `(booking, rule)`, so this is two cases with two different reasons — correct, since
   they are two different problems, and the queue shows both. If the intent was a single
   case per booking with a combined reason, `open_key` becomes `check:<booking_id>` and
   the reasons merge — one-line change, but it loses the distinction the D2 ruling was
   about.
4. **Nothing after pickup.** Because both rules are now before pickup, an "arrived" press
   at T−1 min legitimately resolves the arrival case; a booking whose pickup has passed
   is outside both windows, and no rule closes it. That matches "within 15 minutes [of]
   pickup" read as before. The time the passenger actually waits on the kerb is not
   modelled — it is out of scope (nothing reads the WhatsApp inbox), and the WhatsApp
   button plus the 60-minute ack rule are the tools for it.

## 4b. Chat stores nothing when triage is unavailable — consequences

- **Silence during an outage is the accepted cost.** A RED message that arrives while
  Jev is down is not queued and is not recoverable from the case table. The request's own
  wording — "If the Jev call fails or TYPESAFE_API_KEY isn't set, save the case as AMBER"
  — was written before this exception, so the user's later instruction is the more
  specific one and wins. Recorded here so nobody "fixes" it back.
- **The chat must still not break.** DC7 holds: the reply is unchanged and no 5xx. The
  test asserts `create_case` is **not called at all**, which is stronger than "no AMBER
  case" and catches a future refactor that writes the fallback anyway.
- **The other origins keep the fallback**, so the missing key is visible on `/admin/cases`
  via the New case form and via ack feedback, and the page says triage is unconfigured.
- **The check needs no fallback** because it never calls Jev: its light is RED by
  construction and its reason is the rule, not a model's opinion. DL6 now says this
  explicitly instead of implying every origin gets the AMBER fallback.

## 5. Migration and platform-contract review

- Four new Flyway files, `V5`–`V8`, single-clause statements, no foreign keys — matching
  `V2`/`V4`'s explicit OceanBase notes. `cases` has no FK to `bookings` because the
  schema has none anywhere and OceanBase's HADR cluster treats them as a liability; the
  reference is a string, and a deleted booking (there is no delete path) would only orphan
  a label.
- Backend image: one new `COPY scripts/limo_jev.py ./`; the shim falls back to `.` so the
  import resolves both in `/app` and in the repo layout. `requirements.txt` gains nothing
  for the core (Jev is stdlib `urllib`); the stretch email is stdlib `smtplib`. No new
  wheels, so the `--only-binary=:all:` install is unaffected.
- Frontend stays Vite + React, relative `/api` paths only, no `VITE_API_URL`. `/ack/<token>`
  is a client route, and `cicd/nginx.conf` already falls back to `index.html`, so deep
  links work with no nginx change. Verified against the existing config.
- No `k8s/`, no new `services:`, `database: oceanbase` unchanged.

## 6. Test-plan critique

The tests are mostly pure or `TestClient`-with-stubbed-`db`, which is the right level and
matches the existing suite's habits (49 tests, no network). Gaps to close before coding
each part:

1. **7.2 must assert the app password never appears in `notify_error`** — a raising SMTP
   whose `str(exc)` embeds the credentials is exactly how a secret reaches the UI.
2. **3.3 must assert 404 vs 410 bodies are indistinguishable in detail**, not just in
   status, so a prober cannot tell "unknown token" from "expired".
3. **4.1's "one SQL query" should be asserted as one round trip** (a `fetch_all` call
   count), otherwise a loop of per-booking queries would pass the tests and put N queries
   on every page open.
4. **2.4's replay test belongs at `create_case`**, not through HTTP, or it will appear to
   pass while `TestClient` hides the second insert.
5. Frontend: `node --test` for pure helpers and scripted browser checks against the
   stubbed preview are adequate; do not add a headless test harness for anything that is
   only markup.

## 7. Decisions — settled

- **D1 (W1)** — **accepted.** Check runs on page open, every 5 minutes while the page is
  open, and on the button. The README will say so in those words.
- **D2 (W3)** — **overruled by the user.** The 15-minute rule is *before* pickup and
  checks a separate driver "arrived" acknowledgement, shown from T−30 min. Plan updated
  (§4a).
- **D3 (W4)** — **accepted.** Default tab is Open.
- **D4 (N5)** — **accepted.** Nullable `driver_phone`, staff-edited on the dispatch
  board; booking creation unchanged.

Open question carried into the build, not blocking it: **§4a(2)'s T−30 gate** and
**§4a(3)'s two-cases-per-booking** reading. Both are implemented as described; each is a
one-line change if the user disagrees once they see it.

## 8. What I would refuse to sign off on

- Shipping the check as a "every 5 minutes" claim in the README when it only runs with the
  page open — the README must say what W1 says.
- Triaging feedback *before* recording the acknowledgement (a Jev stall would lose the ack).
- Storing GREEN cases "for completeness" — DL8 is explicit, and the table is meant to be
  a work queue, not a log.
- Any copy of the thresholds in `backend/` — the guard test is there to keep N2 true.
## 9. Post-build outcome (2026-11-25)

Everything in §1 shipped and is live on dev. This section records what the build actually
cost and what only the deployed app revealed, because those are the parts a plan review
cannot tell you.

### Defects found after "all green" — and why the tests missed them

1. **Acknowledgement links came back `http://`.** TLS terminates at the ingress, so
   `request.base_url` is plain HTTP. Every link the app handed out for an HTTPS site would
   be blocked as mixed content. The unit tests stubbed `resolve` and asserted the token,
   never the origin. Fixed by deriving the scheme from `X-Forwarded-Proto` (default
   https), with six new tests; found by calling the real endpoint once.
2. **Acknowledging with feedback returned 500** after both the acknowledgement and the
   case had been saved. The light was written to `feedback_light` as the literal
   `"triaged"`; the column is `VARCHAR(5)`, so MySQL raised 1406. The existing fake
   accepted any string. Two new tests assert the stored value is a real light and that a
   failing bookkeeping write still returns 200 — both checked against the old code to
   confirm they fail there.

### Defects found while building, before any deploy

3. **The Jev call blocked the event loop.** `limo_jev.py` uses `urllib`; an `async`
   background task therefore held the loop, and a 5 s Jev made every other request wait.
   Caught by measuring against a real uvicorn (`tests/test_chat_latency.py` fails at 6.0 s
   without the offload). Same trap applied to `smtplib` in the notifier, offloaded too.
4. **A new case was prepended above a RED one.** Caught by looking at the rendered page;
   ordering is the server's, so the page reloads after a save.

### What did not ship as planned

- **No scheduler, as expected (§3 W1).** The check runs on queue open, every 5 minutes
  while the page is open, and on the button. The README and the page state this; neither
  calls it a cron. A real cadence needs an external trigger or a worker.
- **Chat triage was never exercised against live Jev.** `TYPESAFE_API_KEY` is unset in
  dev (as `.env.example` declares it), and the user's instruction is that no key is ever
  requested from a person. On live that means chat stores nothing — verified — and ack
  feedback / manual cases store the AMBER fallback — verified. The triage rules
  themselves are the script's own code, tested against canned answers, and the script's
  live behaviour is recorded in `results/jev_triage_2026-11-24.txt`. Deliberately not
  claimed as proven end to end.
- **The owner email was not sent to a real inbox** for the same reason (`OWNER_EMAIL`,
  `GMAIL_APP_PASSWORD` unset). The skipped path is what live shows.

### Verified against the deployed app

Migrations V5–V8 applied; the case table, status changes, 422/404 paths, the check with
real bookings (one case at T-20, dedupe on a second run, none for a cancelled or completed
booking), the acknowledgement write and replay, the arrival 409 before T-30, the WhatsApp
link with the driver's own ack URL, and the acknowledgement page in its acknowledged and
not-yet-acknowledged states — all against the dev database, screenshots kept in the
session.
