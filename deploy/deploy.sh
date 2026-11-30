#!/usr/bin/env bash
# Deploy (or roll back) an Älgamo CRM instance. Run as the instance user:
#
#   sudo -u crm /var/www/crm/app/deploy/deploy.sh crm                    # latest main
#   sudo -u crm /var/www/crm/app/deploy/deploy.sh crm --rollback <sha>   # previous commit
#
# Deploy: fast-forward main, uv sync --frozen, build the frontend, check and apply
# migrations (a failing migration stops here, before any restart, so the old version keeps
# serving), restart the API and worker, then poll /api/health until it reports ok.
# Rollback: check out <sha>, rebuild and restart WITHOUT running migrations (migrations
# are backward compatible, docs/database.md). The next normal deploy returns to main.
#
# Every deploy writes /var/lib/<instance>/deployed.json (commit, time, previous commit).
set -euo pipefail

usage() {
  echo "usage: $0 crm|crm-staging [--rollback <sha>]" >&2
  exit 2
}

[[ $# -ge 1 ]] || usage
INSTANCE=$1
shift
case $INSTANCE in crm | crm-staging) ;; *) usage ;; esac
ROLLBACK=
if [[ $# -gt 0 ]]; then
  [[ $1 == --rollback && $# -eq 2 ]] || usage
  ROLLBACK=$2
fi

APP_DIR=/var/www/$INSTANCE/app
ENV_FILE=/etc/$INSTANCE/$INSTANCE.env
STATE=/var/lib/$INSTANCE/deployed.json
HEALTH_TIMEOUT=60

log() { printf 'deploy[%s]: %s\n' "$INSTANCE" "$*"; }
die() { printf 'deploy[%s]: %s\n' "$INSTANCE" "$*" >&2; exit 1; }

[[ $(id -un) == "$INSTANCE" ]] || die "run as the $INSTANCE user: sudo -u $INSTANCE $0 $INSTANCE"
[[ -r $ENV_FILE ]] || die "cannot read $ENV_FILE"
cd "$APP_DIR"

crm() { uv run --frozen --no-sync --env-file "$ENV_FILE" crm "$@"; }

base_url=$(sed -n 's/^APP_BASE_URL=//p' "$ENV_FILE" | tail -n 1)
[[ -n $base_url ]] || die "APP_BASE_URL is not set in $ENV_FILE"

[[ -z $(git status --porcelain --untracked-files=no) ]] || die "the checkout has local changes; refusing"
previous=$(git rev-parse HEAD)

# 1. Code -----------------------------------------------------------------------------
git fetch --quiet origin
if [[ -n $ROLLBACK ]]; then
  target=$(git rev-parse --verify --quiet "$ROLLBACK^{commit}") || die "unknown commit $ROLLBACK"
  git -c advice.detachedHead=false checkout --quiet "$target"
  log "rolled back the checkout to $(git log -1 --format='%h %s')"
else
  git checkout --quiet main
  git merge --ff-only --quiet origin/main || die "main cannot be fast-forwarded to origin/main"
  log "at $(git log -1 --format='%h %s')"
fi

restore_previous() {
  # Back to the code the running processes were started from, so an unplanned restart
  # (Restart=on-failure) does not load new code against the old schema.
  git -c advice.detachedHead=false checkout --quiet "$previous"
  uv sync --frozen --no-dev --quiet
  rm -rf frontend/dist.new
}

# 2. Dependencies and frontend build ------------------------------------------------------
# The build goes to dist.new; nginx keeps serving dist until the swap after migrations.
uv sync --frozen --no-dev --quiet
rm -rf frontend/dist.new
(
  cd frontend
  nice -n 10 npm ci --no-audit --no-fund --silent
  nice -n 10 npm run build --silent -- --outDir dist.new --emptyOutDir
) || { restore_previous; die "frontend build failed; nothing changed"; }
log "built frontend/dist.new"

# 3. Migrations (deploy only) --------------------------------------------------------------
if [[ -z $ROLLBACK ]]; then
  if ! crm db-migrate --check || ! crm db-migrate; then
    restore_previous
    die "migration failed; NOT restarting, the old version keeps serving (checkout restored
    to $previous). Fix forward with a new commit."
  fi
fi

# Swap the frontend in one rename (nginx serves dist).
rm -rf frontend/dist.old
[[ -d frontend/dist ]] && mv frontend/dist frontend/dist.old
mv frontend/dist.new frontend/dist

# 4. Restart --------------------------------------------------------------------------------
sudo /usr/bin/systemctl restart "$INSTANCE-api" "$INSTANCE-worker"
log "restarted $INSTANCE-api and $INSTANCE-worker"

# 5. Health -----------------------------------------------------------------------------------
deadline=$((SECONDS + HEALTH_TIMEOUT))
until body=$(curl --silent --fail --max-time 5 "$base_url/api/health") && [[ $body == *'"status":"ok"'* ]]; do
  if ((SECONDS >= deadline)); then
    sudo /usr/bin/systemctl status "$INSTANCE-api" "$INSTANCE-worker" | head -n 40 || true
    die "health check failed after ${HEALTH_TIMEOUT}s. Previous commit: $previous
    roll back with: $0 $INSTANCE --rollback $previous"
  fi
  sleep 2
done
log "healthy: $body"

# 6. Security headers on the live site (#103).
python3 scripts/check_headers.py "$base_url" ||
  die "security headers are wrong (nginx config?); the new version is running. Fix the
  nginx config, or roll back: $0 $INSTANCE --rollback $previous"

current=$(git rev-parse HEAD)
printf '{"commit": "%s", "previous": "%s", "deployed_at": "%s", "rollback": %s}\n' \
  "$current" "$previous" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$([[ -n $ROLLBACK ]] && echo true || echo false)" \
  >"$STATE"
log "done ($current); recorded in $STATE"
