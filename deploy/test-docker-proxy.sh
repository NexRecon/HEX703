#!/usr/bin/env bash
# The monitor's Docker proxy (#21, #250) answers the container list and one container's numbers,
# and nothing else. Runs the pinned proxy with our rules on this machine's Docker; run by CI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
image=$(grep -oE 'tecnativa/docker-socket-proxy:v[0-9.]+' "$here/docker-compose.yml" | sort -u)
name="hexproxytest$$"
docker run -d --name "$name" -p 127.0.0.1::2375 -v /var/run/docker.sock:/var/run/docker.sock:ro \
  -v "$here/docker-proxy.cfg:/usr/local/etc/haproxy/haproxy.cfg.template:ro" "$image" >/dev/null
trap 'docker rm -f "$name" >/dev/null' EXIT
url="http://$(docker port "$name" 2375 | head -1)"
id=$(docker inspect -f '{{.Id}}' "$name")
for _ in $(seq 1 30); do curl -fs "$url/containers/json" >/dev/null 2>&1 && break; sleep 1; done
got() { curl -s --max-time 20 --path-as-is -o "${out:-/dev/null}" -w '%{http_code}' "$@" || true; }
[ "$(got "$url/containers/json?all=1")" = 200 ] || fail "the container list is refused"
out=$(mktemp)
[ "$(got "$url/containers/$id/stats?stream=false&one-shot=true")" = 200 ] || fail "the numbers are refused"
jq -e '.cpu_stats.cpu_usage.total_usage and .memory_stats.usage' "$out" >/dev/null || fail "no numbers: $(head -c 300 "$out")"
[ "$(got "$url/v1.47/containers/$id/stats?stream=false&one-shot=true")" = 200 ] || fail "the versioned path is refused"
out=""
for path in "containers/$id/json" "containers/$id/logs?stdout=1" "containers/$id/archive?path=/etc" "containers/$id/export" \
  "containers/$id/top" "containers/$id/stats" "containers/$id/stats?stream=true" "containers/$id/stats?stream=false" \
  "containers/$id/stats?stream=false&one-shot=true&x=1" "containers/$name/stats?stream=false&one-shot=true" \
  "containers/$id/stats/../json?stream=false&one-shot=true" "containers/$id%2fjson%3f/stats?stream=false&one-shot=true" \
  "containers/$id/json%00/stats?stream=false&one-shot=true" "images/json" "info" "version" "secrets" "volumes" "events" "_ping" ""; do
  code=$(got "$url/$path")
  [ "$code" = 403 ] || [ "$code" = 400 ] || fail "answered $code for /$path"
done
for method in POST PUT DELETE; do
  code=$(got -X "$method" --max-time 5 "$url/containers/$id/stats?stream=false&one-shot=true")
  [ "$code" = 403 ] || fail "answered $code for $method"
done
[ "$(got -I "$url/containers/$id/stats?stream=false&one-shot=true")" = 403 ] || fail "answered HEAD"
echo "docker proxy: ok"
