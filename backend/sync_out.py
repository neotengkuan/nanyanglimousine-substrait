"""Shared acknowledgements (2 Dec 2026): tell the other systems what happened here.

The booking runs in two systems side by side (AWS and Microsoft Power Platform), and the
chat's copy of each booking sits in DynamoDB. When a driver or passenger acknowledges,
arrives, rates the trip or changes their details through this app's link, the same event is
sent on, so no system escalates a booking that was in fact acknowledged in the other:

  * Power Automate: an HTTP-trigger flow (POWER_AUTOMATE_ACK_URL) that updates the booking
    row in Dataverse.
  * DynamoDB: the chatbot API's /ack-copy route (CHAT_API_URL + CHAT_API_KEY), which updates
    the booking's item in nanyang-leads.

The reverse direction is POST /api/intake/acks: Power Automate calls it when someone
acknowledges through its own link. An event that arrived from Power Automate is not sent back
to it (no loops) but still goes to DynamoDB.

Sending happens after the person's tap is recorded and never raises: a slow or broken
partner must not cost anyone their acknowledgement. Each failure is logged.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import urllib.request
from datetime import datetime

from starlette.concurrency import run_in_threadpool

log = logging.getLogger(__name__)

EVENTS = ("ack", "arrival", "feedback", "details", "cancel", "unable", "help", "issue")
TIMEOUT_SECONDS = 8


def power_automate_url(specific: str) -> str:
    """One flow can take everything (7 Dec 2026): POWER_AUTOMATE_URL is used for acknowledgements,
    dispatch changes and drivers alike, and every body says which it is in "kind". A specific
    setting (POWER_AUTOMATE_ACK_URL, _BOOKING_URL, _DRIVER_URL), if entered, wins for its kind."""
    return ((os.environ.get(specific) or "").strip()
            or (os.environ.get("POWER_AUTOMATE_URL") or "").strip())


def targets() -> list[tuple[str, str, dict]]:
    """(name, url, headers) for each partner that is configured. Read on every call so a
    setting changed with set_one.sh takes effect without a code change."""
    out = []
    pa = power_automate_url("POWER_AUTOMATE_ACK_URL")
    if pa:
        out.append(("power_automate", pa, {}))
    chat_url = (os.environ.get("CHAT_API_URL") or "").strip().rstrip("/")
    chat_key = (os.environ.get("CHAT_API_KEY") or "").strip()
    if chat_url and chat_key:
        out.append(("dynamodb", f"{chat_url}/ack-copy", {"x-api-key": chat_key}))
    return out


def _iso(value) -> str | None:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    return str(value) if value else None


def payload(*, external_ref: str | None, reference: str, role: str, event: str,
            at, rating: int | None = None, comment: str | None = None,
            details: dict | None = None, source: str = "aws") -> dict:
    """The event as both partners receive it. Pure.

    `booking_id` is the chat's own ID (LBS-...), which is the key in Dataverse and in
    DynamoDB; a booking made directly in this app has none, and its `reference` is used.
    """
    return {
        "kind": "ack",
        "booking_id": external_ref or reference,
        "reference": reference,
        "role": role,
        "event": event,
        "at": _iso(at),
        "rating": rating,
        "comment": comment,
        "details": details or {},
        "source": source,
    }


def _post(url: str, headers: dict, body: dict) -> int:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:   # noqa: S310 (configured URL)
        return resp.status


async def send(body: dict) -> dict[str, str]:
    """Send one event to every partner except where it came from. Never raises.
    Returns {partner: "ok" | "error: ..."} for the log and the tests."""
    results: dict[str, str] = {}
    for name, url, headers in targets():
        if body.get("source") == name:
            continue
        try:
            status = await run_in_threadpool(_post, url, headers, body)
            results[name] = "ok" if 200 <= status < 300 else f"error: HTTP {status}"
        except Exception as exc:   # noqa: BLE001 — a partner's failure is logged, not raised
            results[name] = f"error: {type(exc).__name__}"
        if results[name] != "ok":
            log.warning("shared acknowledgement to %s failed for %s: %s",
                        name, body.get("booking_id"), results[name])
    return results


def send_soon(body: dict) -> None:
    """Fire and forget, so the person's page answers at once."""
    try:
        asyncio.get_running_loop().create_task(send(body))
    except RuntimeError:
        log.warning("no event loop: shared acknowledgement not sent for %s", body.get("booking_id"))


