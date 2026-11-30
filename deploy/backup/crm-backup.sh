#!/usr/bin/env bash
# Nightly encrypted off-site backup of the CRM database (run by crm-backup.service as the
# crm-backup user; see docs/operations.md, "Backup och återställning").
#
# 1. pg_dump --format=custom (one snapshot, owners and grants included) as crm_backup
#    (BYPASSRLS: nothing filtered),
# 2. piped straight into age, encrypted to Adam's public key (the plaintext dump never
#    touches the disk; the server cannot read its own backups),
# 3. uploaded with its .sha256 to the Hetzner Storage Box over SFTP (port 23, own key,
#    pinned host key) and the remote size checked,
# 4. old backups pruned (14 daily, 8 weekly, 6 monthly; deploy/backup/prune.py),
# 5. status written to /var/lib/crm-backup/status.json (read by `crm ops-status`).
#
# Configuration: /etc/crm/backup.env (EnvironmentFile of the unit):
#   PGHOST, PGPORT, PGDATABASE, PGUSER=crm_backup, PGPASSWORD
#   AGE_RECIPIENT=age1...                 (public key; the private key stays offline)
#   STORAGE_BOX_USER=u123456-sub1  STORAGE_BOX_HOST=u123456.your-storagebox.de
#   STORAGE_BOX_DIR=crm                   (relative to the sub-account's home)
#   SSH_KEY=/etc/crm-backup/ssh_key  KNOWN_HOSTS=/etc/crm-backup/known_hosts
set -euo pipefail
umask 077

: "${PGDATABASE:?}" "${PGUSER:?}" "${AGE_RECIPIENT:?}"
: "${STORAGE_BOX_USER:?}" "${STORAGE_BOX_HOST:?}" "${STORAGE_BOX_DIR:?}"
: "${SSH_KEY:=/etc/crm-backup/ssh_key}" "${KNOWN_HOSTS:=/etc/crm-backup/known_hosts}"
: "${STATE_DIR:=/var/lib/crm-backup}" "${KEEP_DAILY:=14}" "${KEEP_WEEKLY:=8}" "${KEEP_MONTHLY:=6}"

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
log() { printf 'crm-backup: %s\n' "$*"; }

sftp_batch() { # commands on stdin
  sftp -q -b - -P 23 -i "$SSH_KEY" \
    -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$KNOWN_HOSTS" \
    "$STORAGE_BOX_USER@$STORAGE_BOX_HOST"
}

started=$(date +%s)
name="crm-$(date -u +%Y%m%d-%H%M).dump.age"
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

# 4. Prune old backups (never the one just written: prune.py keeps the newest).
remote=$(printf 'cd %s\nls -1\n' "$STORAGE_BOX_DIR" | sftp_batch | grep -E '^crm-[0-9]{8}-[0-9]{4}\.dump\.age$' || true)
doomed=$(printf '%s\n' "$remote" | python3 "$HERE/prune.py" --daily "$KEEP_DAILY" --weekly "$KEEP_WEEKLY" --monthly "$KEEP_MONTHLY")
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

# 5. Status for `crm ops-status` (readable by everyone: it holds no secret).
cat >"$work/status.json" <<EOF
{"last_success_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)", "file": "$name", "size_bytes": $size, "duration_s": $(($(date +%s) - started))}
EOF
install -m 0644 "$work/status.json" "$STATE_DIR/status.json"
log "done in $(($(date +%s) - started)) s"
