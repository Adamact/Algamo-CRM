#!/usr/bin/env bash
# Deploy (or roll back) an Älgamo CRM instance. Run as the instance user:
#
#   sudo -u crm /var/www/crm/app/deploy/deploy.sh crm                    # latest main
#   sudo -u crm /var/www/crm/app/deploy/deploy.sh crm --rollback <sha>   # previous commit
#   sudo -u crm /var/www/crm/app/deploy/deploy.sh crm --skip-ci-check    # see below
#
# Deploy: fast-forward main, refuse a commit whose CI is not green (scripts/check_ci.py;
# `--skip-ci-check` for an emergency when GitHub cannot be reached), uv sync --frozen,
# build the frontend, check and apply
# migrations (a failing migration stops here, before any restart, so the old version keeps
# serving), restart the API and worker, then poll /api/health until it reports ok and check
# the security headers. Staging (#104) then runs the smoke test (scripts/smoke.py) through
# its basic auth, with the user:password in STAGING_BASIC_AUTH of its env file.
# Rollback: check out <sha>, rebuild and restart WITHOUT running migrations (migrations
# are backward compatible, docs/database.md). The next normal deploy returns to main.
#
# Every deploy writes /var/lib/<instance>/deployed.json (commit, time, previous commit).
set -euo pipefail

usage() {
  echo "usage: $0 crm|crm-staging [--rollback <sha> | --skip-ci-check]" >&2
  exit 2
}

[[ $# -ge 1 ]] || usage
INSTANCE=$1
shift
case $INSTANCE in crm | crm-staging) ;; *) usage ;; esac
ROLLBACK=
SKIP_CI_CHECK=
if [[ $# -gt 0 ]]; then
  if [[ $1 == --skip-ci-check && $# -eq 1 ]]; then
    SKIP_CI_CHECK=1
  else
    [[ $1 == --rollback && $# -eq 2 ]] || usage
    ROLLBACK=$2
  fi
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

# Staging sits behind nginx basic auth (#104): the header check and the smoke test sign in
# with the credentials from the env file (passed by variable name, never on a command line).
auth_args=()
if [[ $INSTANCE == crm-staging ]]; then
  STAGING_BASIC_AUTH=$(sed -n 's/^STAGING_BASIC_AUTH=//p' "$ENV_FILE" | tail -n 1)
  [[ $STAGING_BASIC_AUTH == ?*:?* && $STAGING_BASIC_AUTH != replace-me ]] ||
    die "set STAGING_BASIC_AUTH=<user>:<password> (a user of /etc/nginx/$INSTANCE.htpasswd) in $ENV_FILE"
  export STAGING_BASIC_AUTH
  auth_args=(--basic-auth-env STAGING_BASIC_AUTH)
fi

[[ -z $(git status --porcelain --untracked-files=no) ]] || die "the checkout has local changes; refusing"
previous=$(git rev-parse HEAD)

restore_previous() {
  # Back to the code the running processes were started from, so an unplanned restart
  # (Restart=on-failure) does not load new code against the old schema.
  git -c advice.detachedHead=false checkout --quiet "$previous"
  uv sync --frozen --no-dev --quiet
  rm -rf frontend/dist.new
}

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
  # Only a commit that passed CI is deployed (#193). A rollback returns to a commit that
  # was deployed before, so it is not asked about.
  if [[ -n $SKIP_CI_CHECK ]]; then
    log "WARNING: --skip-ci-check: deploying $(git rev-parse --short HEAD) without asking CI"
  elif ! python3 scripts/check_ci.py "$(git rev-parse HEAD)"; then
    git -c advice.detachedHead=false checkout --quiet "$previous"
    die "CI is not green for origin/main; nothing changed (checkout restored to $previous).
    Wait for CI or fix it. Only if GitHub cannot be reached and the commit is known to be
    good: $0 $INSTANCE --skip-ci-check"
  fi
fi

# 2. Dependencies and frontend build ------------------------------------------------------
# The build goes to dist.new; nginx keeps serving dist until the swap after migrations.
uv sync --frozen --no-dev --quiet
rm -rf frontend/dist.new
(
  cd frontend
  # No install scripts: they would run as the instance user, which can read
  # /etc/<instance>/<instance>.env. No dependency needs one (only fsevents, macOS-only).
  nice -n 10 npm ci --ignore-scripts --no-audit --no-fund --silent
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
python3 scripts/check_headers.py "$base_url" "${auth_args[@]}" ||
  die "security headers are wrong (nginx config?); the new version is running. Fix the
  nginx config, or roll back: $0 $INSTANCE --rollback $previous"

# 7. Smoke test on staging (#104): health, the app shell, test login, the Företag list.
# Recommended flow: deploy staging, let this pass, then deploy production.
if [[ $INSTANCE == crm-staging ]]; then
  python3 scripts/smoke.py --base-url "$base_url" "${auth_args[@]}" ||
    die "smoke test failed; the new version is running. Seeded yet? (crm-cli.sh $INSTANCE
    db-seed --reset --size medium, docs/ops/environments.md). Or roll back:
    $0 $INSTANCE --rollback $previous"
fi

current=$(git rev-parse HEAD)
printf '{"commit": "%s", "previous": "%s", "deployed_at": "%s", "rollback": %s}\n' \
  "$current" "$previous" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$([[ -n $ROLLBACK ]] && echo true || echo false)" \
  >"$STATE"
log "done ($current); recorded in $STATE"
