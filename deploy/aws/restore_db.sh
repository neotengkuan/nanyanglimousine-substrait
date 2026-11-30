#!/usr/bin/env bash
# Loads nanyang-db-export.sql into the EMPTY database of a new server, then prints row counts.
# The export already holds the tables, the data and the Flyway history (V1 to V12), so the numbered
# migration scripts are NOT run first.
# Run it ON THE SERVER:   bash restore_db.sh private/nanyang-db-export.sql
set -euo pipefail
cd "$(dirname "$0")"
FILE="${1:-private/nanyang-db-export.sql}"
[ -f "$FILE" ] || { echo "Not found: $FILE"; exit 1; }
[ -f .env ] || { echo "Run set_env.sh first."; exit 1; }
DB_ROOT_PASSWORD="$(grep -E '^DB_ROOT_PASSWORD=' .env | cut -d= -f2-)"
DC="docker compose -f docker-compose.prod.yml --env-file .env"
SQL() { $DC exec -T -e MYSQL_PWD="$DB_ROOT_PASSWORD" db mysql -uroot --default-character-set=utf8mb4 "$@"; }

EXISTING="$(SQL -N -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='app'")"
if [ "$EXISTING" != "0" ]; then
  echo "The database already has $EXISTING tables. Nothing was changed."
  echo "To start again from empty:  $DC down -v   (this deletes the database), then  $DC up -d"
  exit 1
fi

echo "Loading $FILE ..."
SQL app < "$FILE"

echo "Rows per table (expected: bookings 29, cases 21, booking_acknowledgements 16, booking_reminders 6):"
for T in bookings cases booking_acknowledgements booking_reminders customer_memory voided_ack_tokens app_state flyway_schema_history; do
  printf '  %-28s %s\n' "$T" "$(SQL -N app -e "SELECT COUNT(*) FROM \`$T\`" 2>/dev/null || echo 'missing')"
done
