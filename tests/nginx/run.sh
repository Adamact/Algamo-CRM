#!/usr/bin/env bash
# nginx config test (#103), run by the `nginx-config` CI job: renders the CRM server block
# like deploy/provision.sh, runs it in nginx 1.18 (Ubuntu 22.04's version) with a
# self-signed certificate and a stub upstream, then checks headers, caching, blocked
# paths, the HTTPS redirect and the query-free access log (tests/nginx/check.py).
# Needs docker, openssl, envsubst and python3.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
WORK=$(mktemp -d)
NAME=crm-nginx-test
HOST=crm.example.test
export INSTANCE=crm INSTANCE_ID=crm HOST PORT=8100 API_MEMORY_MAX=768M WORKER_MEMORY_MAX=512M
VARS='${INSTANCE} ${INSTANCE_ID} ${HOST} ${PORT} ${API_MEMORY_MAX} ${WORKER_MEMORY_MAX}'

cleanup() {
  docker logs "$NAME" 2>&1 | tail -n 20 || true
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  [[ -n ${STUB:-} ]] && kill "$STUB" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

mkdir -p "$WORK/conf.d" "$WORK/snippets" "$WORK/letsencrypt/live/$HOST" "$WORK/dist/assets" "$WORK/logs"
envsubst "$VARS" <"$ROOT/deploy/nginx/crm.algamo.se.conf.tmpl" >"$WORK/conf.d/zz-crm-site.conf"
cp "$ROOT/deploy/nginx/conf.d/crm-http.conf" "$WORK/conf.d/crm-http.conf"
cp "$ROOT/deploy/nginx/snippets/crm-security-headers.conf" "$WORK/snippets/"

openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=$HOST" \
  -keyout "$WORK/letsencrypt/live/$HOST/privkey.pem" \
  -out "$WORK/letsencrypt/live/$HOST/fullchain.pem" 2>/dev/null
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
  -v "$WORK/snippets:/etc/nginx/snippets:ro" \
  -v "$WORK/letsencrypt:/etc/letsencrypt:ro" \
  -v "$WORK/dist:/var/www/crm/app/frontend/dist:ro" \
  -v "$WORK/logs:/var/log/crm-nginx" \
  nginx:1.18 >/dev/null

docker exec "$NAME" nginx -t
for _ in $(seq 1 30); do
  curl -sk -o /dev/null --resolve "$HOST:443:127.0.0.1" "https://$HOST/" && break
  sleep 1
done

python3 "$ROOT/tests/nginx/check.py" "$WORK/logs"
