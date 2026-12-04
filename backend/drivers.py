"""The driver register: who the drivers are, and their own answers about how they work.

Added 4 Dec 2026. Before this a driver was only a name, phone and email typed on each
booking; the real register lived in Dataverse (DriverTable, filled by the Microsoft Form).
Now AWS keeps one too, so it can send batch job offers, and every change is copied to
Dataverse (see sync_out.driver_changed) so both registers agree.

Preferences are the driver's own answers. Each can be "not answered yet" ('ask' or NULL),
and an unanswered preference never rules a driver out; only a clear "no" does.

  gender                 'female' | 'male' | 'ask'
  food_policy            'allowed' | 'drinks_only' | 'none' | 'ask'
  children_without_seat  'accepts' | 'declines' | 'ask'  — the driver's own stance on carrying
                         a child whose parents bring no seat (the booking email already carries
                         the child-restraint advisory; the driver is the one responsible)
  infant_seats, child_seats, boosters   kept for later, all 0: no driver carries seats today
  max_large_bags, max_small_bags        the most the driver takes (NULL: not said)
  helps_with_luggage, smoker, meet_and_greet   yes / no / NULL
"""
from __future__ import annotations

import re
import secrets
from datetime import datetime

import db

FOOD = ("allowed", "drinks_only", "none", "ask")
GENDERS = ("female", "male", "ask")
CHILDREN = ("accepts", "declines", "ask")
FIELDS = (
    "name", "phone", "email", "car_plate", "vehicle", "priority_rank", "active", "gender",
    "food_policy", "children_without_seat", "infant_seats", "child_seats", "boosters",
    "max_large_bags", "max_small_bags", "helps_with_luggage", "smoker", "meet_and_greet",
)
# What a driver may change about themselves from their profile link (not rank or active).
# Seat counts stay in the table (all 0) but are not asked: no driver carries child seats
# (owner, 4 Dec 2026); the question that matters is children_without_seat.
SELF_FIELDS = tuple(f for f in FIELDS
                    if f not in ("priority_rank", "active", "name", "infant_seats", "child_seats", "boosters"))
BOOLS = ("active", "helps_with_luggage", "smoker", "meet_and_greet")
COUNTS = ("infant_seats", "child_seats", "boosters")
LIMITS = ("max_large_bags", "max_small_bags")


def new_token() -> str:
    return secrets.token_urlsafe(32)


def normalise_phone(phone: str | None) -> str | None:
    """Digits with a leading +, and +65 for an 8-digit Singapore number."""
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return None
    if len(digits) == 8 and digits[0] in "3689":
        digits = "65" + digits
    return "+" + digits


def clean(values: dict, allowed: tuple[str, ...] = FIELDS) -> dict:
    """Validate and normalise the fields given; ignore anything not allowed. Pure.

    Raises ValueError with a short message a person can act on.
    """
    out: dict = {}
    for key, value in values.items():
        if key not in allowed or value is None and key in ("name",):
            continue
        if key == "name":
            value = str(value).strip()
            if not value:
                raise ValueError("A driver needs a name.")
            out[key] = value[:120]
        elif key == "phone":
            out[key] = normalise_phone(value)
        elif key == "email":
            value = (value or "").strip().lower() or None
            if value and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
                raise ValueError("That email address does not look right.")
            out[key] = value
        elif key == "car_plate":
            out[key] = (str(value or "").strip().upper().replace(" ", "") or None)
        elif key == "vehicle":
            out[key] = (str(value or "").strip()[:80] or None)
        elif key == "priority_rank":
            out[key] = max(1, min(int(value), 9999))
        elif key == "gender":
            if value not in GENDERS:
                raise ValueError("Gender: female, male, or not answered.")
            out[key] = value
        elif key == "food_policy":
            if value not in FOOD:
                raise ValueError("Food in the car: allowed, drinks only, none, or not answered.")
            out[key] = value
        elif key == "children_without_seat":
            if value not in CHILDREN:
                raise ValueError("Children without a seat: accepts, declines, or not answered.")
            out[key] = value
        elif key in COUNTS:
            out[key] = max(0, min(int(value or 0), 9))
        elif key in LIMITS:
            out[key] = None if value in (None, "") else max(0, min(int(value), 20))
        elif key in BOOLS:
            out[key] = None if value is None and key != "active" else bool(value)
    return out


# ------------------------------------------------------------------ matching (pure)

