"""Nanyang Limousine (class demo) — chauffeured car booking and dispatch.

Substrait contract, kept deliberately:
  - listens on port 8000
  - GET /health (readiness probe)
  - every API route under /api (the ingress routes /api here)
  - DATABASE_URL is OceanBase/MySQL wire → asyncmy + %s placeholders
  - schema lives only in resources/db/migration/V*.sql (Flyway)

Every fare, surcharge and policy sentence is read from knowledge.json through
`pricing` and `knowledge`. The cross-border page's content comes only from
transport-enforcement.json. Nothing in this file invents a price or a claim.

Two audiences:
  - customers: fleet + services, an estimate, a booking request, track by reference
  - the operator: a dispatch board behind ADMIN_PASSCODE
"""
from __future__ import annotations

import hmac
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone as dt_timezone

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

import db
import knowledge
import pricing


@asynccontextmanager
async def lifespan(_: FastAPI):
    await db.init_pool()
    yield
    await db.close_pool()


COMPANY = knowledge.company()

app = FastAPI(
    title=f"{COMPANY['name']} (class demo)",
    lifespan=lifespan,
    version="2.0.0",
    description=knowledge.knowledge()["business_profile"]["summary_en"],
)

ADMIN_PASSCODE = os.getenv("ADMIN_PASSCODE", "")

# Optional. When set, the app can measure route distance later (base fare only until
# then). Never required to start: the quote names distance-based fees and defers them
# to staff, which is what knowledge.json's exact_quote_note calls for.
GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "")

REFERENCE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no I/O/0/1
STATUSES = ("pending", "confirmed", "in_progress", "completed", "cancelled")

# Bookings are wall-clock at the pickup point. The container runs in UTC while the
# business and its customers don't, so "now" and "today" are pinned to a fixed offset.
# Singapore has no DST, so one offset is exact.
SERVICE_TZ = dt_timezone(timedelta(hours=8))


# --------------------------------------------------------------------------- models


class Health(BaseModel):
    status: str


class Vehicle(BaseModel):
    key: str
    name: str
    name_zh: str | None
    prices: dict[str, float]


class Capacity(BaseModel):
    passengers: int
    large_luggage: int
    small_luggage: int
    statement_en: str
    warn_only: bool


class ServiceType(BaseModel):
    key: str
    name: str
    name_zh: str | None
    description: str | None


class FleetOut(BaseModel):
    vehicles: list[Vehicle]
    services: list[ServiceType]
    capacity: Capacity
    currency: str
    minimum_hours: int
    add_ons: dict
    cross_border_destinations: list[str]


class CompanyOut(BaseModel):
    name: str
    legal_name: str
    uen: str
    address: str
    email: str
    phone: str
    whatsapp: list[str]
    hours: str
    wechat: str | None
    summary: str


class QuoteIn(BaseModel):
    vehicle_key: str
    service_type: str
    pickup_at: datetime
    hours: float = Field(default=0, ge=0, le=24)
    cross_border: bool = False
    meet_and_greet: bool = False
    infant_seat: bool = False
    booster_seat: bool = False
    bicycle_rack: bool = False
    card_payment: bool = False


class QuoteLineOut(BaseModel):
    label: str
    amount_cents: int


class QuoteOut(BaseModel):
    vehicle_key: str
    vehicle_name: str
    service_type: str
    hours: float
    base_cents: int
    total_cents: int
    currency: str
    lines: list[QuoteLineOut]
    notes: list[str]
    cross_border: bool
    pending_staff: list[str]
    staff_confirmation: str
    exact_quote_note: str


