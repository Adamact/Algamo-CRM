#!/usr/bin/env bash
# Restore drill: restore a backup into the scratch database crm_restore_drill and compare
# it with production. Run as root, interactively (it asks for the age private key):
#
#   sudo /var/www/crm/app/deploy/backup/crm-restore.sh crm-20261201-0230.dump.age
#   sudo /var/www/crm/app/deploy/backup/crm-restore.sh /path/to/crm-....dump.age --keep
#
# A bare file name is downloaded from the Storage Box (settings from /etc/crm/backup.env);
# a path is used as is (its .sha256 must lie next to it). The checksum is verified, the
# file is decrypted in a pipe straight into pg_restore (no plaintext on disk), then:
# `db-migrate --check` against the scratch database and row counts per table, next to
# production's. The scratch database is dropped unless --keep.
#
# For a real disaster recovery onto a new server, see docs/operations.md: the same steps
# with the target database `crm` instead of the scratch one.
set -euo pipefail
umask 077

usage() {
  echo "usage: $0 <backup file or name> [--keep]" >&2
  exit 2
}
[[ $# -ge 1 && $# -le 2 ]] || usage
SOURCE=$1
KEEP=0
[[ ${2:-} == --keep ]] && KEEP=1
[[ $# -eq 2 && $KEEP -eq 0 ]] && usage
[[ $EUID -eq 0 ]] || { echo "crm-restore.sh: run as root (sudo)" >&2; exit 1; }

DRILL_DB=crm_restore_drill
PROD_DB=${PROD_DB:-crm}
APP_DIR=${APP_DIR:-/var/www/crm/app}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
log() { printf 'crm-restore: %s\n' "$*"; }
psql_su() { sudo -u postgres psql -X -v ON_ERROR_STOP=1 -At "$@"; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
started=$(date +%s)

# 1. Get the file and its checksum.
if [[ -f $SOURCE ]]; then
  file=$SOURCE
  [[ -f $SOURCE.sha256 ]] || { log "missing $SOURCE.sha256"; exit 1; }
  cp "$SOURCE.sha256" "$work/"
else
  set -a
  # shellcheck disable=SC1091
  . /etc/crm/backup.env
  set +a
  file=$work/$SOURCE
  sftp -q -b - -P 23 -i "${SSH_KEY:-/etc/crm-backup/ssh_key}" \
    -o BatchMode=yes -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile="${KNOWN_HOSTS:-/etc/crm-backup/known_hosts}" \
    "$STORAGE_BOX_USER@$STORAGE_BOX_HOST" <<EOF
cd $STORAGE_BOX_DIR
get $SOURCE $work/$SOURCE
get $SOURCE.sha256 $work/$SOURCE.sha256
EOF
  log "downloaded $SOURCE"
fi
expected=$(awk '{print $1; exit}' "$work/$(basename "$file").sha256")
actual=$(sha256sum "$file" | awk '{print $1}')
[[ -n $expected && $expected == "$actual" ]] || { log "checksum mismatch: refusing to restore"; exit 1; }
log "checksum OK"

# 2. The private key, never stored: paste the AGE-SECRET-KEY-1... line.
read -rsp 'age private key (AGE-SECRET-KEY-1...): ' key
echo
[[ $key == AGE-SECRET-KEY-1* ]] || { log "that is not an age private key"; exit 1; }

# 3. Fresh scratch database, then decrypt | pg_restore.
psql_su -c "drop database if exists $DRILL_DB"
psql_su -c "create database $DRILL_DB owner crm_owner"
printf '%s\n' "$key" | age --decrypt --identity - "$file" |
  sudo -u postgres pg_restore --dbname="$DRILL_DB" --no-owner --no-privileges --exit-on-error
unset key
log "restored into $DRILL_DB"

# 4. Pending migrations against the restored schema (no app settings needed).
sudo -u postgres "$APP_DIR/.venv/bin/python" - "$DRILL_DB" "$APP_DIR/migrations" <<'PY'
import sys
from pathlib import Path

from crm.core import migrate

pending = migrate.check(f"dbname={sys.argv[1]} host=/var/run/postgresql", Path(sys.argv[2]))
print("db-migrate --check: " + (f"{len(pending)} pending" if pending else "no pending migrations"))
sys.exit(1 if pending else 0)
PY

# 5. Row counts per table: drill vs production (the superuser is not filtered by RLS).
counts() {
  psql_su -d "$1" -c "
    select format('select %L, count(*) from %I;', tablename, tablename)
    from pg_tables where schemaname = 'public' order by tablename" |
    psql_su -d "$1" -F ' '
}
counts "$DRILL_DB" | LC_ALL=C sort >"$work/drill.txt"
{ counts "$PROD_DB" 2>/dev/null || true; } | LC_ALL=C sort >"$work/prod.txt"
printf '\n%-32s %12s %12s\n' table restored production
LC_ALL=C join -a 1 -e '-' -o 0,1.2,2.2 "$work/drill.txt" "$work/prod.txt" |
  awk '{ flag = ($2 == $3 || $3 == "-") ? "" : "  <- differs (production changed since the backup?)";
         printf "%-32s %12s %12s%s\n", $1, $2, $3, flag }'

# 6. Clean up.
if [[ $KEEP -eq 1 ]]; then
  log "kept $DRILL_DB (drop it with: sudo -u postgres dropdb $DRILL_DB)"
else
  psql_su -c "drop database $DRILL_DB"
  log "dropped $DRILL_DB"
fi
log "drill finished in $(($(date +%s) - started)) s; log it in docs/operations.md"
