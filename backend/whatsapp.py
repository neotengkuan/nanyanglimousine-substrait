"""The "WhatsApp driver" message — built here, sent by a human.

The app never messages anyone (out of scope). It prepares a wa.me link whose text box
already holds the booking reference, the pickup time and place, and the driver's own
acknowledgement link; staff press Send in WhatsApp.

Everything here is a pure string function so the encoding is testable: a number with a
stray space, a `+`, or a `&` in the pickup place would otherwise produce a link that looks
right and opens the wrong chat.
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from urllib.parse import quote

WHATSAPP_BASE = "https://wa.me"


def normalise_number(phone: str | None) -> str | None:
    """wa.me wants digits only, country code included: '+65 9123 4567' -> '6591234567'."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 8:
        # A local number with no country code cannot be reached from wa.me; refuse rather
        # than send staff to a broken chat.
        return None
    if len(digits) == 8 and digits[0] in "3689":
        # A Singapore number typed without +65 (how most customers give it): wa.me needs
        # the country code, or the link opens a chat with a number that does not exist.
        return "65" + digits
    return digits


def _when(pickup_at: datetime | str) -> str:
    if isinstance(pickup_at, datetime):
        return pickup_at.strftime("%Y-%m-%d %H:%M")
    return str(pickup_at).replace("T", " ")[:16]


def message_text(
    *,
    reference: str,
    pickup_at: datetime | str,
    pickup_location: str,
    ack_url: str,
) -> str:
    """The message body. One job: the driver can act on it without opening anything else."""
    return (
        f"Nanyang Limousine — booking {reference}\n"
        f"Pickup {_when(pickup_at)}\n"
        f"At {pickup_location}\n"
        f"Please acknowledge here: {ack_url}"
    )


def url(
    *,
    phone: str | None,
    reference: str,
    pickup_at: datetime | str,
    pickup_location: str,
    ack_url: str,
) -> str | None:
    """A wa.me link, or None when there is no usable number.

    `quote(..., safe="")` is deliberate: the text is a query-string *value*, so `&`, `=`,
    `?` and `+` inside a pickup place must all be encoded or the link breaks.
    """
    number = normalise_number(phone)
    if number is None:
        return None
    text = message_text(
        reference=reference,
        pickup_at=pickup_at,
        pickup_location=pickup_location,
        ack_url=ack_url,
    )
    return f"{WHATSAPP_BASE}/{number}?text={quote(text, safe='')}"

# ---------------------------------------------------------------------------------------
# Reminders on WhatsApp (2 Dec 2026).
#
# The scheduler's reminders (T-60 acknowledgement, T-15 arrival) go by email from
# `reminders`. The same reminders are also offered on WhatsApp. Two modes, one setting:
#
#   WHATSAPP_MODE=click     (default) staff press Send: the Cases page lists the reminders
#                           due, each a wa.me link with the message typed in.
#   WHATSAPP_MODE=business  automatic sending through a WhatsApp Business Account linked to
#                           AWS End User Messaging Social. Not connected yet: until it is,
#                           `business_ready()` is False and click mode is used.
#
# The message text is built here once, so both modes send the same words.
# ---------------------------------------------------------------------------------------
KIND_ACK = "ack"
KIND_ARRIVAL = "arrival"
KIND_FEEDBACK = "feedback"


def mode() -> str:
    """'click' or 'business'. Business needs its settings; without them it falls back."""
    wanted = (os.environ.get("WHATSAPP_MODE") or "click").strip().lower()
    return "business" if wanted == "business" and business_ready() else "click"


def business_ready() -> bool:
    """True once a WhatsApp Business number is linked in AWS End User Messaging Social."""
    return bool((os.environ.get("WHATSAPP_ORIGINATION_ID") or "").strip())


def log_kind(kind: str, role: str) -> str:
    """The `booking_reminders.kind` for one WhatsApp reminder (column is 16 characters)."""
    short = {KIND_ARRIVAL: "arr", KIND_FEEDBACK: "fb"}.get(kind, "ack")
    return f"wa_{short}_{role}"[:16]


def _wanted_all(booking: dict, kind: str) -> list[tuple[str, str | None]]:
    """(role, phone) for everyone this reminder concerns. Pure; mirrors the email rule:
    only people who have not yet done their part, and arrival is for the driver only."""
    stamp = {KIND_ARRIVAL: "arrived_at", KIND_FEEDBACK: "rated_at"}.get(kind, "acked_at")
    out: list[tuple[str, str | None]] = []
    if kind in (KIND_ARRIVAL, KIND_FEEDBACK):
        if booking.get(f"driver_{stamp}") is None:
            out.append(("driver", booking.get("driver_phone")))
        if booking.get(f"passenger_{stamp}") is None:
            out.append(("passenger", booking.get("customer_phone")))
        return out
    if booking.get("driver_acked_at") is None:
        out.append(("driver", booking.get("driver_phone")))
    if booking.get("passenger_acked_at") is None:
        out.append(("passenger", booking.get("customer_phone")))
    return out


def reminder_text(*, kind: str, role: str, reference: str, pickup_at: datetime | str,
                  pickup_location: str, link: str) -> str:
    """The reminder as one short WhatsApp message, matching the email's content."""
    details = f"\nUpdate your details: {link}#details"
    if kind == KIND_FEEDBACK:
        first, action, details = ("How was your trip? Please rate it 1 to 5 stars.",
                                  "Rate the trip here", "")
    elif kind == KIND_ARRIVAL and role == "driver":
        first, action = ("Pickup in 15 minutes. Press \"I've arrived\" when you reach the pickup point.",
                         "I've arrived")
    elif kind == KIND_ARRIVAL:
        first, action = ("Your chauffeur is on the way. Press \"I've arrived\" when you reach the pickup point.",
                         "I've arrived")
    elif role == "driver":
        first, action = "You have a pickup to confirm.", "Please acknowledge here"
    else:
        first, action = "Your chauffeur pickup is coming up.", "Please acknowledge here"
    return (
        f"Nanyang Limousine — booking {reference}\n"
        f"{first}\n"
        f"Pickup {_when(pickup_at)} (Singapore time)\n"
        f"At {pickup_location or '—'}\n"
        f"{action}: {link}"
        f"{details}"
    )


def link_for(phone: str | None, text: str) -> str | None:
    """A wa.me link for any prepared text, or None when the number is not usable."""
    number = normalise_number(phone)
    if number is None:
        return None
    return f"{WHATSAPP_BASE}/{number}?text={quote(text, safe='')}"



def wanted(booking: dict, kind: str) -> list[tuple[str, str | None]]:
    """Everyone this reminder concerns, minus a driver who has said "unable" (their RED case is
    the follow-up; reminding them again is noise). Feedback after the trip still goes to all."""
    out = _wanted_all(booking, kind)
    if kind != "feedback" and booking.get("driver_response") == "unable":
        out = [(role, contact) for role, contact in out if role != "driver"]
    return out
