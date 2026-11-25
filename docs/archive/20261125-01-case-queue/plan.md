# Plan — 20261125-01 case queue

Small steps, each with its own test, in the order the request set. Every step leaves the
app deployable: run `cd backend && ../.venv/bin/python -m pytest -q` after each one, plus
`cd frontend && npm run build` and `npm test`.

**Outcome: all steps 1–8 complete and deployed to dev (2026-11-25).** Final suite: 238
backend tests, 9 frontend unit tests, plus scripted browser passes. Two defects were found
only by running the deployed app, not by tests, and are recorded in `plan-audit.md` §9.

Conventions used throughout:
- Migrations are Flyway files `backend/resources/db/migration/V5…V8`, OceanBase/MySQL
  dialect, **one clause per statement** and no `FOREIGN KEY` (the existing schema has
  none, and OceanBase rejects combined ALTERs).
- Times are naive wall-clock in `SERVICE_TZ` (UTC+8), the app's existing convention;
  every new "now" goes through `_now_local()` / `chat.service_now()`, never
  `datetime.now()`.
- New code that can be pure is pure (ordering, windows, URL building) so it is testable
  without a database; DB access lives in one module, `backend/cases.py`.
- Secrets only from the environment (`TYPESAFE_API_KEY`, `OWNER_EMAIL`,
  `GMAIL_APP_PASSWORD`), declared in `backend/.env.example`.

---

## 1. Case table and queue page

- [x] **1.1 Migration `V5__cases.sql`.**
  `cases` table: `id`, `origin VARCHAR(16)`, `contact VARCHAR(254)`, `message TEXT`,
  `booking_reference VARCHAR(12) NULL`, `conversation_id VARCHAR(64) NULL`,
  `intent VARCHAR(32) NULL`, `urgency DECIMAL(2,1) NULL`, `mood DECIMAL(2,1) NULL`,
  `send_now DECIMAL(3,2) NULL`, `light VARCHAR(5)`, `reason VARCHAR(500)`,
  `status VARCHAR(20) NOT NULL DEFAULT 'new'`, `resolved_at DATETIME NULL`,
  `open_key VARCHAR(120) NULL`, `created_at`, `updated_at` (as `bookings` has them). Keys are declared inline in the
  one `CREATE TABLE` — `UNIQUE KEY uq_cases_open_key (open_key)`,
  `KEY ix_cases_light_created (light, created_at)`, `KEY ix_cases_status (status)` — as
  V1 does, so there is no `ALTER` and nothing for OceanBase's multi-clause rule to bite.
  Test: a Python test asserts the file parses as a list of single-clause statements,
  declares no `FOREIGN KEY`/`REFERENCES`/multi-clause `ALTER`, and contains every column
  named in DL1.
- [x] **1.2 `backend/cases.py` — data layer only.** `LIGHTS`, `ORIGINS`, `STATUSES`
  constants; `create_case(...)` (returns the new id, or `None` when `open_key` collided),
  `list_cases(status_filter)`, `get_case(id)`, `set_status(id, status)` (sets
  `resolved_at` on resolve, clears *that* column when moved back; **`open_key` is never
  cleared** — it is a permanent dedupe key, see audit B3), `prune_resolved(days=90)`
  (returns the count). Rows convert to plain dicts with ISO strings, like
  `_row_to_booking`. Ordering is done in SQL:
  `ORDER BY CASE light WHEN 'RED' THEN 0 WHEN 'AMBER' THEN 1 ELSE 2 END, created_at DESC, id DESC`.
  Test: with `db.fetch_all/execute` stubbed, assert the emitted SQL contains the CASE
  ordering and `created_at DESC`; assert `set_status('resolved')` sets `resolved_at` and
  `in_progress` clears it while leaving `open_key` untouched; assert `prune_resolved` emits
  `status = 'resolved' AND resolved_at < %s` with a UTC+8 cutoff exactly 90 days back.
- [x] **1.3 Endpoints.** `GET /api/admin/cases?status=` → `{cases: [...], last_check: null}`
  and `PATCH /api/admin/cases/{id}` `{status}` → the updated case, both
  `dependencies=[Depends(require_admin)]` and `_require_db()`. Reject unknown status with
  422, unknown id with 404 (read-back, not affected rows — same reason as the booking
  patch).
  Test: 401 without the passcode, 503 when `ADMIN_PASSCODE` is unset, 422 on a bad status,
  404 on a missing id, 200 with a case whose `status` changed.
