#!/usr/bin/env bash
# Provision an Älgamo CRM instance on the shared server. Run as root; idempotent.
#
#   sudo deploy/provision.sh crm            # production: crm.algamo.se, port 8100
#   sudo deploy/provision.sh crm-staging    # optional staging: crm-staging.algamo.se, 8101
#
# Creates the system user, directories and env file skeleton, installs the systemd units,
# the sudoers rule for deploys and the nginx server block (HTTP only until the certificate
# exists), then prints what is left to do by hand. The full runbook is in
# docs/operations.md. It never touches Attestro's users, units or nginx server blocks.
#
# Overrides: HOST=..., PORT=..., PG_PORT=..., REPO_URL=... in the environment.
# Staging (#104) always gets nginx basic auth (STAGING_BASIC_AUTH=1), its own slice
# crm_staging.slice, its own journal namespace crm-staging and its own Postgres cluster
# (PG_PORT 5433): docs/ops/environments.md.
set -euo pipefail

usage() {
  echo "usage: $0 crm|crm-staging" >&2
  exit 2
}

[[ $# -eq 1 ]] || usage
INSTANCE=$1
case $INSTANCE in
  crm)
    : "${HOST:=crm.algamo.se}" "${PORT:=8100}" "${PG_PORT:=5432}"
    API_MEMORY_MAX=768M WORKER_MEMORY_MAX=512M
    STAGING_BASIC_AUTH=0
    ;;
  crm-staging)
    : "${HOST:=crm-staging.algamo.se}" "${PORT:=8101}" "${PG_PORT:=5433}"
    API_MEMORY_MAX=384M WORKER_MEMORY_MAX=256M
    # Not overridable: staging runs with test login, which must never be reachable
    # without basic auth in front of it.
    STAGING_BASIC_AUTH=1
    ;;
  *) usage ;;
