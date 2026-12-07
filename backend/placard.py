"""Meet & Greet placard: the passenger's name, large, for the driver to hold up in the arrival hall.

Added 7 Dec 2026, so the AWS booking app gives the driver a placard the way Power Automate's
"Send Booking Confirmation And Placard" does. It is a page, not an attachment: the driver opens
it from the job email or WhatsApp, turns the phone sideways and holds it up, or prints it
(it prints as one landscape A4 sheet). Opened with the driver's own acknowledgement link, so
only the assigned driver can see it, and it closes with that link.
"""
from __future__ import annotations

import html

_STYLE = """
@page { size: A4 landscape; margin: 12mm; }
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; background: #fff; color: #111;
  font-family: Arial, Helvetica, sans-serif; }
.sheet { min-height: 100vh; display: flex; flex-direction: column; align-items: center;
  justify-content: center; text-align: center; padding: 4vh 4vw; border: 1.2vmin solid #1f2a44; }
.brand { font-size: 4.5vmin; font-weight: 700; letter-spacing: .08em; color: #1f2a44; }
.name { font-size: var(--size); font-weight: 800; line-height: 1.05; margin: 4vh 0;
  overflow-wrap: anywhere; }
.small { font-size: 3.4vmin; color: #444; }
.bar { position: fixed; top: 0; left: 0; right: 0; display: flex; gap: 8px; justify-content: center;
  padding: 8px; background: #f1f3f8; font-size: 15px; }
.bar button { font-size: 15px; padding: 8px 14px; border-radius: 8px; border: 1px solid #1f2a44;
  background: #fff; }
@media print { .bar { display: none; } .sheet { min-height: 0; height: 180mm; } }
"""


def name_size(name: str) -> str:
    """A font size that keeps a long name on the sheet: shorter names get bigger letters."""
    n = max(len(name.strip()), 1)
    if n <= 10:
        return "18vmin"
    if n <= 16:
        return "14vmin"
    if n <= 24:
        return "10.5vmin"
    return "8vmin"


def page(name: str | None, reference: str | None, flight: str | None) -> str:
    """The placard as a complete HTML page. Pure; every value is escaped."""
    shown = (name or "").strip() or "Nanyang Limousine guest"
    extra = " · ".join(x for x in (flight and f"Flight {flight}", reference) if x)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Placard {html.escape(reference or '')}</title>
<style>{_STYLE}</style></head>
<body>
<div class="bar"><span>Turn the phone sideways to hold it up.</span>
<button onclick="window.print()">Print or save as PDF</button></div>
<div class="sheet">
<div class="brand">NANYANG LIMOUSINE</div>
<div class="name" style="--size:{name_size(shown)}">{html.escape(shown)}</div>
<div class="small">{html.escape(extra)}</div>
</div>
</body></html>"""


def link_from_ack(ack_link: str) -> str:
    """The placard address for a driver's acknowledgement link ({base}/ack/{token})."""
    base, _, token = ack_link.rpartition("/ack/")
    return f"{base}/api/ack/{token}/placard"
