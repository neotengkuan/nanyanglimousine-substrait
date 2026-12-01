#!/usr/bin/env bash
# Installed on the booking app server by setup_phone_sync.sh (run as root).
#
# Every 5 minutes the server checks GitHub (main branch) for:
#   neotengkuan/nanyanglimousine-substrait  -> /opt/nanyang-app  (booking app: backend, web pages, database scripts)
#   neotengkuan/jev-triage                  -> /opt/jev-triage   (triage crew pages)
# and, when either has a new commit, rebuilds and restarts only what changed:
#   web pages (frontend/) -> rebuilt with Node in a throw-away container
#   database scripts      -> Flyway migrate (no-op when nothing is new)
#   backend               -> image rebuilt, container restarted
#   triage crew           -> image rebuilt, container restarted
# Settings and secrets (.env, app.env, private/) are not in git, so a sync never touches them.
# It reads GitHub with two read-only deploy keys that live only on this server.
set -euo pipefail

command -v git >/dev/null || { apt-get update -qq && apt-get install -y -qq git >/dev/null; }
mkdir -p /root/.ssh && chmod 700 /root/.ssh
for k in substrait jev; do
  [ -f /root/.ssh/${k}_deploy ] || ssh-keygen -q -t ed25519 -N "" -C "nanyang-app $k read-only" -f /root/.ssh/${k}_deploy
done
grep -q "^github.com " /root/.ssh/known_hosts 2>/dev/null || ssh-keyscan -t ed25519 github.com >> /root/.ssh/known_hosts 2>/dev/null
cat > /root/.ssh/config <<'CFG'
Host github-substrait
  HostName github.com
  User git
  IdentityFile /root/.ssh/substrait_deploy
  IdentitiesOnly yes
Host github-jev
  HostName github.com
  User git
  IdentityFile /root/.ssh/jev_deploy
  IdentitiesOnly yes
CFG
chmod 600 /root/.ssh/config

cat > /usr/local/bin/nanyang-app-sync <<'SYNC'
#!/usr/bin/env bash
# Pull new commits from GitHub and rebuild what changed. Safe to run by hand: sudo nanyang-app-sync
set -euo pipefail
exec 9>/run/nanyang-app-sync.lock
flock -n 9 || exit 0                                    # one sync at a time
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
  "${C[@]}" up -d --build backend web
  echo "$NEW_APP" > "$STATE/app"
fi
if [ "$NEW_JEV" != "$OLD_JEV" ]; then
  git -C "$JEV" reset -q --hard origin/main
  log "triage crew at ${NEW_JEV:0:7}"
  "${C[@]}" up -d --build crew
  echo "$NEW_JEV" > "$STATE/jev"
fi
log "sync done"
SYNC
chmod 755 /usr/local/bin/nanyang-app-sync

echo "*/5 * * * * root /usr/local/bin/nanyang-app-sync >>/var/log/nanyang-app-sync.log 2>&1" > /etc/cron.d/nanyang-app-sync
chmod 644 /etc/cron.d/nanyang-app-sync
echo "KEY-substrait: $(cat /root/.ssh/substrait_deploy.pub)"
echo "KEY-jev: $(cat /root/.ssh/jev_deploy.pub)"
