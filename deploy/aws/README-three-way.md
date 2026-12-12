# One chat booking, three stores

A booking sent from the AI chat on the website is confirmed by the existing WordPress plugin as before
(Power Automate, Dataverse). The bridge plugin then sends a copy, with the same booking ID (`LBS-…`), to:

- the AWS chatbot, which saves it in DynamoDB
- the booking app at `book.nanyanglimousine.com`, which shows it on the dispatch board

```
                     ┌─► existing plugin ─► Power Automate ─► Dataverse      (unchanged; answers the customer)
Chat booking form ───┼─► AWS chatbot booking-lead ─► DynamoDB                (copy, same ID)
                     └─► booking app /api/intake/bookings ─► MySQL           (copy, same ID, chat's total kept)
```

**Status (updated 12 December 2026):** live. Bookings from the Classic site (nanyanglimousine.com) reach
all three stores; the first live check was booking NL-FXKK6M on 5 December. Since 7 December the dispatch
board and Dataverse also update each other (statuses, driver, car plate) through two Power Automate flows.
Before going live, the mapping had 19 passing tests and the intake route was exercised against a stand-in
database (401 without the token, 201 on first send, 200 on a repeat, 422 for an unusable booking).

## What changes, by project

| Project | File | Change |
|---|---|---|
| Booking app | `backend/resources/db/migration/V13__external_intake.sql` | New columns: `external_ref` (unique), `source`, `second_destination`, `third_destination`, `wechat_id`, `charge_lines_json` |
| Booking app | `backend/intake.py` | New route `POST /api/intake/bookings`, protected by `INTAKE_TOKEN` (header `X-Intake-Token`) |
| Booking app | `backend/tests/test_intake.py` | Tests for the mapping |
| Booking app | `backend/main.py` | Two lines, added by `deploy/aws/apply_intake.sh` |
| Booking app | `deploy/aws/docker-compose.prod.yml` | A `migrate` helper (Flyway) for numbered scripts |
| Booking app | `deploy/aws/set_env.sh` | Also keeps or generates `INTAKE_TOKEN` |
| Chatbot | `app/wp/booking_lead.py` | Keeps a booking ID sent by the website; changed by `scripts/apply_booking_id_patch.py` |
| Chatbot | `wordpress/nanyang-chat-bridge.php` | Version 0.3.0: sends the two copies |

## How a chat booking is stored in the booking app

- `external_ref` = the chat's ID. Sending the same ID twice creates one booking.
- `quoted_total_cents` = the **chat's total**. The booking app does not re-price it.
- `service_type`: Airport Arrival, Airport Departure, Point to Point and Hourly Charter map directly.
  Cross Border Malaysia becomes point to point with the cross-border flag.
- A booking with no phone number is accepted (`customer_phone` = "not given"); the WeChat ID has its own column.
- Second and third stops, WeChat ID, adults and children, a declined child seat, the special request and
  the itemised charges are also written into `notes`, so the dispatch board shows them without a page change.
- The booking keeps its own `NL-…` reference for tracking links.

## Order of work

1. Booking app: copy the files in, run `apply_intake.sh`, run the tests, commit and push.
2. Booking app server: upload, add `INTAKE_TOKEN`, run the `migrate` helper for `V13`, rebuild the backend.
3. Test the intake by hand with a made-up booking; delete that booking by its exact reference afterwards.
4. Chatbot: run `apply_booking_id_patch.py`, run its tests, redeploy the Lambda, commit and push.
5. Website copy: install bridge 0.3.0 and add the two `define` lines for the booking app.
6. Send one booking from the chat and check all three stores show the same `LBS-…` ID and the same total.

## Acceptance tests

| # | Test | Pass when |
|---|---|---|
| 1 | `POST /api/intake/bookings` without the token | 401 |
| 2 | Same, with the token and a made-up booking | 201, with an `NL-…` reference |
| 3 | The same booking sent again | 200, `created` false, same reference; one row only |
| 4 | Dispatch board | The booking appears as pending, with the chat's total and the notes |
| 5 | Chat booking on the website copy | Customer sees the usual confirmation, no slower than about 6 seconds extra |
| 6 | Dataverse, DynamoDB, booking app | All three hold the same `LBS-…` ID |
| 7 | Totals | The same figure in all three |
| 8 | Booking app switched off, then a chat booking | Customer still gets the confirmation; Dataverse still receives it |
| 9 | Bridge deactivated | Everything behaves as it did before version 0.3.0 |

## Known limits

- While sending the copies, the customer's confirmation can take up to about 3 seconds longer per copy.
- Since bridge 0.7.0 (12 December 2026), the copy for the booking app waits on a list and is sent again every
  5 minutes for 24 hours until the booking app confirms it; this is safe because the booking app keeps one booking
  per LBS- ID. Tools → Nanyang check shows any copy still waiting or given up. The copy to the AWS chatbot is not
  retried, because its route also sends emails. Dataverse stays the complete record.
- The dispatch board page does not yet show the new columns separately; it shows them through `notes`.
- The AWS chatbot's own email for each copy is still labelled as the course demo.
