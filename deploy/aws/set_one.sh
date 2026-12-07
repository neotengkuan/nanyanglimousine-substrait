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
# A phone paste can arrive two or more times (the Paste button plus a long-press paste):
# when the value is one piece repeated, keep one copy.
for N in 2 3 4 5; do
  if [ $(( ${#V} % N )) -eq 0 ]; then
    P=${V:0:$(( ${#V} / N ))}; R=""
    for _ in $(seq "$N"); do R="$R$P"; done
    if [ -n "$P" ] && [ "$R" = "$V" ]; then
      V=$P; echo "The value was pasted $N times; one copy is kept."; break
    fi
  fi
done
if [ "$NAME" = OPENROUTER_API_KEY ] && ! printf '%s' "$V" | grep -Eq '^sk-or-v1-[0-9a-f]{64}$'; then
  echo "That does not look like an OpenRouter key (sk-or-v1- and 64 letters/digits), so nothing changed."; exit 1
fi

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
  if "${C[@]}" exec -T crew python3 -c "import os,sys,httpx;r=httpx.get('https://openrouter.ai/api/v1/key',headers={'Authorization':'Bearer '+os.environ['OPENROUTER_API_KEY']},timeout=15);print('OpenRouter check:', 'key accepted' if r.status_code==200 else 'REJECTED (HTTP %s)' % r.status_code);sys.exit(r.status_code!=200)" </dev/null; then
    rm -f app.env.bak
  else
    cp app.env.bak app.env && "${C[@]}" up -d --force-recreate backend crew >/dev/null 2>&1
    echo "The old value is back in place. Create a new key and run this again."
  fi
fi
echo "Tip: paste only once at the hidden prompt, then press Enter."
