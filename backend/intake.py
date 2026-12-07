"""Intake for bookings made in the website's AI chat.

The public route POST /api/bookings is for this app's own form: it needs a phone number, takes one
destination, issues its own reference and prices the trip itself (base fare and fixed extras only).
A chat booking is different: it already has an ID (LBS-...), may have three destinations, may give
only a WeChat ID or an email, and carries a total that includes distance and extra-stop charges.

So chat bookings come in through POST /api/intake/bookings instead:
  - protected by INTAKE_TOKEN (header X-Intake-Token), because it accepts a price from the caller
  - the chat's total is stored as quoted_total_cents; nothing is re-priced here
  - the chat's ID is stored in bookings.external_ref (unique), so the same ID sent twice makes one row
  - details the dispatch board has no column for are also written into notes, which the board shows

`from_chat` is a pure function (no database, no network) so it can be tested on its own.
"""
from __future__ import annotations

import hmac
import json
import math
import logging
import os
import re
import secrets
from datetime import datetime

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse

router = APIRouter()

REFERENCE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # same alphabet as main.py: no I/O/0/1
EXTERNAL_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{5,39}$")
DEFAULT_VEHICLE = "toyota_alphard_vellfire"
MERCEDES_VEHICLE = "mercedes_v_series"
DATE_TIME_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %I:%M %p")


# ------------------------------------------------------------------ small helpers


def _text(data: dict, *keys: str, limit: int = 255) -> str:
    """The first non-empty value among `keys`, as trimmed single-line text."""
    for key in keys:
        value = data.get(key)
        if value is None or isinstance(value, (dict, list)):
            continue
        value = re.sub(r"\s+", " ", str(value)).strip()
        if value:
            return value[:limit]
    return ""


