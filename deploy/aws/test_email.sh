#!/usr/bin/env bash
# Send one test email from the booking app, exactly the way it sends owner alerts
# (Amazon SES when the MAIL_SMTP_* settings are set, otherwise Gmail; port 465).
#   cd /opt/nanyang-app/deploy/aws && sudo bash test_email.sh
# Prints "sent to <owner address>" or the reason it failed. The app password is never printed.
set -euo pipefail
cd "$(dirname "$0")"
docker compose -f docker-compose.prod.yml --env-file .env exec -T backend python - <<'PY'
import notify
from email.message import EmailMessage

cfg = notify.config()
if cfg is None:
    print("Email is not configured: set MAIL_SMTP_USER, MAIL_SMTP_PASSWORD and MAIL_FROM (Amazon SES), or GMAIL_USER and GMAIL_APP_PASSWORD, in app.env.")
    raise SystemExit(1)
user, password, owner = cfg
msg = EmailMessage()
msg["Subject"] = "Nanyang booking app on AWS: test email"
msg["From"] = user
msg["To"] = owner
msg.set_content("This is a test from the booking app on AWS (book.nanyanglimousine.com).\n"
                "If you can read this, owner alerts and reminders can be emailed.\n")
try:
    notify._send(user, password, msg)
    print(f"Test email sent through {notify.provider()} from {user} to {owner}.")
except Exception as exc:   # noqa: BLE001
    print(f"Test email FAILED ({notify.provider()}):", notify._redact(f"{type(exc).__name__}: {exc}", password))
    raise SystemExit(1)
PY
