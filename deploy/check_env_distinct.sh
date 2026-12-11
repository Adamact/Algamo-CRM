#!/usr/bin/env bash
# Prove that staging shares no secret with production (#104). Run as root on the server:
#
#   sudo /var/www/crm/app/deploy/check_env_distinct.sh
#   sudo deploy/check_env_distinct.sh <production env> <staging env>      # other paths
#
# Reads both env files without sourcing them (no code runs), turns each value into a
# SHA-256 fingerprint as it is read and keeps only the fingerprints, then prints one line
# per variable name: `same`, `different`, `unset` (empty or missing in a file) or
# `only in ...`. It never prints a value or a fingerprint, so the output can be pasted
# into an issue or PR.
#
# Secrets are compared piece by piece: the passwords inside DATABASE_URL,
# MIGRATION_DATABASE_URL and REDIS_URL, and every key of the TOKEN_ENCRYPTION_KEYS keyring
# (one shared key is `same`). Exit 1 when any secret is `same`, 2 on a usage error,
# otherwise 0. Other variables are listed for information (LOG_LEVEL may well be `same`).
set -euo pipefail

PROD_ENV=${1:-/etc/crm/crm.env}
STAGING_ENV=${2:-/etc/crm-staging/crm-staging.env}

# Must differ between the instances. NAME:password compares only the URL's password.
SECRETS=(
  SESSION_SECRET
  TOKEN_ENCRYPTION_KEYS
  GDPR_SUPPRESSION_KEY
  MICROSOFT_CLIENT_SECRET
  MICROSOFT_CLIENT_ID
  DATABASE_URL:password
  MIGRATION_DATABASE_URL:password
  REDIS_URL:password
)

for file in "$PROD_ENV" "$STAGING_ENV"; do
  [[ -r $file ]] || { echo "check_env_distinct: cannot read $file (run as root)" >&2; exit 2; }
done
[[ $PROD_ENV -ef $STAGING_ENV ]] && { echo "check_env_distinct: both paths are the same file" >&2; exit 2; }

fingerprint() { # stdin -> hex SHA-256; the value only ever travels through a pipe
  sha256sum | cut -d ' ' -f 1
}

url_password() { # scheme://user:password@host... -> password (empty when there is none)
  local rest=${1#*://} userinfo
  [[ $rest == *@* ]] || return 0
  userinfo=${rest%@*}
  [[ $userinfo == *:* ]] && printf '%s' "${userinfo#*:}"
  return 0
}

declare -A PROD STAGING

# read_env FILE ARRAY: ARRAY[NAME] = fingerprint, ARRAY[NAME:password] for URLs,
# ARRAY[NAME#n] for the n-th keyring key. Empty values are stored as "" (unset).
# shellcheck disable=SC2004,SC2034  # `into` is a nameref to an associative array
read_env() {
  local file=$1 line name value key i=0
  local -a keys=()
  local -n into=$2
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    [[ $line =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
    name=${BASH_REMATCH[2]}
    value=${BASH_REMATCH[3]}
    # Quotes as systemd's EnvironmentFile= strips them.
    if [[ $value =~ ^\"(.*)\"$ || $value =~ ^\'(.*)\'$ ]]; then
      value=${BASH_REMATCH[1]}
    fi
    if [[ -z $value ]]; then
      into[$name]=""
    else
      into[$name]=$(printf '%s' "$value" | fingerprint)
    fi
    if [[ $name == *_URL ]]; then
      key=$(url_password "$value")
      if [[ -n $key ]]; then
        into[$name:password]=$(printf '%s' "$key" | fingerprint)
      else
        into[$name:password]=""
      fi
    fi
    if [[ $name == TOKEN_ENCRYPTION_KEYS ]]; then
      i=0
      IFS=, read -r -a keys <<<"$value"
      for key in "${keys[@]}"; do
        key=${key//[[:space:]]/}
        [[ -n $key ]] || continue
        into[$name#$i]=$(printf '%s' "$key" | fingerprint)
        i=$((i + 1))
      done
    fi
  done <"$file"
  value="" key="" line="" keys=()
}

read_env "$PROD_ENV" PROD
read_env "$STAGING_ENV" STAGING

# compare NAME -> same | different | unset (...) | only in ...
compare() {
  local name=$1
  if [[ ! -v PROD[$name] && ! -v STAGING[$name] ]]; then
    echo "unset (in neither file)"
  elif [[ ! -v STAGING[$name] ]]; then
    echo "only in production"
  elif [[ ! -v PROD[$name] ]]; then
    echo "only in staging"
  elif [[ -z ${PROD[$name]} && -z ${STAGING[$name]} ]]; then
    echo "unset (empty in both)"
  elif [[ -z ${PROD[$name]} ]]; then
    echo "unset (empty in production)"
  elif [[ -z ${STAGING[$name]} ]]; then
    echo "unset (empty in staging)"
  elif [[ ${PROD[$name]} == "${STAGING[$name]}" ]]; then
    echo same
  else
    echo different
  fi
}

# A keyring is `same` when any key appears in both.
compare_keyring() {
  local name=$1 p s
  local verdict
  verdict=$(compare "$name")
  [[ $verdict == different ]] || { echo "$verdict"; return; }
  for p in "${!PROD[@]}"; do
    [[ $p == "$name#"* ]] || continue
    for s in "${!STAGING[@]}"; do
      [[ $s == "$name#"* ]] || continue
      if [[ ${PROD[$p]} == "${STAGING[$s]}" ]]; then
        echo "same (a key is in both keyrings)"
        return
      fi
    done
  done
  echo different
}

echo "check_env_distinct: $PROD_ENV (production) vs $STAGING_ENV (staging)"
echo "Secrets and the app registration (must be different):"
shared=0
for name in "${SECRETS[@]}"; do
  if [[ $name == TOKEN_ENCRYPTION_KEYS ]]; then
    verdict=$(compare_keyring "$name")
  else
    verdict=$(compare "$name")
  fi
  [[ $verdict == same* ]] && shared=1
  printf '  %-32s %s\n' "$name" "$verdict"
done

echo "Other variables (for information):"
declare -A listed=()
for name in "${SECRETS[@]}"; do listed[${name%%:*}]=1; done
mapfile -t others < <(printf '%s\n' "${!PROD[@]}" "${!STAGING[@]}" | grep -v '[:#]' | sort -u)
for name in "${others[@]}"; do
  [[ -n $name && ! -v listed[$name] ]] || continue
  printf '  %-32s %s\n' "$name" "$(compare "$name")"
done

if ((shared)); then
  echo "check_env_distinct: FAILED: staging shares a secret with production; give staging its own" >&2
  exit 1
fi
echo "check_env_distinct: OK, no secret is shared"
