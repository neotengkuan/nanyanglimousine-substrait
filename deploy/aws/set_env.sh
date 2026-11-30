#!/usr/bin/env bash
# Asks for each setting with hidden typing and writes two files beside this script:
#   .env      domain name and database passwords (the database passwords are generated here)
#   app.env   the backend's secrets
# Nothing typed here is shown on screen, sent anywhere, or stored outside this folder.
# Run it ON THE SERVER, in a plain terminal:   bash set_env.sh
set -euo pipefail
cd "$(dirname "$0")"
umask 077

DOMAIN_DEFAULT="book.nanyanglimousine.com"

ask_visible() {            # ask_visible NAME "question" [default]
  local name="$1" question="$2" default="${3:-}" value=""
  read -r -p "$question${default:+ [$default]}: " value
  value="${value:-$default}"
  printf -v "$name" '%s' "$value"
}

ask_hidden() {             # ask_hidden NAME "question"  (typed twice; may not be empty or contain a single quote)
  local name="$1" question="$2" first="" second=""
  while true; do
    read -r -s -p "$question (hidden): " first; echo
    read -r -s -p "  again to confirm: " second; echo
    if [ -z "$first" ]; then echo "  Empty. Please type a value."; continue; fi
    if [ "$first" != "$second" ]; then echo "  The two entries differ. Try again."; continue; fi
    case "$first" in *"'"*) echo "  A single quote (') cannot be stored. Try again."; continue;; esac
    break
  done
  printf -v "$name" '%s' "$first"
}

random_hex() { head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n'; }

echo "Settings for the booking app. Hidden answers are typed twice."
echo

ask_visible APP_DOMAIN       "Address of the app, without https://" "$DOMAIN_DEFAULT"
ask_hidden  ADMIN_PASSCODE   "ADMIN_PASSCODE  - passcode for the admin and dispatch pages"
ask_visible GMAIL_USER       "GMAIL_USER      - the Gmail address that sends the emails"
ask_hidden  GMAIL_APP_PASSWORD "GMAIL_APP_PASSWORD - the Gmail app password for that address"
ask_visible OWNER_EMAIL      "OWNER_EMAIL     - where owner alerts are sent" "$GMAIL_USER"
ask_hidden  TYPESAFE_API_KEY "TYPESAFE_API_KEY"
ask_hidden  OPENROUTER_API_KEY "OPENROUTER_API_KEY"
ask_visible OPENROUTER_MODEL "OPENROUTER_MODEL - model name, as set on Substrait"
ask_hidden  GOOGLE_MAPS_API_KEY "GOOGLE_MAPS_API_KEY"

# Keep generated values from an earlier run, so the database password never changes under a live database.
old() { [ -f "$1" ] && grep -E "^$2=" "$1" | head -1 | cut -d= -f2- | sed -e "s/^'//" -e "s/'$//" || true; }
DB_ROOT_PASSWORD="$(old .env DB_ROOT_PASSWORD)"; [ -n "$DB_ROOT_PASSWORD" ] || DB_ROOT_PASSWORD="$(random_hex)"
DB_PASSWORD="$(old .env DB_PASSWORD)";           [ -n "$DB_PASSWORD" ]      || DB_PASSWORD="$(random_hex)"
CHECK_TOKEN="$(old app.env CHECK_TOKEN)";        [ -n "$CHECK_TOKEN" ]      || CHECK_TOKEN="$(random_hex)"
INTAKE_TOKEN="$(old app.env INTAKE_TOKEN)";      [ -n "$INTAKE_TOKEN" ]     || INTAKE_TOKEN="$(random_hex)"

cat > .env <<ENVFILE
APP_DOMAIN=$APP_DOMAIN
DB_ROOT_PASSWORD=$DB_ROOT_PASSWORD
DB_PASSWORD=$DB_PASSWORD
ENVFILE

# Single quotes make Docker Compose take each value exactly as typed.
cat > app.env <<ENVFILE
ADMIN_PASSCODE='$ADMIN_PASSCODE'
CHECK_TOKEN='$CHECK_TOKEN'
INTAKE_TOKEN='$INTAKE_TOKEN'
GMAIL_USER='$GMAIL_USER'
GMAIL_APP_PASSWORD='$GMAIL_APP_PASSWORD'
OWNER_EMAIL='$OWNER_EMAIL'
TYPESAFE_API_KEY='$TYPESAFE_API_KEY'
OPENROUTER_API_KEY='$OPENROUTER_API_KEY'
OPENROUTER_MODEL='$OPENROUTER_MODEL'
GOOGLE_MAPS_API_KEY='$GOOGLE_MAPS_API_KEY'
ENVFILE

chmod 600 .env app.env
echo
echo "Saved: .env and app.env (readable by this user only). CHECK_TOKEN, INTAKE_TOKEN and the database passwords were generated (or kept from before)."
echo "DATABASE_URL, APP_URL and APP_BASE_URL are built from these inside docker-compose.prod.yml."
