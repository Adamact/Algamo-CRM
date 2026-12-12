#!/usr/bin/env bash
# Install the backup and restore tools root-owned in /usr/local/lib/crm-tools (security
# review 2026-12-12). Run as root from the root-owned clone (docs/operations.md, step 3);
# deploy/provision.sh calls it for production. Idempotent: run it again after pulling a
# change to deploy/backup/, scripts/verify_restore.py or src/crm/core/migrate.py.
#
# Why: these run as root (the restore), as postgres (its Python steps) and as crm-backup
# (the backup unit, which holds the Storage Box key and the BYPASSRLS password). The app
# checkout /var/www/crm/app and its .venv belong to the crm user, so anything run from
# there could be changed by whoever runs code as crm. Here nothing is writable by anyone
# but root:
#
#   /usr/local/lib/crm-tools/crm-backup.sh, crm-restore.sh, prune.py
#   /usr/local/lib/crm-tools/lib/crm_migrate.py, verify_restore.py   (stdlib + psycopg)
#   /usr/local/lib/crm-tools/python/   a uv-managed CPython 3.11, root-owned
#   /usr/local/lib/crm-tools/venv/     psycopg and its dependencies only, wheels only,
#                                      every file checked against the hashes in uv.lock
set -euo pipefail
umask 022

TOOLS=${TOOLS:-/usr/local/lib/crm-tools}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
UV=${UV:-/usr/local/bin/uv}
# What the restore's Python steps import; nothing else goes into the venv.
PACKAGES="psycopg psycopg-binary typing-extensions"

die() { echo "install-tools.sh: $*" >&2; exit 1; }
log() { echo "install-tools: $*"; }

[[ $EUID -eq 0 ]] || die "run as root (sudo)"

# The source must be root's own: copying from a tree another user can write would only
# move the problem.
sources=("$ROOT" "$ROOT/uv.lock" "$ROOT/deploy/backup" "$ROOT/deploy/backup/crm-backup.sh"
  "$ROOT/deploy/backup/crm-restore.sh" "$ROOT/deploy/backup/prune.py"
  "$ROOT/scripts/verify_restore.py" "$ROOT/src/crm/core/migrate.py" "$UV")
for path in "${sources[@]}"; do
  [[ -e $path ]] || die "missing $path"
  if [[ $(stat -c %U "$path") != root ]] || [[ -n $(find "$path" -maxdepth 0 -perm /022) ]]; then
    die "$path must be owned by root and writable by root only (clone the repo as root, e.g. /root/algamo-crm)"
  fi
done

install -d -m 0755 -o root -g root "$TOOLS" "$TOOLS/lib"
install -m 0755 -o root -g root "$HERE/crm-backup.sh" "$HERE/crm-restore.sh" "$TOOLS/"
install -m 0644 -o root -g root "$HERE/prune.py" "$TOOLS/"
install -m 0644 -o root -g root "$ROOT/src/crm/core/migrate.py" "$TOOLS/lib/crm_migrate.py"
install -m 0644 -o root -g root "$ROOT/scripts/verify_restore.py" "$TOOLS/lib/"
log "installed the scripts in $TOOLS"

# A Python of our own: the app's interpreter lives in the crm user's uv directory.
export UV_PYTHON_INSTALL_DIR=$TOOLS/python
"$UV" python install --quiet 3.11

# Only the locked psycopg packages, with their hashes, as wheels.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
(cd "$ROOT" && "$UV" export --quiet --frozen --no-dev --no-emit-project \
  --format requirements-txt --output-file "$tmp/all.txt")
awk -v want=" $PACKAGES " '
  /^[A-Za-z0-9]/ { name = tolower($0); sub(/[=<>!~;[ ].*/, "", name); keep = index(want, " " name " ") > 0 }
  /^[A-Za-z0-9]/ || /^ / { if (keep) print }
' "$tmp/all.txt" >"$tmp/requirements.txt"
for package in $PACKAGES; do
  grep -q "^$package==" "$tmp/requirements.txt" || die "$package is not in uv.lock"
done

rm -rf "$TOOLS/venv.new"
"$UV" venv --quiet --python 3.11 --python-preference only-managed "$TOOLS/venv.new"
"$UV" pip install --quiet --python "$TOOLS/venv.new/bin/python" \
  --require-hashes --no-build --no-deps -r "$tmp/requirements.txt"
"$TOOLS/venv.new/bin/python" -I -c "import psycopg, psycopg_binary"
rm -rf "$TOOLS/venv.old"
[[ -d $TOOLS/venv ]] && mv "$TOOLS/venv" "$TOOLS/venv.old"
mv "$TOOLS/venv.new" "$TOOLS/venv"
rm -rf "$TOOLS/venv.old"
chown -R root:root "$TOOLS"
chmod -R go-w "$TOOLS"
log "installed $PACKAGES in $TOOLS/venv"
