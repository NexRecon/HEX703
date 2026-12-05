#!/usr/bin/env bash
# Build every add-on image as compose does and start each compose service that runs one (#205),
# with no network (a server: an internal one, no way out) and no settings: the code must load and reach its own settings check (or its
# usage text), or answer on its port. Uses deploy/.env.example; needs no secrets. The images stay in
# the local Docker: the scheduled scan uses them.
set -euo pipefail
cd "$(dirname "$0")/../.."

# The compose model, read from a copy: `config` wants every secret file to exist, so empty ones stand in.
t=$(mktemp -d)
net=hex703-test-images-$$ # the servers' own network, below
trap 'docker network rm "$net" >/dev/null 2>&1; rm -rf "$t"' EXIT
mkdir "$t/secrets"
cp deploy/docker-compose.yml "$t/"
for f in $(grep -oE 'secrets/[A-Za-z0-9_.-]+' deploy/docker-compose.yml | sort -u); do : >"$t/$f"; done
model=$(docker compose -f "$t/docker-compose.yml" --env-file deploy/.env.example --profile '*' config --format json)
# Ours: what compose builds, and what else runs one of those images.
ours='.services | to_entries[] | select(.value.build or (.value.image | startswith("hex703/")))'
images=$(jq -r "[$ours | .value.image] | unique[]" <<<"$model")
services=$(jq -r "$ours | .key" <<<"$model")

# A Dockerfile no service builds would never be tested.
built=$(jq -r '.services[].build.dockerfile // empty' <<<"$model" | sort)
unused=$(git ls-files '*Dockerfile*' ':!*.dockerignore' | sort | comm -23 - <(echo "$built"))
[ -z "$unused" ] || { echo "FAIL: no compose service builds $unused" >&2; exit 1; }
# Two services that build one image name race on a new version: "already exists" (#319).
twice=$(jq -r '[.services[] | select(.build) | .image] | group_by(.) | map(select(length > 1)[0])[]' <<<"$model")
[ -z "$twice" ] || { echo "FAIL: more than one service builds $twice; give each its own image name" >&2; exit 1; }

docker compose -f deploy/docker-compose.yml --env-file deploy/.env.example --profile '*' build

failed=0
# Every module of ours in the image, also those imported on demand.
import_all='
import importlib, pkgutil
prefixes = ("connector_", "service_", "hex_")
names = [m.name for m in pkgutil.iter_modules() if m.name.startswith(prefixes)]
assert len(names) > 1, names
for n in names:
    for m in pkgutil.walk_packages(importlib.import_module(n).__path__, n + "."):
        importlib.import_module(m.name)
print("imports ok:", *names)
import os
if os.environ.get("HEX_LOCALES_DIR"):  # i18n.load gives {} for a missing file: say so here (#249)
    from hex_common import i18n
    sizes = {lang: len(i18n.load(lang)) for lang in i18n.LANGS}
    assert all(sizes.values()), f"locales missing from the image: {sizes}"
    print("locales ok:", sizes)'
for image in $images; do
  echo "== $image"
  docker run --rm --pull never --network none --entrypoint python "$image" -c "$import_all" || failed=1
done

# Servers answer on a network of their own with no way out, asked from a second container:
# one that listens only on 127.0.0.1 inside (SETTINGS_HOST dropped) fails here (#249).
docker network create --internal "$net" >/dev/null
# Any HTTP reply is an answer: settings refuses host names it does not know (#253) with one.
answers='
import sys, urllib.error, urllib.request
try:
    urllib.request.urlopen(sys.argv[1], timeout=5)
except urllib.error.HTTPError:
    pass'
for s in $services; do
  image=$(jq -r --arg s "$s" '.services[$s].image' <<<"$model")
  port=$(jq -r --arg s "$s" '.services[$s].ports[0].target // empty' <<<"$model")
  mapfile -t cmd < <(jq -r --arg s "$s" '.services[$s].command // [] | .[]' <<<"$model")
  if [ -n "$port" ]; then
    id=$(docker run -d --pull never --network "$net" --network-alias probe-me "$image" "${cmd[@]}")
  else
    id=$(docker run -d --pull never --network none "$image" "${cmd[@]}")
  fi
  result=FAIL
  if [ -n "$port" ]; then # a server: it must answer, from outside its container
    for _ in {1..30}; do
      if docker run --rm --pull never --network "$net" --entrypoint python "$image" \
        -c "$answers" "http://probe-me:$port/" &>/dev/null; then
        result=ok
        break
      fi
      sleep 1
    done
  elif timeout 60 docker wait "$id" >/dev/null &&
    last=$(docker logs "$id" 2>&1 | tail -1) &&
    [[ $last =~ ^hex_common\.settings\.SettingsError:|error:\ the\ following\ arguments\ are\ required ]]; then
    result=ok
  fi
  echo "== $s starts: $result"
  if [ "$result" != ok ]; then
    docker logs "$id" 2>&1 | tail -30
    failed=1
  fi
  docker rm -f "$id" >/dev/null
done
exit "$failed"
