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
# Overrides: HOST=..., PORT=..., REPO_URL=... in the environment.
set -euo pipefail

usage() {
  echo "usage: $0 crm|crm-staging" >&2
  exit 2
}

[[ $# -eq 1 ]] || usage
INSTANCE=$1
case $INSTANCE in
  crm)
    : "${HOST:=crm.algamo.se}" "${PORT:=8100}"
    API_MEMORY_MAX=768M WORKER_MEMORY_MAX=512M
    ;;
  crm-staging)
    : "${HOST:=crm-staging.algamo.se}" "${PORT:=8101}"
    API_MEMORY_MAX=384M WORKER_MEMORY_MAX=256M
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
  [[ $INSTANCE == crm-staging ]] && app_env=staging
  cat >"$tmp/env" <<EOF
# $INSTANCE configuration. Mode 0640 root:$INSTANCE. Secrets only here (docs/secrets.md).
APP_ENV=$app_env
APP_BASE_URL=https://$HOST
DATABASE_URL=postgresql://crm_app:replace-me@127.0.0.1:5432/${INSTANCE_ID}
MIGRATION_DATABASE_URL=postgresql://crm_owner:replace-me@127.0.0.1:5432/${INSTANCE_ID}
REDIS_URL=redis://crm:replace-me@127.0.0.1:6379/0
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
  install -m 0640 -o root -g "$INSTANCE" "$tmp/env" "$ENV_FILE"
  echo "provision: wrote $ENV_FILE (fill in every replace-me)"
fi

# 3. systemd units ----------------------------------------------------------------------
render "$HERE/systemd/crm-api.service.tmpl" >"$tmp/api"
render "$HERE/systemd/crm-worker.service.tmpl" >"$tmp/worker"
install_if_changed "$tmp/api" "/etc/systemd/system/$INSTANCE-api.service" 0644
install_if_changed "$tmp/worker" "/etc/systemd/system/$INSTANCE-worker.service" 0644
# Host check every 10 minutes (#105): disk, memory, units; pings the external monitor.
render "$HERE/systemd/crm-hostcheck.service.tmpl" >"$tmp/hostcheck"
install_if_changed "$tmp/hostcheck" "/etc/systemd/system/$INSTANCE-hostcheck.service" 0644
install_if_changed "$HERE/systemd/crm-hostcheck.timer" "/etc/systemd/system/$INSTANCE-hostcheck.timer" 0644
# One resource ceiling for every CRM unit, and the CRM's own journal namespace (#106).
install_if_changed "$HERE/systemd/crm.slice" /etc/systemd/system/crm.slice 0644
install_if_changed "$HERE/systemd/journald@crm.conf" /etc/systemd/journald@crm.conf 0644
systemctl daemon-reload
systemctl enable --quiet "$INSTANCE-api.service" "$INSTANCE-worker.service"
systemctl enable --quiet --now "$INSTANCE-hostcheck.timer"

# 4. sudoers rule for deploy.sh (restart/status of its own two units only) --------------
render "$HERE/sudoers/crm-deploy.tmpl" >"$tmp/sudoers"
visudo -cqf "$tmp/sudoers" || { echo "provision.sh: sudoers template invalid" >&2; exit 1; }
install_if_changed "$tmp/sudoers" "/etc/sudoers.d/$INSTANCE-deploy" 0440

# 5. nginx server block (HTTP only until the certificate exists) ------------------------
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
if sudo -u postgres psql -Atqc "select 1 from pg_database where datname = '$INSTANCE_ID'" | grep -q 1; then
  sudo -u postgres psql -d "$INSTANCE_ID" -v ON_ERROR_STOP=1 -q -f "$HERE/postgres/hardening.sql"
  echo "provision: applied postgres/hardening.sql to $INSTANCE_ID"
  hardened=1
else
  hardened=0
fi

# 7. What is left ----------------------------------------------------------------------
cat <<EOF

provision: $INSTANCE is set up. Remaining manual steps (docs/operations.md):
EOF
[[ $need_cert == 1 ]] && cat <<EOF
  - TLS: certbot certonly --webroot -w /var/www/letsencrypt -d $HOST
         then run this script again to enable the HTTPS server block.
EOF
cat <<EOF
  - Database: sudo -u postgres psql -v db=$INSTANCE_ID -f $HERE/postgres/create_db.sql
              then run this script again (it applies postgres/hardening.sql), and set the
              crm_readonly password: sudo -u postgres psql -c '\password crm_readonly'
              and the pg_hba.conf lines from $HERE/postgres/pg_hba.snippet
  - Redis:    ACL user from $HERE/redis/acl.snippet
  - Secrets:  fill in every replace-me in $ENV_FILE
  - Deploy:   sudo -u $INSTANCE $APP_DIR/deploy/deploy.sh $INSTANCE
  - Admin:    sudo -u $INSTANCE $APP_DIR/deploy/crm-cli.sh $INSTANCE user-create --email ... --name ...
EOF