def needs(booking: dict) -> dict:
    """What a booking asks of a driver, from its own columns."""
    return {
        "meet_and_greet": bool(booking.get("meet_and_greet")),
        "large": int(booking.get("large_luggage") or 0),
        "small": int(booking.get("small_luggage") or 0),
        "infant_seat": bool(booking.get("infant_seat")),
        "booster_seat": bool(booking.get("booster_seat")),
        "gender": booking.get("driver_gender_pref") if booking.get("driver_gender_pref") in ("female", "male") else None,
        "non_smoking": bool(booking.get("non_smoking_driver")),
    }


def fits(driver: dict, booking: dict) -> tuple[bool, str | None]:
    """Can this driver be offered this booking? (ok, reason when not). Pure.

    Only a driver's clear "no" rules them out; an unanswered preference does not.
    """
    n = needs(booking)
    if not driver.get("active", 1):
        return False, "not active"
    # A requested driver gender, or a non-smoking driver, is a requirement: only drivers who
    # have answered it are offered (an unanswered driver could be either).
    if n["gender"] and driver.get("gender") != n["gender"]:
        return False, f"the passenger asked for a {'lady' if n['gender'] == 'female' else 'male'} driver"
    if n["non_smoking"] and driver.get("smoker") is not False:
        return False, "the passenger asked for a non-smoking driver"
    if n["meet_and_greet"] and driver.get("meet_and_greet") is not None and not driver["meet_and_greet"]:
        return False, "does not do Meet & Greet"
    if driver.get("max_large_bags") is not None and n["large"] > int(driver["max_large_bags"]):
        return False, f"takes at most {driver['max_large_bags']} large bags"
    if driver.get("max_small_bags") is not None and n["small"] > int(driver["max_small_bags"]):
        return False, f"takes at most {driver['max_small_bags']} small bags"
    # A booking with an infant or booster seat ticked has young children. No driver carries
    # enough seats for every child (one seat does not cover two or three children), so the
    # driver's own answer decides: a driver who declines children without a seat is never
    # offered it, whatever seats they own (owner, 4 Dec 2026).
    if (n["infant_seat"] or n["booster_seat"]) and driver.get("children_without_seat") == "declines":
        return False, "declines children without a seat"
    return True, None


def accepts_everything(driver: dict) -> bool:
    """Has said yes to every job condition: children without a seat, Meet & Greet, help with
    luggage, and no bag limit. These drivers make up the first batch (owner, 4 Dec 2026). Pure."""
    return (driver.get("children_without_seat") == "accepts"
            and driver.get("meet_and_greet") is True
            and driver.get("helps_with_luggage") is True
            and driver.get("max_large_bags") is None and driver.get("max_small_bags") is None)


def order(drivers: list[dict], booking: dict) -> list[dict]:
    """Eligible drivers in offer order. Pure.

    1. drivers who accept everything, 2. for a booking with children, drivers who accept
    children without a seat before those who have not answered, 3. priority rank, then id.
    """
    n = needs(booking)
    child = n["infant_seat"] or n["booster_seat"]
    eligible = [d for d in drivers if fits(d, booking)[0]]
    return sorted(eligible, key=lambda d: (
        0 if accepts_everything(d) else 1,
        0 if (not child or d.get("children_without_seat") == "accepts") else 1,
        int(d.get("priority_rank") or 100), int(d["id"])))


# ------------------------------------------------------------------ star rating

RATING_WINDOW = 100


def star_rating(recent: list[int]) -> float:
    """The driver's rating over their last RATING_WINDOW passenger ratings, newest first.

    Every driver starts with 100 five-star ratings, and each real rating pushes the oldest
    out: one 4-star among 99 fives is 499 / 100 = 4.99 (owner, 4 Dec 2026). Pure.
    """
    real = [int(r) for r in recent[:RATING_WINDOW] if r]
    padded = real + [5] * (RATING_WINDOW - len(real))
    return round(sum(padded) / RATING_WINDOW, 2)


async def ratings(driver_ids: list[int] | None = None) -> dict[int, dict]:
    """{driver_id: {"stars": 4.99, "count": n}} from the passengers' trip ratings."""
    rows = await db.fetch_all(
        """SELECT b.driver_id, a.rating FROM booking_acknowledgements a
           JOIN bookings b ON b.id = a.booking_id
           WHERE a.role = 'passenger' AND a.rating IS NOT NULL AND b.driver_id IS NOT NULL
             AND b.test_booking = 0
           ORDER BY a.rated_at DESC""")
    by: dict[int, list[int]] = {}
    for r in rows:
        by.setdefault(int(r["driver_id"]), []).append(int(r["rating"]))
    ids = driver_ids if driver_ids is not None else list(by)
    return {i: {"stars": star_rating(by.get(i, [])), "count": len(by.get(i, []))} for i in ids}


