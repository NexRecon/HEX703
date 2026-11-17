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
    init: true # forwards SIGTERM so stop does not wait out backup.sh's 120 s grace period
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
[ "$(cat "$b/volumes")" = data ] || fail "backup does not list its volumes"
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

newest() { find "$t/bk" -mindepth 1 -maxdepth 1 -name '20*Z' | sort | tail -1; }

# .env values with quotes and inline comments are read like compose reads them
printf 'BACKUP_DIR="../bk"   # local\nBACKUP_ENABLED="true" # on\nBACKUP_KEEP='"'"'2'"'"'\n' >"$d/.env"
before=$(newest); sleep 1; "$here/backup.sh" >/dev/null
[ "$(newest)" != "$before" ] || fail "quoted BACKUP_ENABLED/BACKUP_DIR did not back up to ../bk"
[ ! -e "$d/\"" ] && [ -z "$(find "$d" -maxdepth 1 -name '20*Z')" ] || fail "backup landed inside deploy/"

for bad in "BACKUP_ENABLED=yes" "BACKUP_DIR=/" "BACKUP_DIR=.." "BACKUP_KEEP=0"; do
  printf 'BACKUP_DIR=../bk\n%s\n' "$bad" >"$d/.env"
  if "$here/backup.sh" >/dev/null 2>&1; then fail "accepted $bad"; fi
done
printf 'BACKUP_DIR=../bk\nBACKUP_KEEP=2\n' >"$d/.env"

# a lock held by another run makes backup refuse
flock "/run/lock/hex703-$project.lock" sleep 5 &
sleep 1
if "$here/backup.sh" >/dev/null 2>&1; then fail "backup ran while locked"; fi
wait

# a truncated archive is refused before any data is touched
b=$(newest); bad="$t/broken"; mkdir "$bad"; cp -r "$b/secrets" "$b/env" "$bad/"
docker run --rm -v "$b:/src:ro" -v "$bad:/dst" busybox:1.37.0 sh -c 'head -c 100 /src/data.tgz > /dst/data.tgz'
"${c[@]}" exec -T app sh -c 'echo keep-me > /data/marker'
if "$here/restore.sh" "$bad" --yes >/dev/null 2>&1; then fail "restore accepted a truncated archive"; fi
[ "$("${c[@]}" exec -T app cat /data/marker)" = keep-me ] || fail "failed restore changed the data"
running || fail "failed restore stopped the stack"

# a backup that lost an archive (e.g. a copy cut short) is refused before any data is touched
b=$(newest); lost="$t/lost"; mkdir "$lost"; cp -r "$b/secrets" "$b/env" "$b/volumes" "$lost/"
if "$here/restore.sh" "$lost" --yes >/dev/null 2>&1; then fail "restore accepted a backup missing data.tgz"; fi
[ "$("${c[@]}" exec -T app cat /data/marker)" = keep-me ] || fail "refused restore changed the data"
rm "$lost/volumes" # the same, made before backups listed their volumes
if "$here/restore.sh" "$lost" --yes >/dev/null 2>&1; then fail "restore accepted an old backup missing data.tgz"; fi
[ "$("${c[@]}" exec -T app cat /data/marker)" = keep-me ] || fail "refused restore changed the data"

# a damaged (empty) volumes list is refused, not read as "every volume is newer"
dmg="$t/damaged"; mkdir "$dmg"; cp -r "$b/secrets" "$b/env" "$dmg/"; : >"$dmg/volumes"
docker run --rm -v "$b:/src:ro" -v "$dmg:/dst" busybox:1.37.0 sh -c 'cp /src/data.tgz /dst/ && chmod 644 /dst/data.tgz'
if "$here/restore.sh" "$dmg" --yes >/dev/null 2>&1; then fail "restore accepted an empty volumes list"; fi
[ "$("${c[@]}" exec -T app cat /data/marker)" = keep-me ] || fail "refused restore changed the data"

# a volume added to the stack after the backup is emptied by restore, not refused
sed -i 's|volumes: \["data:/data"\]|volumes: ["data:/data", "telegramstate:/later"]|; s|^  data:$|  data:\n  telegramstate:|' "$d/docker-compose.yml"
"${c[@]}" up -d >/dev/null
"${c[@]}" exec -T app sh -c 'echo newer > /later/state; echo changed > /data/marker'
out=$("$here/restore.sh" "$b" --yes 2>&1) || fail "restore refused a backup older than a new volume: $out"
grep -q 'telegramstate is newer than this backup' <<<"$out" || fail "the emptied volume was not reported: $out"
"${c[@]}" exec -T app test ! -e /later/state || fail "the newer volume kept data the backup does not match"
[ "$("${c[@]}" exec -T app cat /data/marker)" = original ] || fail "the old volume was not restored"

# the same from a backup made before backups listed their volumes (only telegramstate may lack one)
old_b="$t/old"; mkdir "$old_b"; cp -r "$b/secrets" "$b/env" "$old_b/"
docker run --rm -v "$b:/src:ro" -v "$old_b:/dst" busybox:1.37.0 sh -c 'cp /src/data.tgz /dst/ && chmod 644 /dst/data.tgz'
"${c[@]}" exec -T app sh -c 'echo newer > /later/state; echo changed > /data/marker'
out=$("$here/restore.sh" "$old_b" --yes 2>&1) || fail "restore refused an old backup without telegramstate: $out"
"${c[@]}" exec -T app test ! -e /later/state || fail "old backup: telegramstate kept newer data"
[ "$("${c[@]}" exec -T app cat /data/marker)" = original ] || fail "old backup: data not restored"

# an unfinished backup folder is refused
mkdir "$t/bk/.partial-test"
if "$here/restore.sh" "$t/bk/.partial-test" --yes >/dev/null 2>&1; then fail "restore accepted an unfinished backup"; fi

"${c[@]}" stop >/dev/null; sleep 1; "$here/backup.sh" >/dev/null
[ -z "$("${c[@]}" ps --services --status running)" ] || fail "a stopped stack was started by backup"
echo "backup/restore: all tests passed"
