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
import json
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone as dt_timezone

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

import asyncio

import acks
import confirmations
import drivers
import offers
import placard
import results
import cases
import cases_ack
import cases_chat
import chat
import checks
import db
import intake
import triage_feed
import knowledge
import notify
import pricing
import reminder_log
import state
import sync_out
import triage
import whatsapp
from starlette.concurrency import run_in_threadpool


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

# Bookings sent by the website's AI chat, behind INTAKE_TOKEN (see intake.py).
app.include_router(intake.router)
# Bookings for the triage crew's clerk, behind CREW_LOOKUP_TOKEN (see triage_feed.py).
app.include_router(triage_feed.router)

ADMIN_PASSCODE = os.getenv("ADMIN_PASSCODE", "")

# Bearer-style secret for the external scheduler (an EventBridge rule POSTing every five
# minutes). Read from the environment only; never logged, never returned.
CHECK_TOKEN = os.getenv("CHECK_TOKEN", "")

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
    customer_email: str | None = Field(default=None, max_length=254)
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
    # 4 Dec 2026: the passenger's own answers, and what they ask of the driver.
    passenger_gender: str | None = Field(default=None, pattern="^(female|male)$")
    passenger_smoker: bool | None = None
    driver_gender_pref: str = Field(default="any", pattern="^(any|female|male)$")
    non_smoking_driver: bool = False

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
    customer_email: str | None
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
    # Staff-only: never on PublicBooking, because a reference is the only credential a
    # customer has there. Added in V7 for the WhatsApp button.
    driver_phone: str | None
    # Staff-only, like driver_phone: never on PublicBooking.
    driver_email: str | None
    driver_plate: str | None = None    # the car's plate (V14), shown to the passenger with the driver
    admin_notes: str | None
    created_at: str
    test_booking: bool = False
    source: str | None = None          # where it came from, e.g. "Nanyang AI Chat · Classic site"
    passenger_gender: str | None = None
    passenger_smoker: bool | None = None
    driver_gender_pref: str = "any"
    non_smoking_driver: bool = False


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
    driver_phone: str | None = Field(default=None, max_length=40)
    driver_email: str | None = Field(default=None, max_length=254)
    driver_plate: str | None = Field(default=None, max_length=20)
    admin_notes: str | None = Field(default=None, max_length=2000)
    # Kept out of the Results page (V16). Ticked on the dispatch board while testing.
    test_booking: bool | None = None
    # Gender and smoking (V18), editable by staff, e.g. for a chat booking.
    passenger_gender: str | None = Field(default=None, pattern="^(female|male|unknown)$")
    passenger_smoker: str | None = Field(default=None, pattern="^(yes|no|unknown)$")
    driver_gender_pref: str | None = Field(default=None, pattern="^(any|female|male)$")
    non_smoking_driver: bool | None = None


class CustomerMemoryRow(BaseModel):
    """One memory row.

    The number is shown masked. `phone_key` carries the digits needed to delete the row;
    it is a primary key, not contact information, and the board needs it so a Delete
    button can name the row it removes.
    """
    phone_masked: str
    phone_key: str
    customer_name: str | None
    usual_pickup: str | None
    preferred_vehicle: str | None
    consent_at: str
    created_at: str
    updated_at: str


class CustomerMemoryList(BaseModel):
    table: str
    columns: list[str]
    total: int
    rows: list[CustomerMemoryRow]


class AdminStats(BaseModel):
    pending: int
    confirmed: int
    in_progress: int
    trips_today: int
    revenue_today_cents: int
    currency: str


class CaseOut(BaseModel):
    """One row of the staff case queue.

    The Jev numbers are optional because a case whose triage was unavailable has a light
    and a reason but no opinion behind them (see `triage`).
    """

    id: int
    origin: str
    contact: str | None
    message: str
    booking_reference: str | None
    # The booking's status when the case was raised; None for a case with no booking or
    # from before this column existed.
    booking_status: str | None = None
    conversation_id: str | None
    intent: str | None
    urgency: float | None
    mood: float | None
    send_now: float | None
    light: str
    reason: str
    status: str
    resolved_at: str | None
    created_at: str
    updated_at: str
    # NULL when the owner email does not apply; 'sent' / 'skipped' / 'failed' otherwise.
    notify_state: str | None = None
    notify_error: str | None = None
    # The acknowledgement/arrival reminder outcome, kept apart from the owner alert.
    reminder_state: str | None = None
    reminder_error: str | None = None
    # A customer's booking-page message (6 Dec 2026): the triage crew's draft reply.
    draft_reply: str | None = None
    draft_state: str | None = None
    draft_note: str | None = None
    # Ready-to-send WhatsApp of the draft, to the case's contact number (staff press Send).
    draft_whatsapp: str | None = None


class CaseList(BaseModel):
    cases: list[CaseOut]
    # When the acknowledgement check last ran in this process, if it has. The page shows
    # it so staff can see the queue is not stale; None means "not since this container
    # started", not "never".
    last_check: str | None = None
    # The last run of the *scheduler* endpoint, from app_state — durable, unlike
    # `last_check`, and a different question: "is the five-minute rule firing?", not
    # "has anyone opened this page?".
    last_scheduler_run: str | None = None
    scheduler_configured: bool = True
    triage_configured: bool = True
    # Diagnostics only, and only here (passcode-gated) — never the value itself, just
    # whether the key reached the container and how long it is. Same idea as
    # /api/chat/status uses for the OpenRouter key.
    triage_key_length: int = 0


class CaseStatusUpdate(BaseModel):
    status: str


class NewCaseIn(BaseModel):
    """A case a staff member logs by hand.

    Only the three channels staff actually transcribe: `chat`, `ack` and `check` are set
    by the system, and letting a form claim them would put made-up rows in the same queue
    as triaged ones with no way to tell them apart.
    """

    origin: str = Field(pattern="^(whatsapp|email|phone)$")
    contact: str = Field(min_length=1, max_length=254)
    message: str = Field(min_length=1, max_length=4000)


class CheckResult(BaseModel):
    created: int
    pruned: int
    ran_at: str
    # How many reminders were dispatched this run (one per case-and-kind, at most).
    reminded: int = 0


class AckView(BaseModel):
    """What the public acknowledgement page may see: one booking, no contact details."""

    reference: str
    service_type: str
    vehicle_name: str
    pickup_at: str
    pickup_location: str
    dropoff_location: str | None
    passengers: int | None
    flight_number: str | None
    role: str
    acknowledged_at: str | None
    arrived_at: str | None
    # Whether the "I've arrived" button should be offered now (T-30 min onward). Since
    # 2 Dec 2026 the passenger has one too, pressed only when they are at the pickup point.
    can_arrive: bool
    expired: bool
    # Acknowledging and arriving close at pickup + 2 h; the link itself stays open 7 days
    # for the after-trip rating, so "closed" and "expired" are now two different things.
    ack_closed: bool = False
    can_rate: bool = False
    rating: int | None = None
    rated_at: str | None = None
    # The person's latest "something is wrong" answer, if any (cancel | unable | help | issue).
    response: str | None = None
    responded_at: str | None = None
    # Whom the office has assigned. A driver should be able to see that the link they hold
    # is for them — and, if they have been given someone else's, that it is not.
    driver_name: str | None = None


class AckIn(BaseModel):
    action: str = Field(default="acknowledge", pattern="^(acknowledge|arrive|rate|cancel|unable|help|issue)$")
    feedback: str | None = Field(default=None, max_length=1000)
    rating: int | None = Field(default=None, ge=1, le=5)


class AckResult(BaseModel):
    acknowledged_at: str | None
    arrived_at: str | None
    already: bool
    rated_at: str | None = None
    # For the "something is wrong" answers: when it was recorded and what happens next.
    responded_at: str | None = None
    message: str | None = None


class DetailsIn(BaseModel):
    """Only the person's own contact details; unknown fields are ignored."""

    name: str | None = None
    phone: str | None = None
    email: str | None = None
    wechat_id: str | None = None
    flight_number: str | None = None
    pickup_note: str | None = None
    car_plate: str | None = None


class AckEventIn(BaseModel):
    """An acknowledgement made in the other system (Power Automate), sent here so both agree."""

    booking_id: str = Field(min_length=3, max_length=40)   # the chat's ID (LBS-...) or our reference
    role: str = Field(pattern="^(driver|passenger)$")
    event: str = Field(pattern="^(ack|arrival|feedback|cancel|unable|help|issue)$")
    rating: int | None = Field(default=None, ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)


class MessageState(BaseModel):
    label: str
    role: str
    state: str | None          # sent | failed | skipped | None (not sent yet)
    at: str | None = None
    error: str | None = None


class AckLinks(BaseModel):
    driver: str | None
    passenger: str | None
    base_url: str
    # Which emails went, for this booking (6 Dec 2026): so staff can see a missing one.
    messages: list[MessageState] = []


class WhatsAppLink(BaseModel):
    """One prepared link, or why there isn't one."""

    link: str | None
    problem: str | None


class WhatsAppDue(BaseModel):
    """One scheduler reminder offered on WhatsApp: open the link, press Send."""

    booking_id: int
    reference: str
    pickup_at: str
    kind: str                  # "ack" (T-60) | "arrival" (T-15) | "feedback" (after the trip) | "confirm" | "offer" | "received" | "early"
    role: str                  # "driver" | "passenger"
    link: str | None
    problem: str | None
    sent_at: str | None        # when staff opened it, if they have
    offer_id: int | None = None   # for a job offer: which driver's offer
    driver_name: str | None = None


class WhatsAppDueList(BaseModel):
    mode: str                  # "click" | "business"
    items: list[WhatsAppDue]


class WhatsAppSentIn(BaseModel):
    booking_id: int
    kind: str = Field(pattern="^(ack|arrival|feedback|confirm|offer|received|early)$")
    role: str = Field(pattern="^(driver|passenger)$")
    offer_id: int | None = None


class DriverIn(BaseModel):
    """A driver's details and own answers (4 Dec 2026). Every field optional on update."""

    name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    car_plate: str | None = Field(default=None, max_length=20)
    vehicle: str | None = Field(default=None, max_length=80)
    priority_rank: int | None = Field(default=None, ge=1, le=9999)
    active: bool | None = None
    gender: str | None = Field(default=None, pattern="^(female|male|ask)$")
    food_policy: str | None = Field(default=None, pattern="^(allowed|drinks_only|none|ask)$")
    children_without_seat: str | None = Field(default=None, pattern="^(accepts|declines|ask)$")
    max_large_bags: int | None = Field(default=None, ge=0, le=20)
    max_small_bags: int | None = Field(default=None, ge=0, le=20)
    helps_with_luggage: bool | None = None
    smoker: bool | None = None
    meet_and_greet: bool | None = None


class OfferIn(BaseModel):
    action: str = Field(pattern="^(accept|decline)$")


class Me(BaseModel):
    email: str | None
    user: str | None


class ChatTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=4000)


