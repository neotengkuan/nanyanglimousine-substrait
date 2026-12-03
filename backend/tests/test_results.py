"""3 Dec 2026: the Results page's figures, computed from rows (no database)."""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import results  # noqa: E402

PAST = datetime(2026, 11, 2, 10, 0)   # a Monday, well before "now"


def bk(i, created, status="completed", chat=True, confirm_after=10, driver_after=30, pickup_hours=24):
    return {"id": i, "reference": f"NL-{i}", "external_ref": "LBS-1" if chat else None,
            "status": status, "created_at": created, "pickup_at": created + timedelta(hours=pickup_hours),
            "confirmed_at": created + timedelta(minutes=confirm_after) if confirm_after is not None else None,
            "driver_assigned_at": created + timedelta(minutes=driver_after) if driver_after is not None else None,
            "completed_at": None, "quoted_total_cents": 10000}


def test_after_hours_is_outside_weekday_nine_to_six():
    assert not results.after_hours(datetime(2026, 12, 2, 9, 0))      # Wednesday 9 am
    assert results.after_hours(datetime(2026, 12, 2, 18, 0))         # 6 pm
    assert results.after_hours(datetime(2026, 12, 2, 7, 59))
    assert results.after_hours(datetime(2026, 12, 5, 12, 0))         # Saturday


def test_summary_counts_and_medians():
    rows = [bk(1, PAST), bk(2, PAST.replace(hour=22), chat=False, confirm_after=50),
            bk(3, PAST, status="cancelled")]
    acks = [
        {"booking_id": 1, "role": "driver", "acknowledged_at": PAST + timedelta(hours=1),
         "arrived_at": PAST + timedelta(hours=23, minutes=55), "rating": 5},
        {"booking_id": 2, "role": "driver", "acknowledged_at": None, "arrived_at": None, "rating": None},
        {"booking_id": 1, "role": "passenger", "acknowledged_at": PAST + timedelta(hours=2),
         "arrived_at": None, "rating": 4},
    ]
    cases = [{"light": "RED", "created_at": PAST, "resolved_at": PAST + timedelta(minutes=20)}]
    p = results.summarise("Nov", rows, acks, cases, messages=6, clock_offset=timedelta(0))
    assert (p.bookings, p.cancelled, p.from_chat, p.after_hours) == (2, 1, 1, 1)
    assert p.minutes_to_confirm == 30.0 and p.minutes_to_driver == 30.0
    assert p.driver_ack_rate == 50.0 and p.driver_on_time_rate == 50.0
    assert p.passenger_ack_rate == 100.0
    assert p.average_rating == 4.5 and p.ratings == 2
    assert (p.cases, p.red_cases, p.minutes_to_resolve, p.messages_sent) == (1, 1, 20.0, 6)
    assert p.revenue_cents == 20000


def test_database_clock_offset_is_applied_to_created_at():
    # The database writes created_at in UTC: 02:00 UTC is 10:00 in Singapore (office hours),
    # and confirmed 10 minutes later in Singapore time.
    utc = PAST - timedelta(hours=8)
    row = bk(1, utc)
    row["confirmed_at"] = PAST + timedelta(minutes=10)
    row["driver_assigned_at"] = None
    p = results.summarise("x", [row], [], [], 0, clock_offset=timedelta(hours=8))
    assert p.after_hours == 0 and p.minutes_to_confirm == 10.0


def test_empty_period_has_no_rates():
    p = results.summarise("x", [], [], [], 0, timedelta(0))
    assert p.bookings == 0 and p.driver_ack_rate is None and p.minutes_to_confirm is None


def test_months_cover_the_range():
    assert results.month_starts(date(2026, 11, 20), date(2027, 2, 3)) == [
        date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1), date(2027, 2, 1)]


def test_migration_v16_is_one_clause_per_statement():
    sql = (Path(__file__).resolve().parent.parent / "resources/db/migration/V16__results.sql").read_text()
    for stmt in [s for s in sql.split(";") if "ALTER TABLE" in s]:
        assert "," not in stmt.split("ALTER TABLE", 1)[1]
