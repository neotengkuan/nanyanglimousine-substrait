# Nanyang Limousine

Booking and dispatch for a chauffeured car service in Singapore. See `CLAUDE.md`
for the deployment contract; this file covers the triage script.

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