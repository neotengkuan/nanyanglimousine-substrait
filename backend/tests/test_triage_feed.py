"""Bookings for the triage crew (backend/triage_feed.py): the sample-file shape. No database."""
from datetime import datetime

import triage_feed

ROW = {
    "reference": "NL-2H4QT3", "status": "pending", "customer_name": "Test Passenger",
    "customer_phone": "81813860", "pickup_at": datetime(2026, 12, 4, 7, 0), "flight_number": "SQ799",
    "pickup_location": "Changi Airport Terminal 4", "dropoff_location": "Tuas Checkpoint",
    "second_destination": "Genting Highlands", "third_destination": "Marina Bay Sands",
    "vehicle_key": "toyota_alphard_vellfire", "quoted_total_cents": 115100, "currency": "SGD",
}


def test_same_fields_and_formats_as_the_sample_file():
    b = triage_feed.to_triage(ROW)
    assert b == {
        "reference": "NL-2H4QT3", "status": "active", "passenger": "Test Passenger", "phone": "81813860",
        "pickup_time": "Fri 04 Dec 2026, 07:00", "flight_number": "SQ799",
        "pickup_address": "Changi Airport Terminal 4",
        "dropoff_address": "Tuas Checkpoint → Genting Highlands → Marina Bay Sands",
        "car_type": "Toyota Alphard / Vellfire (7-seater)", "fare": "S$1,151.00",
    }


def test_open_statuses_are_active_and_closed_ones_kept():
    assert triage_feed.to_triage(dict(ROW, status="confirmed"))["status"] == "active"
    assert triage_feed.to_triage(dict(ROW, status="in_progress"))["status"] == "active"
    assert triage_feed.to_triage(dict(ROW, status="cancelled"))["status"] == "cancelled"
    assert triage_feed.to_triage(dict(ROW, status="completed"))["status"] == "completed"


def test_missing_details_are_left_out_not_invented():
    b = triage_feed.to_triage(dict(ROW, flight_number=None, second_destination=None, third_destination="",
                                   customer_phone="not given"))
    assert "flight_number" not in b and "phone" not in b
    assert b["dropoff_address"] == "Tuas Checkpoint"


def test_the_date_reads_like_the_crew_expects():
    # jev-triage's _booking_date parses "04 Dec 2026" from this text
    assert triage_feed.to_triage(ROW)["pickup_time"].startswith("Fri 04 Dec 2026")