class ChatIn(BaseModel):
    messages: list[ChatTurn] = Field(min_length=1, max_length=60)
    # The chat is stateless between calls: the transcript is the conversation state.
    phone: str | None = Field(default=None, max_length=40)
    # Generated by the page, one per conversation, so a case can point back at the chat it
    # came from. The server keeps no session, and older callers may omit it.
    conversation_id: str | None = Field(default=None, max_length=64)


class ChatBooking(BaseModel):
    reference: str
    pickup_at: str
    vehicle_name: str
    service_type: str
    quoted_total_cents: int
    currency: str
    pickup_location: str | None = None


class ChatOut(BaseModel):
    reply: str
    booking: ChatBooking | None = None
    remembered: bool = False
    forgotten: bool = False
    knowledge_used: dict
    memory_applied: bool
    model: str
    # What the queue did with this turn, for the page and for tests to observe.
    case_id: int | None = None
    case_updated: int | None = None
    asked_for_contact: bool = False


class ChatStatus(BaseModel):
    configured: bool
    model: str
    provider: str
    # Diagnostics only — never the value itself, just whether it reached the container.
    key_present: bool = False
    key_length: int = 0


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


def _mask_phone(phone: str | None) -> str:
    """Last four digits only: '•••• 7788'. Enough to recognise, not enough to contact."""
    digits = re.sub(r"\D", "", phone or "")
    return f"•••• {digits[-4:]}" if len(digits) >= 4 else "••••"


def _new_reference() -> str:
    body = "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(6))
    return f"NL-{body}"


def _iso(value) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S") if isinstance(value, datetime) else str(value)


def _base_url(request: Request) -> str:
    """The site's own origin, for links the app hands out.

    APP_BASE_URL wins when set. Otherwise the request's host is used, with the scheme
    taken from the ingress's `X-Forwarded-Proto`.

    The scheme cannot come from `request.base_url`: TLS ends at the ingress, so the app
    sees plain HTTP and would hand out `http://` links for an HTTPS site — which browsers
    block as mixed content and which WhatsApp renders as an insecure link. Found on the
    first deploy: the links came back `http://`. Default to https, because every
    environment this runs in is served over TLS.
    """
    configured = (os.getenv("APP_BASE_URL") or "").strip().rstrip("/")
    if configured:
        return configured

    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    scheme = proto if proto in ("http", "https") else "https"
    host = request.headers.get("x-forwarded-host") or request.url.hostname or ""
    port = request.headers.get("x-forwarded-port")

    host = (host or "").split(",")[0].strip()
    if not host:
        # Last resort: the ASGI server's own idea, which is still better than nothing.
        return str(request.base_url).rstrip("/")

    # A forwarded port that is not the scheme's default has to survive; 80/443 are implied.
    default_port = "443" if scheme == "https" else "80"
    if port and port != default_port and ":" not in host:
        host = f"{host}:{port}"
    return f"{scheme}://{host}"


def _vehicle_name(key: str) -> str:
    v = knowledge.vehicle(key)
    return v["name"] if v else key


def _booking_reply(booking: ChatBooking) -> str:
    """The wording every chat booking uses. Never says 'confirmed'."""
    return (
        "request received, awaiting staff confirmation. "
        f"Reference: {booking.reference} — {booking.vehicle_name}, "
        f"pickup {booking.pickup_at.replace('T', ' ')}."
    )


async def _booking_summary(reference: str) -> ChatBooking | None:
    """An existing booking as the chat card, or None if it can't be read."""
    try:
        row = await db.fetch_one("SELECT * FROM bookings WHERE reference = %s", (reference,))
    except Exception:
        return None
    if not row:
        return None
    return ChatBooking(
        reference=row["reference"],
        pickup_at=_iso(row["pickup_at"]),
        vehicle_name=_vehicle_name(row["vehicle_key"]),
        service_type=row["service_type"],
        quoted_total_cents=row["quoted_total_cents"],
        currency=row["currency"],
        # Older rows and stubbed callers may not carry this column; a summary is still
        # useful without it.
        pickup_location=row.get("pickup_location") if hasattr(row, "get") else None,
    )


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
        driver_phone=row.get("driver_phone") if hasattr(row, "get") else row["driver_phone"],
        driver_email=row.get("driver_email") if hasattr(row, "get") else row["driver_email"],
        driver_plate=row.get("driver_plate") if hasattr(row, "get") else None,
        admin_notes=row["admin_notes"],
        created_at=_iso(row["created_at"]),
        test_booking=bool(row.get("test_booking") if hasattr(row, "get") else 0),
        source=row.get("source") if hasattr(row, "get") else None,
        passenger_gender=row.get("passenger_gender") if hasattr(row, "get") else None,
        passenger_smoker=(None if not hasattr(row, "get") or row.get("passenger_smoker") is None
                          else bool(row.get("passenger_smoker"))),
        driver_gender_pref=(row.get("driver_gender_pref") if hasattr(row, "get") else None) or "any",
        non_smoking_driver=bool(row.get("non_smoking_driver") if hasattr(row, "get") else 0),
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
async def create_booking(body: BookingIn, request: Request):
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
                    (body.customer_email or "").strip() or None,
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
            await _store_preferences(reference, body)
            break
        except Exception as exc:
            # Only a duplicate reference is worth retrying (MySQL error 1062).
            if getattr(exc, "args", (None,))[0] != 1062 or attempt == 4:
                raise HTTPException(
                    status_code=503,
                    detail="We couldn't save your booking just now. Please try again.",
                ) from exc

    # Tell the customer at once that the booking is in (pending confirmation). Never blocks it.
    try:
        row = await db.fetch_one("SELECT * FROM bookings WHERE reference = %s", (reference,))
        if row:
            await confirmations.send_received(dict(row), _base_url(request), chat.service_now())
    except Exception:          # noqa: BLE001
        log.warning("booking-received email skipped for %s", reference, exc_info=True)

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
    if row is None and reference.strip().upper().startswith("LBS-"):
        # A chat booking is also found by the website's own booking ID (LBS-…), kept as external_ref.
        row = await db.fetch_one("SELECT * FROM bookings WHERE external_ref = %s", (reference.strip().upper(),))
    if row is None:
        raise HTTPException(status_code=404, detail="No booking with that reference.")
    booking = _row_to_booking(row)
    # A reference is the only credential here, so the response carries the trip and no
    # customer contact details. Staff see those on the passcode-gated dispatch board.
    return PublicBooking(
        **booking.model_dump(
            exclude={
                "customer_name", "customer_email", "customer_phone",
                "admin_notes", "driver_phone", "driver_email",
                "passenger_gender", "passenger_smoker",
            }
        )
    )


# --------------------------------------------------------- acknowledgement links
#
# Public on purpose: a driver or passenger cannot have a login (out of scope), so the
# token in the URL is the credential. It is 32 random bytes, expires 2 h after pickup, and
# the page it opens shows one booking with no customer contact details. Nothing here is
# under /api/admin, and nothing here is listed in an OpenAPI summary that hints at a list.


REASSIGNED_DETAIL = "This trip has been reassigned."


async def _ack_refusal(token: str) -> HTTPException | None:
    """The refusal for a token that must not open a booking, or None to carry on.

    A reassigned link gets its own message. "That link is not valid" would send the old
    driver round a loop — they know the link worked a minute ago, and the useful thing to
    tell them is that the trip is no longer theirs.
    """
    if await acks.voided_reason(token) == acks.VOID_REASSIGNED:
        return HTTPException(status_code=410, detail=REASSIGNED_DETAIL)
    return None


def _ack_pickup(summary: dict) -> datetime:
    """The pickup as a naive datetime, whichever way the driver gave it back."""
    value = summary["pickup_at"]
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


@app.get(
    "/api/ack/{token}",
    response_model=AckView,
    summary="Open an acknowledgement link",
)
async def get_acknowledgement(token: str):
    """The booking behind an acknowledgement link, or a clear refusal."""
    _require_db()
    refusal = await _ack_refusal(token)
    if refusal is not None:
        raise refusal
    summary = await acks.resolve(token)
    if summary is None:
        # Same shape for unknown and too-short tokens: a prober learns only "not usable".
        raise HTTPException(status_code=404, detail="That link is not valid.")
    pickup_at = _ack_pickup(summary)
    if not acks.link_alive(pickup_at):
        raise HTTPException(
            status_code=410,
            detail="This link has expired. It closes 7 days after pickup.",
        )
    return AckView(
        reference=summary["reference"],
        service_type=summary["service_type"],
        vehicle_name=_vehicle_name(summary["vehicle_key"]),
        pickup_at=_iso(pickup_at),
        pickup_location=summary["pickup_location"],
        dropoff_location=summary["dropoff_location"],
        passengers=summary["passengers"],
        flight_number=summary["flight_number"],
        role=summary["role"],
        acknowledged_at=summary["acknowledged_at"],
        arrived_at=summary["arrived_at"],
        can_arrive=acks.arrival_open(pickup_at) and not acks.is_expired(pickup_at),
        expired=False,
        driver_name=summary.get("driver_name"),
        ack_closed=acks.is_expired(pickup_at),
        can_rate=acks.feedback_open(pickup_at) and not summary.get("rated_at"),
        rating=summary.get("rating"),
        rated_at=summary.get("rated_at"),
        response=summary.get("response"),
        responded_at=summary.get("responded_at"),
    )


@app.get("/api/ack/{token}/placard", summary="The driver's Meet & Greet placard (a printable page)")
async def get_placard(token: str):
    """The passenger's name, large, for the arrival hall. Driver links only; closes with the link."""
    from fastapi.responses import HTMLResponse

    _require_db()
    refusal = await _ack_refusal(token)
    if refusal is not None:
        raise refusal
    summary = await acks.resolve(token)
    if summary is None or summary.get("role") != "driver":
        raise HTTPException(status_code=404, detail="That link is not valid.")
    if not acks.link_alive(_ack_pickup(summary)):
        raise HTTPException(status_code=410, detail="This link has expired. It closes 7 days after pickup.")
    row = await db.fetch_one("SELECT customer_name FROM bookings WHERE id = %s",
                             (summary["booking_id"],))
    return HTMLResponse(
        placard.page((row or {}).get("customer_name"), summary.get("reference"), summary.get("flight_number")),
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
    )


class CustomerMessageIn(BaseModel):
    text: str = Field(default="", max_length=1000)
    urgent: bool = False


URGENT_TEXT = "URGENT: my driver is not here."
MESSAGES_PER_HOUR = 5
CREW_DRAFT_URL = os.environ.get("CREW_DRAFT_URL", "http://crew:8000/api/internal/draft")


async def _crew_draft(case_id: int, message: str) -> None:
    """Ask the triage crew for a reply to a booking-page message, and keep it on the case.
    Runs after the customer has their answer; never raises."""
    token = os.environ.get("CREW_LOOKUP_TOKEN", "").strip()
    if not token:
        await cases.set_draft(case_id, "failed", note="the triage crew is not set up here")
        return
    try:
        import httpx

        async with httpx.AsyncClient(timeout=240) as client:
            r = await client.post(CREW_DRAFT_URL, json={"message": message},
                                  headers={"X-Crew-Token": token})
        r.raise_for_status()
        out = r.json()
    except Exception as exc:          # noqa: BLE001
        await cases.set_draft(case_id, "failed", note=f"the triage crew did not answer ({type(exc).__name__})")
        return
    if out.get("outcome") == "pass" and out.get("reply"):
        await cases.set_draft(case_id, "ready", reply=str(out["reply"]))
    else:
        await cases.set_draft(case_id, "staff", note=str(out.get("reason") or "left to staff"))


