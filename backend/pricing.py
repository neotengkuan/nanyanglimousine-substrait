"""Fare quoting, built entirely from knowledge.json.

Every figure here is read from the authority file at import time — there are no rate
literals in this module. The rules implemented:

  * base fare per service type and vehicle           (public_prices_sgd)
  * hourly charter: rate x hours, minimum 2 hours    (pricing, pricing_rules)
  * midnight surcharge                              (extra_charges.midnight_surcharge)
  * Malaysia / cross-border surcharge                (extra_charges.malaysia_trip_extra_charge)
  * optional add-ons                                 (extra_charges.*

Long-distance and additional-location fees depend on measured route distance. This
deployment has no routing key, so they are *not* estimated — the quote names them and
defers to staff, exactly as the file's `exact_quote_note` requires. When
GOOGLE_MAPS_API_KEY is configured the app can compute distance later; the shape of the
quote already has a place for it.

Hourly charter never carries long-distance or additional-location fees during booked
hours (`hourly_charter_rule_en`), and this module enforces that structurally.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import knowledge

CURRENCY = knowledge.knowledge()["pricing"]["currency"]
MIN_HOURS = knowledge.knowledge()["pricing"]["minimum_hours"]

SERVICE_LABELS = {
    "point_to_point": "Point-to-Point Transfer",
    "airport_arrival": "Arrival Booking",
    "airport_departure": "Airport Departure",
    "hourly_charter": "Hourly Charter",
}

# Which published price column each service uses.
_SERVICE_PRICE_KEY = {
    "point_to_point": "point_to_point",
    "airport_arrival": "airport_arrival",
    "airport_departure": "airport_departure",
    "hourly_charter": "hourly_charter_from",
}


@dataclass(frozen=True)
class Line:
    label: str
    amount_cents: int


@dataclass(frozen=True)
class Quote:
    vehicle_key: str
    vehicle_name: str
    service_type: str
    hours: float
    base_cents: int
    total_cents: int
    currency: str
    lines: list[Line]
    notes: list[str]
    cross_border: bool
    pending_staff: list[str] = field(default_factory=list)
    staff_confirmation: str = ""


def _cents(sgd: float) -> int:
    return round(sgd * 100)


def _money(cents: int) -> str:
    symbol = "S$" if CURRENCY == "SGD" else f"{CURRENCY} "
    return f"{symbol}{cents / 100:,.2f}"


def _is_midnight(pickup_at: datetime) -> bool:
    """23:00–07:00 Singapore time, 07:00 included (pricing_rules.midnight_boundary_inclusive_7am)."""
    hour = pickup_at.hour
    if hour >= 23:
        return True
    if hour < 7:
        return True
    return hour == 7 and pickup_at.minute == 0 and knowledge.knowledge()["pricing_rules"]["midnight_boundary_inclusive_7am"]


def supported_service_types() -> list[str]:
    return [s["key"] for s in knowledge.services()]


def quote(
    *,
    vehicle_key: str,
    service_type: str,
    pickup_at: datetime,
    hours: float = 0,
    airport_pickup: bool = False,
    cross_border: bool = False,
    infant_seat: bool = False,
    booster_seat: bool = False,
    bicycle_rack: bool = False,
    meet_and_greet: bool = False,
    card_payment: bool = False,
) -> Quote:
    if service_type not in supported_service_types():
        raise ValueError(f"unknown service type '{service_type}'")
    vehicle = knowledge.vehicle(vehicle_key)
    if vehicle is None:
        raise ValueError(f"unknown vehicle '{vehicle_key}'")

    prices = vehicle["prices"]
    extras = knowledge.extra_charges()
    lines: list[Line] = []
    pending_staff: list[str] = []
    notes: list[str] = []

    # ---- base fare -------------------------------------------------------
    if service_type == "hourly_charter":
        rate_sgd = prices["hourly_charter_from"]
        billed_hours = max(hours, MIN_HOURS)
        base = _cents(rate_sgd * billed_hours)
        lines.append(
            Line(
                f"{SERVICE_LABELS['hourly_charter']} — {billed_hours:g} hour"
                f"{'s' if billed_hours != 1 else ''} at {_money(_cents(rate_sgd))}/hour",
                base,
            )
        )
        if hours < MIN_HOURS:
            notes.append(f"Hourly charter has a {MIN_HOURS}-hour minimum.")
        # The file is explicit: no long-distance or additional-location fee in booked hours.
        notes.append(
            "Long-distance and additional-stop fees do not apply during your booked hours."
        )
    else:
        price_sgd = prices[_SERVICE_PRICE_KEY[service_type]]
        base = _cents(price_sgd)
        lines.append(Line(f"{SERVICE_LABELS[service_type]} ({vehicle['name']})", base))
        # Distance-based fees exist for these services but need a measured route.
        pending_staff.append(
            "Long-distance fee beyond the included distance (confirmed by staff once the route is known)"
        )
        pending_staff.append("Additional stops beyond the first destination (confirmed by staff)")

    # ---- fixed surcharges ------------------------------------------------
    if _is_midnight(pickup_at):
        amount = _cents(extras["midnight_surcharge"]["amount_sgd"])
        lines.append(Line(f"Midnight surcharge ({extras['midnight_surcharge']['time_en']})", amount))

    if cross_border:
        amount = _cents(extras["malaysia_trip_extra_charge"]["amount_sgd"])
        lines.append(Line("Singapore–Malaysia cross-border surcharge", amount))
        notes.append(
            "Cross-border trips are limited to licensed cross-border taxis. "
            "See why this matters on our cross-border page."
        )

    # ---- optional add-ons -----------------------------------------------
    if meet_and_greet or (airport_pickup and service_type == "airport_arrival"):
        lines.append(
            Line("Meet & Greet (arrival hall, name placard)", _cents(extras["meet_and_greet"]["amount_sgd"]))
        )
    if infant_seat:
        lines.append(Line("Infant seat", _cents(extras["infant_seat"]["amount_sgd"])))
    if booster_seat:
        lines.append(Line("Child / booster seat", _cents(extras["booster_seat"]["amount_sgd"])))
    if bicycle_rack:
        lines.append(Line("Bicycle rack (up to 3 bicycles)", _cents(extras["bicycle_rack"]["amount_sgd"])))

    subtotal = sum(line.amount_cents for line in lines)
    if card_payment:
        pct = extras["card_service_fee"]["percentage"]
        lines.append(Line(f"Card service fee ({pct}%)", round(subtotal * pct / 100)))

    total = sum(line.amount_cents for line in lines)

    return Quote(
        vehicle_key=vehicle["key"],
        vehicle_name=vehicle["name"],
        service_type=service_type,
        hours=hours if service_type == "hourly_charter" else 0.0,
        base_cents=base,
        total_cents=total,
        currency=CURRENCY,
        lines=lines,
        notes=notes,
        cross_border=cross_border,
        pending_staff=pending_staff,
        staff_confirmation=knowledge.staff_confirmation_sentence(),
    )