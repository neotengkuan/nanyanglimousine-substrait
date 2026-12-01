#!/usr/bin/env bash
# Set (or change) the staff login for the triage crew pages at crew.nanyanglimousine.com.
#   cd /opt/nanyang-app/deploy/aws && sudo bash set_crew_login.sh
# Asks for a user name and, with hidden typing, the password twice. Only a one-way hash of the password is
# stored (in .env, as CREW_LOGIN_HASH); the password itself is not written anywhere. The new settings are
# checked before the web server is restarted, and the login is tested at the end.
set -euo pipefail
cd "$(dirname "$0")"
C=(docker compose -f docker-compose.prod.yml --env-file .env --profile crew)

read -rp "User name [staff]: " U; U=${U:-staff}
case "$U" in *[!A-Za-z0-9._-]*) echo "Use letters, digits, dot, dash or underscore only."; exit 1;; esac
read -rsp "New password (hidden, at least 10 characters): " P; echo
read -rsp "Same password again: " P2; echo
[ "$P" = "$P2" ] || { echo "The two passwords differ, so nothing changed."; exit 1; }
[ ${#P} -ge 10 ] || { echo "Too short, so nothing changed."; exit 1; }

HASH=$(printf '%s\n' "$P" | "${C[@]}" exec -T web caddy hash-password 2>/dev/null | tail -1 | tr -d '\r')
printf '%s' "$HASH" | grep -Eq '^\$2[aby]\$' || { echo "Could not make the password hash, so nothing changed."; exit 1; }
B64=$(printf '%s' "$HASH" | base64 -w0)

if ! "${C[@]}" run --rm --no-deps -T -e CREW_LOGIN_USER="$U" -e CREW_LOGIN_HASH="$B64" web \
     caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 </dev/null; then
  echo "The web server rejected the new login settings, so nothing changed."; exit 1
fi

umask 077
cp .env .env.bak
grep -v -e '^CREW_LOGIN_USER=' -e '^CREW_LOGIN_HASH=' .env.bak > .env.new || true
printf 'CREW_LOGIN_USER=%s\nCREW_LOGIN_HASH=%s\n' "$U" "$B64" >> .env.new
mv .env.new .env && rm -f .env.bak
"${C[@]}" up -d web >/dev/null 2>&1
echo "Staff login saved for user '$U'. Web server restarted."

sleep 4
DOMAIN=$(grep '^CREW_DOMAIN=' .env 2>/dev/null | cut -d= -f2- || true); DOMAIN=${DOMAIN:-crew.nanyanglimousine.com}
NO=$(curl -s -o /dev/null -w '%{http_code}' "https://$DOMAIN/api/triage/config" || true)
YES=$(printf 'user = "%s:%s"\n' "$U" "$P" | curl -s -K - -o /dev/null -w '%{http_code}' "https://$DOMAIN/api/triage/config" || true)
echo "Check: without the password the page answers $NO (should be 401); with it, $YES (should be 200)."