@app.post("/api/ack/{token}/message", summary="A message from the customer's booking page")
async def booking_page_message(token: str, body: CustomerMessageIn, background: BackgroundTasks):
    """'Need help with this trip?' (6 Dec 2026). The message becomes a case: Jev sets the
    light, the urgent button makes it RED and emails the office, and the triage crew drafts a
    reply for staff to check and send. The link itself proves who is writing."""
    refusal = await _ack_refusal(token)
    if refusal:
        raise refusal
    summary = await acks.resolve(token)
    if summary is None:
        raise HTTPException(status_code=404, detail="That link is not valid.")
    pickup_at = _ack_pickup(summary)
    if not acks.link_alive(pickup_at):
        raise HTTPException(status_code=410, detail="This link has closed. Please WhatsApp us.")
    text = (body.text or "").strip()
    if body.urgent and not text:
        text = URGENT_TEXT
    if len(text) < 2:
        raise HTTPException(status_code=422, detail="Please type your message.")
    role = summary["role"]
    reference = summary["reference"]
    if await cases.recent_messages(reference, role, chat.service_now() - timedelta(hours=1)) >= MESSAGES_PER_HOUR:
        raise HTTPException(status_code=429, detail="Thank you, we have your messages. Please WhatsApp us if it is urgent.")

    details = await acks.get_details(int(summary["booking_id"]), role)
    phone = (details or {}).get("phone") or None
    contact = phone or (details or {}).get("email") or None

    result = await run_in_threadpool(triage.triage, text, timeout=triage.BROWSER_TIMEOUT)
    light = "RED" if body.urgent else result.light
    reason = ("urgent button on the booking page" if body.urgent
              else (result.reason if result.available else "booking-page message (triage unavailable)"))
    case_id = await cases.create_case(
        origin="ack", light=light, reason=reason[:500],
        message=f"From the {role}'s booking page: {text}",
        contact=contact, booking_reference=reference, booking_status=summary.get("status"),
        intent=result.intent, urgency=result.urgency, mood=result.mood, send_now=result.send_now,
        open_key=f"msg:{role}:{secrets.token_hex(8)}",
    )
    if case_id is None:
        raise HTTPException(status_code=500, detail="Sorry, that did not go through. Please try again.")
    if light == "RED":
        await notify.notify_red(await cases.get_case(case_id))
    if role == "passenger":
        await cases.set_draft(case_id, "pending")
        # The booking reference and the number on it let the crew's clerk open this booking.
        crew_text = f"Booking {reference}. My phone number is {phone or 'not given'}. {text}"
        background.add_task(_crew_draft, case_id, crew_text)
    return {"received": True, "urgent": light == "RED",
            "message": ("We have alerted our team now." if light == "RED"
                        else "Thank you. Our team will reply to you.")}


@app.post("/api/ack/{token}", response_model=AckResult)
async def submit_acknowledgement(token: str, body: AckIn):
    """Record an acknowledgement (and optional feedback) or the driver's arrival."""
    _require_db()
    refusal = await _ack_refusal(token)
    if refusal is not None:
        raise refusal
    summary = await acks.resolve(token)
    if summary is None:
        raise HTTPException(status_code=404, detail="That link is not valid.")
    pickup_at = _ack_pickup(summary)
    if not acks.link_alive(pickup_at):
        raise HTTPException(status_code=410, detail="This link has expired. It closes 7 days after pickup.")

    booking_id = int(summary["booking_id"])
    role = str(summary["role"])

    def shared(event: str, at, **extra) -> None:
        sync_out.send_soon(sync_out.payload(
            external_ref=summary.get("external_ref"), reference=summary["reference"],
            role=role, event=event, at=at, **extra))

    if body.action in acks.RESPONSES:
        # "Something is wrong" (2 Dec 2026), as in the Power Automate response flows: a RED
        # case and an email to the office at once, and the answer shared with Dataverse.
        problem = acks.response_allowed(body.action, role, pickup_at)
        if problem:
            raise HTTPException(status_code=409, detail=problem)
        note = (body.feedback or "").strip() or None
        responded_at = await acks.respond(booking_id, role, body.action, note)
        await _open_response_case(booking_id, summary["reference"], summary.get("status"),
                                  role, body.action, note, email_office=True)
        shared(body.action, responded_at, comment=note)
        return AckResult(acknowledged_at=summary["acknowledged_at"], arrived_at=summary["arrived_at"],
                         already=False, responded_at=_iso(responded_at),
                         message=await _response_message(booking_id, body.action))

    if body.action == "rate":
        # After the trip: 1 to 5 stars and a message, once. A low score opens a case so a
        # person looks at it the same day.
        if not acks.feedback_open(pickup_at):
            raise HTTPException(status_code=409, detail="Rating opens at the pickup time.")
        if body.rating is None:
            raise HTTPException(status_code=422, detail="Please choose 1 to 5 stars.")
        before = summary.get("rated_at")
        rated_at = await acks.rate(booking_id, role, body.rating, body.feedback)
        if not before and rated_at:
            comment = (body.feedback or "").strip()
            if body.rating <= 2:
                await cases.create_case(
                    origin="ack", light="AMBER",
                    message=f"{body.rating}-star rating from the {role}: {comment or '(no comment)'}",
                    reason=f"low rating ({body.rating}/5) from the {role}",
                    booking_reference=summary["reference"], booking_status=summary.get("status"),
                    open_key=f"rating:{booking_id}:{role}",
                )
            shared("feedback", rated_at, rating=body.rating, comment=comment or None)
        return AckResult(acknowledged_at=summary["acknowledged_at"], arrived_at=summary["arrived_at"],
                         already=bool(before), rated_at=_iso(rated_at))

    if acks.is_expired(pickup_at):
        raise HTTPException(
            status_code=410,
            detail="This link has expired. Acknowledgement closes 2 hours after pickup.",
        )

    if body.action == "arrive":
        # Arrival is each person's own act (driver, and since 2 Dec 2026 the passenger),
        # and only once the window opens. Refusing outside it is what makes the 15-minute
        # check mean something.
        if not acks.arrival_open(pickup_at):
            opens = pickup_at - acks.ARRIVE_OPENS
            raise HTTPException(
                status_code=409,
                detail=f"Arrival can be confirmed from {_iso(opens).replace('T', ' ')}.",
            )
        before = summary["arrived_at"]
        arrived_at = await acks.arrive(booking_id, role)
        if not before and arrived_at:
            shared("arrival", arrived_at)
        return AckResult(
            acknowledged_at=summary["acknowledged_at"],
            arrived_at=_iso(arrived_at),
            already=bool(before),
        )

    # Acknowledge: record first, ask questions later. A slow Jev must never cost the
    # customer their acknowledgement, so triage happens after the write and its failure
    # produces a case rather than an error.
    before = summary["acknowledged_at"]
    acknowledged_at = await acks.acknowledge(booking_id, role, body.feedback)
    if not before and acknowledged_at:
        shared("ack", acknowledged_at, comment=(body.feedback or "").strip() or None)

    feedback = (body.feedback or "").strip()
    if feedback:
        triaged = await cases_ack.record_feedback(
            booking_id=booking_id,
            role=role,
            reference=summary["reference"],
            contact=None,
            feedback=feedback,
        )
        if triaged is not None:
            # Keep the light on the acknowledgement row too. This is bookkeeping *about*
            # a case that already exists, so a failure here must never surface to the
            # driver who just acknowledged — a 500 after a successful write was exactly
            # what happened when this column was handed a value it could not hold.
            try:
                await acks.set_feedback_light(booking_id, role, triaged.light)
            except Exception:   # noqa: BLE001
                log.warning("could not store feedback_light for booking %s", booking_id, exc_info=True)

    return AckResult(
        acknowledged_at=_iso(acknowledged_at),
        arrived_at=summary["arrived_at"],
        already=bool(before),
    )


OFFICE_CONTACT = "WhatsApp +65 9619 1711 or WeChat neotengkuan"


async def _open_response_case(booking_id: int, reference: str, status: str | None, role: str,
                              action: str, note: str | None, email_office: bool) -> None:
    """A RED case for a "something is wrong" answer. Deduped per person and answer. When the
    answer came from Power Automate, the office has already been emailed by that flow."""
    text = acks.RESPONSE_TEXT[action]
    case_id = await cases.create_case(
        origin="ack", light="RED",
        message=f"{text}: {note or '(no note)'}",
        reason=f"staff now: {text} — {reference}",
        booking_reference=reference, booking_status=status,
        open_key=f"response:{booking_id}:{role}:{action}",
    )
    if case_id is None or not email_office:
        return
    case = await cases.get_case(case_id)
    if case is not None:
        await notify.notify_red(case)
    if action == "cancel":
        await _tell_driver_cancel_requested(booking_id, reference)


async def _tell_driver_cancel_requested(booking_id: int, reference: str) -> None:
    """The driver hears at once that the passenger asked not to proceed (as Power Automate
    does). Best effort: the case and the office email already carry it."""
    row = await db.fetch_one("SELECT driver_email FROM bookings WHERE id = %s", (booking_id,))
    to = (row or {}).get("driver_email")
    configured = notify.config()
    if not to or configured is None:
        return
    user, password, _owner = configured
    from email.message import EmailMessage
    message = EmailMessage()
    message["From"] = user
    message["To"] = to
    message["Subject"] = f"Hold: passenger asked not to proceed — {reference}"
    message.set_content(
        f"The passenger on booking {reference} has asked not to proceed.\n\n"
        f"Please do not go to the pickup until the office confirms. The office has been alerted "
        f"and will contact you.\n\n— Nanyang Limousine\n")
    try:
        await run_in_threadpool(notify._send, user, password, message)
    except Exception:   # noqa: BLE001
        log.warning("could not email the driver about the cancel request on %s", reference, exc_info=True)


async def _response_message(booking_id: int, action: str) -> str:
    """What the person sees after answering."""
    if action == "help":
        row = await db.fetch_one("SELECT driver_name, driver_phone FROM bookings WHERE id = %s", (booking_id,))
        driver = ""
        if row and row.get("driver_phone"):
            driver = f" Your driver {row.get('driver_name') or ''} is on {row['driver_phone']}.".replace("  ", " ")
        return f"The office has been alerted.{driver} You can also {OFFICE_CONTACT}."
    if action == "cancel":
        return (f"Your request has been sent to the office, who will confirm the cancellation with "
                f"you. Fees follow our cancellation policy. Questions: {OFFICE_CONTACT}.")
    return f"The office has been alerted and will contact you. {OFFICE_CONTACT}."


