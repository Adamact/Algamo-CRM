#!/usr/bin/env bash
# Encrypted off-site backup of the CRM database, twice a day (run by crm-backup.service as the
# crm-backup user; see docs/operations.md, "Backup och återställning").
#
# 1. pg_dump --format=custom (one snapshot, owners and grants included) as crm_backup
#    (BYPASSRLS: nothing filtered),
# 2. piped straight into age, encrypted to Adam's public key (the plaintext dump never
#    touches the disk; the server cannot read its own backups),
# 3. uploaded with its .sha256 to the Hetzner Storage Box over SFTP (port 23, own key,
#    pinned host key) and the remote size checked; the uploaded files (#122: quote PDFs,
#    already encrypted per file by the app) go the same way as a tar encrypted with age,
#    crm-<stamp>.files.tar.age (skipped while FILES_DIR does not exist),
# 4. dumps older than 30 days pruned (deploy/backup/prune.py): erased personal data leaves
#    the backups within the time the DPA promises (#110),
# 5. the GDPR erasure journal (#116) uploaded, encrypted to the same key, to
#    <dir>/journal/ (skipped while the journal directory does not exist; never pruned),
# 6. status written to /var/lib/crm-backup/status.json (read by `crm ops-status`),
# 7. the backup heartbeat pinged (the external monitor alerts when it stays away, #105).
#
# The log holds file names, sizes and durations only.
#
# Configuration: /etc/crm/backup.env (EnvironmentFile of the unit):
#   PGHOST, PGPORT, PGDATABASE, PGUSER=crm_backup, PGPASSWORD
#   AGE_RECIPIENT=age1...                 (public key; the private key stays offline)
#   STORAGE_BOX_USER=u123456-sub1  STORAGE_BOX_HOST=u123456.your-storagebox.de
#   STORAGE_BOX_DIR=crm                   (relative to the sub-account's home; the
#                                          sub-account sees nothing else and cannot
#                                          delete the box's snapshots)
#   BACKUP_HEARTBEAT_URL=https://...      (optional: pinged after a successful run)
#   JOURNAL_DIR=/var/lib/crm/gdpr-journal (optional: the erasure journal to upload)
#   FILES_DIR=/var/lib/crm/files          (optional: the uploaded files, #122)
#   SSH_KEY=/etc/crm-backup/ssh_key  KNOWN_HOSTS=/etc/crm-backup/known_hosts
set -euo pipefail
umask 077

: "${PGDATABASE:?}" "${PGUSER:?}" "${AGE_RECIPIENT:?}"
: "${STORAGE_BOX_USER:?}" "${STORAGE_BOX_HOST:?}" "${STORAGE_BOX_DIR:?}"
: "${SSH_KEY:=/etc/crm-backup/ssh_key}" "${KNOWN_HOSTS:=/etc/crm-backup/known_hosts}"
: "${STATE_DIR:=/var/lib/crm-backup}" "${KEEP_DAYS:=30}"
: "${JOURNAL_DIR:=/var/lib/crm/gdpr-journal}" "${BACKUP_HEARTBEAT_URL:=}"
: "${FILES_DIR:=/var/lib/crm/files}"

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
log() { printf 'crm-backup: %s\n' "$*"; }

sftp_batch() { # commands on stdin
  sftp -q -b - -P 23 -i "$SSH_KEY" \
    -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$KNOWN_HOSTS" \
    "$STORAGE_BOX_USER@$STORAGE_BOX_HOST"
}

started=$(date +%s)
stamp=$(date -u +%Y%m%d-%H%M)
name="crm-$stamp.dump.age"
files_name="crm-$stamp.files.tar.age"
work=$(mktemp -d "$STATE_DIR/tmp.XXXXXX")
trap 'rm -rf "$work"' EXIT

# 1 + 2. Dump and encrypt in one pipe: only ciphertext is written.
# Owners and privileges stay in the dump: a disaster-recovery restore must give back
# crm_owner's tables and crm_app's grants (the restore drill ignores them).
pg_dump --format=custom --compress=6 \
  | age --encrypt --recipient "$AGE_RECIPIENT" --output "$work/$name"
size=$(stat -c %s "$work/$name")
(cd "$work" && sha256sum "$name" >"$name.sha256")
log "dumped and encrypted $name ($size bytes)"

# 3. Upload, then check the remote size.
sftp_batch <<EOF
-mkdir $STORAGE_BOX_DIR
cd $STORAGE_BOX_DIR
put $work/$name $name.part
put $work/$name.sha256 $name.sha256
rename $name.part $name
EOF
remote_size=$(printf 'cd %s\nls -l %s\n' "$STORAGE_BOX_DIR" "$name" | sftp_batch | awk -v n="$name" '$NF == n {print $5}')
[[ $remote_size == "$size" ]] || { log "upload size mismatch: local $size, remote ${remote_size:-none}"; exit 1; }
log "uploaded to $STORAGE_BOX_HOST:$STORAGE_BOX_DIR/$name"

