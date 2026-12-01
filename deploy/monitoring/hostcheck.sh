#!/usr/bin/env bash
# Älgamo CRM host check (#105), run every 10 minutes by crm-hostcheck.timer as the crm user.
# Checks disk, memory and the CRM units; pings the external heartbeat URL only when all is
# fine. Any failure, including this timer dying, leaves the heartbeat overdue and the
# external monitor alerts (docs/ops/monitoring.md). The CRM itself sends nothing (R1).
#
# Settings (environment, from /etc/crm/hostcheck.env):
#   HOSTCHECK_URL          heartbeat URL of the external monitor (empty: check only)
#   DISK_MAX_PERCENT       default 85, for / and the Postgres data volume
#   PG_DATA_DIR            default /var/lib/postgresql
#   MEM_MIN_AVAILABLE_MB   default 300
#   UNITS                  default "crm-api crm-worker"
set -euo pipefail

DISK_MAX_PERCENT="${DISK_MAX_PERCENT:-85}"
PG_DATA_DIR="${PG_DATA_DIR:-/var/lib/postgresql}"
MEM_MIN_AVAILABLE_MB="${MEM_MIN_AVAILABLE_MB:-300}"
UNITS="${UNITS:-crm-api crm-worker}"
problems=()

for mount in / "$PG_DATA_DIR"; do
  [ -e "$mount" ] || continue
  used=$(df --output=pcent "$mount" | tail -1 | tr -dc '0-9')
  if [ "${used:-0}" -ge "$DISK_MAX_PERCENT" ]; then
    problems+=("disk $mount at ${used}%")
  fi
done

available_kb=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
if [ $((available_kb / 1024)) -lt "$MEM_MIN_AVAILABLE_MB" ]; then
  problems+=("only $((available_kb / 1024)) MB memory available")
fi

for unit in $UNITS; do
  if ! systemctl is-active --quiet "$unit"; then
    problems+=("$unit is not active")
  fi
done

if [ "${#problems[@]}" -gt 0 ]; then
  printf 'hostcheck: %s\n' "${problems[@]}" >&2
  exit 1
fi

echo "hostcheck: ok"
if [ -n "${HOSTCHECK_URL:-}" ]; then
  curl --fail --silent --show-error --max-time 10 --retry 2 "$HOSTCHECK_URL" >/dev/null \
    || echo "hostcheck: heartbeat ping failed" >&2
fi
