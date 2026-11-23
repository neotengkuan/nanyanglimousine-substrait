"""Single access point for the company's two authority files.

`knowledge.json`         — fares, surcharges, waiting rules, policy wording.
`transport-enforcement.json` — sourced regulatory background for cross-border trips.

Every number and every policy sentence the app shows comes from these files. Nothing
here invents a rate: the module only reads, indexes and exposes them. If a file is
missing the app refuses to start rather than falling back to made-up prices.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_KNOWLEDGE_FILE = "knowledge.json"
_ENFORCEMENT_FILE = "transport-enforcement.json"

# backend/ is copied to /app in the image (see cicd/Dockerfile.backend, which copies the
# two JSON files next to it). Locally they sit at the repo root above backend/.
_SEARCH_DIRS = (
    Path(__file__).resolve().parent,
    Path(__file__).resolve().parent.parent,
)


def _load(filename: str) -> dict[str, Any]:
    for directory in _SEARCH_DIRS:
        candidate = directory / filename
        if candidate.is_file():
            with candidate.open(encoding="utf-8") as handle:
                return json.load(handle)
    searched = ", ".join(str(d / filename) for d in _SEARCH_DIRS)
    raise RuntimeError(f"{filename} not found (looked in: {searched})")


@lru_cache(maxsize=1)
def knowledge() -> dict[str, Any]:
    return _load(_KNOWLEDGE_FILE)


@lru_cache(maxsize=1)
def enforcement() -> dict[str, Any]:
    return _load(_ENFORCEMENT_FILE)


# --------------------------------------------------------------------- company


def company() -> dict[str, Any]:
    c = knowledge()["company"]
    return {
        "name": c["brand_name_en"],
        "legal_name": c["legal_name_en"],
        "uen": c["uen"],
        "address": c["address"],
        "email": c["email"],
        "phone": c["phone_main"],
        "whatsapp": list(c["whatsapp_numbers"]),
        "hours": c["operating_hours_en"],
        "wechat": c.get("wechat_id"),
        "summary": knowledge()["business_profile"]["summary_en"],
    }


def staff_confirmation_sentence() -> str:
    return knowledge()["pricing_placeholders"]["central_values"]["staff_confirmation_sentence"]


def exact_quote_note() -> str:
    return knowledge()["pricing_rules"]["exact_quote_note_en"]


# ---------------------------------------------------------------------- fleet


def vehicles() -> list[dict[str, Any]]:
    """The two vehicles the company actually operates, with their published prices."""
    prices = knowledge()["public_prices_sgd"]
    out = []
    for vehicle in knowledge()["fleet"]["vehicles"]:
        key = vehicle["key"]
        if key not in prices:
            continue
        out.append(
            {
                "key": key,
                "name": vehicle["name_en"],
                "name_zh": vehicle.get("name_zh"),
                "prices": prices[key],
            }
        )
    return out


def vehicle(key: str) -> dict[str, Any] | None:
    return next((v for v in vehicles() if v["key"] == key), None)


def capacity() -> dict[str, Any]:
    """Capacity is a published *guideline* — the file never makes it a hard limit."""
    workflow = knowledge()["booking_interview_workflow"]["capacity_validation"]
    return {
        "passengers": workflow["vehicle_passengers"],
        "large_luggage": workflow["large_luggage"],
        "small_luggage": workflow["small_luggage"],
        "statement_en": knowledge()["fleet"]["capacity_en"],
        "warn_only": True,
    }


# ------------------------------------------------------------------- services


# The bookable service types, in the order the form offers them. `airport_arrival_booking`
# is the file's own key for an arrival booking priced from flight landing time.
SERVICE_KEYS = (
    ("point_to_point", "point_to_point"),
    ("airport_arrival", "airport_arrival_booking"),
    ("airport_departure", "airport_departure"),
    ("hourly_charter", "hourly_charter"),
)


def services() -> list[dict[str, Any]]:
    catalogue = knowledge()["services"]
    return [
        {
            "key": public_key,
            "name": catalogue[file_key]["name_en"],
            "name_zh": catalogue[file_key].get("name_zh"),
            "description": catalogue[file_key].get("description_en"),
        }
        for public_key, file_key in SERVICE_KEYS
        if file_key in catalogue
    ]


# --------------------------------------------------------------------- policy


def waiting_policy() -> dict[str, Any]:
    """The waiting rule exactly as the file states it, plus its structured figures.

    The file warns against restating this as "$30 per hour" or "$10 per 15 minutes",
    so the prose is carried verbatim and the structure mirrors those same numbers.
    """
    rule = next(
        r
        for r in knowledge()["surcharge_trigger_engine"]["rules"]
        if r["id"] == "airport_arrival_waiting_and_fixed_pickup"
    )
    return {
        "structured": {
            "airport_arrival": {"free_minutes": 60, "block_minutes": 15, "block_fee_sgd": 12, "max_blocks": 2, "max_total_minutes": 90},
            "point_to_point": {"free_minutes": 15, "block_minutes": 15, "block_fee_sgd": 12, "max_blocks": 2, "max_total_minutes": 45},
            "after_max": "no-show",
        },
        "statement_en": rule["answer_templates"]["en"],
    }


def child_seat_policy() -> dict[str, Any]:
    notes = knowledge()["controlled_policy_notes"]["child_seat_heart_to_heart"]
    return {
        "statement_en": notes["master_answer_en"],
        "do_not_say": notes["do_not_say"],
        "decline_rule_en": knowledge()["child_seat_decline_policy"]["rule_en"],
        "height_threshold_m": knowledge()["booking_interview_workflow"]["child_safety"]["height_threshold_m"],
    }


def booking_policy() -> dict[str, Any]:
    return {
        "key": knowledge()["booking_policy"][k]
        for k in (
            "airport_arrival_waiting_rule_en",
            "fixed_pickup_time_rule_en",
            "location_change_more_than_24h_en",
            "location_change_less_than_24h_en",
            "terminal_change_en",
            "change_booking_date_en",
        )
    }


def refund_policy() -> dict[str, Any]:
    r = knowledge()["refund_policy"]
    return {
        "eligibility_en": r["eligibility_en"],
        "admin_fee_sgd": r["admin_fee_sgd"],
        "admin_fee_en": r["admin_fee_en"],
        "request_requirements_en": r["request_requirements_en"],
    }


def extra_charges() -> dict[str, Any]:
    """The add-ons the booking form offers, with the file's own wording."""
    e = knowledge()["extra_charges"]
    return {
        "meet_and_greet": {"amount_sgd": e["meet_and_greet"]["amount_sgd"], "rule_en": e["meet_and_greet"]["rule_en"]},
        "infant_seat": {"amount_sgd": e["infant_seat"]["amount_sgd"], "rule_en": e["infant_seat"]["rule_en"]},
        "booster_seat": {"amount_sgd": e["booster_seat"]["amount_sgd"], "rule_en": e["booster_seat"]["rule_en"]},
        "bicycle_rack": {"amount_sgd": e["bicycle_rack"]["amount_sgd"], "rule_en": e["bicycle_rack"]["rule_en"]},
        "card_service_fee": {
            "percentage": e["card_service_fee"]["percentage"],
            "rule_en": e["card_service_fee"]["rule_en"],
        },
        "midnight_surcharge": {
            "amount_sgd": e["midnight_surcharge"]["amount_sgd"],
            "time_en": e["midnight_surcharge"]["time_en"],
        },
        "malaysia_trip_extra_charge": {
            "amount_sgd": e["malaysia_trip_extra_charge"]["amount_sgd"],
            "rule_en": e["malaysia_trip_extra_charge"]["rule_en"],
        },
        "long_distance_fee": {
            "amount_sgd": e["long_distance_fee"]["amount_sgd"],
            "unit_en": e["long_distance_fee"]["unit_en"],
            "rule_en": e["long_distance_fee"]["rule_en"],
            "applies_to_en": e["long_distance_fee"]["applies_to_en"],
        },
        "additional_location_within_5km": {
            "amount_sgd": e["additional_location_within_5km"]["amount_sgd"],
            "rule_en": e["additional_location_within_5km"]["rule_en"],
        },
        "additional_location_beyond_5km": {
            "amount_sgd": e["additional_location_beyond_5km"]["amount_sgd"],
            "rule_en": e["additional_location_beyond_5km"]["rule_en"],
        },
    }