async def _details_summary(token: str) -> dict:
    """The booking behind a link, for the details page; same refusals as the ack page."""
    refusal = await _ack_refusal(token)
    if refusal is not None:
        raise refusal
    summary = await acks.resolve(token)
    if summary is None:
        raise HTTPException(status_code=404, detail="That link is not valid.")
    if acks.is_expired(_ack_pickup(summary)):
        raise HTTPException(status_code=410, detail="Details can be changed until 2 hours after pickup.")
    return summary


@app.get("/api/ack/{token}/details", summary="The person's own contact details on this booking")
async def get_my_details(token: str):
    """Only the holder's own details: the passenger's link never shows the driver's, and
    the other way round."""
    _require_db()
    summary = await _details_summary(token)
    role = str(summary["role"])
    return {"role": role, "details": await acks.get_details(int(summary["booking_id"]), role)}


@app.post("/api/ack/{token}/details", summary="Update the person's own contact details")
async def update_my_details(token: str, body: DetailsIn):
    _require_db()
    summary = await _details_summary(token)
    role = str(summary["role"])
    booking_id = int(summary["booking_id"])
    changes, problem = acks.validate_details(role, body.model_dump(exclude_none=True))
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    await acks.update_details(booking_id, role, changes)
    details = await acks.get_details(booking_id, role)
    if changes:
        sync_out.send_soon(sync_out.payload(
            external_ref=summary.get("external_ref"), reference=summary["reference"], role=role,
            event="details", at=acks.now(), details=details))
    return {"role": role, "details": details, "changed": sorted(changes)}


