#!/usr/bin/env bash
# Read-only: what the booking app recorded for one booking, and whether the 5-minute scheduler is reaching it.
#   cd /opt/nanyang-app/deploy/aws && sudo bash check_booking.sh NL-BDZXVB
# Prints status, every reminder/confirmation attempt with its error, acknowledgements, and the scheduler's
# last successful run. No passwords or links are printed, so the output is safe to share.
set -euo pipefail
cd "$(dirname "$0")"
REF="${1:-}"
echo "Server code: $(git -C /opt/nanyang-app log -1 --format='%h %s' 2>/dev/null | cut -c1-70)"
docker compose -f docker-compose.prod.yml --env-file .env exec -T backend python - "$REF" <<'PY'
import asyncio, sys
import db, notify

async def main(ref):
    await db.init_pool()
    row = await db.fetch_one("SELECT value FROM app_state WHERE state_key='ack_check.last_scheduler_run'")
    print("Scheduler last succeeded:", row["value"] if row else "never")
    print("Email goes through:", notify.provider())
    if not ref:
        return
    b = await db.fetch_one("SELECT id, status, pickup_at, driver_name, "
                           "customer_email IS NOT NULL AND customer_email<>'' AS p_mail, "
                           "driver_email IS NOT NULL AND driver_email<>'' AS d_mail, test_booking "
                           "FROM bookings WHERE reference=%s", (ref,))
    if not b:
        print("No booking", ref); return
    print(f"{ref}: status={b['status']} pickup={b['pickup_at']} driver={b['driver_name']} "
          f"passenger_email={'yes' if b['p_mail'] else 'NO'} driver_email={'yes' if b['d_mail'] else 'NO'} "
          f"test={b['test_booking']}")
    print("Messages (kind, state, when, error):")
    for r in await db.fetch_all("SELECT * FROM booking_reminders WHERE booking_id=%s ORDER BY 1", (b["id"],)):
        r = dict(r)
        when = r.get("sent_at")
        print(f"  {r.get('kind')}: {r.get('state')} {when} {(r.get('error') or '')[:160]}")
    print("Acknowledgements (role, acknowledged, arrived):")
    for r in await db.fetch_all("SELECT role, acknowledged_at, arrived_at FROM booking_acknowledgements "
                                "WHERE booking_id=%s", (b["id"],)):
        print(f"  {r['role']}: {r['acknowledged_at']} {r['arrived_at']}")

asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else ""))
PY