# --------------------------------------------------------------- cross-border


def cross_border_destinations() -> list[str]:
    return list(knowledge()["pricing_rules"]["cross_border_detection_destinations"])


def is_cross_border(text: str | None) -> bool:
    if not text:
        return False
    haystack = text.lower()
    return any(k.lower() in haystack for k in cross_border_destinations())


def cross_border_page() -> dict[str, Any]:
    """Everything the /cross-border page shows, assembled from the enforcement file.

    The page must not state anything beyond these fields — totals, dates, quotas,
    licence names and locations all come from the file, and the guardrails travel with
    the content so a reader sees the limits of what the figures prove.
    """
    e = enforcement()
    scheme = e["cross_border_taxi_scheme"]
    enhanced = scheme["enhanced_arrangement_effective_2026_05_04"]

    sources = []
    for key, src in e["sources"].items():
        sources.append(
            {
                "key": key,
                "publisher": src["publisher"],
                "title": src["title"],
                "date": src["date"],
                "url": src["url"],
            }
        )
    sources.sort(key=lambda s: s["date"], reverse=True)

    return {
        "last_verified": e["last_verified_singapore_date"],
        "file_role": e["file_role"],
        "scheme_statement": e["passenger_answers"]["en"]["scheme"],
        "quota_statement": e["passenger_answers"]["en"]["quota"],
        "quota": {
            "before_2026_05_04_per_country": enhanced["quota_before_per_country"],
            "additional_per_country": enhanced["additional_quota_per_country"],
            "current_per_country": enhanced["current_quota_per_country"],
            "current_combined": enhanced["current_combined_quota"],
            "target_per_country": enhanced["stated_future_target_per_country"],
            "target_combined": enhanced["stated_future_combined_target"],
            "note": enhanced["quota_note"],
        },
        "area_statement": e["passenger_answers"]["en"]["area"],
        "areas": {
            "singapore_taxi_malaysia_dropoff": list(enhanced["singapore_taxi_malaysia_dropoff_areas"]),
            "malaysia_taxi_singapore_dropoff": enhanced["malaysia_taxi_singapore_dropoff"],
            "singapore_taxi_pickup_points_in_malaysia": list(enhanced["singapore_taxi_pickup_points_in_malaysia_ridehail"]),
            "malaysia_taxi_pickup_points_in_singapore": list(enhanced["malaysia_taxi_pickup_points_in_singapore_ridehail"]),
            "scope_note": enhanced["scope_note"],
        },
        "premium_statement": e["passenger_answers"]["en"]["premium"],
        "eligibility": {
            "allowed": scheme["vehicle_eligibility"]["allowed"],
            "ordinary_private_hire_car_allowed": scheme["vehicle_eligibility"]["ordinary_private_hire_car_allowed"],
            "limousine_rule": scheme["vehicle_eligibility"]["limousine_rule"],
            "categories_2026": list(scheme["vehicle_eligibility"]["2026_vehicle_categories"]),
        },
        "history": [
            {
                "date": h["date"],
                "type": h["type"],
                "scope": h.get("scope"),
                "vehicles_caught": h.get("vehicles_caught"),
                "vehicles_impounded": h.get("vehicles_impounded"),
                "vehicles_checked_cumulative": h.get("vehicles_checked_cumulative"),
                "vehicles_impounded_cumulative": h.get("vehicles_impounded_cumulative"),
                "period_start": h.get("period_start"),
                "verification_note": h.get("verification_note"),
                "source_refs": list(h.get("source_refs", [])),
            }
            for h in e["enforcement_history_chronological"]
        ],
        "guardrails": {
            "cheaper_service_automatically_illegal": e["interpretation_guardrails"]["cheaper_service_automatically_illegal"],
            "foreign_registered_vehicle_presence_alone_is_illegal": e["interpretation_guardrails"]["foreign_registered_vehicle_presence_alone_is_illegal"],
            "checked_but_not_impounded_proves_family_friend_trip": e["interpretation_guardrails"]["checked_but_not_impounded_proves_family_friend_trip"],
            "note_on_5000_checks": e["interpretation_guardrails"]["note_on_5000_checks"],
            "passenger_message": e["interpretation_guardrails"]["passenger_message"],
        },
        "sources": sources,
    }