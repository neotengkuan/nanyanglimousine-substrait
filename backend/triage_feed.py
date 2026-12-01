"""Bookings for the triage crew (repo neotengkuan/jev-triage, crew.nanyanglimousine.com).

The crew's booking clerk looks a booking up by reference, by phone number or by flight number. With its
"Live" switch on, it reads them here instead of its made-up sample file. The rows are given in exactly the
shape of that sample file (jev-triage backend/data/bookings.json), so the crew's lookup, privacy and code
checks run unchanged:

    reference, status ("active" / "completed" / "cancelled"), passenger, phone,
    pickup_time ("Fri 27 Nov 2026, 06:15"), flight_number, pickup_address, dropoff_address, car_type, fare

GET /api/internal/triage-bookings is protected by CREW_LOOKUP_TOKEN (header X-Crew-Token). The crew sits on
the same server and calls the backend directly; the token is created on the server by deploy/aws/sync.sh and
is shared by both boxes through app.env, so nobody has to type it.

Only bookings with a pickup from 45 days ago onwards are given (enough for lost items and complaints about a
recent ride), at most 500. `to_triage` is pure, so it is tested without a database.
"""
from __future__ import annotations

import hmac
import os
from datetime import datetime

from fastapi import APIRouter, Header, HTTPException

router = APIRouter()

ACTIVE = {"pending", "confirmed", "in_progress", "dispatched", "assigned"}
CAR_NAMES = {
    "toyota_alphard_vellfire": "Toyota Alphard / Vellfire (7-seater)",
    "mercedes_v_series": "Mercedes V Series",
}
DAYS_BACK = 45
LIMIT = 500


def _status(value: str | None) -> str:
    value = (value or "").strip().lower()
    if value in ACTIVE:
        return "active"
    return value or "active"


def _pickup_time(value) -> str:
    if isinstance(value, datetime):
        return value.strftime("%a %d %b %Y, %H:%M")
    return str(value or "")


def _dropoff(row: dict) -> str:
    stops = [row.get(k) for k in ("dropoff_location", "second_destination", "third_destination")]
    return " → ".join(s.strip() for s in stops if s and str(s).strip())


def _fare(cents, currency: str | None) -> str:
    try:
        amount = int(cents) / 100
    except (TypeError, ValueError):
        return ""
    symbol = "S$" if (currency or "SGD").upper() == "SGD" else (currency or "") + " "
    return f"{symbol}{amount:,.2f}"


def to_triage(row: dict) -> dict:
    """One bookings row in the crew's sample-file shape. Empty values are left out, as in the sample."""
    out = {
        "reference": row.get("reference") or "",
        "status": _status(row.get("status")),
        "passenger": row.get("customer_name") or "",
        "phone": row.get("customer_phone") or "",
        "pickup_time": _pickup_time(row.get("pickup_at")),
        "flight_number": (row.get("flight_number") or "").strip(),
        "pickup_address": row.get("pickup_location") or "",
        "dropoff_address": _dropoff(row),
        "car_type": CAR_NAMES.get(row.get("vehicle_key") or "", row.get("vehicle_key") or ""),
        "fare": _fare(row.get("quoted_total_cents"), row.get("currency")),
    }
    phone = out["phone"].strip().lower()
    if phone in ("not given", "none", "n/a", "-"):
        out["phone"] = ""
    return {k: v for k, v in out.items() if v or k in ("reference", "status")}


SELECT_SQL = f"""
    SELECT reference, status, customer_name, customer_phone, pickup_at, flight_number, pickup_location,
           dropoff_location, second_destination, third_destination, vehicle_key, quoted_total_cents, currency
    FROM bookings
    WHERE pickup_at >= DATE_SUB(NOW(), INTERVAL {DAYS_BACK} DAY)
    ORDER BY pickup_at
    LIMIT {LIMIT}
"""


@router.get("/api/internal/triage-bookings", summary="Bookings for the triage crew's clerk (token only)")
async def triage_bookings(x_crew_token: str | None = Header(default=None)):
    expected = os.getenv("CREW_LOOKUP_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="The crew lookup is not configured (CREW_LOOKUP_TOKEN).")
    if not x_crew_token or not hmac.compare_digest(x_crew_token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Bad or missing crew token.")

    import db          # imported here so `to_triage` can be tested without a database

    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Bookings are temporarily unavailable.")
    rows = await db.fetch_all(SELECT_SQL)
    return {"bookings": [to_triage(r) for r in rows], "days_back": DAYS_BACK}
