#!/usr/bin/env bash
# Restore drill: restore a backup into the throwaway database crm_drill_<date> on this
# cluster and compare it with production. Real data never leaves the production server.
# Run as root, interactively (it asks for the age private key):
#
#   sudo /usr/local/lib/crm-tools/crm-restore.sh crm-20261201-0130.dump.age --verify
#   sudo /usr/local/lib/crm-tools/crm-restore.sh /path/to/crm-....dump.age --keep
#
# Only the root-owned copy installed by deploy/backup/install-tools.sh runs: this script,
# its Python and its modules must not come from the app checkout, which the crm user can
# write (it runs as root and as postgres, and is handed the age private key).
#
# A bare file name is downloaded from the Storage Box (settings from /etc/crm/backup.env);
# a path is used as is (its .sha256 must lie next to it). The checksum is verified, the
# file is decrypted in a pipe straight into pg_restore (no plaintext on disk), then:
# `db-migrate --check` against the drill database and row counts per table, next to
# production's. The drill database is dropped unless --keep.
#
# --verify (#110) restores with owners and grants and then runs scripts/verify_restore.py
# as crm_readonly, one organization at a time through row-level security: rows the
# restore lacks and checksums of random rows against production (hashes only). The
# script's exit code is non-zero when the verification fails.
#
# For a real disaster recovery onto a new server, see docs/operations.md: the same steps
# with the target database `crm` instead of the drill one.
set -euo pipefail
umask 077

usage() {
  echo "usage: $0 <backup file or name> [--keep] [--verify]" >&2
  exit 2
}
[[ $# -ge 1 ]] || usage
SOURCE=$1
shift
KEEP=0
VERIFY=0
for flag in "$@"; do
  case $flag in
    --keep) KEEP=1 ;;
    --verify) VERIFY=1 ;;
    *) usage ;;
  esac
done
[[ $EUID -eq 0 ]] || { echo "crm-restore.sh: run as root (sudo)" >&2; exit 1; }

DRILL_DB=${DRILL_DB:-crm_drill_$(date -u +%Y%m%d)}
[[ $DRILL_DB =~ ^crm_drill_[a-z0-9_]+$ ]] || { echo "crm-restore.sh: DRILL_DB must be crm_drill_<name>" >&2; exit 1; }
PROD_DB=${PROD_DB:-crm}
APP_DIR=${APP_DIR:-/var/www/crm/app}
TOOLS=/usr/local/lib/crm-tools
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
log() { printf 'crm-restore: %s\n' "$*"; }
psql_su() { sudo -u postgres psql -X -v ON_ERROR_STOP=1 -At "$@"; }
# Isolated (-I): no current directory, PYTHONPATH or user site on sys.path.
py_postgres() { sudo -u postgres "$TOOLS/venv/bin/python" -I "$@"; }

[[ $HERE == "$TOOLS" ]] || {
  echo "crm-restore.sh: run the root-owned copy: sudo $TOOLS/crm-restore.sh ..." >&2
  echo "  (install or update it with deploy/backup/install-tools.sh from root's clone)" >&2
  exit 1
}
[[ -x $TOOLS/venv/bin/python ]] || { echo "crm-restore.sh: $TOOLS/venv is missing (install-tools.sh)" >&2; exit 1; }
# Older tools still work, but say so: the drill should check the code that is deployed.
for pair in "lib/crm_migrate.py:src/crm/core/migrate.py" "lib/verify_restore.py:scripts/verify_restore.py"; do
  if ! cmp -s "$TOOLS/${pair%%:*}" "$APP_DIR/${pair#*:}"; then
    log "note: $TOOLS/${pair%%:*} differs from the deployed ${pair#*:}; update with install-tools.sh"
  fi
done
# A local file given relative to where the operator stands, before leaving it: nothing
# runs from the current directory, which may be the crm user's.
[[ -f $SOURCE ]] && SOURCE=$(realpath "$SOURCE")
cd /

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

# 3. Fresh drill database, then decrypt | pg_restore. For --verify the owners and grants
# are restored too (the roles exist on this cluster), so crm_readonly can read the copy
# through the same policies as production.
restore_flags=(--no-owner --no-privileges)
[[ $VERIFY -eq 1 ]] && restore_flags=()
psql_su -c "drop database if exists $DRILL_DB"
psql_su -c "create database $DRILL_DB owner crm_owner"
printf '%s\n' "$key" | age --decrypt --identity - "$file" |
  sudo -u postgres pg_restore --dbname="$DRILL_DB" "${restore_flags[@]}" --exit-on-error
unset key
log "restored into $DRILL_DB"

# 4. Pending migrations against the restored schema (no app settings needed).
# The migration files are read as data only; the code that reads them is the tools' copy.
py_postgres - "$DRILL_DB" "$APP_DIR/migrations" "$TOOLS/lib" <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[3])
import crm_migrate as migrate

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

# 6. --verify: per organization, as crm_readonly (row-level security applies).
verified=0
if [[ $VERIFY -eq 1 ]]; then
  # The restore point is the UTC time in the file name (taken just before the dump).
  stamp=$(basename "$file")
  if [[ $stamp =~ ^crm-([0-9]{4})([0-9]{2})([0-9]{2})-([0-9]{2})([0-9]{2})\.dump\.age$ ]]; then
    point="${BASH_REMATCH[1]}-${BASH_REMATCH[2]}-${BASH_REMATCH[3]}T${BASH_REMATCH[4]}:${BASH_REMATCH[5]}:00Z"
  else
    log "cannot read the restore point from the file name: --verify needs crm-YYYYMMDD-HHMM.dump.age"
    point=
  fi
  org_args=()
  while read -r org; do
    [[ -n $org ]] && org_args+=(--org "$org")
  done < <(psql_su -d "$DRILL_DB" -c "select id from organizations order by created_at")
  if [[ -z $point || ${#org_args[@]} -eq 0 ]]; then
    log "nothing to verify (no restore point or no organizations)"
    verified=1
  else
    echo
    py_postgres "$TOOLS/lib/verify_restore.py" \
      --restored "dbname=$DRILL_DB host=/var/run/postgresql" \
      --production "dbname=$PROD_DB host=/var/run/postgresql" \
      --role crm_readonly --restore-point "$point" "${org_args[@]}" || verified=$?
  fi
fi

# 7. Clean up.
if [[ $KEEP -eq 1 ]]; then
  log "kept $DRILL_DB (drop it with: sudo -u postgres dropdb $DRILL_DB)"
else
  psql_su -c "drop database $DRILL_DB"
  log "dropped $DRILL_DB"
fi
log "drill finished in $(($(date +%s) - started)) s; log it in docs/operations.md"
if [[ $verified -ne 0 ]]; then
  log "VERIFICATION FAILED: see the PROBLEM lines above"
  exit 1
fi