@app.post("/api/intake/acks", summary="Record an acknowledgement made in Power Automate")
async def intake_ack(body: AckEventIn, x_intake_token: str | None = Header(default=None)):
    """The other half of shared acknowledgements. Power Automate calls this (with the same
    X-Intake-Token as the booking intake) when a driver or passenger acknowledges, arrives
    or rates through its own link. Recorded once, like a tap on this app's link, and passed
    on to DynamoDB, but not back to Power Automate."""
    expected = os.getenv("INTAKE_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="The intake is not configured. Set INTAKE_TOKEN in the app's settings.")
    if not _intake_token_ok(x_intake_token, expected):
        raise HTTPException(status_code=401, detail="Bad or missing intake token.")
    _require_db()
    key = body.booking_id.strip()
    booking = await db.fetch_one(
        "SELECT id, reference, external_ref FROM bookings WHERE external_ref = %s OR reference = %s",
        (key, key.upper()),
    )
    if booking is None:
        raise HTTPException(status_code=404, detail="No booking with that ID.")
    booking_id = int(booking["id"])
    await acks.ensure_tokens(booking_id)
    if body.event in acks.RESPONSES:
        if acks.RESPONSES[body.event][0] != body.role:
            raise HTTPException(status_code=422, detail=f"'{body.event}' is not a {body.role} answer.")
        at = await acks.respond(booking_id, body.role, body.event, body.comment)
        status = await db.fetch_one("SELECT status FROM bookings WHERE id = %s", (booking_id,))
        await _open_response_case(booking_id, booking["reference"], (status or {}).get("status"),
                                  body.role, body.event, body.comment, email_office=False)
    elif body.event == "ack":
        at = await acks.acknowledge(booking_id, body.role, body.comment)
    elif body.event == "arrival":
        at = await acks.arrive(booking_id, body.role)
    else:
        if body.rating is None:
            raise HTTPException(status_code=422, detail="A feedback event needs a rating of 1 to 5.")
        at = await acks.rate(booking_id, body.role, body.rating, body.comment)
    sync_out.send_soon(sync_out.payload(
        external_ref=booking.get("external_ref"), reference=booking["reference"], role=body.role,
        event=body.event, at=at, rating=body.rating, comment=body.comment, source="power_automate"))
    return {"reference": booking["reference"], "event": body.event, "role": body.role, "at": _iso(at)}


@app.get(
    "/api/admin/cases/booking/{booking_id}/links",
    response_model=AckLinks,
    dependencies=[Depends(require_admin)],
    summary="Get a booking's acknowledgement links",
)
async def admin_booking_ack_links(booking_id: int, request: Request):
    """The two acknowledgement URLs for a booking, whether or not it has a case.

    Every booking needs its links, not just the ones that happened to raise a case — a
    driver has to be able to acknowledge a quiet trip too. Minting is lazy (see `acks`),
    so this is also how a booking created before this feature gets its links.
    """
    _require_db()
    booking = await db.fetch_one(
        "SELECT id FROM bookings WHERE id = %s", (booking_id,)
    )
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found.")
    tokens = await acks.ensure_tokens(booking_id)
    base = _base_url(request)
    return AckLinks(
        driver=f"{base}/ack/{tokens['driver']}" if "driver" in tokens else None,
        passenger=f"{base}/ack/{tokens['passenger']}" if "passenger" in tokens else None,
        base_url=base,
        messages=await _message_states(booking_id),
    )


_MESSAGE_KINDS = (
    ("Passenger: booking received", "passenger", confirmations.RECEIVED),
    ("Passenger: confirmed, driver to follow", "passenger", confirmations.EARLY),
    ("Passenger: driver details", "passenger", confirmations.email_kind("passenger")),
    ("Driver: new job", "driver", confirmations.email_kind("driver")),
)


async def _message_states(booking_id: int) -> list[MessageState]:
    out = []
    for label, role, kind in _MESSAGE_KINDS:
        row = await reminder_log.get(booking_id, kind)
        out.append(MessageState(label=label, role=role, state=(row or {}).get("state"),
                                at=(row or {}).get("sent_at"), error=(row or {}).get("error")))
    return out


class ResendIn(BaseModel):
    role: str = Field(pattern="^(driver|passenger)$")


@app.post("/api/admin/bookings/{booking_id}/resend", response_model=AckLinks,
          dependencies=[Depends(require_admin)], summary="Email the confirmation again")
async def admin_resend_confirmation(booking_id: int, body: ResendIn, request: Request):
    """Send the driver's 'new job' or the passenger's driver-details email again, e.g. after
    the address was added late. Its WhatsApp goes back on the Cases list too."""
    _require_db()
    row = await db.fetch_one("SELECT * FROM bookings WHERE id = %s", (booking_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if not confirmations.ready({**dict(row), "booking_id": booking_id}):
        raise HTTPException(status_code=422, detail="Confirm the booking and add a driver first.")
    if body.role == "driver":
        await confirmations.release_driver(booking_id)
    else:
        await confirmations.release_passenger(booking_id)
    await confirmations.send({**dict(row), "booking_id": booking_id}, _base_url(request), chat.service_now())
    return await admin_booking_ack_links(booking_id, request)


# ------------------------------------------------------------------ chat routes


@app.get("/api/chat/status", response_model=ChatStatus)
def chat_status():
    """Lets the page explain itself before the customer types anything."""
    key = (os.getenv("OPENROUTER_API_KEY") or "").strip()
    return ChatStatus(
        configured=chat.is_configured(),
        model=os.getenv("OPENROUTER_MODEL", chat.DEFAULT_MODEL),
        provider="openrouter",
        key_present=bool(key),
        key_length=len(key),
    )


@app.post("/api/chat", response_model=ChatOut)
async def chat_turn(body: ChatIn, background: BackgroundTasks):
    """One turn of the booking conversation.

    The request carries the whole transcript, the number the customer gave (if any) and
    the server adds the matching slice of knowledge. Replies and any booking/memory
    action come back together.
    """
    if not chat.is_configured():
        raise HTTPException(
            status_code=503,
            detail="The AI assistant is not configured yet. Set OPENROUTER_API_KEY in the app's settings.",
        )

    history = [chat.ChatMessage(role=m.role, content=m.content) for m in body.messages]
    latest_user = next((m.content for m in reversed(history) if m.role == "user"), "")

    memory = await chat.load_memory(body.phone) if body.phone else None
    messages = chat.build_request(
        history, question=latest_user, memory=memory, phone=body.phone
    )

    # Jev is asked at the same time as the chat model, not after it. The reply now depends
    # on whether a contactless case was raised, but the added wait is the *difference*
    # between two network calls rather than Jev's full latency, and the Jev call blocks —
    # so it runs in a thread, off the event loop.
    triage_task = asyncio.create_task(
        run_in_threadpool(triage.ask, latest_user, timeout=triage.DEFAULT_TIMEOUT)
    )

    booking_out: ChatBooking | None = None
    remembered = False
    forgotten = False
    save_attempted = False          # did the model actually try to save this turn?

    # "Forget me" is honoured deterministically: a clear request does not depend on the
    # model choosing the tool, and it needs the number the customer gave.
    forget_requested = chat.wants_forgetting(latest_user)
    acted: set[str] = set()          # each tool may run at most once per turn
    booking_error: str | None = None

    # A booking already made earlier in THIS conversation must not be made again. The
    # transcript is sent in full every turn, so a later "yes please book it" makes the
    # model call create_booking a second time for the same trip — which charged the
    # customer twice. The transcript is the only cross-turn state, so it is what we scan.
    existing_reference = chat.reference_in_transcript([m.content for m in history])

    # Forget-me, done up front so it cannot be talked out of by the model.
    forget_note = ""
    if forget_requested:
        target = (body.phone or "").strip()
        if not target:
            forget_note = (
                "To remove your details I need the phone number they were saved under. "
                "Please give me that number."
            )
        else:
            removed = await chat.delete_memory(target)
            forgotten = removed
            forget_note = (
                "Done — I've deleted the details saved for that number. Nothing about you "
                "is stored now, and I won't remember anything unless you ask me to again."
                if removed
                else "There were no details saved for that number, so there was nothing to delete."
            )

    # Whether the *conversation* contains an ambiguous date that must be read back before
    # a booking can be made. Not just the latest message: a customer says "next Friday" and
    # then answers "Amelia Tan, 9123 4001, from Changi T3" in the next turn — the date that
    # needs confirming is one turn back. Found live: the single-message case was guarded
    # correctly, but this two-turn shape booked without ever naming the date.
    ambiguous_date_in_chat = any(
        chat.has_ambiguous_date(m.content or "") for m in history if m.role == "user"
    )

    # Tool loop. The first pass lets the model act; if it acted, the request is re-sent so
    # it can phrase the result. Each tool may run at most once per turn: a second
    # create_booking in one turn is a duplicate, which happened before this guard.
    for pass_no in range(3):
        try:
            # Retries once internally; raises only if the model still cannot answer.
            reply = await chat.call_model_with_retry(messages)
        except chat.ChatUnavailable as exc:
            # Never a 500: the message was received and the chat is working, only the
            # model is not. Anything the tools already did survives on the card; the text
            # is the one thing we cannot invent.
            log.warning("the chat model is unavailable: %s", exc)
            return ChatOut(
                reply=chat.FALLBACK_MESSAGE,
                booking=booking_out,
                remembered=remembered,
                forgotten=forgotten,
                knowledge_used={"fares": 0, "vehicles": 0, "policies": 0},
                memory_applied=bool(memory),
                model=os.getenv("OPENROUTER_MODEL", chat.DEFAULT_MODEL),
            )
        pending = [c for c in reply.tool_calls if c.name not in acted]
        if not pending:
            break

        messages.append({
            "role": "assistant",
            "content": reply.text,
            "tool_calls": [
                {"id": f"call_{i}", "type": "function",
                 "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                for i, c in enumerate(reply.tool_calls)
            ],
        })

        for i, call in enumerate(reply.tool_calls):
            if call.name in acted:
                messages.append({
                    "role": "tool",
                    "tool_call_id": f"call_{i}",
                    "content": json.dumps({"ok": False,
                        "error": "this action was already performed in this turn; do not repeat it"}),
                })
                continue
            acted.add(call.name)
            result: dict
            if call.name == "create_booking":
                # Only a REPEAT of the same trip is refused. A different date, route or
                # service is a new trip (a return journey, a second leg) and must go
                # through. When the trip does repeat, the existing booking is returned so
                # the customer still sees their card and keeps their reference.
                repeated: str | None = None
                if existing_reference:
                    prior = await _booking_summary(existing_reference)
                    if prior is not None and chat.same_trip(prior, call.arguments):
                        repeated = existing_reference
                        booking_out = booking_out or prior

                if repeated:
                    result = {
                        "ok": False,
                        "already_booked": True,
                        "reference": repeated,
                        "error": (
                            f"this exact trip is already booked ({repeated}) — do not "
                            "create it again. Tell the customer it is already booked, give "
                            "them that reference, and say it is awaiting staff confirmation."
                        ),
                    }
                    messages.append({
                        "role": "tool",
                        "tool_call_id": f"call_{i}",
                        "content": json.dumps(result),
                    })
                    continue

                # The date guard. When the customer said something that could be read two
                # ways ("next Friday", "the 27th"), the reply must state the exact date
                # before a booking may be created. A prompt instruction alone would be a
                # wish — the model can skip it — so the call is refused here and the model
                # is told why, which makes it say the date in its next reply.
                pickup_value = str(call.arguments.get("pickup_at") or "")
                # The date may have been read back in an earlier assistant turn — that is
                # the normal case when the customer confirms before giving their details —
                # so this turn's reply and the transcript before it both count.
                said_the_date = chat.states_date(reply.text or "", pickup_value) or any(
                    chat.states_date(m.content or "", pickup_value)
                    for m in history if m.role == "assistant"
                )
                if ambiguous_date_in_chat and not said_the_date:
                    result = {
                        "ok": False,
                        "needs_date_confirmation": True,
                        "error": (
                            "the customer's date could be read more than one way. Do NOT "
                            "book it yet: reply stating the exact date you would use "
                            '(e.g. "Friday 27 Nov — is that right?") and ask them to '
                            "confirm. Create the booking once they agree."
                        ),
                    }
                    messages.append({
                        "role": "tool",
                        "tool_call_id": f"call_{i}",
                        "content": json.dumps(result),
                    })
                    acted.discard("create_booking")   # it did not happen; allow it next turn
                    continue

                try:
                    # Reuse the existing booking route so a chat booking goes through the
                    # same validation, quoting and insertion as the form.
                    created = await create_booking(BookingIn(**call.arguments))
                    # Everything the card shows came back from create_booking, so there
                    # is no need for a second read here.
                    booking_out = ChatBooking(
                        reference=created.reference,
                        pickup_at=created.pickup_at,
                        vehicle_name=created.vehicle_name,
                        service_type=created.service_type,
                        quoted_total_cents=created.quoted_total_cents,
                        currency=created.currency,
                        pickup_location=call.arguments.get("pickup_location"),
                    )
                    result = {"ok": True, "reference": created.reference,
                              "pickup_at": created.pickup_at,
                              "vehicle": created.vehicle_name,
                              "total_cents": created.quoted_total_cents}
                except HTTPException as exc:
                    booking_error = str(exc.detail)
                    result = {"ok": False, "error": exc.detail}
                except Exception:
                    booking_error = "the booking could not be saved"
                    result = {"ok": False, "error": booking_error}


            elif call.name == "forget_customer_memory":
                target = call.arguments.get("phone") or body.phone or ""
                try:
                    removed = await chat.delete_memory(target)
                    # Only ever set true. The up-front forget may already have deleted the
                    # row, so this second pass would find nothing and must not undo it.
                    forgotten = forgotten or removed
                    result = {"ok": True, "deleted": forgotten,
                              "note": "details deleted" if forgotten else "nothing was stored"}
                except Exception:
                    result = {"ok": False, "error": "the stored details could not be deleted"}

            elif call.name == "save_customer_memory":
                # Consent gate: the model is told to ask first, and the server checks the
                # customer's own last message too, so a model that skips the question
                # still cannot write a row.
                if not chat.consent_given(latest_user):
                    result = {"ok": False,
                              "error": "the customer has not agreed to this yet — ask them first"}
                else:
                    save_attempted = True
                    try:
                        await chat.save_memory(
                            call.arguments.get("phone") or body.phone or "",
                            call.arguments.get("name"),
                            call.arguments.get("usual_pickup"),
                            call.arguments.get("preferred_vehicle"),
                        )
                        remembered = True
                        result = {"ok": True, "saved": True}
                    except Exception:
                        result = {"ok": False, "error": "memory could not be saved"}
            else:
                result = {"ok": False, "error": "unknown tool"}

            messages.append({
                "role": "tool",
                "tool_call_id": f"call_{i}",
                "content": json.dumps(result),
            })

    sel = chat.select_knowledge(latest_user)

    text = (reply.text or "").strip()
    if not text:
        if booking_out:
            text = _booking_reply(booking_out)
        elif booking_error:
            text = f"I couldn't create that booking: {booking_error}"
        else:
            text = "Sorry — could you say that again?"

    # A forget request is answered by the server, not left to the model to describe.
    if forget_note:
        text = forget_note
    # Honesty guard: the model said it saved something but no save happened. Overwrite the
    # claim rather than let it stand.
    elif not remembered and chat.claims_saved(text) and not save_attempted:
        text = chat.no_save_reply()

    if booking_out and booking_out.reference not in text:
        # The reference must reach the customer — it is both their tracking key and how a
        # later turn knows the trip is already booked. A model that answers with only the
        # "awaiting confirmation" phrase would otherwise leave them without one.
        text = f"{text}\n\nReference: {booking_out.reference}"

    # Decide the light now (the answers are already in flight), so the reply can ask for
    # contact details when a contactless case is about to be raised. The decision is pure.
    reference = (
        booking_out.reference if booking_out
        else chat.reference_in_transcript([m.content for m in history])
    )
    previous_assistant = chat.previous_assistant_message(history)
    try:
        result = triage.decide(await triage_task, booking_out is not None)
    except Exception:          # noqa: BLE001 — triage must never fail the chat
        log.warning("triage decision failed for a chat turn", exc_info=True)
        result = triage.decide(None, booking_out is not None)

    contact = cases_chat.contact_for(body.phone, latest_user)
    case_id: int | None = None
    follow_up_id: int | None = None
    if cases_chat.should_store(result):
        case_id = await cases_chat.store(
            latest_user,
            result,
            conversation_id=body.conversation_id,
            contact=contact,
            booking_reference=reference,
        )
        if case_id is not None:
            await notify.notify_red(await cases.get_case(case_id))
    elif body.conversation_id:
        # Not stored this time: the message may still be the one that carries the
        # reference or number an earlier case is waiting for.
        follow_up_id = await cases_chat.follow_up(
            latest_user, conversation_id=body.conversation_id
        )

    if cases_chat.needs_contact(result, booking_reference=reference, phone=contact):
        text = cases_chat.reply_with_contact_request(text, COMPANY["phone"])

    return ChatOut(
        reply=text,
        booking=booking_out,
        remembered=remembered,
        forgotten=forgotten,
        knowledge_used={
            "fares": len(sel.fares),
            "vehicles": len(sel.vehicles),
            "policies": len(sel.policies),
        },
        memory_applied=bool(memory),
        model=os.getenv("OPENROUTER_MODEL", chat.DEFAULT_MODEL),
        case_id=case_id,
        case_updated=follow_up_id,
        asked_for_contact=bool(text) and cases_chat.ASK_FOR_CONTACT_MARK in text,
    )


# ------------------------------------------------------------------- admin routes


# The case queue. `last_check` is process-local: Substrait has no scheduler, so the check
# runs when this page is opened and when staff press the button (see `checks`). It is
# advisory — the queue is always served, whether or not a check has run here yet.
_last_check_at: datetime | None = None

log = logging.getLogger(__name__)


async def _run_checks(base_url: str | None = None) -> CheckResult:
    """The acknowledgement check plus the 90-day case retention, in one pass.

    Both are "housekeeping that needs a clock", and both otherwise wait for someone to
    open the page — so they run together and the page can report one honest timestamp.
    """
    result = await checks.run(base_url=base_url)
    pruned = await cases.prune_resolved(cases.RETENTION_DAYS)
    return CheckResult(
        created=result["created"],
        pruned=pruned,
        ran_at=result["ran_at"],
        reminded=result.get("reminded", 0),
    )


@app.get(
    "/api/admin/cases",
    response_model=CaseList,
    dependencies=[Depends(require_admin)],
    summary="List the staff case queue",
)
async def admin_cases(request: Request, status: str | None = None):
    """Every case, RED first then AMBER then GREEN, newest first within a light.

    `status` picks a tab: `open` (the default: new + in progress), `all`, or one of the
    three statuses. Opening this also runs the acknowledgement check (throttled to once a
    minute per process), because Substrait has no scheduler.
    """
    _require_db()
    # Substrait has no scheduler, so opening the queue is when the check runs. The
    # throttle is per process and only guards rapid tab opens; the page also polls the
    # explicit /check endpoint every 5 minutes while it stays open.
    global _last_check_at
    ran = None
    now = _now_local()
    if _last_check_at is None or (now - _last_check_at).total_seconds() >= 60:
        try:
            ran = await _run_checks(_base_url(request))
            _last_check_at = now
        except Exception:      # noqa: BLE001 — a failed check must not hide the queue
            log.warning("acknowledgement check failed on queue open", exc_info=True)

    try:
        rows = await cases.list_cases(status)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return CaseList(
        cases=[CaseOut(**r, draft_whatsapp=(whatsapp.link_for(r.get("contact"), r["draft_reply"])
                                             if r.get("draft_reply") else None)) for r in rows],
        last_check=_iso(_last_check_at) if _last_check_at else None,
        last_scheduler_run=await state.get_time(state.LAST_SCHEDULER_RUN),
        scheduler_configured=bool(CHECK_TOKEN),
        triage_configured=bool(os.getenv("TYPESAFE_API_KEY", "").strip()),
        triage_key_length=len(os.getenv("TYPESAFE_API_KEY", "").strip()),
    )


@app.post(
    "/api/cases/run-check",
    response_model=CheckResult,
    summary="Run the acknowledgement check (scheduler)",
)
async def scheduler_run_check(request: Request, x_check_token: str | None = Header(default=None)):
    """The scheduler's entry point: same check as the button, authenticated differently.

    An EventBridge rule cannot hold the admin passcode — a passcode is for people — so this
    has its own secret. The comparison is constant-time: a token check that returns early
    leaks the secret a character at a time to anyone willing to time it.

    The body is ignored on purpose. EventBridge posts its own envelope (source, detail,
    time, …) and refusing it would mean every rule needed a matching schema here. The
    request is read and discarded rather than parsed.

    Safe every five minutes: cases are deduped by `open_key`, and each reminder is
    claimed with a conditional UPDATE, so a retry or an overlapping manual run adds
    nothing and sends nothing twice.
    """
    _require_db()
    if not CHECK_TOKEN:
        raise HTTPException(
            status_code=503,
            detail="The scheduler endpoint is not configured. Set CHECK_TOKEN in the app's settings.",
        )
    if not x_check_token or not hmac.compare_digest(x_check_token, CHECK_TOKEN):
        raise HTTPException(status_code=401, detail="Bad or missing check token.")

    # Drain an EventBridge envelope without trusting or parsing it.
    try:
        await request.body()
    except Exception:          # noqa: BLE001 — the body is not required
        pass

    try:
        result = await _run_checks(_base_url(request))
    except Exception as exc:   # noqa: BLE001
        log.warning("scheduler check failed", exc_info=True)
        raise HTTPException(status_code=503, detail="The check could not run just now.") from exc

    # Stored, so "last run by scheduler" survives a restart and is visible to the page.
    await state.stamp_now(state.LAST_SCHEDULER_RUN)
    return result


@app.post(
    "/api/admin/cases/check",
    response_model=CheckResult,
    dependencies=[Depends(require_admin)],
)
async def admin_run_check(request: Request):
    """Run the acknowledgement check and the retention sweep now (the page's button)."""
    _require_db()
    global _last_check_at
    try:
        result = await _run_checks(_base_url(request))
    except Exception as exc:   # noqa: BLE001
        log.warning("manual check failed", exc_info=True)
        raise HTTPException(status_code=503, detail="The check could not run just now.") from exc
    _last_check_at = _now_local()
    return result


async def _manual_case(body: NewCaseIn) -> CaseOut:
    """Triage a hand-logged contact and save it, the same way everything else is saved.

    Unavailable triage is saved here (DL6): a person typed this in and asked for it to be
    looked at, so the honest outcome is an AMBER "triage unavailable" case, not silence.
    """
    result = await run_in_threadpool(triage.triage, body.message, timeout=triage.BROWSER_TIMEOUT)
    case_id = await cases.create_case(
        origin=body.origin,
        contact=body.contact.strip(),
        message=body.message.strip(),
        intent=result.intent,
        urgency=result.urgency,
        mood=result.mood,
        send_now=result.send_now,
        light=result.light,
        reason=result.reason,
    )
    if case_id is None:
        # create_case only returns None for a duplicate open_key, and a manual case has
        # none — so this is a bug, not a dedupe, and saying so is better than a 500.
        raise HTTPException(status_code=503, detail="The case could not be saved.")
    created = await cases.get_case(case_id)
    await notify.notify_red(created)
    return CaseOut(**created)


@app.post(
    "/api/admin/cases",
    response_model=CaseOut,
    status_code=201,
    dependencies=[Depends(require_admin)],
    summary="Log a case by hand",
)
async def admin_create_case(body: NewCaseIn):
    """Save a contact staff took by WhatsApp, email or phone.

    The message is triaged like any other, and an unavailable triage still saves the case
    as AMBER with the reason `triage unavailable`.
    """
    _require_db()
    return await _manual_case(body)


@app.get(
    "/api/admin/cases/{case_id}/whatsapp",
    response_model=WhatsAppLink,
    dependencies=[Depends(require_admin)],
    summary="Prepare a WhatsApp message for the driver",
)
async def admin_case_whatsapp(case_id: int, request: Request, role: str = "driver"):
    """A prepared wa.me link for the driver or the passenger on this case's booking.

    Each role gets **its own** link: a driver must not be able to acknowledge on the
    passenger's behalf, or the acknowledgement stops meaning anything.

    Nothing is sent: the link opens WhatsApp with the message typed in, and staff press
    Send. When the person's phone is not on the booking there is a `problem` instead of a
    URL, so the button can say what is missing rather than being mysteriously disabled.
    """
    _require_db()
    if role not in acks.ROLES:
        raise HTTPException(status_code=422, detail=f"Unknown role '{role}'.")
    case = await cases.get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found.")
    if not case["booking_reference"]:
        raise HTTPException(status_code=404, detail="This case has no booking.")
    booking = await db.fetch_one(
        "SELECT id, reference, pickup_at, pickup_location, customer_email, "
        "driver_phone, customer_phone "
        "FROM bookings WHERE reference = %s",
        (case["booking_reference"],),
    )
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found.")

    # The passenger's number is the booking's own contact number; the driver's is the
    # column staff fill in on the dispatch board.
    if role == "driver":
        phone = booking.get("driver_phone")
        missing = "no driver phone on the booking"
        unusable = "the driver's phone number is not usable for WhatsApp"
    else:
        phone = booking.get("customer_phone")
        missing = "no passenger phone on the booking"
        unusable = "the passenger's phone number is not usable for WhatsApp"

    problem = None
    if not (phone or "").strip():
        problem = missing
    tokens = await acks.ensure_tokens(int(booking["id"]))
    if role not in tokens:
        problem = problem or f"the {role}'s acknowledgement link could not be created"

    link = None
    if problem is None:
        link = whatsapp.url(
            phone=phone,
            reference=booking["reference"],
            pickup_at=booking["pickup_at"],
            pickup_location=booking["pickup_location"],
            ack_url=f"{_base_url(request)}/ack/{tokens[role]}",
        )
        if link is None:
            problem = unusable
    return WhatsAppLink(link=link, problem=problem)


@app.get(
    "/api/admin/whatsapp/due",
    response_model=WhatsAppDueList,
    dependencies=[Depends(require_admin)],
    summary="Scheduler reminders due now, prepared as WhatsApp messages",
)
async def admin_whatsapp_due(request: Request):
    """The same reminders the scheduler emails (T-60 acknowledgement, T-15 arrival), each as
    a wa.me link with the message typed in, for the people who have not yet done their part.

    In click mode nothing is sent by the app: staff open the link and press Send, then the
    item is ticked off with POST /api/admin/whatsapp/sent.
    """
    _require_db()
    now = chat.service_now()
    base = _base_url(request)
    items: list[WhatsAppDue] = []
    due_rows = [(b, checks.reminders_due(b, now)) for b in await checks.candidates(now)]
    due_rows += [(b, [checks.RULE_FEEDBACK]) for b in await checks.feedback_candidates(now)
                 if checks.feedback_due(b, now)]
    for booking, rules in due_rows:
        booking_id = int(booking["booking_id"])
        for rule in rules:
            kind = checks.RULE_REMINDER[rule]
            for role, phone in whatsapp.wanted(booking, kind):
                tokens = await acks.ensure_tokens(booking_id)
                problem, link = None, None
                if not (phone or "").strip():
                    problem = f"no {role} phone on the booking"
                elif role not in tokens:
                    problem = f"the {role}'s acknowledgement link could not be created"
                else:
                    text = whatsapp.reminder_text(
                        kind=kind, role=role, reference=booking.get("reference") or "",
                        pickup_at=booking["pickup_at"],
                        pickup_location=booking.get("pickup_location") or "",
                        link=f"{base}/ack/{tokens[role]}",
                    )
                    link = whatsapp.link_for(phone, text)
                    if link is None:
                        problem = f"the {role}'s phone number is not usable for WhatsApp"
                sent = await reminder_log.get(booking_id, whatsapp.log_kind(kind, role))
                items.append(WhatsAppDue(
                    booking_id=booking_id, reference=booking.get("reference") or "",
                    pickup_at=str(booking["pickup_at"]).replace(" ", "T")[:16],
                    kind=kind, role=role, link=link, problem=problem,
                    sent_at=(sent or {}).get("sent_at"),
                ))
    # Booking confirmations (Confirm pressed, driver assigned), until staff tick them off.
    for booking in await confirmations.candidates(now):
        booking_id = int(booking["booking_id"])
        tokens = await acks.ensure_tokens(booking_id)
        for role in confirmations.ROLES:
            kind_key = confirmations.whatsapp_kind(role)
            sent = await reminder_log.get(booking_id, kind_key)
            if sent:
                continue                   # ticked off: no longer due
            phone = booking.get("driver_phone" if role == "driver" else "customer_phone")
            problem, link = None, None
            if not (phone or "").strip():
                problem = f"no {role} phone on the booking"
            elif role not in tokens:
                problem = f"the {role}'s link could not be created"
            else:
                told_early = role == "passenger" and bool(
                    await reminder_log.get(booking_id, confirmations.EARLY)
                    or await reminder_log.get(booking_id, confirmations.WA_KINDS["early"][0]))
                link = whatsapp.link_for(phone, confirmations.whatsapp_text(
                    booking, role, f"{base}/ack/{tokens[role]}", driver_update=told_early))
                if link is None:
                    problem = f"the {role}'s phone number is not usable for WhatsApp"
            items.append(WhatsAppDue(
                booking_id=booking_id, reference=booking.get("reference") or "",
                pickup_at=str(booking["pickup_at"]).replace(" ", "T")[:16],
                kind=confirmations.KIND, role=role, link=link, problem=problem, sent_at=None,
            ))
    # Passenger: "booking received" and "confirmed, driver to follow" (5 Dec 2026), the
    # WhatsApp twins of those emails, until staff tick them off.
    for it in await confirmations.whatsapp_passenger_due(now, base):
        b = it["booking"]
        items.append(WhatsAppDue(
            booking_id=int(b["booking_id"]), reference=b.get("reference") or "",
            pickup_at=str(b["pickup_at"]).replace(" ", "T")[:16], kind=it["kind"], role="passenger",
            link=it["link"], problem=it["problem"], sent_at=None,
        ))
    # Job offers to drivers (4 Dec 2026), until staff tick them off or the job is taken.
    for o in await offers.whatsapp_due():
        link = whatsapp.link_for(o["driver_phone"], offers.whatsapp_text(o, f"{base}/offer/{o['token']}"))
        items.append(WhatsAppDue(
            booking_id=int(o["booking_id"]), reference=o.get("reference") or "",
            pickup_at=str(o["pickup_at"]).replace(" ", "T")[:16], kind="offer", role="driver",
            link=link, problem=None if link else f"{o['driver_name']} has no usable phone",
            sent_at=None, offer_id=int(o["id"]), driver_name=o["driver_name"],
        ))
    return WhatsAppDueList(mode=whatsapp.mode(), items=items)


@app.post(
    "/api/admin/whatsapp/sent",
    dependencies=[Depends(require_admin)],
    summary="Tick off a WhatsApp reminder staff have sent",
)
async def admin_whatsapp_sent(body: WhatsAppSentIn):
    """Recorded once per booking, reminder and person, in the same table as the emails."""
    _require_db()
    now = chat.service_now()
    if body.kind == "offer":
        if body.offer_id is None:
            raise HTTPException(status_code=422, detail="Which offer? offer_id is missing.")
        await offers.mark_whatsapp(body.offer_id, now)
        return {"sent_at": now.strftime("%Y-%m-%dT%H:%M:%S")}
    if body.kind in confirmations.WA_KINDS:
        kind = confirmations.WA_KINDS[body.kind][1]
    else:
        kind = (confirmations.whatsapp_kind(body.role) if body.kind == confirmations.KIND
                else whatsapp.log_kind(body.kind, body.role))
    if await reminder_log.claim(body.booking_id, kind, now):
        await reminder_log.record(body.booking_id, kind, reminder_log.STATE_SENT, "WhatsApp, sent by staff")
    sent = await reminder_log.get(body.booking_id, kind)
    return {"sent_at": (sent or {}).get("sent_at")}


@app.patch(
    "/api/admin/cases/{case_id}",
    response_model=CaseOut,
    dependencies=[Depends(require_admin)],
)
async def admin_update_case(case_id: int, body: CaseStatusUpdate):
    _require_db()
    if body.status not in cases.STATUSES:
        raise HTTPException(status_code=422, detail=f"Unknown status '{body.status}'.")
    # Existence is decided by the read-back inside set_status, not by an affected-row
    # count: MySQL reports 0 for a no-op UPDATE (same status twice).
    updated = await cases.set_status(case_id, body.status)
    if updated is None:
        raise HTTPException(status_code=404, detail="Case not found.")
    return CaseOut(**updated)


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


@app.get(
    "/api/admin/customer-memory",
    response_model=CustomerMemoryList,
    dependencies=[Depends(require_admin)],
)
async def admin_customer_memory():
    """What the booking chat has remembered, for support and for honouring a deletion.

    Read-only, and the phone number is masked to its last four digits: the store is
    keyed by a full number, but nothing in this response exposes one.
    """
    _require_db()
    rows = await db.fetch_all(
        """
        SELECT phone, customer_name, usual_pickup, preferred_vehicle,
               consent_at, created_at, updated_at
        FROM customer_memory
        ORDER BY updated_at DESC
        LIMIT 500
        """
    )
    return CustomerMemoryList(
        table="customer_memory",
        columns=[
            "phone", "customer_name", "usual_pickup", "preferred_vehicle",
            "consent_at", "created_at", "updated_at",
        ],
        total=len(rows),
        rows=[
            CustomerMemoryRow(
                phone_masked=_mask_phone(r["phone"]),
                # Canonical key, so a Delete button posts back exactly what the row
                # was stored under (legacy rows may lack the '+').
                phone_key=chat._normalise_phone(r["phone"] or "").lstrip("+"),
                customer_name=r["customer_name"],
                usual_pickup=r["usual_pickup"],
                preferred_vehicle=r["preferred_vehicle"],
                consent_at=_iso(r["consent_at"]),
                created_at=_iso(r["created_at"]),
                updated_at=_iso(r["updated_at"]),
            )
            for r in rows
        ],
    )


class MemoryDeleted(BaseModel):
    deleted: bool
    phone_masked: str


class RetentionResult(BaseModel):
    retention_months: int
    cutoff: str
    deleted: int


@app.delete(
    "/api/admin/customer-memory/{phone_digits}",
    response_model=MemoryDeleted,
    dependencies=[Depends(require_admin)],
)
async def admin_delete_customer_memory(phone_digits: str):
    """Delete one customer's memory row. Identified by the phone number it is keyed by."""
    _require_db()
    removed = await chat.delete_memory(phone_digits)
    return MemoryDeleted(deleted=removed, phone_masked=_mask_phone(phone_digits))


@app.post(
    "/api/admin/customer-memory/purge",
    response_model=RetentionResult,
    dependencies=[Depends(require_admin)],
)
async def admin_purge_customer_memory():
    """Apply the retention rule now: remove rows unused for RETENTION_MONTHS."""
    _require_db()
    cutoff = chat.service_now() - timedelta(days=int(chat.RETENTION_MONTHS * 30.44))
    removed = await chat.purge_stale_memory()
    return RetentionResult(
        retention_months=chat.RETENTION_MONTHS,
        cutoff=_iso(cutoff),
        deleted=removed,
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
async def admin_update_booking(booking_id: int, body: StatusUpdate, request: Request):
    return await _update_booking(booking_id, body, request, "aws")


async def _update_booking(booking_id: int, body: StatusUpdate, request: Request, source: str):
    """A save on the dispatch board, or the same change from Power Automate (flow D,
    source "dataverse"), which is then not sent back to Power Automate."""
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
    if body.driver_phone is not None:
        sets.append("driver_phone = %s")
        args.append(body.driver_phone.strip() or None)
    if body.driver_email is not None:
        sets.append("driver_email = %s")
        args.append(body.driver_email.strip().lower() or None)
    if body.driver_plate is not None:
        sets.append("driver_plate = %s")
        args.append(re.sub(r"\s+", "", body.driver_plate).upper() or None)
    if body.admin_notes is not None:
        sets.append("admin_notes = %s")
        args.append(body.admin_notes.strip() or None)
    if body.test_booking is not None:
        sets.append("test_booking = %s")
        args.append(int(body.test_booking))
    if body.passenger_gender is not None:
        sets.append("passenger_gender = %s")
        args.append(None if body.passenger_gender == "unknown" else body.passenger_gender)
    if body.passenger_smoker is not None:
        sets.append("passenger_smoker = %s")
        args.append({"yes": 1, "no": 0}.get(body.passenger_smoker))
    if body.driver_gender_pref is not None:
        sets.append("driver_gender_pref = %s")
        args.append(body.driver_gender_pref)
    if body.non_smoking_driver is not None:
        sets.append("non_smoking_driver = %s")
        args.append(int(body.non_smoking_driver))
    if not sets:
        raise HTTPException(status_code=422, detail="Nothing to update.")

    # MySQL reports 0 affected rows when the UPDATE is a no-op (same values), so
    # existence is decided by the read-back, not by the affected count.
    existing = await db.fetch_one(
        "SELECT id, driver_name, driver_email, driver_plate FROM bookings WHERE id = %s", (booking_id,)
    )
    if existing is None:
        raise HTTPException(status_code=404, detail="Booking not found.")

    args.append(booking_id)
    await db.execute(f"UPDATE bookings SET {', '.join(sets)} WHERE id = %s", tuple(args))
    await _stamp_milestones(booking_id)
    if body.driver_phone is not None or body.driver_name is not None:
        await _link_register_driver(booking_id)

    # A different driver means a different person holding the link. Reassigning the token
    # is what stops the old driver acknowledging — or worse, marking themselves arrived —
    # for a trip that is no longer theirs. Compared after stripping, so saving the form
    # with the same name does not rotate a link that was already sent.
    before = (existing.get("driver_name") or "").strip()
    after = (body.driver_name or "").strip() if body.driver_name is not None else before
    if body.driver_name is not None and after != before:
        await acks.reassign_driver(booking_id, before or None)
        await confirmations.release_driver(booking_id)
    elif body.driver_email is not None and \
            (body.driver_email.strip().lower() != (existing.get("driver_email") or "").strip().lower()):
        # Same driver, new address (e.g. a typo fixed): email the job to the new address.
        await confirmations.release_driver_email(booking_id)
    if after == before and before:
        plate_now = await db.fetch_one("SELECT driver_plate FROM bookings WHERE id = %s", (booking_id,))
        if ((plate_now or {}).get("driver_plate") or "") != (existing.get("driver_plate") or ""):
            # Same driver, car plate added or changed: the passenger gets the driver's details again.
            await confirmations.release_passenger(booking_id)

    row = await db.fetch_one("SELECT * FROM bookings WHERE id = %s", (booking_id,))
    # Confirmed with a driver: tell the driver and the passenger now, not at T-60.
    await confirmations.send({**dict(row), "booking_id": booking_id},
                             _base_url(request), chat.service_now())
    # The same change to Dataverse, so Power Automate's flows run too (7 Dec 2026).
    sync_out.booking_changed_soon(dict(row), source)
    return _row_to_booking(row)


def _intake_token_ok(given: str | None, expected: str) -> bool:
    """The token as Power Automate sends it, minus any spaces or line breaks a phone copy
    added (7 Dec 2026: a token pasted into a flow header arrived wrapped). Tokens never
    contain whitespace, so removing it cannot make a wrong token right."""
    cleaned = "".join(str(given or "").split())
    return bool(cleaned) and hmac.compare_digest(cleaned, "".join(expected.split()))


class BookingUpdateIn(StatusUpdate):
    booking_id: str = Field(min_length=3, max_length=60)


_DATAVERSE_STATUS = {"pending confirmation": "pending", "pending": "pending", "confirmed": "confirmed",
                     "in progress": "in_progress", "in_progress": "in_progress", "dispatched": "in_progress",
                     "on the road": "in_progress", "completed": "completed", "complete": "completed",
                     "cancelled": "cancelled", "canceled": "cancelled"}


def _dataverse_status(word: str | None) -> str | None:
    """A BookingStatus value from Dataverse as one of the booking app's five, or None."""
    return _DATAVERSE_STATUS.get(" ".join(str(word or "").replace("_", " ").split()).lower())


_STATUS_ORDER = {"pending": 0, "confirmed": 1, "in_progress": 2, "completed": 3}


def _status_moves_forward(now: str | None, new: str) -> bool:
    """8 Dec 2026: a status from Dataverse only moves a booking forward (or cancels it). A late
    echo of an older change, such as "Pending Confirmation" arriving after Confirm, is ignored."""
    if new == "cancelled" or now not in _STATUS_ORDER or new not in _STATUS_ORDER:
        return new != now
    return _STATUS_ORDER[new] > _STATUS_ORDER[now]


@app.post("/api/intake/booking-update", summary="A dispatch change made in Power Apps / Dataverse")
async def intake_booking_update(body: BookingUpdateIn, request: Request,
                                x_intake_token: str | None = Header(default=None)):
    """Flow D (7 Dec 2026): a booking confirmed, given a driver or car plate, or cancelled in
    the Power App. Applied exactly as a save on the dispatch board (so the AWS emails and
    WhatsApps go too), and not sent back to Power Automate."""
    expected = os.getenv("INTAKE_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="The intake is not configured. Set INTAKE_TOKEN in the app's settings.")
    if not _intake_token_ok(x_intake_token, expected):
        raise HTTPException(status_code=401, detail="Bad or missing intake token.")
    _require_db()
    key = body.booking_id.strip()
    booking = await db.fetch_one(
        "SELECT id, status FROM bookings WHERE external_ref = %s OR reference = %s", (key, key.upper()))
    if booking is None:
        raise HTTPException(status_code=404, detail="No booking with that ID.")
    data = body.model_dump(exclude={"booking_id"}, exclude_unset=True)
    # Dataverse keeps its own words ("Pending Confirmation", "In Progress"); a word that is not
    # one of the five is ignored rather than refused, so the flow can send the column as it is.
    if "status" in data:
        data["status"] = _dataverse_status(data["status"])
        if data["status"] is None or not _status_moves_forward(booking.get("status"), data["status"]):
            data.pop("status")
    # 8 Dec 2026: an empty column in Dataverse never wipes what the dispatch board holds. The
    # flow fires on every change to the row, often before AWS's own copy has reached it.
    for field in ("driver_name", "driver_phone", "driver_email", "driver_plate"):
        if field in data and not (data[field] or "").strip():
            data.pop(field)
    if not data:
        row = await db.fetch_one("SELECT * FROM bookings WHERE id = %s", (booking["id"],))
        return _row_to_booking(row) if row else {"id": booking["id"], "unchanged": True}
    changes = StatusUpdate(**data)
    if body.driver_phone is not None and body.driver_phone.strip().isdigit():
        # DriverTable keeps mobiles as 65XXXXXXXX: give the booking a +, as staff type it.
        changes.driver_phone = "+" + body.driver_phone.strip()
    return await _update_booking(int(booking["id"]), changes, request, "dataverse")


# ------------------------------------------------------------------ drivers and offers (4 Dec 2026)

def _driver_out(d: dict, base: str | None = None) -> dict:
    out = {k: d.get(k) for k in ("id", *drivers.FIELDS, "external_ref")}
    out["updated_at"] = str(d.get("updated_at") or "") or None
    out["updated_by"] = d.get("updated_by")
    out["summary"] = drivers.summary(d)
    if base:
        out["profile_link"] = f"{base}/driver/{d['profile_token']}"
    return out


@app.get("/api/admin/drivers", dependencies=[Depends(require_admin)])
async def admin_drivers(request: Request):
    _require_db()
    base = _base_url(request)
    return await _staff_drivers(await drivers.list_all(), base)


async def _staff_drivers(rows: list[dict], base: str) -> list[dict]:
    """Drivers as the staff page shows them: with star rating and the first-batch flag. Used
    for the list and for the answer to an add or an edit, so the card never loses its stars."""
    stars = await drivers.ratings([int(d["id"]) for d in rows])
    out = []
    for d in rows:
        item = _driver_out(d, base)
        item["stars"] = stars[int(d["id"])]["stars"]
        item["ratings"] = stars[int(d["id"])]["count"]
        item["accepts_everything"] = drivers.accepts_everything(d)
        out.append(item)
    return out


@app.post("/api/admin/drivers", status_code=201, dependencies=[Depends(require_admin)])
async def admin_create_driver(body: DriverIn, request: Request):
    _require_db()
    try:
        d = await drivers.create(body.model_dump(exclude_none=True), chat.service_now(), "staff")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    sync_out.driver_changed_soon(d)
    return (await _staff_drivers([d], _base_url(request)))[0]


@app.patch("/api/admin/drivers/{driver_id}", dependencies=[Depends(require_admin)])
async def admin_update_driver(driver_id: int, body: DriverIn, request: Request):
    _require_db()
    if await drivers.get(driver_id) is None:
        raise HTTPException(status_code=404, detail="No such driver.")
    try:
        d = await drivers.update(driver_id, body.model_dump(exclude_unset=True), chat.service_now(), "staff")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    sync_out.driver_changed_soon(d)
    return (await _staff_drivers([d], _base_url(request)))[0]


@app.get("/api/driver/{token}")
async def driver_profile(token: str):
    """A driver's own profile page, by their private link."""
    _require_db()
    d = await drivers.by_token(token)
    if d is None:
        raise HTTPException(status_code=404, detail="This link is not valid.")
    out = _driver_out(d)
    out.pop("priority_rank", None)
    out.pop("external_ref", None)
    return out


@app.put("/api/driver/{token}")
async def driver_profile_update(token: str, body: DriverIn):
    _require_db()
    d = await drivers.by_token(token)
    if d is None:
        raise HTTPException(status_code=404, detail="This link is not valid.")
    try:
        d = await drivers.update(int(d["id"]), body.model_dump(exclude_unset=True), chat.service_now(),
                                 "driver", allowed=drivers.SELF_FIELDS)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    sync_out.driver_changed_soon(d)
    out = _driver_out(d)
    out.pop("priority_rank", None)
    out.pop("external_ref", None)
    return out


@app.post("/api/intake/drivers")
async def intake_driver(body: DriverIn, x_intake_token: str | None = Header(default=None)):
    """A driver change from Dataverse (Microsoft Form or Power App), matched by phone."""
    _require_db()
    expected = os.getenv("INTAKE_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="The intake is not configured. Set INTAKE_TOKEN.")
    if not _intake_token_ok(x_intake_token, expected):
        raise HTTPException(status_code=401, detail="Bad or missing intake token.")
    if not body.phone:
        raise HTTPException(status_code=422, detail="A driver from Dataverse needs a phone.")
    values = body.model_dump(exclude_unset=True)
    try:
        d = await drivers.upsert_from_dataverse(values, chat.service_now())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"id": d["id"], "name": d["name"]}


@app.post("/api/admin/bookings/{booking_id}/offers", dependencies=[Depends(require_admin)])
async def admin_start_offers(booking_id: int, request: Request):
    """Offer the booking to drivers in batches until one accepts."""
    _require_db()
    try:
        return await offers.start(booking_id, chat.service_now(), _base_url(request))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/api/admin/bookings/{booking_id}/offers", dependencies=[Depends(require_admin)])
async def admin_stop_offers(booking_id: int):
    _require_db()
    await offers.stop(booking_id, chat.service_now())
    return await offers.status(booking_id)


@app.get("/api/admin/bookings/{booking_id}/offers", dependencies=[Depends(require_admin)])
async def admin_offer_status(booking_id: int):
    _require_db()
    return await offers.status(booking_id)


async def _offer_view(token: str) -> dict:
    o = await offers.by_token(token)
    if o is None:
        raise HTTPException(status_code=404, detail="This offer link is not valid.")
    b = await db.fetch_one("SELECT * FROM bookings WHERE id = %s", (o["booking_id"],))
    b = dict(b) if b else {}
    taken = o["response"] == "withdrawn" or (
        o["response"] == "pending" and (b.get("driver_name") or "").strip())
    return {
        "reference": b.get("reference"),
        "pickup_at": str(b.get("pickup_at") or "").replace(" ", "T")[:16],
        "lines": offers.offer_lines(b) if b else [],
        "driver_name": o["driver_name"],
        "response": "taken" if taken else o["response"],
        "profile_token": o["profile_token"],
    }


@app.get("/api/offer/{token}")
async def offer_view(token: str):
    _require_db()
    return await _offer_view(token)


@app.post("/api/offer/{token}")
async def offer_answer(token: str, body: OfferIn, request: Request):
    """Accept or decline a job offer. The first acceptance wins; then the usual workflow."""
    _require_db()
    now = chat.service_now()
    if body.action == "decline":
        await offers.decline(token, now)
        return await _offer_view(token)
    outcome, booking_id = await offers.accept(token, now)
    if outcome == "unknown":
        raise HTTPException(status_code=404, detail="This offer link is not valid.")
    if outcome == "accepted" and booking_id is not None:
        # Same steps as staff saving a driver on the dispatch board.
        try:
            await acks.reassign_driver(booking_id, None)
            await confirmations.release_driver(booking_id)
            await _stamp_milestones(booking_id)
            row = await db.fetch_one("SELECT * FROM bookings WHERE id = %s", (booking_id,))
            await confirmations.send({**dict(row), "booking_id": booking_id}, _base_url(request), now)
            sync_out.booking_changed_soon(dict(row))      # and to Dataverse (7 Dec 2026)
        except Exception:                      # noqa: BLE001 — the driver has the job either way
            log.warning("after-accept steps failed for booking %s", booking_id, exc_info=True)
    return await _offer_view(token)


async def _store_preferences(reference: str, body) -> None:
    """Gender and smoking (V18), kept out of the long INSERT so it stays readable."""
    try:
        await db.execute(
            """UPDATE bookings SET passenger_gender = %s, passenger_smoker = %s,
                      driver_gender_pref = %s, non_smoking_driver = %s WHERE reference = %s""",
            (body.passenger_gender, None if body.passenger_smoker is None else int(body.passenger_smoker),
             body.driver_gender_pref, int(body.non_smoking_driver), reference))
    except Exception:                          # noqa: BLE001 — before V18 runs, or a test stub
        log.warning("booking preferences not stored for %s", reference, exc_info=True)


async def _link_register_driver(booking_id: int) -> None:
    """A driver typed on the dispatch board is matched to the register by mobile, so the
    passenger's star rating counts towards that driver (4 Dec 2026)."""
    try:
        row = await db.fetch_one("SELECT driver_phone, driver_name FROM bookings WHERE id = %s", (booking_id,))
        d = await drivers.by_phone(row.get("driver_phone")) if row else None
        await db.execute("UPDATE bookings SET driver_id = %s WHERE id = %s",
                         (int(d["id"]) if d else None, booking_id))
        if d:
            # Missing car plate or email filled from the driver register (6 Dec 2026).
            await db.execute(
                "UPDATE bookings SET driver_plate = COALESCE(NULLIF(driver_plate, ''), %s), "
                "driver_email = COALESCE(NULLIF(driver_email, ''), %s) WHERE id = %s",
                (d.get("car_plate") or None, d.get("email") or None, booking_id))
    except Exception:                          # noqa: BLE001 — before V17 runs, or a test stub
        log.warning("register link skipped for %s", booking_id, exc_info=True)


async def _stamp_milestones(booking_id: int) -> None:
    """First confirmed, first driver assigned, completed: each stamped once (V16), for the
    Results page. COALESCE keeps the first time; a Reopen does not move it."""
    now = chat.service_now()
    try:
        await db.execute(
            """
            UPDATE bookings SET
              confirmed_at = CASE WHEN status IN ('confirmed','in_progress','completed')
                                  THEN COALESCE(confirmed_at, %s) ELSE confirmed_at END,
              driver_assigned_at = CASE WHEN driver_name IS NOT NULL AND driver_name <> ''
                                        THEN COALESCE(driver_assigned_at, %s) ELSE driver_assigned_at END,
              completed_at = CASE WHEN status = 'completed'
                                  THEN COALESCE(completed_at, %s) ELSE completed_at END
            WHERE id = %s
            """,
            (now, now, now, booking_id),
        )
    except Exception:                          # noqa: BLE001 — before V16 runs, or a test stub
        logging.getLogger(__name__).warning("milestone stamp skipped for %s", booking_id, exc_info=True)


class ResultsSettings(BaseModel):
    live_from: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    baseline: dict[str, float | None] | None = None


@app.get("/api/admin/results", dependencies=[Depends(require_admin)])
async def admin_results():
    """Business results, month by month, test bookings left out."""
    _require_db()
    return await results.report()


@app.put("/api/admin/results/settings", dependencies=[Depends(require_admin)])
async def admin_results_settings(body: ResultsSettings):
    """Go-live date and the "before AI" numbers typed in by the owner."""
    _require_db()
    if body.live_from is not None:
        await results.set_live_from(date.fromisoformat(body.live_from) if body.live_from else None)
    if body.baseline is not None:
        await results.set_baseline(body.baseline)
    return await results.report()


@app.post("/api/admin/verify", status_code=204, dependencies=[Depends(require_admin)])
def admin_verify():
    """Cheap endpoint the dispatch board calls to check the passcode."""
    return Response(status_code=204)