class BookingIn(BaseModel):
    customer_name: str = Field(min_length=1, max_length=120)
    customer_email: str = Field(min_length=3, max_length=254)
    customer_phone: str = Field(min_length=3, max_length=40)
    vehicle_key: str
    service_type: str
    pickup_at: datetime
    hours: float = Field(default=0, ge=0, le=24)
    pickup_location: str = Field(min_length=1, max_length=255)
    dropoff_location: str | None = Field(default=None, max_length=255)
    passengers: int = Field(default=1, ge=1, le=12)
    large_luggage: int = Field(default=0, ge=0, le=12)
    small_luggage: int = Field(default=0, ge=0, le=12)
    flight_number: str | None = Field(default=None, max_length=20)
    cross_border: bool = False
    meet_and_greet: bool = False
    infant_seat: bool = False
    booster_seat: bool = False
    bicycle_rack: bool = False
    card_payment: bool = False
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("service_type")
    @classmethod
    def _known_service(cls, value: str) -> str:
        if value not in pricing.supported_service_types():
            raise ValueError(f"unknown service type '{value}'")
        return value


class Booking(BaseModel):
    id: int
    reference: str
    customer_name: str
    customer_email: str
    customer_phone: str
    vehicle_key: str
    vehicle_name: str
    service_type: str
    hours: float
    pickup_at: str
    pickup_location: str
    dropoff_location: str | None
    passengers: int
    large_luggage: int
    small_luggage: int
    flight_number: str | None
    cross_border: bool
    meet_and_greet: bool
    infant_seat: bool
    booster_seat: bool
    bicycle_rack: bool
    card_payment: bool
    notes: str | None
    status: str
    quoted_total_cents: int
    currency: str
    driver_name: str | None
    admin_notes: str | None
    created_at: str


class PublicBooking(BaseModel):
    """What a customer sees when tracking: their trip, not their stored contact details."""

    reference: str
    vehicle_key: str
    vehicle_name: str
    service_type: str
    hours: float
    pickup_at: str
    pickup_location: str
    dropoff_location: str | None
    passengers: int
    large_luggage: int
    small_luggage: int
    flight_number: str | None
    cross_border: bool
    meet_and_greet: bool
    infant_seat: bool
    booster_seat: bool
    bicycle_rack: bool
    card_payment: bool
    notes: str | None
    status: str
    quoted_total_cents: int
    currency: str
    driver_name: str | None
    created_at: str


class BookingCreated(BaseModel):
    reference: str
    status: str
    quoted_total_cents: int
    currency: str
    pickup_at: str
    vehicle_name: str
    service_type: str
    cross_border: bool
    staff_confirmation: str


class BookingList(BaseModel):
    bookings: list[Booking]
    total: int


class StatusUpdate(BaseModel):
    status: str | None = None
    driver_name: str | None = Field(default=None, max_length=120)
    admin_notes: str | None = Field(default=None, max_length=2000)


class AdminStats(BaseModel):
    pending: int
    confirmed: int
    in_progress: int
    trips_today: int
    revenue_today_cents: int
    currency: str


class Me(BaseModel):
    email: str | None
    user: str | None


class WaitingPolicyOut(BaseModel):
    structured: dict
    statement_en: str


class PolicyOut(BaseModel):
    waiting: WaitingPolicyOut
    child_seat: dict
    booking: dict
    refund: dict
    staff_confirmation: str
    exact_quote_note: str


class CrossBorderOut(BaseModel):
    last_verified: str
    information_as_of: str
    file_role: str
    scheme_statement: str
    quota_statement: str
    quota: dict
    area_statement: str
    areas: dict
    premium_statement: str
    eligibility: dict
    history: list[dict]
    guardrails: dict
    sources: list[dict]


# ------------------------------------------------------------------------ helpers


def _now_local() -> datetime:
    """Current wall-clock time in the service timezone, naive."""
    return datetime.now(SERVICE_TZ).replace(tzinfo=None)


def _wall_clock(dt: datetime) -> datetime:
    """Booking times are local wall-clock at the pickup point; drop any offset."""
    return dt.replace(tzinfo=None) if dt.tzinfo else dt


