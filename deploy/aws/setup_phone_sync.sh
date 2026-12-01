#!/usr/bin/env bash
# Run ONCE from the laptop, in this repository:   bash deploy/aws/setup_phone_sync.sh
#
# After this, a push to GitHub (main) of either the booking app or jev-triage reaches the booking app server
# within 5 minutes, so changes can be made from the phone.
#   1. installs the 5-minute sync job and two read-only GitHub keys on the server (server_sync_install.sh)
#   2. registers the keys on the two repositories with the gh tool
#   3. runs the first sync: the booking app is checked against GitHub and the triage crew is built and started
set -euo pipefail
cd "$(dirname "$0")"
SSH_KEY=~/.ssh/lightsail-sg.pem
APP=ubuntu@52.221.121.214

echo "== 1. Sync job on the server"
OUT=$(ssh -i "$SSH_KEY" "$APP" "sudo bash -s" < server_sync_install.sh 2>/dev/null)
K1=$(printf '%s\n' "$OUT" | sed -n 's/^KEY-substrait: //p'); K2=$(printf '%s\n' "$OUT" | sed -n 's/^KEY-jev: //p')
[ -n "$K1" ] && [ -n "$K2" ] || { echo "Could not read the server's keys"; exit 1; }
echo "Installed (runs every 5 minutes)."

echo "== 2. Read-only keys on GitHub"
add_key() {   # repo key
  printf '%s\n' "$2" > /tmp/nanyang-key.pub
  gh repo deploy-key add /tmp/nanyang-key.pub -R "$1" -t "nanyang-app server read-only" 2>&1 | grep -iv "already" || true
  rm -f /tmp/nanyang-key.pub
}
add_key neotengkuan/nanyanglimousine-substrait "$K1"
add_key neotengkuan/jev-triage "$K2"
echo "Keys added."

echo "== 3. First sync (builds the triage crew: about 5-10 minutes)"
ssh -i "$SSH_KEY" "$APP" "sudo /usr/local/bin/nanyang-app-sync </dev/null 2>&1 | tail -6; cd /opt/nanyang-app/deploy/aws && sudo docker compose -f docker-compose.prod.yml --env-file .env --profile crew ps --format '{{.Service}} {{.Status}}' </dev/null"