- [x] **1.4 Frontend `/admin/cases`.** New page `frontend/src/pages/CasesPage.jsx`;
  route in `App.jsx`; nav entry "Cases" beside "Dispatch". Reuse `PasscodeGate` (extract
  it from `AdminPage.jsx` into `components/PasscodeGate.jsx`, both pages import it) and
  the `nl_admin_passcode` key so unlocking one unlocks the other. Tabs
  `Open / All / New / In progress / Resolved` (default Open, N3); each row shows origin,
  contact, message, reference, intent/urgency/mood/send_now, a light pill (text + colour,
  never colour alone), reason, status control, created/updated.
  Test: `npm run build` passes; a Node test (`frontend/test/cases.test.mjs`,
  `node --test`) covers the pure `lightMeta()`/`sortKey()` helpers; a scripted browser
  check against the local preview (stub DB) confirms the page renders stubbed cases RED
  → AMBER → GREEN and that status buttons PATCH.
- [x] **1.5 No regressions.** Full backend suite green; `/admin` still loads.

## 2. Chat triage (shared rules, background, only AMBER/RED stored)

- [x] **2.1 Ship the script with the backend.** `cicd/Dockerfile.backend`: add
  `COPY scripts/limo_jev.py ./` beside the JSON copies. In `backend/`, import it via a
  small `backend/jev.py` shim that inserts the repo's `scripts/` dir on `sys.path`
  (`Path(__file__).parent.parent / "scripts"`, falling back to `.` for the image where
  the file sits in `/app`).
  Test: import `jev` with only `backend/` on the path and assert
  `jev.classify is limo_jev.classify` and that `RED_URGENCY == 3.5` comes from the script
  module, not a local copy.