def _quote_out(q: pricing.Quote) -> QuoteOut:
    return QuoteOut(
        vehicle_key=q.vehicle_key,
        vehicle_name=q.vehicle_name,
        service_type=q.service_type,
        hours=q.hours,
        base_cents=q.base_cents,
        total_cents=q.total_cents,
        currency=q.currency,
        lines=[QuoteLineOut(label=l.label, amount_cents=l.amount_cents) for l in q.lines],
        notes=q.notes,
        cross_border=q.cross_border,
        pending_staff=q.pending_staff,
        staff_confirmation=q.staff_confirmation,
        exact_quote_note=knowledge.exact_quote_note(),
    )


def _new_reference() -> str:
    body = "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(6))
    return f"NL-{body}"


def _iso(value) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S") if isinstance(value, datetime) else str(value)


def _vehicle_name(key: str) -> str:
    v = knowledge.vehicle(key)
    return v["name"] if v else key


def _row_to_booking(row: dict) -> Booking:
    return Booking(
        id=row["id"],
        reference=row["reference"],
        customer_name=row["customer_name"],
        customer_email=row["customer_email"],
        customer_phone=row["customer_phone"],
        vehicle_key=row["vehicle_key"],
        vehicle_name=_vehicle_name(row["vehicle_key"]),
        service_type=row["service_type"],
        hours=float(row["hours"]),
        pickup_at=_iso(row["pickup_at"]),
        pickup_location=row["pickup_location"],
        dropoff_location=row["dropoff_location"],
        passengers=row["passengers"],
        large_luggage=row["large_luggage"],
        small_luggage=row["small_luggage"],
        flight_number=row["flight_number"],
        cross_border=bool(row["cross_border"]),
        meet_and_greet=bool(row["meet_and_greet"]),
        infant_seat=bool(row["infant_seat"]),
        booster_seat=bool(row["booster_seat"]),
        bicycle_rack=bool(row["bicycle_rack"]),
        card_payment=bool(row["card_payment"]),
        notes=row["notes"],
        status=row["status"],
        quoted_total_cents=row["quoted_total_cents"],
        currency=row["currency"],
        driver_name=row["driver_name"],
        admin_notes=row["admin_notes"],
        created_at=_iso(row["created_at"]),
    )


def require_admin(x_admin_passcode: str | None = Header(default=None)) -> None:
    if not ADMIN_PASSCODE:
        raise HTTPException(
            status_code=503,
            detail="The dispatch board is not configured yet. Set ADMIN_PASSCODE in the app's settings.",
        )
    if not x_admin_passcode or not hmac.compare_digest(x_admin_passcode, ADMIN_PASSCODE):
        raise HTTPException(status_code=401, detail="Incorrect passcode.")


def _require_db() -> None:
    if not db.is_ready():
        raise HTTPException(status_code=503, detail="Bookings are temporarily unavailable.")