esac
: "${REPO_URL:=https://github.com/Adamact/Algamo-CRM.git}"
INSTANCE_ID=${INSTANCE//-/_}
export INSTANCE INSTANCE_ID HOST PORT API_MEMORY_MAX WORKER_MEMORY_MAX
VARS='${INSTANCE} ${INSTANCE_ID} ${HOST} ${PORT} ${API_MEMORY_MAX} ${WORKER_MEMORY_MAX}'

[[ $EUID -eq 0 ]] || { echo "provision.sh: run as root (sudo)" >&2; exit 1; }
command -v envsubst >/dev/null || { echo "provision.sh: needs envsubst (apt install gettext-base)" >&2; exit 1; }

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
HOME_DIR=/var/www/$INSTANCE
APP_DIR=$HOME_DIR/app
STATE_DIR=/var/lib/$INSTANCE
ETC_DIR=/etc/$INSTANCE
ENV_FILE=$ETC_DIR/$INSTANCE.env
# A dash in a slice name means nesting in systemd (crm-staging.slice would sit inside
# crm.slice and share production's ceiling), so the slice is named after INSTANCE_ID.
SLICE=$INSTANCE_ID.slice
HTPASSWD=/etc/nginx/$INSTANCE.htpasswd

render() { # template -> stdout, only our variables (nginx's $uri etc. stay)
  envsubst "$VARS" <"$1"
}

install_if_changed() { # content-file target mode
  if [[ ! -f $2 ]] || ! cmp -s "$1" "$2"; then
    install -m "$3" "$1" "$2"
    echo "provision: wrote $2"
  fi
}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# 1. System user and directories ------------------------------------------------------
if ! id -u "$INSTANCE" >/dev/null 2>&1; then
  useradd --system --home "$HOME_DIR" --shell /usr/sbin/nologin "$INSTANCE"
  echo "provision: created system user $INSTANCE"
fi
install -d -m 0750 -o "$INSTANCE" -g "$INSTANCE" "$HOME_DIR" "$STATE_DIR"
install -d -m 0750 -o root -g "$INSTANCE" "$ETC_DIR"
# nginx (www-data) needs to traverse the home directory to serve frontend/dist.
chmod 0751 "$HOME_DIR"

if [[ ! -d $APP_DIR/.git ]]; then
  sudo -u "$INSTANCE" git clone --quiet "$REPO_URL" "$APP_DIR"
  echo "provision: cloned $REPO_URL into $APP_DIR"
fi

# 2. Env file skeleton (never overwritten; values are filled in by hand) ---------------
if [[ ! -f $ENV_FILE ]]; then
  app_env=production
  redis_url=redis://crm:replace-me@127.0.0.1:6379/0
  if [[ $INSTANCE == crm-staging ]]; then
    app_env=staging
    # Its own Redis user and DB, or its own redis-server: docs/ops/environments.md.
    redis_url=replace-me
  fi
  cat >"$tmp/env" <<EOF
# $INSTANCE configuration. Mode 0640 root:$INSTANCE. Secrets only here (docs/secrets.md).
APP_ENV=$app_env
APP_BASE_URL=https://$HOST
DATABASE_URL=postgresql://crm_app:replace-me@127.0.0.1:$PG_PORT/${INSTANCE_ID}
MIGRATION_DATABASE_URL=postgresql://crm_owner:replace-me@127.0.0.1:$PG_PORT/${INSTANCE_ID}
REDIS_URL=$redis_url
# python3 -c "import secrets; print(secrets.token_urlsafe(48))"
SESSION_SECRET=replace-me
# Same generator. Until it is set, permanent erasure (GDPR) is refused (docs/secrets.md).
GDPR_SUPPRESSION_KEY=
MICROSOFT_CLIENT_ID=
MICROSOFT_CLIENT_SECRET=
TOKEN_ENCRYPTION_KEYS=
PRODUCTION_DB_NAME=crm
LOG_FORMAT=json
LOG_LEVEL=INFO
EOF
  if [[ $INSTANCE == crm-staging ]]; then
    cat >>"$tmp/env" <<'EOF'
# Staging only (#104). Every secret above differs from production's
# (deploy/check_env_distinct.sh). Fictional seed data only (docs/ops/environments.md).
ENABLE_TEST_LOGIN=true
SEED_USER_PASSWORD=replace-me
# user:password of the basic-auth user the deploy's smoke test signs in with (its line in
# /etc/nginx/crm-staging.htpasswd holds only the hash). Read by deploy.sh; the app ignores it.
STAGING_BASIC_AUTH=replace-me
EOF
  fi
  install -m 0640 -o root -g "$INSTANCE" "$tmp/env" "$ENV_FILE"
  echo "provision: wrote $ENV_FILE (fill in every replace-me)"
fi

# Uploaded files (#122: quote PDFs, encrypted by the app): the instance's own, never in the
# web root. Added to an env file written before this existed.
FILES_DIR=$STATE_DIR/files
install -d -m 0700 -o "$INSTANCE" -g "$INSTANCE" "$FILES_DIR"
if ! grep -q '^CRM_FILES_DIR=' "$ENV_FILE"; then
  printf '# Uploaded files, encrypted (#122; provision.sh).\nCRM_FILES_DIR=%s\n' "$FILES_DIR" >>"$ENV_FILE"
  echo "provision: added CRM_FILES_DIR to $ENV_FILE (restart $INSTANCE-api and $INSTANCE-worker)"
fi
# Production's backup reads the files and the GDPR erasure journal (#110, #116) through
# ACLs: traverse on the state directory, read (and a default for new files) below it. The
# app creates them 0640/0750 so the ACL mask lets crm-backup read; journal files written
# 0600 before that fix get group read here.
if [[ $INSTANCE == crm ]] && id crm-backup >/dev/null 2>&1; then
  command -v setfacl >/dev/null || { echo "provision.sh: needs setfacl (apt install acl)" >&2; exit 1; }
  JOURNAL_DIR=$STATE_DIR/gdpr-journal
  install -d -m 0750 -o "$INSTANCE" -g "$INSTANCE" "$JOURNAL_DIR"
  find "$JOURNAL_DIR" -maxdepth 1 -type f -exec chmod 0640 {} +
  find "$FILES_DIR" -type f -exec chmod 0640 {} +
  find "$FILES_DIR" -mindepth 1 -type d -exec chmod 0750 {} +
  setfacl -m u:crm-backup:x "$STATE_DIR"
  setfacl -R -m u:crm-backup:rX,d:u:crm-backup:rX "$FILES_DIR" "$JOURNAL_DIR"
fi

# 3. systemd units ----------------------------------------------------------------------
render "$HERE/systemd/crm-api.service.tmpl" >"$tmp/api"
render "$HERE/systemd/crm-worker.service.tmpl" >"$tmp/worker"
install_if_changed "$tmp/api" "/etc/systemd/system/$INSTANCE-api.service" 0644
install_if_changed "$tmp/worker" "/etc/systemd/system/$INSTANCE-worker.service" 0644
# Host check every 10 minutes (#105): disk, memory, units; pings the external monitor.
# It runs as the crm user in crm.slice and checks the host, so production only: staging
# units never run as crm or inside production's slice.
if [[ $INSTANCE == crm ]]; then
  render "$HERE/systemd/crm-hostcheck.service.tmpl" >"$tmp/hostcheck"
  install_if_changed "$tmp/hostcheck" /etc/systemd/system/crm-hostcheck.service 0644
  install_if_changed "$HERE/systemd/crm-hostcheck.timer" /etc/systemd/system/crm-hostcheck.timer 0644
fi
# One resource ceiling per instance and its own journal namespace (#106, #104):
# crm.slice + journald@crm.conf, or crm_staging.slice + journald@crm-staging.conf.
install_if_changed "$HERE/systemd/$SLICE" "/etc/systemd/system/$SLICE" 0644
install_if_changed "$HERE/systemd/journald@$INSTANCE.conf" "/etc/systemd/journald@$INSTANCE.conf" 0644
systemctl daemon-reload
systemctl enable --quiet "$INSTANCE-api.service" "$INSTANCE-worker.service"
if [[ $INSTANCE == crm ]]; then
  systemctl enable --quiet --now crm-hostcheck.timer
fi

# Backup and restore tools (production only): root-owned in /usr/local/lib/crm-tools, so
# nothing that runs as root, postgres or crm-backup comes from the crm user's checkout.
if [[ $INSTANCE == crm ]]; then
  "$HERE/backup/install-tools.sh"
fi

# 4. sudoers rule for deploy.sh (restart/status of its own two units only) --------------
render "$HERE/sudoers/crm-deploy.tmpl" >"$tmp/sudoers"
visudo -cqf "$tmp/sudoers" || { echo "provision.sh: sudoers template invalid" >&2; exit 1; }
install_if_changed "$tmp/sudoers" "/etc/sudoers.d/$INSTANCE-deploy" 0440

# 5. nginx server block (HTTP only until the certificate exists) ------------------------
# Staging: the gate secret nginx adds behind basic auth (X-CRM-Staging-Gate) and test
# login requires. Generated once; the env file gets the same value if it lacks one.
if [[ $STAGING_BASIC_AUTH == 1 ]]; then
  GATE_CONF=/etc/nginx/$INSTANCE-gate.conf
  if [[ ! -s $GATE_CONF ]]; then
    gate=$(openssl rand -hex 32)
    (umask 077 && printf 'proxy_set_header X-CRM-Staging-Gate "%s";\n' "$gate" >"$GATE_CONF")
    chown root:root "$GATE_CONF"
    echo "provision: wrote $GATE_CONF"
  fi
  gate=$(sed -n 's/^proxy_set_header X-CRM-Staging-Gate "\([0-9a-f]\{64\}\)";$/\1/p' "$GATE_CONF")
  [[ -n $gate ]] || { echo "provision.sh: $GATE_CONF is not in the expected form" >&2; exit 1; }
  if ! grep -q '^STAGING_GATE_SECRET=.' "$ENV_FILE"; then
    sed -i '/^STAGING_GATE_SECRET=/d' "$ENV_FILE"
    printf '# Sent by nginx behind basic auth; test login requires it (provision.sh).\nSTAGING_GATE_SECRET=%s\n' "$gate" >>"$ENV_FILE"
    echo "provision: added STAGING_GATE_SECRET to $ENV_FILE (restart $INSTANCE-api)"
  fi
  unset gate
fi
install -d -m 0755 /var/www/letsencrypt
# CRM-only includes (#103): log format and rate-limit zones (http context), security
# headers, and the CRM's own log directory with its logrotate config.
install -d -m 0750 -o www-data -g adm /var/log/crm-nginx
install_if_changed "$HERE/nginx/conf.d/crm-http.conf" /etc/nginx/conf.d/crm-http.conf 0644
install -d -m 0755 /etc/nginx/snippets
install_if_changed "$HERE/nginx/snippets/crm-security-headers.conf" \
  /etc/nginx/snippets/crm-security-headers.conf 0644
install_if_changed "$HERE/logrotate/crm-nginx" /etc/logrotate.d/crm-nginx 0644
render "$HERE/nginx/crm.algamo.se.conf.tmpl" >"$tmp/nginx"
# Basic auth only on staging (#104); production gets none of those lines.
if [[ $STAGING_BASIC_AUTH != 1 ]]; then
  sed -i '/^[[:space:]]*# BEGIN STAGING_BASIC_AUTH$/,/^[[:space:]]*# END STAGING_BASIC_AUTH$/d' "$tmp/nginx"
fi
if [[ ! -f /etc/letsencrypt/live/$HOST/fullchain.pem ]]; then
  sed -i '/^# BEGIN TLS$/,/^# END TLS$/d' "$tmp/nginx"
  need_cert=1
else
  need_cert=0
fi
install_if_changed "$tmp/nginx" "/etc/nginx/sites-available/$HOST.conf" 0644
ln -sfn "/etc/nginx/sites-available/$HOST.conf" "/etc/nginx/sites-enabled/$HOST.conf"
nginx -t -q
systemctl reload nginx

# 6. Role hardening (#106): once the database exists (create_db.sql), idempotent ------
# Staging's database lives in its own cluster (PG_PORT 5433, docs/operations.md).
db_exists=$(sudo -u postgres psql -p "$PG_PORT" -Atqc "select 1 from pg_database where datname = '$INSTANCE_ID'" 2>/dev/null || true)
if [[ $db_exists == 1 ]]; then
  sudo -u postgres psql -p "$PG_PORT" -d "$INSTANCE_ID" -v ON_ERROR_STOP=1 -q -f "$HERE/postgres/hardening.sql"
  echo "provision: applied postgres/hardening.sql to $INSTANCE_ID (port $PG_PORT)"
fi

# 7. What is left ----------------------------------------------------------------------
cat <<EOF

provision: $INSTANCE is set up. Remaining manual steps (docs/operations.md):
EOF
[[ $need_cert == 1 ]] && cat <<EOF
  - TLS: certbot certonly --webroot -w /var/www/letsencrypt -d $HOST
         then run this script again to enable the HTTPS server block.
EOF
if [[ $STAGING_BASIC_AUTH == 1 && ! -s $HTPASSWD ]]; then
  cat <<EOF
  - Basic auth: $HTPASSWD is missing, so nginx refuses everything but /api/health.
         Create it (docs/ops/environments.md), then: systemctl reload nginx
EOF
fi
cat <<EOF
  - Database: sudo -u postgres psql -p $PG_PORT -v db=$INSTANCE_ID -f $HERE/postgres/create_db.sql
              then run this script again (it applies postgres/hardening.sql), and set the
              crm_readonly password: sudo -u postgres psql -p $PG_PORT -c '\password crm_readonly'
              and the pg_hba.conf lines from $HERE/postgres/pg_hba.snippet
              (staging: in its own cluster's pg_hba.conf, for database crm_staging;
              docs/ops/environments.md)
  - Redis:    ACL user from $HERE/redis/acl.snippet
  - Secrets:  fill in every replace-me in $ENV_FILE
  - Deploy:   sudo -u $INSTANCE $APP_DIR/deploy/deploy.sh $INSTANCE
  - Admin:    sudo -u $INSTANCE $APP_DIR/deploy/crm-cli.sh $INSTANCE user-create --email ... --name ...
EOF