- [x] **2.2 `backend/triage.py` — one adapter, no rules.** `triage(text, *, previous=None,
  draft=False, timeout=20)` → `Triage(light, reason, intent, urgency, mood, send_now)`
  with `Triage.available: bool` alongside. Calls `jev.ask_jev` + `jev.classify`; on a
  missing key or `jev.JevError` returns
  `Triage("AMBER", "triage unavailable", available=False, ...)` with the numeric fields
  empty. The *caller* decides what unavailable means: origin `chat` stores nothing,
  origin `ack` and the New case form store the AMBER fallback (DL6). Add an
  optional `timeout: float = 60.0` parameter to `ask_jev` in `scripts/limo_jev.py`
  (passed through to `_post`, and used as the **per-attempt** timeout: the script's two
  attempts mean 2 × 20 s plus the 1.5 s back-off ≈ 41.5 s worst case). The ack page and
  the New case form therefore use `timeout=8` (≈ 17.5 s worst case, comfortably inside a
  proxy's read timeout); the background chat path uses 20. CLI behaviour unchanged.
  Test: fake `jev.ask_jev` with canned `Answer`s → assert the light and reason are
  *identical strings* to `jev.classify(...)`'s (proves reuse, not reimplementation); unset
  `TYPESAFE_API_KEY` and a raising `ask_jev` both yield exactly
  `("AMBER", "triage unavailable", available=False)`; a successful call has
  `available=True`; a guard test greps `backend/**.py` and fails if
  `3.5`, `1.5`, `0.70`, `0.80`, `0.30` appear as triage thresholds; a test that the
  `timeout` reaches `_post` (monkeypatched) unchanged.
- [x] **2.3 Conversation id.** `ChatIn.conversation_id: str | None` (max 64);
  `frontend/src/pages/ChatPage.jsx` generates `crypto.randomUUID()` per session and sends
  it; "Start over" makes a new one.
  Test: the endpoint accepts a request with and without the id; the returned `ChatOut` is
  byte-identical in shape either way.
- [x] **2.4 Background triage on `/api/chat`.** After building `ChatOut` (and after
  `booking_out` is known), schedule `triage_and_record(...)` with FastAPI
  `BackgroundTasks`. The no-key case is decided **before** scheduling, so an unset key
  costs no round trip. It writes a case only when triage was **available** *and* the
  light is AMBER or RED (DL6/DL8: an unavailable triage stores nothing on chat), with
  `origin='chat'`, contact = the chat's phone if given, message = the latest user
  message, `conversation_id`, `booking_reference` = the new booking's reference else
  `chat.reference_in_transcript(...)`, `draft = booking_out is not None`, `open_key =
  'chat:' + conversation_id + ':' + sha256(message)[:16]`. Any exception inside is caught
  and logged, never raised.
  Test: (a) GREEN answer → no `create_case` call; (b) RED answer → exactly one case with
  the expected fields; (c) `ask_jev` raising → **no `create_case` call at all**, response
  still 200 with the same reply text as without triage, and the case table unchanged;
  (c2) `TYPESAFE_API_KEY` unset → same, no row and no Jev call; (d) `create_case` raising
  → still 200; (e) a **replay** produces one row rather than two — the second insert hits
  the unique `open_key` and `create_case` returns `None` (asserted directly at the
  `cases.create_case` level, since `TestClient` runs background tasks synchronously);
  (f) a booking created in the turn is linked by reference and triaged as if a draft
  existed (N4).
- [x] **2.5 Latency guard.** The reply must not wait on Jev, and this cannot be proved
  through `TestClient` (it runs background tasks inline). Proof is structural plus a
  runtime check: a source/AST test asserts the handler schedules `triage_and_record`
  **only** via `background.add_task` and never `await`s it or any `jev`/`triage` symbol;
  a manual timing check against the local preview with `ask_jev` monkeypatched to sleep
  3 s shows the chat reply time unchanged, recorded in the archive note.
  Test: the AST test; the timing measurement logged, not asserted, in CI.

## 3. Acknowledgement links and page

- [x] **3.1 Migration `V6__booking_acknowledgements.sql`.**
  `booking_acknowledgements`: `id`, `booking_id BIGINT NOT NULL`, `role VARCHAR(12)`
  (`driver`/`passenger`), `token CHAR(43) NOT NULL` (base64url of 32 random bytes),
  `created_at`, `acknowledged_at DATETIME NULL`, `arrived_at DATETIME NULL`,
  `feedback VARCHAR(1000) NULL`, `feedback_light VARCHAR(5) NULL`; unique on `token` and
  on `(booking_id, role)`. `arrived_at` is only ever set on the `driver` row (N14).
  Test: same single-clause/column test as 1.1; token length is 43 chars and decodes to 32
  bytes; the column list includes `arrived_at`.
- [x] **3.2 Token provisioning.** `cases.ensure_ack_tokens(booking_id)` inserts up to two
  rows with `secrets.token_urlsafe(32)` and `ON DUPLICATE KEY UPDATE id=id` (idempotent).
  Called lazily wherever a booking's links are needed — the case list when it has a
  booking, `/api/admin/cases/{id}/links`, and the check when it builds a WhatsApp
  message — so pre-existing rows (including the demo seed) get theirs with no data
  migration and **booking creation is untouched**, as the out-of-scope list requires.
  Test: two calls return the same two tokens and never more than two rows; driver and
  passenger tokens differ; `POST /api/bookings` is unchanged (its request/response model
  and SQL are byte-identical — a diff-level assertion in the plan audit, not a runtime
  test); a failure inside `ensure_ack_tokens` degrades to "links unavailable" on the case
  row instead of failing the page.
- [x] **3.3 Public read `GET /api/ack/{token}`.** Resolves token → booking; returns
  reference, service, vehicle, pickup time, pickup and drop-off place, passengers,
  flight, and `role`, `acknowledged_at`, `arrived_at`, and `can_arrive` (true only for
  the driver row and only from pickup − 30 min). **Excludes** customer name, email,
  phone and admin notes. Expired (`now > pickup + 2h`) → 410 with a plain-English
  message. Unknown token → 404, same body shape for every unknown token.
  Test: response has no customer contact keys; a second booking's reference never
  appears; expiry at exactly pickup + 2h fails and one minute before succeeds; unknown
  and too-short tokens both 404 without leaking which; `can_arrive` is false for a
  passenger token, false for a driver 31 minutes before pickup, true at T−30 min and
  true at T−1 min.
- [x] **3.4 Public write `POST /api/ack/{token}`.** Body
  `{feedback?: str, action: "acknowledge" | "arrive" = "acknowledge"}`.
  For `acknowledge`: records `acknowledged_at = now` **first** (single statement,
  `WHERE acknowledged_at IS NULL` so a replay cannot move the time), then, if feedback
  is non-empty, triages with `triage.triage(feedback, timeout=8)` and creates an
  AMBER/RED case (origin `ack`, booking reference, contact = booking phone, message =
  feedback, `open_key` = `ack:<booking_id>:<role>:<sha256(feedback)[:16]>`).
  For `arrive`: allowed only on the driver row and only from pickup − 30 min (else 409,
  nothing written); records `arrived_at = now` with the same `WHERE arrived_at IS NULL`
  guard, and creates no case. Returns `{acknowledged_at, arrived_at, already: bool}`.
  Expired → 410, nothing written.
  Test: first call sets the time and returns `already: false`; second call keeps the
  original time, returns `already: true`, and does not duplicate a case; empty feedback
  writes no case; GREEN feedback writes no case; a raising triage still records the ack
  and creates the AMBER `triage unavailable` case; expired token writes nothing; an
  unknown token and an expired one return bodies of the same shape (only the message
  differs), so a prober learns nothing beyond "not usable"; `arrive` at T−31 min → 409
  and `arrived_at` stays empty; `arrive` at T−29 min → sets it; `arrive` from the
  passenger token → 409; a second `arrive` keeps the first timestamp; acknowledging and
  arriving are independent (acknowledge does not set `arrived_at` and vice versa).
- [x] **3.5 Frontend `/ack`.** `frontend/src/pages/AckPage.jsx` + route; reads the token
  from the path (`/ack/<token>`), shows the single booking, role-specific heading
  ("Driver acknowledgement" / "Passenger acknowledgement"), a big "I acknowledge" button
  and an optional feedback textarea. On the driver's page, when `can_arrive` is true, a
  second button "I've arrived at the pickup point" with its own recorded time; when
  `can_arrive` is false and nothing is recorded yet, a quiet line saying when it opens
  ("Arrival confirmation opens 30 minutes before pickup"). Already-acknowledged or
  arrived → confirmation with the time(s). Expired/unknown → a plain message, no form.
  Test: `npm run build`; scripted browser check of the states: passenger form, driver
  form before T−30 (no arrive button + the "opens at" line), driver form inside T−30
  (both buttons), done, and expired, against the stubbed preview.
- [x] **3.6 Every booking can be reached, case or not.** `GET
  /api/admin/cases/booking/{booking_id}/links` (passcode-gated) resolves/creates the two
  tokens and returns `{driver: url, passenger: url, base_url}`; the dispatch board's
  `BookingRow` gains an "Ack links" disclosure showing both URLs with Copy buttons and
  whether each was acknowledged. This is the route for a booking that has never raised a
  case — otherwise DL9's "each booking gets links" is only true for bookings that happened
  to generate a case.
  Test: endpoint returns two distinct `/ack/<token>` URLs for a booking with no case; 404
  for an unknown booking id; 401 without the passcode; build plus a scripted browser check
  that the disclosure renders and Copy targets the right URL.

## 4. Acknowledgement check

- [x] **4.1 `cases.check_acknowledgements(now)`.** One SQL query selecting non-cancelled,
  non-completed bookings with `pickup_at` in `[now, now + 60min)` — i.e. only trips still
  ahead — carrying the selected acknowledgement flags, evaluated in Python by two pure
  rules:
  - `missing-ack`: no `driver` acknowledgement row acknowledged, or no `passenger` one —
    one case per booking, regardless of which (or both) is missing.
  - `driver-arrival`: pickup is in `[now, now + 15min)` and the `driver` row has
    `arrived_at IS NULL` — a separate case, from the separate acknowledgement (N14).
  For each hit, `create_case(origin='check', light='RED', reason=..., open_key=
  'check:<booking_id>:<rule>')`, so the two rules never collide with each other or with
  an open case. `INSERT … ON DUPLICATE KEY UPDATE id=id`, so a re-run adds nothing —
  open *or* resolved, inside the same pickup window. `open_key` is permanent (DL12);
  only the 90-day retention sweep deleting the row can let a future, genuinely different
  occurrence raise it again.
  Test: with a stubbed booking/ack table at a frozen `now`, exactly one `missing-ack` case
  per at-risk booking; a booking missing both acknowledgements yields one case, not two;
  a booking with both acknowledged yields none; a booking 90 minutes out, a cancelled one
  and a completed one yield none; running twice yields one row per rule; running at T−20
  and again at T−10 raises `missing-ack` once and `driver-arrival` once (two rows, two
  distinct reasons); the exact `now`, `now+60min`, `now+15min` boundaries behave as
  specified; a pickup in the past yields nothing from either rule; at most one query
  fetches candidates (call-counted `fetch_all`) plus at most one insert per case — no
  per-booking fetch, so a busy day does not turn into hundreds of round trips on page
  open.
- [x] **4.2 Trigger endpoints.** `POST /api/admin/cases/check` (the button) runs
  `check_acknowledgements` + `prune_resolved` and returns `{created, pruned, ran_at}`.
  `GET /api/admin/cases` runs the same function at most once per 60 s (module-level
  timestamp, per-process) and returns `last_check`. The UI calls `POST …/check` **every
  5 minutes while the page is open** (the closest honest stand-in for a scheduler), so
  the 60 s throttle on GET only matters for rapid tab opens, not for cadence.
  Test: the button returns the counts; two GETs in the same minute run the check once; a
  check that raises still returns 200 with the case list and `last_check` unchanged; the
  page's interval is registered once on mount and cleared on unmount (asserted in the
  scripted browser check by counting `/check` requests over a shortened interval).