def summary(driver: dict) -> list[str]:
    """Short labels for staff and the offer email. Pure."""
    out = []
    if driver.get("gender") in ("female", "male"):
        out.append(driver["gender"])
    food = {"allowed": "food OK", "drinks_only": "drinks only", "none": "no food or drink"}
    if driver.get("food_policy") in food:
        out.append(food[driver["food_policy"]])
    seats = [f"{driver[k]} {label}" for k, label in (("infant_seats", "infant seat"),
             ("child_seats", "child seat"), ("boosters", "booster")) if int(driver.get(k) or 0)]
    if seats:
        out.append("owns " + ", ".join(seats))
    if driver.get("children_without_seat") == "accepts":
        out.append("takes children without a seat")
    elif driver.get("children_without_seat") == "declines":
        out.append("declines children without a seat")
    if driver.get("max_large_bags") is not None or driver.get("max_small_bags") is not None:
        large = driver.get("max_large_bags")
        small = driver.get("max_small_bags")
        out.append(f"max {'?' if large is None else large} large / {'?' if small is None else small} small bags")
    if driver.get("helps_with_luggage") is not None:
        out.append("helps with luggage" if driver["helps_with_luggage"] else "does not load luggage")
    if driver.get("smoker") is not None:
        out.append("smoker" if driver["smoker"] else "non-smoker")
    if driver.get("meet_and_greet") is not None:
        out.append("does Meet & Greet" if driver["meet_and_greet"] else "no Meet & Greet")
    return out


# ------------------------------------------------------------------ database

def _row(r) -> dict:
    d = dict(r)
    for k in BOOLS:
        if d.get(k) is not None:
            d[k] = bool(d[k])
    return d


async def list_all(active_only: bool = False) -> list[dict]:
    where = "WHERE active = 1" if active_only else ""
    return [_row(r) for r in await db.fetch_all(
        f"SELECT * FROM drivers {where} ORDER BY active DESC, priority_rank, name")]


async def get(driver_id: int) -> dict | None:
    r = await db.fetch_one("SELECT * FROM drivers WHERE id = %s", (driver_id,))
    return _row(r) if r else None


async def by_token(token: str) -> dict | None:
    r = await db.fetch_one("SELECT * FROM drivers WHERE profile_token = %s", (token,))
    return _row(r) if r else None


async def by_phone(phone: str | None) -> dict | None:
    phone = normalise_phone(phone)
    if not phone:
        return None
    r = await db.fetch_one("SELECT * FROM drivers WHERE phone = %s", (phone,))
    return _row(r) if r else None


async def create(values: dict, now: datetime, by: str) -> dict:
    data = clean(values)
    if "name" not in data:
        raise ValueError("A driver needs a name.")
    if data.get("phone") and await by_phone(data["phone"]):
        raise ValueError("A driver with that phone is already in the register.")
    data["profile_token"] = new_token()
    data["updated_at"], data["updated_by"] = now, by
    cols = ", ".join(data)
    marks = ", ".join(["%s"] * len(data))
    await db.execute(f"INSERT INTO drivers ({cols}) VALUES ({marks})", tuple(data.values()))
    return await by_token(data["profile_token"])


async def update(driver_id: int, values: dict, now: datetime, by: str,
                 allowed: tuple[str, ...] = FIELDS) -> dict:
    data = clean(values, allowed)
    if data.get("phone"):
        other = await by_phone(data["phone"])
        if other and int(other["id"]) != int(driver_id):
            raise ValueError("Another driver already has that phone.")
    if data:
        data["updated_at"], data["updated_by"] = now, by
        sets = ", ".join(f"{k} = %s" for k in data)
        await db.execute(f"UPDATE drivers SET {sets} WHERE id = %s", (*data.values(), driver_id))
    return await get(driver_id)


async def upsert_from_dataverse(values: dict, now: datetime) -> dict:
    """A driver change from Dataverse (the Microsoft Form or the Power App), matched by phone."""
    existing = await by_phone(values.get("phone"))
    if existing:
        return await update(int(existing["id"]), values, now, "dataverse")
    return await create(values, now, "dataverse")