# A directory this user cannot look into reads as "does not exist" below. Fail instead of
# leaving the files or the journal out of every backup without anyone noticing; the dump
# above is already uploaded. deploy/provision.sh sets the ACLs.
for dir in "$FILES_DIR" "$JOURNAL_DIR"; do
  parent=$(dirname "$dir")
  if [[ -d $parent && ! -x $parent ]]; then
    log "cannot look into $parent, so $dir would be left out: run deploy/provision.sh crm (ACLs for crm-backup)"
    exit 1
  fi
done

# 3b. The uploaded files (#122), right after the dump: a restore needs both from the same
# run (a file's key is in the database). Each file is already encrypted by the app.
if [[ -d $FILES_DIR ]]; then
  tar --create --file=- --directory="$FILES_DIR" --exclude='.tmp-*' . \
    | age --encrypt --recipient "$AGE_RECIPIENT" --output "$work/$files_name"
  files_size=$(stat -c %s "$work/$files_name")
  (cd "$work" && sha256sum "$files_name" >"$files_name.sha256")
  sftp_batch <<EOF
cd $STORAGE_BOX_DIR
put $work/$files_name $files_name.part
put $work/$files_name.sha256 $files_name.sha256
rename $files_name.part $files_name
EOF
  remote_size=$(printf 'cd %s\nls -l %s\n' "$STORAGE_BOX_DIR" "$files_name" | sftp_batch | awk -v n="$files_name" '$NF == n {print $5}')
  [[ $remote_size == "$files_size" ]] || { log "files upload size mismatch: local $files_size, remote ${remote_size:-none}"; exit 1; }
  log "uploaded $files_name ($files_size bytes)"
else
  log "no files directory ($FILES_DIR does not exist): skipped"
fi

# 4. Prune old backups (never the one just written: prune.py keeps the newest).
remote=$(printf 'cd %s\nls -1\n' "$STORAGE_BOX_DIR" | sftp_batch | grep -E '^crm-[0-9]{8}-[0-9]{4}\.(dump|files\.tar)\.age$' || true)
doomed=$(printf '%s\n' "$remote" | python3 "$HERE/prune.py" --max-age-days "$KEEP_DAYS")
if [[ -n $doomed ]]; then
  {
    echo "cd $STORAGE_BOX_DIR"
    while read -r old; do
      echo "-rm $old"
      echo "-rm $old.sha256"
    done <<<"$doomed"
  } | sftp_batch
  log "pruned $(wc -l <<<"$doomed") old backup(s)"
fi

# 5. The GDPR erasure journal (#116): append-only and small, so every file is encrypted
# and uploaded again each run, and nothing is pruned. A restore replays it, so that data
# erased after the dump was taken does not come back.
journal_files=0
if [[ -d $JOURNAL_DIR ]]; then
  mkdir "$work/journal"
  {
    echo "-mkdir $STORAGE_BOX_DIR/journal"
    echo "cd $STORAGE_BOX_DIR/journal"
    while IFS= read -r -d '' entry; do
      base=$(basename "$entry")
      [[ $base =~ ^[A-Za-z0-9._-]+$ ]] || continue
      age --encrypt --recipient "$AGE_RECIPIENT" --output "$work/journal/$base.age" "$entry"
      echo "put $work/journal/$base.age $base.age.part"
      echo "rename $base.age.part $base.age"
      journal_files=$((journal_files + 1))
    done < <(find "$JOURNAL_DIR" -maxdepth 1 -type f -print0 | sort -z)
  } >"$work/journal.batch"
  if [[ $journal_files -gt 0 ]]; then
    sftp_batch <"$work/journal.batch"
  fi
  log "uploaded $journal_files encrypted journal file(s)"
else
  log "no erasure journal yet ($JOURNAL_DIR does not exist): skipped"
fi

# 6. Status for `crm ops-status` (readable by everyone: it holds no secret).
cat >"$work/status.json" <<EOF
{"last_success_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)", "file": "$name", "size_bytes": $size, "duration_s": $(($(date +%s) - started))}
EOF
install -m 0644 "$work/status.json" "$STATE_DIR/status.json"
log "done in $(($(date +%s) - started)) s"

# 7. Dead-man's switch: only a complete run pings. A failed ping is logged, not fatal: the
# backup itself succeeded, and the monitor alerts anyway when the ping stays away.
if [[ -n $BACKUP_HEARTBEAT_URL ]]; then
  curl --fail --silent --show-error --max-time 10 --retry 3 --output /dev/null \
    "$BACKUP_HEARTBEAT_URL" || log "heartbeat ping failed"
fi
