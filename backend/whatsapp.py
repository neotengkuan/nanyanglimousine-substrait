"""The "WhatsApp driver" message — built here, sent by a human.

The app never messages anyone (out of scope). It prepares a wa.me link whose text box
already holds the booking reference, the pickup time and place, and the driver's own
acknowledgement link; staff press Send in WhatsApp.

Everything here is a pure string function so the encoding is testable: a number with a
stray space, a `+`, or a `&` in the pickup place would otherwise produce a link that looks
right and opens the wrong chat.
"""
from __future__ import annotations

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