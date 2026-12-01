#!/usr/bin/env bash
# The booking app server's update steps. /usr/local/bin/nanyang-app-sync runs the copy of this file on
# GitHub main every 5 minutes, so a change here takes effect on the next run without logging in.
set -euo pipefail
APP=/opt/nanyang-app; JEV=/opt/jev-triage; STATE=/var/lib/nanyang-sync
mkdir -p "$STATE"
log() { echo "$(date '+%F %T') $*"; logger -t nanyang-app-sync "$*"; }

# booking app: /opt/nanyang-app becomes a git working copy the first time (settings files are untracked and stay)
if [ ! -d "$APP/.git" ]; then
  git -C "$APP" init -q
  git -C "$APP" remote add origin git@github-substrait:neotengkuan/nanyanglimousine-substrait.git
fi
git -C "$APP" fetch -q --depth 50 origin main
NEW_APP=$(git -C "$APP" rev-parse origin/main); OLD_APP=$(cat "$STATE/app" 2>/dev/null || echo none)

[ -d "$JEV/.git" ] || git clone -q --depth 1 git@github-jev:neotengkuan/jev-triage.git "$JEV"
git -C "$JEV" fetch -q --depth 1 origin main
NEW_JEV=$(git -C "$JEV" rev-parse origin/main); OLD_JEV=$(cat "$STATE/jev" 2>/dev/null || echo none)

[ "$NEW_APP" = "$OLD_APP" ] && [ "$NEW_JEV" = "$OLD_JEV" ] && exit 0
cd "$APP/deploy/aws"
C=(docker compose -f docker-compose.prod.yml --env-file .env --profile crew)

if [ "$NEW_APP" != "$OLD_APP" ]; then
  FRONT=yes
  if [ "$OLD_APP" != none ] && git -C "$APP" cat-file -e "$OLD_APP" 2>/dev/null \
     && [ -f "$APP/frontend/dist/index.html" ] \
     && [ -z "$(git -C "$APP" diff --name-only "$OLD_APP" "$NEW_APP" -- frontend)" ]; then FRONT=no; fi
  git -C "$APP" reset -q --hard origin/main
  log "booking app at ${NEW_APP:0:7} (web pages rebuilt: $FRONT)"
  if [ "$FRONT" = yes ]; then
    docker run --rm -v "$APP/frontend:/app" -w /app node:22-alpine \
      sh -c "npm ci --no-audit --no-fund --loglevel=error && npm run build" >/dev/null
  fi
  "${C[@]}" --profile tools run --rm migrate 2>&1 | grep -iv password | tail -2 || true
  "${C[@]}" up -d --build            # every box, so settings changes in this folder apply too
  echo "$NEW_APP" > "$STATE/app"
fi
if [ "$NEW_JEV" != "$OLD_JEV" ]; then
  git -C "$JEV" reset -q --hard origin/main
  log "triage crew at ${NEW_JEV:0:7}"
  "${C[@]}" up -d --build crew
  echo "$NEW_JEV" > "$STATE/jev"
fi
log "sync done"
