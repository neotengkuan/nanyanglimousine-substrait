"""4 Dec 2026: the driver register's answers decide who is offered a job, and in what order."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import drivers  # noqa: E402
import offers  # noqa: E402
import sync_out  # noqa: E402

CHILD_MG = {"infant_seat": 1, "meet_and_greet": 1, "large_luggage": 3, "small_luggage": 1}


def d(i, rank, **kw):
    return {"id": i, "priority_rank": rank, "active": True, "children_without_seat": "ask", **kw}


def test_only_a_clear_no_rules_a_driver_out():
    assert drivers.fits(d(1, 1), CHILD_MG) == (True, None)          # nothing answered
    assert drivers.fits(d(1, 1, children_without_seat="declines"), CHILD_MG)[0] is False
    assert drivers.fits(d(1, 1, meet_and_greet=False), CHILD_MG)[0] is False
    assert drivers.fits(d(1, 1, max_large_bags=2), CHILD_MG)[0] is False
    assert drivers.fits(d(1, 1, max_small_bags=0), CHILD_MG)[0] is False
    assert drivers.fits(d(1, 1, active=False), CHILD_MG)[0] is False


def test_owning_a_seat_does_not_replace_the_answer():
    # One seat does not cover two or three children: a driver who declines is left out.
    owner = d(1, 1, children_without_seat="declines", infant_seats=2, boosters=1)
    assert drivers.fits(owner, CHILD_MG)[0] is False
    # Without children, declining does not matter.
    assert drivers.fits(owner, {"meet_and_greet": 0})[0] is True


def test_order_puts_accepting_drivers_first_for_a_child_booking():
    pool = [d(1, 1), d(2, 2, children_without_seat="accepts"), d(3, 3, children_without_seat="declines"),
            d(4, 4, children_without_seat="accepts")]
    assert [x["id"] for x in drivers.order(pool, CHILD_MG)] == [2, 4, 1]
    assert [x["id"] for x in drivers.order(pool, {})] == [1, 2, 3, 4]


def test_clean_normalises_and_refuses_bad_values():
    c = drivers.clean({"phone": "9111 0001", "email": " A@X.COM ", "car_plate": "sla 1234 x",
                       "max_large_bags": "", "smoker": False, "unknown": 1})
    assert c == {"phone": "+6591110001", "email": "a@x.com", "car_plate": "SLA1234X",
                 "max_large_bags": None, "smoker": False}
    with pytest.raises(ValueError):
        drivers.clean({"food_policy": "maybe"})
    with pytest.raises(ValueError):
        drivers.clean({"email": "not-an-email"})
    # A driver cannot change their own rank, name or active flag.
    assert drivers.clean({"priority_rank": 1, "name": "x", "active": False}, drivers.SELF_FIELDS) == {}


def test_summary_reads_plainly():
    s = drivers.summary(d(1, 1, food_policy="drinks_only", children_without_seat="accepts",
                          max_large_bags=4, helps_with_luggage=True, smoker=False, meet_and_greet=True))
    assert s == ["drinks only", "takes children without a seat", "max 4 large / ? small bags",
                 "helps with luggage", "non-smoker", "does Meet & Greet"]


def test_offer_text_has_no_customer_price():
    b = {"reference": "NL-1", "pickup_at": datetime(2026, 12, 4, 15, 0), "pickup_location": "Changi T2",
         "dropoff_location": "MBS", "passengers": 4, "quoted_total_cents": 128000, **CHILD_MG}
    text = "\n".join(offers.offer_lines(b)) + offers.whatsapp_text(b, "https://x/offer/T")
    assert "S$" not in text and "1280" not in text
    assert "Meet & Greet" in text and "young children" in text and "https://x/offer/T" in text


def test_batch_settings(monkeypatch):
    monkeypatch.delenv("OFFER_BATCH_SIZE", raising=False)
    monkeypatch.delenv("OFFER_GAP_MINUTES", raising=False)
    assert offers.batch_size() == 5 and offers.gap() == timedelta(minutes=2) and offers.max_batches() == 10
    monkeypatch.setenv("OFFER_BATCH_SIZE", "50")
    assert offers.batch_size() == 50
    monkeypatch.setenv("OFFER_BATCH_SIZE", "lots")
    assert offers.batch_size() == 5


def test_driver_copy_for_power_automate():
    body = sync_out.driver_payload({"name": "C", "phone": "+6591110003", "smoker": False,
                                    "children_without_seat": "accepts"})
    assert body["mobile"] == "6591110003" and body["smoker"] is False and body["source"] == "aws"
    assert "profile_token" not in body


def test_star_rating_starts_at_100_fives():
    assert drivers.star_rating([]) == 5.0
    assert drivers.star_rating([4]) == 4.99                 # 495 + 4 = 499 / 100
    assert drivers.star_rating([1, 3]) == 4.94              # 490 + 1 + 3 = 494 / 100
    assert drivers.star_rating([4] * 150) == 4.0            # only the last 100 count


def test_drivers_who_accept_everything_go_first():
    all_yes = d(9, 50, children_without_seat="accepts", meet_and_greet=True, helps_with_luggage=True)
    pool = [d(1, 1), d(2, 2, children_without_seat="accepts"), all_yes]
    assert [x["id"] for x in drivers.order(pool, {})] == [9, 1, 2]
    assert [x["id"] for x in drivers.order(pool, CHILD_MG)] == [9, 2, 1]
    assert drivers.accepts_everything({**all_yes, "max_large_bags": 6})     # a bag limit is fine
    assert not drivers.accepts_everything({**all_yes, "meet_and_greet": None})


def test_gender_and_non_smoking_are_requirements():
    lady = {"driver_gender_pref": "female"}
    assert drivers.fits(d(1, 1, gender="female"), lady)[0] is True
    assert drivers.fits(d(1, 1, gender="male"), lady)[0] is False
    assert drivers.fits(d(1, 1), lady)[0] is False                    # not answered: not offered
    assert drivers.fits(d(1, 1, gender="male"), {"driver_gender_pref": "any"})[0] is True
    smoke_free = {"non_smoking_driver": 1}
    assert drivers.fits(d(1, 1, smoker=False), smoke_free)[0] is True
    assert drivers.fits(d(1, 1, smoker=True), smoke_free)[0] is False
    assert drivers.fits(d(1, 1), smoke_free)[0] is False
    assert drivers.clean({"gender": "female"}) == {"gender": "female"}
    assert "gender" in drivers.SELF_FIELDS
    with pytest.raises(ValueError):
        drivers.clean({"gender": "x"})


def test_offer_shows_requests_and_passenger_answers():
    b = {"reference": "NL-1", "pickup_at": datetime(2026, 12, 4, 15, 0), "driver_gender_pref": "female",
         "non_smoking_driver": 1, "passenger_gender": "female", "passenger_smoker": 0}
    text = "\n".join(offers.offer_lines(b))
    assert "lady driver requested" in text and "non-smoking driver requested" in text
    assert "Passenger: female, non-smoker" in text
