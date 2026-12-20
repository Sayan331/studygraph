#!/usr/bin/env bash
# update.sh - put the newest code live (or roll back to an older one), and check that it came up.
#
# Usage, on the server, as the app user (ubuntu on AWS Lightsail):
#   ./deploy/update.sh              pull the newest main, rebuild, restart
#   ./deploy/update.sh abc1234      switch to that commit (rollback), rebuild, restart
#
# What it does, in order: check the env file, update the code, check the Caddy config, build, start, wait until the API is
# healthy and print what /health says. It stops at the first problem and leaves the old containers running if the build fails.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
export STUDYGRAPH_ENV_FILE="${STUDYGRAPH_ENV_FILE:-/opt/studygraph/.env}"
export API_HOST="${API_HOST:-api.studygraph.sayansadhukhan.dev}"
ref="${1:-}"

echo "== 1. env file"
"$here/check_env.sh" "$STUDYGRAPH_ENV_FILE" --check-mode

echo "== 2. code"
cd "$repo"
if [ -n "$ref" ]; then
  git fetch --quiet origin
  git checkout --quiet "$ref"
else
  git checkout --quiet main
  git pull --ff-only --quiet
fi
COMMIT="$(git rev-parse --short HEAD)"
export COMMIT
echo "code is at $COMMIT: $(git log -1 --format=%s)"

cd "$here"
echo "== 3. Caddy config"
docker run --rm -e "API_HOST=$API_HOST" -v "$here/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2 caddy validate --config /etc/caddy/Caddyfile

echo "== 4. build and start"
docker compose build
docker compose up -d

echo "== 5. wait for the API"
cid="$(docker compose ps -q api)"
for _ in $(seq 1 40); do
  state="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$cid")"
  [ "$state" = "healthy" ] && break
  [ "$state" = "unhealthy" ] && { echo "API is unhealthy. Last log lines:"; docker compose logs --tail 40 api; exit 1; }
  sleep 3
done
[ "$state" = "healthy" ] || { echo "API did not become healthy in 2 minutes. Last log lines:"; docker compose logs --tail 40 api; exit 1; }

echo "== done. The API says:"
docker compose exec -T api python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).read().decode())"
echo "(commit above should be $COMMIT, auth should be jwt)"
