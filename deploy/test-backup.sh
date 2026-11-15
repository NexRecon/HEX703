#!/usr/bin/env bash
# Round-trip test for backup.sh / restore.sh against a throwaway compose project
# (one busybox service, one volume). Needs docker; run by CI, locally with sudo.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }

t=$(mktemp -d)
d="$t/deploy"
mkdir -p "$d/secrets"
project="hexbackuptest$$"
cat >"$d/docker-compose.yml" <<EOF
name: $project
services:
  app:
    image: busybox:1.37.0
    command: ["sleep", "3600"]
    volumes: ["data:/data"]
volumes:
  data:
EOF
printf 'BACKUP_DIR=../bk\nBACKUP_KEEP=2\n' >"$d/.env"
echo "K=v" >"$d/secrets/a.env"
c=(docker compose --progress quiet -f "$d/docker-compose.yml")
cleanup() { "${c[@]}" down -v >/dev/null 2>&1 || true; rm -rf "$t"; }
trap cleanup EXIT

export HEX_DEPLOY_DIR="$d"
"${c[@]}" up -d >/dev/null
"${c[@]}" exec -T app sh -c 'echo original > /data/marker'
running() { [ "$("${c[@]}" ps --services --status running)" = app ]; }

"$here/backup.sh" >/dev/null
b=$(find "$t/bk" -mindepth 1 -maxdepth 1 -name '20*Z' | sort | tail -1)
[ -f "$b/data.tgz" ] && [ -f "$b/env" ] && [ -f "$b/secrets/a.env" ] || fail "backup is incomplete"
[ "$(stat -c %a "$t/bk")" = 700 ] || fail "backup dir is not 700"
running || fail "app not restarted after backup"

sleep 1; "$here/backup.sh" >/dev/null; sleep 1; "$here/backup.sh" >/dev/null
[ "$(find "$t/bk" -mindepth 1 -maxdepth 1 -name '20*Z' | wc -l)" = 2 ] || fail "BACKUP_KEEP=2 not applied"
b=$(find "$t/bk" -mindepth 1 -maxdepth 1 -name '20*Z' | sort | tail -1)

"${c[@]}" exec -T app sh -c 'echo changed > /data/marker; echo extra > /data/new'
if "$here/restore.sh" "$b" >/dev/null 2>&1; then fail "restore ran without --yes"; fi
"$here/restore.sh" "$b" --yes >/dev/null
[ "$("${c[@]}" exec -T app cat /data/marker)" = original ] || fail "restore did not bring the data back"
"${c[@]}" exec -T app test ! -e /data/new || fail "restore kept a file the backup did not have"
running || fail "app not running after restore"

echo "K=other" >"$d/secrets/a.env"
if "$here/restore.sh" "$b" --yes >/dev/null 2>&1; then fail "restore accepted different secrets"; fi
echo "K=v" >"$d/secrets/a.env"

n=$(find "$t/bk" -mindepth 1 -maxdepth 1 -name '20*Z' | wc -l)
echo "BACKUP_ENABLED=false" >>"$d/.env"; sleep 1; "$here/backup.sh" >/dev/null
[ "$(find "$t/bk" -mindepth 1 -maxdepth 1 -name '20*Z' | wc -l)" = "$n" ] || fail "BACKUP_ENABLED=false still backed up"
sed -i '/BACKUP_ENABLED/d' "$d/.env"

"${c[@]}" stop >/dev/null; sleep 1; "$here/backup.sh" >/dev/null
[ -z "$("${c[@]}" ps --services --status running)" ] || fail "a stopped stack was started by backup"
echo "backup/restore: all tests passed"
