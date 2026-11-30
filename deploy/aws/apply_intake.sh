#!/usr/bin/env bash
# Adds the chat-booking intake (backend/intake.py) to backend/main.py: one import line and one
# include_router line. Safe to run twice. Run from anywhere:   bash deploy/aws/apply_intake.sh
set -euo pipefail
MAIN="$(cd "$(dirname "$0")/../.." && pwd)/backend/main.py"
[ -f "$MAIN" ] || { echo "Not found: $MAIN"; exit 1; }
if grep -q '^import intake$' "$MAIN" && grep -q 'app.include_router(intake.router)' "$MAIN"; then
  echo "main.py already includes the intake. Nothing changed."; exit 0
fi
grep -q '^import db$' "$MAIN" || { echo "Could not find the line 'import db' in main.py. Nothing changed."; exit 1; }
grep -q '^ADMIN_PASSCODE = os.getenv' "$MAIN" || { echo "Could not find the ADMIN_PASSCODE line in main.py. Nothing changed."; exit 1; }
cp "$MAIN" "$MAIN.before-intake"
grep -q '^import intake$' "$MAIN" || sed -i 's/^import db$/import db\nimport intake/' "$MAIN"
grep -q 'app.include_router(intake.router)' "$MAIN" || sed -i '/^ADMIN_PASSCODE = os.getenv/i # Bookings sent by the website'"'"'s AI chat, behind INTAKE_TOKEN (see intake.py).\napp.include_router(intake.router)\n' "$MAIN"
python3 -m py_compile "$MAIN" && rm -f "$MAIN.before-intake"
echo "main.py updated:"; grep -n -E '^import intake$|include_router\(intake' "$MAIN"
