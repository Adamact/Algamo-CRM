#!/usr/bin/env bash
# Run a `crm` command on the server with the instance's configuration, as the instance
# user. The env file is read by uv (never exported through `env $(cat ...)`, which would
# show secrets in the process list).
#
#   sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm user-create --email ... --name ...
#   sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm db-status
set -euo pipefail

[[ $# -ge 2 ]] || { echo "usage: $0 crm|crm-staging <crm subcommand> [args...]" >&2; exit 2; }
INSTANCE=$1
shift
case $INSTANCE in crm | crm-staging) ;; *) echo "unknown instance: $INSTANCE" >&2; exit 2 ;; esac
[[ $(id -un) == "$INSTANCE" ]] || { echo "run as the $INSTANCE user (sudo -u $INSTANCE)" >&2; exit 1; }

cd "/var/www/$INSTANCE/app"
exec uv run --frozen --no-sync --env-file "/etc/$INSTANCE/$INSTANCE.env" crm "$@"