def _quote_for(body: QuoteIn | BookingIn) -> pricing.Quote:
    try:
        return pricing.quote(
            vehicle_key=body.vehicle_key,
            service_type=body.service_type,
            pickup_at=_wall_clock(body.pickup_at),
            hours=body.hours,
            cross_border=body.cross_border,
            meet_and_greet=body.meet_and_greet,
            infant_seat=body.infant_seat,
            booster_seat=body.booster_seat,
            bicycle_rack=body.bicycle_rack,
            card_payment=body.card_payment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ------------------------------------------------------------------ public routes


@app.get("/health", response_model=Health)
def health():
    return {"status": "ok"}


@app.get("/api/me", response_model=Me)
def me(request: Request):
    # Populated when the app owner enables Google SSO; absent otherwise → anonymous.
    return {
        "email": request.headers.get("x-forwarded-email"),
        "user": request.headers.get("x-forwarded-user"),
    }


@app.get("/api/company", response_model=CompanyOut)
def company():
    return CompanyOut(**COMPANY)


@app.get("/api/fleet", response_model=FleetOut)
def fleet():
    return FleetOut(
        vehicles=knowledge.vehicles(),
        services=knowledge.services(),
        capacity=knowledge.capacity(),
        currency=pricing.CURRENCY,
        minimum_hours=pricing.MIN_HOURS,
        add_ons=knowledge.extra_charges(),
        cross_border_destinations=knowledge.cross_border_destinations(),
    )


@app.get("/api/policy", response_model=PolicyOut)
def policy():
    return PolicyOut(
        waiting=knowledge.waiting_policy(),
        child_seat=knowledge.child_seat_policy(),
        booking=knowledge.booking_policy(),
        refund=knowledge.refund_policy(),
        staff_confirmation=knowledge.staff_confirmation_sentence(),
        exact_quote_note=knowledge.exact_quote_note(),
    )


@app.get("/api/cross-border", response_model=CrossBorderOut)
def cross_border():
    page = knowledge.cross_border_page()
    return CrossBorderOut(
        information_as_of="November 2026",
        **page,
    )


@app.post("/api/quote", response_model=QuoteOut)
def quote_route(body: QuoteIn):
    return _quote_out(_quote_for(body))


@app.post("/api/bookings", status_code=201, response_model=BookingCreated)
async def create_booking(body: BookingIn):
    _require_db()
    pickup_at = _wall_clock(body.pickup_at)
    if pickup_at < _now_local() - timedelta(minutes=5):
        raise HTTPException(
            status_code=422,
            detail="That pickup time has already passed. Choose a time in the future.",
        )

    q = _quote_for(body)

    for attempt in range(5):
        reference = _new_reference()
        try:
            await db.execute(
                """
                INSERT INTO bookings (
                    reference, customer_name, customer_email, customer_phone,
                    vehicle_key, service_type, hours, pickup_at, pickup_location,
                    dropoff_location, passengers, large_luggage, small_luggage,
                    flight_number, cross_border, meet_and_greet, infant_seat,
                    booster_seat, bicycle_rack, card_payment, notes, status,
                    quoted_total_cents, currency
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s)
                """,
                (
                    reference,
                    body.customer_name.strip(),
                    body.customer_email.strip(),
                    body.customer_phone.strip(),
                    body.vehicle_key,
                    body.service_type,
                    body.hours if body.service_type == "hourly_charter" else 0,
                    pickup_at,
                    body.pickup_location.strip(),
                    (body.dropoff_location or "").strip() or None,
                    body.passengers,
                    body.large_luggage,
                    body.small_luggage,
                    (body.flight_number or "").strip() or None,
                    int(body.cross_border),
                    int(body.meet_and_greet),
                    int(body.infant_seat),
                    int(body.booster_seat),
                    int(body.bicycle_rack),
                    int(body.card_payment),
                    (body.notes or "").strip() or None,
                    q.total_cents,
                    q.currency,
                ),
            )
            break
        except Exception as exc:
            # Only a duplicate reference is worth retrying (MySQL error 1062).
            if getattr(exc, "args", (None,))[0] != 1062 or attempt == 4:
                raise HTTPException(
                    status_code=503,
                    detail="We couldn't save your booking just now. Please try again.",
                ) from exc

    return BookingCreated(
        reference=reference,
        status="pending",
        quoted_total_cents=q.total_cents,
        currency=q.currency,
        pickup_at=_iso(pickup_at),
        vehicle_name=q.vehicle_name,
        service_type=q.service_type,
        cross_border=q.cross_border,
        staff_confirmation=q.staff_confirmation,
    )


@app.get("/api/bookings/{reference}", response_model=PublicBooking)
async def get_booking(reference: str):
    _require_db()
    row = await db.fetch_one("SELECT * FROM bookings WHERE reference = %s", (reference.strip().upper(),))
    if row is None:
        raise HTTPException(status_code=404, detail="No booking with that reference.")
    booking = _row_to_booking(row)
    # A reference is the only credential here, so the response carries the trip and no
    # customer contact details. Staff see those on the passcode-gated dispatch board.
    return PublicBooking(
        **booking.model_dump(
            exclude={"customer_name", "customer_email", "customer_phone", "admin_notes"}
        )
    )


# ------------------------------------------------------------------- admin routes


@app.get("/api/admin/stats", response_model=AdminStats, dependencies=[Depends(require_admin)])
async def admin_stats():
    _require_db()
    rows = await db.fetch_all("SELECT status, COUNT(*) AS n FROM bookings GROUP BY status")
    counts = {r["status"]: int(r["n"]) for r in rows}
    day_start = _now_local().replace(hour=0, minute=0, second=0, microsecond=0)
    today = await db.fetch_one(
        """
        SELECT COUNT(*) AS n, COALESCE(SUM(quoted_total_cents), 0) AS revenue
        FROM bookings
        WHERE status IN ('confirmed', 'in_progress', 'completed')
          AND pickup_at >= %s
          AND pickup_at < %s
        """,
        (day_start, day_start + timedelta(days=1)),
    )
    return AdminStats(
        pending=counts.get("pending", 0),
        confirmed=counts.get("confirmed", 0),
        in_progress=counts.get("in_progress", 0),
        trips_today=int(today["n"]) if today else 0,
        revenue_today_cents=int(today["revenue"]) if today else 0,
        currency=pricing.CURRENCY,
    )


@app.get("/api/admin/bookings", response_model=BookingList, dependencies=[Depends(require_admin)])
async def admin_bookings(status: str | None = None, limit: int = 200):
    _require_db()
    if status and status != "all":
        if status not in STATUSES:
            raise HTTPException(status_code=422, detail=f"Unknown status '{status}'.")
        rows = await db.fetch_all(
            "SELECT * FROM bookings WHERE status = %s ORDER BY pickup_at ASC LIMIT %s",
            (status, min(max(limit, 1), 500)),
        )
    else:
        rows = await db.fetch_all(
            "SELECT * FROM bookings ORDER BY pickup_at DESC LIMIT %s",
            (min(max(limit, 1), 500),),
        )
    return BookingList(bookings=[_row_to_booking(r) for r in rows], total=len(rows))


@app.patch("/api/admin/bookings/{booking_id}", response_model=Booking, dependencies=[Depends(require_admin)])
async def admin_update_booking(booking_id: int, body: StatusUpdate):
    _require_db()
    sets: list[str] = []
    args: list = []
    if body.status is not None:
        if body.status not in STATUSES:
            raise HTTPException(status_code=422, detail=f"Unknown status '{body.status}'.")
        sets.append("status = %s")
        args.append(body.status)
    if body.driver_name is not None:
        sets.append("driver_name = %s")
        args.append(body.driver_name.strip() or None)
    if body.admin_notes is not None:
        sets.append("admin_notes = %s")
        args.append(body.admin_notes.strip() or None)
    if not sets:
        raise HTTPException(status_code=422, detail="Nothing to update.")

    # MySQL reports 0 affected rows when the UPDATE is a no-op (same values), so
    # existence is decided by the read-back, not by the affected count.
    existing = await db.fetch_one("SELECT id FROM bookings WHERE id = %s", (booking_id,))
    if existing is None:
        raise HTTPException(status_code=404, detail="Booking not found.")

    args.append(booking_id)
    await db.execute(f"UPDATE bookings SET {', '.join(sets)} WHERE id = %s", tuple(args))
    row = await db.fetch_one("SELECT * FROM bookings WHERE id = %s", (booking_id,))
    return _row_to_booking(row)


@app.post("/api/admin/verify", status_code=204, dependencies=[Depends(require_admin)])
def admin_verify():
    """Cheap endpoint the dispatch board calls to check the passcode."""
    return Response(status_code=204)