- [x] **4.3 Frontend.** "Run check now" button and a "Last check: … ago / Retention: N
  deleted" line on `/admin/cases`; refresh the list after the button.
  Test: build; scripted browser check that the button fires the POST and the line
  updates.

## 5. WhatsApp driver button

- [x] **5.1 Migration `V7__driver_phone.sql`.** `ALTER TABLE bookings ADD COLUMN
  driver_phone VARCHAR(40) NULL;` Extend `Booking`, `_row_to_booking`, `StatusUpdate` and
  `PATCH /api/admin/bookings/{id}` to accept `driver_phone` (stored as given, trimmed);
  dispatch board gets a phone input beside the driver name.
  Test: patch sets and clears it; it appears in `GET /api/admin/bookings`; it does **not**
  appear in `PublicBooking` / `GET /api/bookings/{reference}` (the reference is the only
  credential there).
- [x] **5.2 `cases.whatsapp_url(booking, driver_token, base_url)` (pure).** Builds
  `https://wa.me/<digits>?text=<urlencoded>` where digits strip `+`/spaces and any
  non-digit (a Singapore number prefixed `65`), and the text is:
  `Nanyang Limousine — booking {ref}` / `Pickup {YYYY-MM-DD HH:MM}` (UTC+8 wall clock) /
  `At {pickup_location}` / `Please acknowledge here: {base_url}/ack/{driver_token}`.
  `base_url` leans on the `APP_BASE_URL` env var; when that is empty the endpoint passes
  whatever the request's own forwarded host/port is (`request.base_url`), so the pure
  builder never guesses and the WhatsApp button does not depend on the new secret.
  Test: spaces, `&`, `?` and the `+` in a Singapore number are encoded correctly
  (`urlencode`/`quote`, so `+65 6123 4567` → `wa.me/6561234567` and the text round-trips
  through `parse_qs` unchanged); a missing `driver_phone` returns `None`; an empty base
  URL is never emitted as a broken `/ack/` link.
