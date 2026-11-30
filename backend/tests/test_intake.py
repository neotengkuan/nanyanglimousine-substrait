"""The chat-booking mapping (backend/intake.py). No database and no network."""
from datetime import datetime

import pytest

import intake

GENTING = {
    "booking_id": "LBS-20261130184751-260", "customer_name": "Test Passenger", "customer_phone": "96967111",
    "wechat_id": "testwechat", "email": "test@example.com", "service": "Cross Border Malaysia",
    "vehicle": "Toyota Alphard/Vellfire", "pickup": "Changi Airport Terminal 3", "destination": "Marina Bay Sands",
    "second_destination": "Genting Highlands", "date": "2026-12-01", "time": "15:00", "adult_count": "2",
    "child_count": "2", "child_age": "3", "large_luggage_count": "5", "small_luggage_count": "4",
    "flight_number": "SQ619", "meet_and_greet": "Yes", "child_seat_declined": "Yes", "estimated_total": "723",
    "charge_lines": [
        {"item_code": "BASE", "description": "Cross Border Malaysia base fare", "line_amount": 85},
        {"item_code": "LEG2", "description": "Previous stop to destination leg 2 (412.8 km)", "line_amount": 528},
        {"item_code": "MG", "description": "Meet & Greet placard", "line_amount": 10},
        {"item_code": "MY", "description": "Malaysia / cross-border surcharge", "line_amount": 100},
    ],
}


def test_the_chat_total_is_kept_not_repriced():
    row = intake.from_chat(GENTING)
    assert row["quoted_total_cents"] == 72300
    assert "Chat total S$723.00" in row["notes"]


def test_the_chat_id_becomes_the_external_reference():
    assert intake.from_chat(GENTING)["external_ref"] == "LBS-20261130184751-260"


def test_cross_border_is_point_to_point_with_the_flag():
    row = intake.from_chat(GENTING)
    assert (row["service_type"], row["cross_border"]) == ("point_to_point", True)


def test_extra_stops_wechat_and_child_details_reach_the_notes():
    row = intake.from_chat(GENTING)
    assert row["second_destination"] == "Genting Highlands"
    assert row["wechat_id"] == "testwechat"
    for expected in ("2nd stop: Genting Highlands", "WeChat: testwechat", "Adults 2, children 2", "does not want"):
        assert expected in row["notes"]


def test_passengers_and_luggage():
    row = intake.from_chat(GENTING)
    assert (row["passengers"], row["large_luggage"], row["small_luggage"]) == (4, 5, 4)


def test_pickup_time_is_read():
    assert intake.from_chat(GENTING)["pickup_at"] == datetime(2026, 12, 1, 15, 0)


@pytest.mark.parametrize("service, expected", [
    ("Airport Arrival", "airport_arrival"), ("Airport Departure", "airport_departure"),
    ("Point to Point", "point_to_point"), ("Hourly Charter", "hourly_charter"),
])
def test_service_names(service, expected):
    row = intake.from_chat({**GENTING, "service": service, "charge_lines": []})
    assert row["service_type"] == expected
    assert row["cross_border"] is False


def test_wechat_only_contact_is_accepted():
    row = intake.from_chat({**GENTING, "customer_phone": "", "email": ""})
    assert row["customer_phone"] == "not given"
    assert row["customer_email"] is None
    assert "No phone number given." in row["notes"]


def test_total_falls_back_to_the_sum_of_lines():
    row = intake.from_chat({**GENTING, "estimated_total": ""})
    assert row["quoted_total_cents"] == 72300


def test_mercedes_and_unknown_vehicle():
    assert intake.from_chat({**GENTING, "vehicle": "Mercedes V Series"})["vehicle_key"] == "mercedes_v_series"
    assert intake.from_chat({**GENTING, "vehicle": "Mercedes V Series"}, ["only_one"])["vehicle_key"] == "only_one"


def test_hourly_hours_come_from_the_charge_line():
    row = intake.from_chat({**GENTING, "service": "Hourly Charter", "charge_lines": [
        {"item_code": "HOURLY", "description": "Hourly charter", "quantity": 3, "line_amount": 225}]})
    assert row["hours"] == 3


@pytest.mark.parametrize("bad", [{"booking_id": ""}, {"booking_id": "x"}, {"date": ""}, {"time": "soon"}])
def test_unusable_bookings_are_refused(bad):
    with pytest.raises(ValueError):
        intake.from_chat({**GENTING, **bad})


def test_notes_fit_the_column():
    row = intake.from_chat({**GENTING, "special_request": "x" * 900})
    assert len(row["notes"]) <= 1000
