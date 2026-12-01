#!/usr/bin/env bash
# Change ONE setting in app.env with hidden typing, then restart the boxes that read it.
#   cd /opt/nanyang-app/deploy/aws && sudo bash set_one.sh OPENROUTER_API_KEY
# The value is never shown; only its length and first 6 characters are printed so you can tell it is the
# right kind of key. A backup of the old file is kept as app.env.bak (also readable by root only).
set -euo pipefail
cd "$(dirname "$0")"
NAME=${1:?usage: sudo bash set_one.sh NAME}
case "$NAME" in *[!A-Z0-9_]*|"") echo "Setting names are capital letters, digits and _ only"; exit 1;; esac
[ -f app.env ] || { echo "app.env not found in $(pwd)"; exit 1; }

read -rsp "Paste the value for $NAME (it stays hidden), then press Enter: " V; echo
V=$(printf '%s' "$V" | tr -d '\r\n' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
[ -n "$V" ] || { echo "Nothing was pasted, so nothing changed."; exit 1; }

umask 077
cp app.env app.env.bak
grep -v "^$NAME=" app.env.bak > app.env.new || true
printf '%s=%s\n' "$NAME" "$V" >> app.env.new
mv app.env.new app.env
echo "$NAME saved: ${#V} characters, starts ${V:0:6}"

C=(docker compose -f docker-compose.prod.yml --env-file .env --profile crew)
"${C[@]}" up -d --force-recreate backend crew >/dev/null 2>&1 && echo "Booking app and triage crew restarted with the new value."

if [ "$NAME" = OPENROUTER_API_KEY ]; then
  sleep 3
  "${C[@]}" exec -T crew python3 -c "import os,httpx;r=httpx.get('https://openrouter.ai/api/v1/key',headers={'Authorization':'Bearer '+os.environ['OPENROUTER_API_KEY']},timeout=15);print('OpenRouter check:', 'key accepted' if r.status_code==200 else 'REJECTED (HTTP %s)' % r.status_code)" </dev/null
fi