- [x] **5.3 Endpoint `GET /api/admin/cases/{id}/whatsapp`.** Returns `{url: str|null,
  problem: str|null}`; 404 if the case has no booking. Never sends anything.
  Test: case with a booking + driver phone → a `wa.me` URL containing the reference, the
  pickup time and the driver token; booking without a phone → `{url: null, problem:
  "no driver phone on the booking"}`; case without a booking → 404; a network-send test
  that monkeypatches `httpx.AsyncClient.send` to raise and asserts the endpoint still
  returns 200 with a URL — proving nothing is sent. No test asserts "no await"; the
  passing request proves the handler is a pure builder.
- [x] **5.4 Frontend.** Button "WhatsApp driver" on each case with a booking; enabled only
  with a URL, disabled with the `problem` as a tooltip/label; opens in a new tab with
  `rel="noopener noreferrer"`; a "Copy passenger link" control beside it (the passenger
  link has no channel to be sent through, N12/out-of-scope).
  Test: build; scripted browser check of enabled and disabled states.

## 6. New case form

- [x] **6.1 `POST /api/admin/cases`.** Body `{origin, contact, message}`; origin must be
  one of `whatsapp`/`email`/`phone` (422 otherwise — `chat`/`ack`/`check` are
  system-only, N10); contact 1–254 chars; message 1–4000. Triages with the same adapter
  (`draft=False`, `previous=None`, `timeout=8`) and saves — including the AMBER
  `triage unavailable` fallback. Returns the created case.
  Test: each of the three origins works; `chat`/`ack`/`check` are rejected; a fake RED
  triage stores RED; an unconfigured key stores AMBER `triage unavailable`; a 2000-char
  message is accepted; missing fields are 422; the endpoint requires the passcode.
