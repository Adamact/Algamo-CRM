#!/usr/bin/env bash
# nginx config test (#103), run by the `nginx-config` CI job: renders the CRM server block
# like deploy/provision.sh, runs it in nginx 1.18 (Ubuntu 22.04's version) with a
# self-signed certificate and a stub upstream, then checks headers, caching, blocked
# paths, the HTTPS redirect and the query-free access log (tests/nginx/check.py).
# A second server block renders the template as staging (#104): basic auth in front of
# everything but /api/health, with the same headers.
# Needs docker, openssl, envsubst and python3.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
WORK=$(mktemp -d)
NAME=crm-nginx-test
HOST=crm.example.test
STAGING_HOST=crm-staging.example.test
export INSTANCE=crm INSTANCE_ID=crm HOST PORT=8100 API_MEMORY_MAX=768M WORKER_MEMORY_MAX=512M
VARS='${INSTANCE} ${INSTANCE_ID} ${HOST} ${PORT} ${API_MEMORY_MAX} ${WORKER_MEMORY_MAX}'
# A throwaway basic-auth user for the staging block; check.py reads it from the environment.
STAGING_BASIC_AUTH="smoke-runner:$(openssl rand -hex 12)"
export STAGING_BASIC_AUTH
# A throwaway gate secret, written as provision.sh writes /etc/nginx/crm-staging-gate.conf.
STAGING_GATE=$(openssl rand -hex 32)
export STAGING_GATE

render_site() { # instance instance_id host basic_auth(0|1) -> stdout, like provision.sh
  INSTANCE=$1 INSTANCE_ID=$2 HOST=$3 envsubst "$VARS" <"$ROOT/deploy/nginx/crm.algamo.se.conf.tmpl" |
    if [[ $4 == 1 ]]; then
      cat
    else
      sed '/^[[:space:]]*# BEGIN STAGING_BASIC_AUTH$/,/^[[:space:]]*# END STAGING_BASIC_AUTH$/d'
    fi
}

cleanup() {
  docker logs "$NAME" 2>&1 | tail -n 20 || true
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  [[ -n ${STUB:-} ]] && kill "$STUB" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

mkdir -p "$WORK/conf.d" "$WORK/snippets" "$WORK/letsencrypt/live/$HOST" \
  "$WORK/letsencrypt/live/$STAGING_HOST" "$WORK/dist/assets" "$WORK/logs"
render_site crm crm "$HOST" 0 >"$WORK/conf.d/zz-crm-site.conf"
render_site crm-staging crm_staging "$STAGING_HOST" 1 >"$WORK/conf.d/zz-crm-staging-site.conf"
printf '%s:%s\n' "${STAGING_BASIC_AUTH%%:*}" "$(openssl passwd -apr1 "${STAGING_BASIC_AUTH#*:}")" \
  >"$WORK/crm-staging.htpasswd"
printf 'proxy_set_header X-CRM-Staging-Gate "%s";\n' "$STAGING_GATE" >"$WORK/crm-staging-gate.conf"
cp "$ROOT/deploy/nginx/conf.d/crm-http.conf" "$WORK/conf.d/crm-http.conf"
cp "$ROOT/deploy/nginx/snippets/crm-security-headers.conf" "$WORK/snippets/"

for host in "$HOST" "$STAGING_HOST"; do
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=$host" \
    -keyout "$WORK/letsencrypt/live/$host/privkey.pem" \
    -out "$WORK/letsencrypt/live/$host/fullchain.pem" 2>/dev/null
done
openssl dhparam -dsaparam -out "$WORK/letsencrypt/ssl-dhparams.pem" 2048 2>/dev/null

cat >"$WORK/dist/index.html" <<'EOF'
<!doctype html><html><head><script type="module" src="/assets/app.js"></script></head><body></body></html>
EOF
echo 'console.log("app")' >"$WORK/dist/assets/app.js"
echo 'self.addEventListener("fetch", () => {})' >"$WORK/dist/sw.js"
echo '{"name":"CRM"}' >"$WORK/dist/manifest.webmanifest"
echo '{"version":3}' >"$WORK/dist/assets/app.js.map"
echo 'hidden' >"$WORK/dist/assets/.hidden"
echo 'SECRET=hidden' >"$WORK/dist/.env"
chmod -R a+rwX "$WORK"

python3 "$ROOT/tests/nginx/stub_upstream.py" &
STUB=$!

docker run -d --name "$NAME" --network host \
  -v "$WORK/conf.d/crm-http.conf:/etc/nginx/conf.d/crm-http.conf:ro" \
  -v "$WORK/conf.d/zz-crm-site.conf:/etc/nginx/conf.d/zz-crm-site.conf:ro" \
  -v "$WORK/conf.d/zz-crm-staging-site.conf:/etc/nginx/conf.d/zz-crm-staging-site.conf:ro" \
  -v "$WORK/crm-staging.htpasswd:/etc/nginx/crm-staging.htpasswd:ro" \
  -v "$WORK/crm-staging-gate.conf:/etc/nginx/crm-staging-gate.conf:ro" \
  -v "$WORK/snippets:/etc/nginx/snippets:ro" \
  -v "$WORK/letsencrypt:/etc/letsencrypt:ro" \
  -v "$WORK/dist:/var/www/crm/app/frontend/dist:ro" \
  -v "$WORK/dist:/var/www/crm-staging/app/frontend/dist:ro" \
  -v "$WORK/logs:/var/log/crm-nginx" \
  nginx:1.18 >/dev/null

docker exec "$NAME" nginx -t
for _ in $(seq 1 30); do
  curl -sk -o /dev/null --resolve "$HOST:443:127.0.0.1" "https://$HOST/" && break
  sleep 1
done

python3 "$ROOT/tests/nginx/check.py" "$WORK/logs"