def _yes(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("yes", "true", "1", "on", "y")


def _number(value) -> float:
    try:
        return float(str(value).replace(",", "").replace("S$", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return 0.0


def _int(value, lowest: int, highest: int) -> int:
    return max(lowest, min(highest, int(_number(value))))


def _lines(data: dict) -> list[dict]:
    """The chat's itemised charges, reduced to what staff need to read."""
    raw = data.get("charge_lines")
    if not isinstance(raw, list) or not raw:
        raw = data.get("ChargeLines") if isinstance(data.get("ChargeLines"), list) else data.get("price_breakdown")
    out: list[dict] = []
    for line in raw if isinstance(raw, list) else []:
        if not isinstance(line, dict):
            continue
        description = _text(line, "description", "Description", "item_name", "charge_type", "ChargeType", "label")
        amount = _number(line.get("line_amount", line.get("LineAmount", line.get("amount", 0))))
        if not description and not amount:
            continue
        out.append({
            "code": _text(line, "item_code", "Code", "code", limit=40),
            "description": description or "Charge",
            "quantity": _number(line.get("quantity", line.get("Quantity", 1))) or 1.0,
            "amount": round(amount, 2),
        })
    return out[:40]


def _pickup_at(data: dict) -> datetime:
    date = _text(data, "date", "TravelDate", limit=20)
    time_ = _text(data, "time", "PickupTime", limit=20)
    if not date or not time_:
        raise ValueError("the travel date and pickup time are both required")
    for fmt in DATE_TIME_FORMATS:
        try:
            return datetime.strptime(f"{date} {time_}", fmt)
        except ValueError:
            continue
    raise ValueError(f"could not read the travel date and time '{date} {time_}'")


def _service(service_text: str, lines: list[dict]) -> tuple[str, bool]:
    """(service_type, cross_border) for this app, from the chat's service label."""
    s = service_text.lower()
    charges = " ".join(f"{l['code']} {l['description']}" for l in lines).lower()
    cross_border = any(word in s or word in charges for word in ("malaysia", "cross border", "cross-border"))
    if "hour" in s:
        return "hourly_charter", cross_border
    # A cross-border trip is priced by the chat on the point-to-point base, wherever it starts.
    if cross_border and "arrival" not in s and "departure" not in s:
        return "point_to_point", True
    if "arrival" in s:
        return "airport_arrival", cross_border
    if "departure" in s:
        return "airport_departure", cross_border
    return "point_to_point", cross_border


def _hours(data: dict, lines: list[dict]) -> float:
    for line in lines:
        if "hour" in f"{line['code']} {line['description']}".lower() and line["quantity"] > 0:
            return min(24.0, line["quantity"])
    given = _number(data.get("hours") or data.get("billed_hours") or data.get("estimated_hours"))
    if given > 0:
        return min(24.0, given)
    minutes = _number(data.get("route_duration_minutes") or data.get("RouteDuration"))
    return min(24.0, float(math.ceil(minutes / 60))) if minutes > 0 else 0.0


def _money(amount: float) -> str:
    return f"S${amount:,.2f}"


# ------------------------------------------------------------------ the mapping


def from_chat(data: dict, vehicle_keys: list[str] | None = None) -> dict:
    """One chat booking as a row for the bookings table. Raises ValueError with a readable reason."""
    if not isinstance(data, dict):
        raise ValueError("the booking must be a JSON object")

    external_ref = _text(data, "booking_id", "BookingID", "BookingReference", limit=60)
    if not EXTERNAL_REF.match(external_ref):
        raise ValueError("a booking ID such as LBS-20261130184751-260 is required")

    lines = _lines(data)
    service_text = _text(data, "service", "ServiceTypeText", limit=80)
    service_type, cross_border = _service(service_text, lines)

    vehicle_text = _text(data, "vehicle", "VehicleTypeText", limit=80).lower()
    vehicle_key = MERCEDES_VEHICLE if ("mercedes" in vehicle_text or "v series" in vehicle_text or "v-class" in vehicle_text) else DEFAULT_VEHICLE
    if vehicle_keys and vehicle_key not in vehicle_keys:
        vehicle_key = vehicle_keys[0]

    adults = _int(data.get("adult_count"), 0, 99)
    children = _int(data.get("child_count"), 0, 99)
    passengers = _int(data.get("passengers", data.get("Passengers")), 0, 99) or (adults + children) or 1

    large = _int(data.get("large_luggage_count", data.get("large_luggage")), 0, 99)
    small = _int(data.get("small_luggage_count", data.get("small_luggage")), 0, 99)
    if not large and not small:
        large = _int(data.get("luggage", data.get("Luggage")), 0, 99)

    total = _number(data.get("estimated_total", data.get("EstimatedTotal", data.get("QuotedPrice"))))
    if total <= 0:
        total = sum(l["amount"] for l in lines)

    second = _text(data, "second_destination", "SecondDest")
    third = _text(data, "third_destination", "ThirdDest")
    wechat = _text(data, "wechat_id", "WechatID", limit=80)
    phone = _text(data, "customer_phone", "CustPhone", limit=40)
    email = _text(data, "email", "customer_email", "CustEmail", limit=254)
    if email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        email = ""
    declined = _yes(data.get("child_seat_declined"))

    # What the dispatch board has no column for, in words staff can read.
    notes = [f"Chat booking {external_ref}."]
    if service_text:
        notes.append(f"Service as booked: {service_text}.")
    if second:
        notes.append(f"2nd stop: {second}.")
    if third:
        notes.append(f"3rd stop: {third}.")
    if wechat:
        notes.append(f"WeChat: {wechat}.")
    if not phone:
        notes.append("No phone number given.")
    if adults or children:
        child = f"Adults {adults}, children {children}"
        age, height = _text(data, "child_age", limit=40), _text(data, "child_height_cm", limit=40)
        if age:
            child += f", age {age}"
        if height:
            child += f", height {height} cm"
        notes.append(child + ".")
    if declined:
        notes.append("Customer does not want an infant or child seat: staff to give the safety guidance.")
    for key, label in (("midnight_surcharge", "Midnight"), ("malay_speaking", "Malay-speaking driver"),
                       ("chinese_speaking", "Chinese-speaking driver")):
        if _yes(data.get(key)):
            notes.append(f"{label}.")
    special = _text(data, "special_request", "SpecialRequest", limit=300)
    if special:
        notes.append(f"Request: {special}.")
    if lines:
        notes.append("Charges: " + "; ".join(f"{l['description']} {_money(l['amount'])}" for l in lines) + ".")
    notes.append(f"Chat total {_money(total)}.")

    return {
        "external_ref": external_ref,
        "source": _text(data, "source", "Source", limit=60) or "Nanyang AI Chat",
        "customer_name": _text(data, "customer_name", "CustName", limit=120) or "Not given",
        "customer_email": email or None,
        "customer_phone": phone or "not given",
        "wechat_id": wechat or None,
        "vehicle_key": vehicle_key,
        "service_type": service_type,
        "hours": _hours(data, lines) if service_type == "hourly_charter" else 0.0,
        "pickup_at": _pickup_at(data),
        "pickup_location": _text(data, "pickup", "PickupLocation") or "Not given",
        "dropoff_location": _text(data, "destination", "Destination") or None,
        "second_destination": second or None,
        "third_destination": third or None,
        "passengers": passengers,
        "large_luggage": large,
        "small_luggage": small,
        "flight_number": _text(data, "flight_number", "FlightNumber", limit=20) or None,
        "cross_border": cross_border,
        "meet_and_greet": _yes(data.get("meet_and_greet")),
        "infant_seat": _yes(data.get("infant_seat")) or _yes(data.get("baby_seat")),
        "booster_seat": _yes(data.get("child_seat")) or _yes(data.get("booster_seat")),
        "bicycle_rack": _yes(data.get("bicycle_rack")),
        "notes": " ".join(notes)[:1000],
        "quoted_total_cents": int(round(total * 100)),
        "currency": "SGD",
        "charge_lines_json": json.dumps(lines, ensure_ascii=False)[:60000] if lines else None,
    }


# ------------------------------------------------------------------ the route


def _new_reference() -> str:
    return "NL-" + "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(6))


def _token_ok(given: str | None, expected: str) -> bool:
    """Spaces or line breaks a phone copy added are ignored (tokens never contain any)."""
    cleaned = "".join(str(given or "").split())
    return bool(cleaned) and hmac.compare_digest(cleaned.encode("utf-8"), "".join(expected.split()).encode("utf-8"))


INSERT_SQL = """
    INSERT INTO bookings (
        reference, external_ref, source, customer_name, customer_email, customer_phone, wechat_id,
        vehicle_key, service_type, hours, pickup_at, pickup_location, dropoff_location,
        second_destination, third_destination, passengers, large_luggage, small_luggage,
        flight_number, cross_border, meet_and_greet, infant_seat, booster_seat, bicycle_rack,
        card_payment, notes, status, quoted_total_cents, currency, charge_lines_json
    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,'pending',%s,%s,%s)
"""


async def _tell_customer(request: Request, reference: str) -> None:
    """5 Dec 2026: the customer hears straight away that the booking is in, pending
    confirmation. Never stops the copy being stored."""
    try:
        import chat
        import confirmations
        import db
        from main import _base_url    # imported here: main imports this module
        row = await db.fetch_one("SELECT * FROM bookings WHERE reference = %s", (reference,))
        if row:
            await confirmations.send_received(dict(row), _base_url(request), chat.service_now())
    except Exception:          # noqa: BLE001
        logging.getLogger(__name__).warning("booking-received email skipped for %s", reference,
                                            exc_info=True)


@router.post("/api/intake/bookings", summary="Receive a booking from the website's AI chat")
async def intake_booking(request: Request, x_intake_token: str | None = Header(default=None)):
    """Store one chat booking. 201 when created, 200 when that booking ID was already stored."""
    expected = os.getenv("INTAKE_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="The intake is not configured. Set INTAKE_TOKEN in the app's settings.")
    if not _token_ok(x_intake_token, expected):
        raise HTTPException(status_code=401, detail="Bad or missing intake token.")

    import db          # imported here so `from_chat` can be tested without a database
    import knowledge

    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Bookings are temporarily unavailable.")
    try:
        data = await request.json()
    except Exception as exc:   # noqa: BLE001
        raise HTTPException(status_code=400, detail="The booking must be JSON.") from exc
    try:
        vehicle_keys = [v["key"] for v in knowledge.vehicles()]
    except Exception:          # noqa: BLE001 - the mapping has its own default
        vehicle_keys = None
    try:
        row = from_chat(data, vehicle_keys)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    async def stored():
        return await db.fetch_one(
            "SELECT reference, quoted_total_cents FROM bookings WHERE external_ref = %s", (row["external_ref"],)
        )

    def answer(found: dict, created: bool) -> JSONResponse:
        return JSONResponse(
            {"reference": found["reference"], "external_ref": row["external_ref"], "created": created,
             "quoted_total_cents": int(found["quoted_total_cents"])},
            status_code=201 if created else 200,
        )

    existing = await stored()
    if existing:
        return answer(existing, False)

    for attempt in range(5):
        reference = _new_reference()
        try:
            await db.execute(INSERT_SQL, (
                reference, row["external_ref"], row["source"], row["customer_name"], row["customer_email"],
                row["customer_phone"], row["wechat_id"], row["vehicle_key"], row["service_type"], row["hours"],
                row["pickup_at"], row["pickup_location"], row["dropoff_location"], row["second_destination"],
                row["third_destination"], row["passengers"], row["large_luggage"], row["small_luggage"],
                row["flight_number"], int(row["cross_border"]), int(row["meet_and_greet"]), int(row["infant_seat"]),
                int(row["booster_seat"]), int(row["bicycle_rack"]), row["notes"], row["quoted_total_cents"],
                row["currency"], row["charge_lines_json"],
            ))
            await _tell_customer(request, reference)
            return answer({"reference": reference, "quoted_total_cents": row["quoted_total_cents"]}, True)
        except Exception as exc:   # noqa: BLE001
            if getattr(exc, "args", (None,))[0] == 1062:      # duplicate key: the same ID arrived twice, or a reference clash
                again = await stored()
                if again:
                    return answer(again, False)
                if attempt < 4:
                    continue
            raise HTTPException(status_code=503, detail="The booking copy could not be saved.") from exc