- [x] **6.2 Frontend form.** Collapsible "New case" panel on `/admin/cases` with origin
  select, contact, message, Save; on success prepend the case to the list and reset.
  A saved case whose reason is `triage unavailable` shows a one-line note in the panel
  ("Saved, but triage was unavailable — it is queued as AMBER"), so staff know the light
  is a fallback and not a judgement.
  Test: build; scripted browser check that submitting with a stubbed API adds a row, and
  that the unavailable note appears when the stubbed response carries that reason.

## 7. Email to the owner on RED (stretch — only if 1–6 pass)

- [x] **7.1 Migration `V8__case_notify.sql`.** `ALTER TABLE cases ADD COLUMN
  notify_state VARCHAR(20) NULL;` and a second statement `ALTER TABLE cases ADD COLUMN
  notify_error VARCHAR(300) NULL;`.
- [x] **7.2 `cases.notify_red(case)`.** Single place where a RED case is created calls a
  background notifier. With `OWNER_EMAIL` and `GMAIL_APP_PASSWORD` both set, sends a
  plain-text email via `smtplib.SMTP_SSL("smtp.gmail.com", 465)` (10 s timeout) with
  `from` = `OWNER_EMAIL`; then sets `notify_state='sent'`. On no config → `'skipped'`.
  On failure → `'failed'` + `notify_error` (truncated, with `GMAIL_APP_PASSWORD`
  redacted from the message before it is stored), and the case stays. Runs in a
  background task after the case row exists.
  Test: fake `smtplib.SMTP_SSL` records host/port/from/to/body → `'sent'`; unset vars →
  no connection attempted, `'skipped'`; a raising SMTP **whose message embeds the app
  password** → case still exists, `'failed'`, error stored and the password absent from
  it; the HTTP create paths still return 200/201 in every case.
- [x] **7.3 Frontend.** Show `notify_state` on the case row only when it is not `sent`
  ("Owner email failed: …" / "not configured") so a silent failure is visible.
  Test: build; scripted browser check of the failed and skipped states.
- [x] **7.4 `.env.example`.** Add `OWNER_EMAIL=` `# secret` and `GMAIL_APP_PASSWORD=`
  `# secret` at the end, with a comment that both are needed and that a Gmail App
  Password (not the account password) is required.
  Test: a parser test asserts every `NAME=` line without trailing space is unique and that
  the two new names are marked secret.

## 8. Wrap-up

- [x] **8.1 Docs.** README section for the case queue (origins, lights, check cadence and
  its limits, ack links, the three env vars); mention in `CLAUDE.md` only if a contract
  fact changed (the `scripts/` copy into the image is one).
- [x] **8.2 Full suite + build + deploy check.** `pytest` (old 49 + new), `npm run
  build`, `python3 scripts/limo_jev.py` still runs from the CLI, then `/substrait:deploy`
  and a manual pass on `/admin/cases`, `/ack/<token>` against the live dev app.
- [x] **8.3 Archive.** Move this folder to `docs/archive/20261125-01-case-queue/` and
  record the final state in `plan-audit.md`'s outcome note.

---

### Test inventory (what "each with tests" means concretely)

| Area | How it is tested |
| --- | --- |
| Migrations | file-shape tests (single clause, no FK, columns present) |
| `backend/cases.py`, `triage.py`, WhatsApp URL | pure functions, stubbed `db`, no network |
| Admin endpoints | `TestClient` + stubbed `db`, passcode on/off |
| Chat triage | fake `jev.ask_jev`, `BackgroundTasks` under `TestClient`, "unavailable stores nothing" |
| Ack page API | token lifecycle, expiry boundaries, replay, contact-detail exclusion, `arrive` gating |
| Check | frozen `now`, before-pickup boundary table, per-rule dedupe, two rules coexisting |
| Email | fake `smtplib.SMTP_SSL` |
| Frontend | `npm run build` + `node --test` for pure helpers + scripted browser checks against the stubbed local preview |

Local preview follows the existing recipe (stub `db`, serve `frontend/dist` with an
`/api` proxy, headless Chrome with the `LD_LIBRARY_PATH`/fontconfig fix).