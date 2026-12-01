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
# The sync runs git as root in folders owned by the ubuntu user; without this git refuses ("dubious ownership").
for d in /opt/nanyang-app /opt/jev-triage; do
  git config --global --get-all safe.directory 2>/dev/null | grep -qx "$d" || git config --global --add safe.directory "$d"
done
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
# Runs deploy/aws/sync.sh as it is on GitHub main (fetched first), one run at a time.
set -euo pipefail
exec 9>/run/nanyang-app-sync.lock
flock -n 9 || exit 0
APP=/opt/nanyang-app
if [ ! -d "$APP/.git" ]; then
  git -C "$APP" init -q
  git -C "$APP" remote add origin git@github-substrait:neotengkuan/nanyanglimousine-substrait.git
fi
git -C "$APP" fetch -q --depth 50 origin main
bash -c "$(git -C "$APP" show origin/main:deploy/aws/sync.sh)"
SYNC
chmod 755 /usr/local/bin/nanyang-app-sync

echo "*/5 * * * * root /usr/local/bin/nanyang-app-sync >>/var/log/nanyang-app-sync.log 2>&1" > /etc/cron.d/nanyang-app-sync
chmod 644 /etc/cron.d/nanyang-app-sync
echo "KEY-substrait: $(cat /root/.ssh/substrait_deploy.pub)"
echo "KEY-jev: $(cat /root/.ssh/jev_deploy.pub)"