# ------------------------------------------------------------------ drivers (4 Dec 2026)
#
# A driver created or changed here (by staff, or by the driver from their profile link) is
# sent to POWER_AUTOMATE_DRIVER_URL: an HTTP-trigger flow that finds the DriverTable row by
# mobile and updates it (or adds it). The reverse direction is POST /api/intake/drivers,
# which the Microsoft Form flow calls after it updates DriverTable. A change that came from
# Dataverse is not sent back (no loops).

DRIVER_FIELDS = (
    "name", "phone", "email", "car_plate", "vehicle", "priority_rank", "active", "gender",
    "food_policy", "children_without_seat", "max_large_bags", "max_small_bags",
    "helps_with_luggage", "smoker", "meet_and_greet",
)


def driver_payload(driver: dict, source: str = "aws") -> dict:
    """The driver as Power Automate receives it. Pure.

    `mobile` is the phone without the + (DriverTable stores 65XXXXXXXX), the key the
    Microsoft Form flow already matches on.
    """
    body = {"kind": "driver", **{k: driver.get(k) for k in DRIVER_FIELDS}}
    body["mobile"] = (driver.get("phone") or "").lstrip("+") or None
    body["updated_at"] = str(driver.get("updated_at") or "") or None
    body["source"] = source
    return body


async def driver_changed(driver: dict, source: str = "aws") -> str:
    """Send one driver to Power Automate. Never raises. Returns "ok", "skipped" or "error: …"."""
    url = power_automate_url("POWER_AUTOMATE_DRIVER_URL")
    if not url or source == "dataverse":
        return "skipped"
    try:
        status = await run_in_threadpool(_post, url, {}, driver_payload(driver, source))
        result = "ok" if 200 <= status < 300 else f"error: HTTP {status}"
    except Exception as exc:   # noqa: BLE001
        result = f"error: {type(exc).__name__}"
    if result != "ok":
        log.warning("driver copy to Power Automate failed for %s: %s", driver.get("phone"), result)
    return result


def driver_changed_soon(driver: dict, source: str = "aws") -> None:
    try:
        asyncio.get_running_loop().create_task(driver_changed(driver, source))
    except RuntimeError:
        log.warning("no event loop: driver %s not copied to Power Automate", driver.get("phone"))


# ------------------------------------------------------------------ dispatch changes (7 Dec 2026)
#
# A booking confirmed, given a driver (name, phone, email, car plate), started, completed or
# cancelled on the AWS dispatch board is sent to POWER_AUTOMATE_BOOKING_URL: an HTTP-trigger
# flow (flow C) that updates the booking row in Dataverse, so Power Automate's own
# confirmation, placard and reminder flows run as well. The reverse direction is
# POST /api/intake/booking-update, which flow D calls when the row changes in the Power App.
# A change that came from Dataverse is not sent back (no loops).

def _mobile(phone) -> str | None:
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    return digits or None


def booking_payload(row: dict, source: str = "aws") -> dict:
    """The dispatch state of one booking as Power Automate receives it. Pure.

    `booking_id` is the LBS-... ID (the key in Dataverse); a booking made directly in the
    booking app has none and sends its NL-... reference instead. Phones go without the +,
    as DriverTable stores them."""
    return {
        "kind": "booking",
        "booking_id": row.get("external_ref") or row.get("reference"),
        "reference": row.get("reference"),
        "status": row.get("status"),
        "driver_name": row.get("driver_name"),
        "driver_mobile": _mobile(row.get("driver_phone")),
        "driver_email": row.get("driver_email"),
        "driver_plate": row.get("driver_plate"),
        "pickup_at": _iso(row.get("pickup_at")),
        "test_booking": bool(row.get("test_booking")),
        "source": source,
    }


async def booking_changed(row: dict, source: str = "aws") -> str:
    """Send one booking's dispatch state to Power Automate. Never raises."""
    url = power_automate_url("POWER_AUTOMATE_BOOKING_URL")
    if not url or source == "dataverse":
        return "skipped"
    try:
        status = await run_in_threadpool(_post, url, {}, booking_payload(row, source))
        result = "ok" if 200 <= status < 300 else f"error: HTTP {status}"
    except Exception as exc:   # noqa: BLE001
        result = f"error: {type(exc).__name__}"
    if result != "ok":
        log.warning("dispatch copy to Power Automate failed for %s: %s", row.get("reference"), result)
    return result


def booking_changed_soon(row: dict, source: str = "aws") -> None:
    try:
        asyncio.get_running_loop().create_task(booking_changed(row, source))
    except RuntimeError:
        log.warning("no event loop: booking %s not copied to Power Automate", row.get("reference"))
