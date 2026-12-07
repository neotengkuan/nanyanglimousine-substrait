"""7 Dec 2026: the AWS booking app gives the driver a Meet & Greet placard, like Power Automate."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OPENROUTER_API_KEY", "test-key-not-real")

import confirmations  # noqa: E402
import placard  # noqa: E402
from tests.test_confirmations import booking  # noqa: E402


def test_page_shows_the_name_escaped_with_flight_and_reference():
    out = placard.page("Wong <b>", "NL-B7LPRN", "SQ799")
    assert "Wong &lt;b&gt;" in out and "<b>" not in out.split("<body>")[1].split("NANYANG")[1]
    assert "Flight SQ799 · NL-B7LPRN" in out and "A4 landscape" in out


def test_page_without_a_name_still_works():
    assert "Nanyang Limousine guest" in placard.page("  ", "NL-X", None)


def test_long_names_get_smaller_letters():
    assert placard.name_size("Wong") == "18vmin"
    assert placard.name_size("Mr and Mrs Alexander Tan Wei Ming") == "8vmin"


def test_link_from_ack():
    assert placard.link_from_ack("https://book.x.com/ack/ABC") == "https://book.x.com/api/ack/ABC/placard"


def test_driver_email_and_whatsapp_carry_the_placard_only_with_meet_and_greet():
    link = "https://x/ack/T"
    with_mg = booking(meet_and_greet=1)
    assert "https://x/api/ack/T/placard" in confirmations.body(with_mg, "driver", link)
    assert "https://x/api/ack/T/placard" in confirmations.whatsapp_text(with_mg, "driver", link)
    assert "placard" not in confirmations.body(booking(meet_and_greet=0), "driver", link)
    assert "placard" not in confirmations.whatsapp_text(booking(), "driver", link)


def test_passenger_is_told_the_driver_holds_a_placard_but_gets_no_link():
    link = "https://x/ack/P"
    p = confirmations.body(booking(meet_and_greet=1), "passenger", link)
    w = confirmations.whatsapp_text(booking(meet_and_greet=1), "passenger", link)
    assert "placard with your name" in p and "placard with your name" in w
    assert "/placard" not in p and "/placard" not in w
