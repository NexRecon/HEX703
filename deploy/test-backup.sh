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
    env_file: secrets/a.env # as the real stack: compose reads nothing without it (#263)
    volumes: ["data:/data"]
  extra: # a profile that is not active (#191)
    image: busybox:1.37.0
    init: true
    command: ["sleep", "3600"]
    profiles: [extra]
    volumes: ["extradata:/x"]
volumes:
  data:
  extradata:
EOF
printf 'BACKUP_DIR=../bk\nBACKUP_KEEP=2\n' >"$d/.env"
echo "K=v" >"$d/secrets/a.env"
c=(docker compose --progress quiet -f "$d/docker-compose.yml")
cleanup() { "${c[@]}" --profile '*' down -v >/dev/null 2>&1 || true; rm -rf "$t"; }
trap cleanup EXIT

export HEX_DEPLOY_DIR="$d" HEX_STACK_LOCK="$t/stack.lock" # not /run: CI may not be root
mkdir -p "$d/alerts" && echo "ALERT_CHANNEL_SOC=telegram:-1" >"$d/alerts/alert-channels.env"
"${c[@]}" up -d >/dev/null
"${c[@]}" exec -T app sh -c 'echo original > /data/marker'
running() { [ "$("${c[@]}" ps --services --status running)" = app ]; }

"$here/backup.sh" >/dev/null
b=$(find "$t/bk" -mindepth 1 -maxdepth 1 -name '20*Z' | sort | tail -1)
[ -f "$b/data.tgz" ] && [ -f "$b/env" ] && [ -f "$b/secrets/a.env" ] || fail "backup is incomplete"
[ -f "$b/alerts/alert-channels.env" ] || fail "backup left out alerts/"
[ "$(cat "$b/volumes")" = data ] || fail "backup does not list its volumes"
docker volume inspect "${project}_extradata" >/dev/null 2>&1 && fail "backup created a volume of a profile never started"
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

# #263: a new machine, without secrets or with an empty folder for them
"${c[@]}" exec -T app sh -c 'echo changed > /data/marker'
mv "$d/secrets" "$t/first-secrets"
mkdir "$t/cut" && cp -r "$b/secrets" "$b/env" "$b/volumes" "$t/cut/" && : >"$t/cut/data.tgz"
for new in missing empty; do
  [ "$new" = missing ] || mkdir "$d/secrets"
  if out=$("$here/restore.sh" "$t/cut" --yes 2>&1); then fail "restore accepted a cut backup ($new secrets)"; fi
  grep -q 'unreadable or truncated' <<<"$out" || fail "cut backup, $new secrets: $out"
  [ -z "$(ls -A "$d/secrets")" ] || fail "a refused restore left secrets behind ($new)"
  rmdir "$d/secrets"
done
for new in missing empty; do
  [ "$new" = missing ] || mkdir "$d/secrets"
  "$here/restore.sh" "$b" --yes >/dev/null || fail "restore with $new secrets failed"
  [ "$("${c[@]}" exec -T app cat /data/marker)" = original ] || fail "restore with $new secrets did not bring the data back"
  [ "$(cat "$d/secrets/a.env")" = K=v ] && [ "$(stat -c %a "$d/secrets")" = 700 ] || fail "restore with $new secrets did not bring them back"
  mv "$d/secrets" "$t/secrets-$new"
done
mv "$t/first-secrets" "$d/secrets"
if "$here/restore.sh" "$t/cut" --yes >/dev/null 2>&1; then fail "restore accepted a cut backup"; fi
[ "$(cat "$d/secrets/a.env")" = K=v ] || fail "a refused restore took out secrets it did not bring"
if [ "$(id -u)" != 0 ]; then # root reads every folder
  chmod 300 "$d/secrets"
  if "$here/restore.sh" "$t/cut" --yes >/dev/null 2>&1; then fail "restore ran with a secrets folder it cannot read"; fi
  chmod 700 "$d/secrets"
  [ "$(cat "$d/secrets/a.env")" = K=v ] || fail "a secrets folder that cannot be read was taken for an empty one"
fi

echo "K=other" >"$d/secrets/a.env"
if "$here/restore.sh" "$b" --yes >/dev/null 2>&1; then fail "restore accepted different secrets"; fi
[ "$(cat "$d/secrets/a.env")" = K=other ] || fail "a refused restore changed the secrets"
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

# --- #191 ------------------------------------------------------------------------------------
sed -i 's|volumes: \["data:/data", "telegramstate:/later"\]|volumes: ["data:/data"]|; /^  telegramstate:$/d' "$d/docker-compose.yml"
"${c[@]}" up -d --remove-orphans >/dev/null
docker volume rm "${project}_telegramstate" >/dev/null 2>&1 || true

# a volume of a profile that is not active is backed up and restored, not emptied
"${c[@]}" --profile extra run --rm extra sh -c 'echo kept > /x/f'
sleep 1; "$here/backup.sh" >/dev/null; b=$(newest)
grep -qx extradata "$b/volumes" || fail "backup left out the volume of an inactive profile"
"${c[@]}" --profile extra run --rm extra sh -c 'echo changed > /x/f'
echo "ALERT_CHANNEL_SOC=telegram:-2" >"$d/alerts/alert-channels.env"
"$here/restore.sh" "$b" --yes >/dev/null
[ "$("${c[@]}" --profile extra run --rm extra cat /x/f)" = kept ] || fail "restore did not bring back the inactive profile's volume"
grep -q 'telegram:-1' "$d/alerts/alert-channels.env" || fail "restore did not bring back alerts/"
grep -q 'telegram:-2' "$d/alerts/alert-channels.env.before-restore" || fail "restore did not keep the changed alerts file"
# ...also on a machine where that volume does not exist yet: created with compose's labels
"${c[@]}" --profile '*' rm -fs extra >/dev/null 2>&1 || true
docker volume rm "${project}_extradata" >/dev/null
"$here/restore.sh" "$b" --yes >/dev/null
[ "$(docker volume inspect "${project}_extradata" --format '{{index .Labels "com.docker.compose.project"}}')" = "$project" ] ||
  fail "restore did not create the missing volume as compose would"
[ "$("${c[@]}" --profile extra run --rm extra cat /x/f)" = kept ] || fail "the created volume was not restored"
# ...and a backup that does not hold an inactive profile's volume leaves that volume alone
"${c[@]}" --profile '*' rm -fs extra >/dev/null 2>&1 || true
docker volume rm "${project}_extradata" >/dev/null
sleep 1; "$here/backup.sh" >/dev/null; without=$(newest) # extradata skipped: none yet
"${c[@]}" --profile extra run --rm extra sh -c 'echo mine > /x/f'
"$here/restore.sh" "$without" --yes >/dev/null
[ "$("${c[@]}" --profile extra run --rm extra cat /x/f)" = mine ] || fail "restore emptied an inactive profile's volume the backup did not hold"

# a backup from another OpenCTI release is refused before anything changes
echo "OPENCTI_VERSION=1.0.0" >>"$d/.env"; sleep 1; "$here/backup.sh" >/dev/null; b=$(newest)
sed -i 's/^OPENCTI_VERSION=.*/OPENCTI_VERSION=2.0.0/' "$d/.env"
"${c[@]}" exec -T app sh -c 'echo keep-me > /data/marker'
out=$("$here/restore.sh" "$b" --yes 2>&1) && fail "restore accepted a backup of another OpenCTI release"
grep -q "set OPENCTI_VERSION=1.0.0" <<<"$out" || fail "the version refusal does not say what to do: $out"
[ "$("${c[@]}" exec -T app cat /data/marker)" = keep-me ] || fail "the refused restore changed the data"
sed -i 's/^OPENCTI_VERSION=.*/OPENCTI_VERSION=1.0.0/' "$d/.env"

# docker failing at one step: always a non-zero exit, never a stack left down silently
real=$(command -v docker)
broken() { # a docker that fails one compose command ($1), else the real one
  mkdir -p "$t/bin-$1"
  printf '#!/bin/sh\ncase " $* " in *" %s "*) echo "test docker: %s fails" >&2; exit 1 ;; esac\nexec %s "$@"\n' "$1" "$1" "$real" >"$t/bin-$1/docker"
  chmod +x "$t/bin-$1/docker"
  echo "$t/bin-$1"
}
PATH="$(broken ps):$PATH" "$here/backup.sh" >/dev/null 2>&1 && fail "backup exited 0 when docker compose ps failed"
running || fail "a failed ps left the stack down"
[ -z "$(find "$t/bk" -maxdepth 1 -name '.partial-*')" ] || fail "a failed ps left a .partial folder"
PATH="$(broken start):$PATH" "$here/backup.sh" >/dev/null 2>&1 && fail "backup exited 0 with the stack left down"
"${c[@]}" start app >/dev/null
PATH="$(broken stop):$PATH" "$here/restore.sh" "$b" --yes >/dev/null 2>&1 && fail "restore went on after stop failed"
[ "$("${c[@]}" exec -T app cat /data/marker)" = keep-me ] || fail "restore changed data after stop failed"
running || fail "a failed restore stopped the stack"

# a stack with no volumes is an error, not an empty backup
e="$t/empty"; mkdir -p "$e/secrets"
printf 'name: %sempty\nservices:\n  a:\n    image: busybox:1.37.0\n' "$project" >"$e/docker-compose.yml"
printf 'BACKUP_DIR=../bk-empty\n' >"$e/.env"
HEX_DEPLOY_DIR="$e" "$here/backup.sh" >/dev/null 2>&1 && fail "backup accepted a stack with no volumes"

# the stack lock: held by someone else, backup and restore wait, then give up and change nothing
flock "$HEX_STACK_LOCK" sleep 6 &
sleep 1
HEX_LOCK_WAIT=1 "$here/backup.sh" >/dev/null 2>&1 && fail "backup ran while the stack lock was held"
HEX_LOCK_WAIT=1 "$here/restore.sh" "$b" --yes >/dev/null 2>&1 && fail "restore ran while the stack lock was held"
wait
# ...held by the caller (the nightly unit, upgrade.sh): no wait on itself
sleep 1
HEX_LOCK_WAIT=5 flock "$HEX_STACK_LOCK" "$here/backup.sh" >/dev/null || fail "backup under the caller's stack lock failed"

# #218: a restore turns LeakRadar spending off (the restored ledger may predate what was spent)
sed -i 's|volumes: \["data:/data"\]|volumes: ["data:/data", "settingsstate:/s", "monitorstate:/m"]|; s|^  data:$|  data:\n  settingsstate:\n  monitorstate:|' "$d/docker-compose.yml"
"${c[@]}" up -d >/dev/null
"${c[@]}" exec -T app sh -c 'echo "{\"daily_cap\": 50}" > /s/leakradar-spend.json && chown 1234:1234 /s/leakradar-spend.json && chmod 600 /s/leakradar-spend.json'
sleep 1; "$here/backup.sh" >/dev/null; b=$(newest)
# #250: the Health page is told when, how big, how long, how many; the backup never fails for it
told() { "${c[@]}" exec -T app cat /m/backup.json; }
[ "$(told | jq -r '.at | strftime("%Y%m%dT%H%M%SZ")')" = "$(basename "$b")" ] || fail "backup.json: $(told)"
told | jq -e '.bytes > 100 and .seconds >= 0 and .kept == 2' >/dev/null || fail "backup.json: $(told)"
first=$(told)
sleep 1; PATH="$(broken -i):$PATH" "$here/backup.sh" >/dev/null 2>"$t/err" || fail "a backup failed because the Health page was not told"
grep -q 'was not told' "$t/err" && [ "$(told)" = "$first" ] || fail "not told, and not said: $(cat "$t/err")"
mkdir "$t/nodu" && printf '#!/bin/sh\nexit 1\n' >"$t/nodu/du" && chmod +x "$t/nodu/du"
sleep 1; PATH="$t/nodu:$PATH" "$here/backup.sh" >/dev/null 2>"$t/err" || fail "a backup failed because its size is not known"
grep -q 'was not told' "$t/err" && [ "$(told)" = "$first" ] || fail "a bad report replaced the last good one: $(told)"
running || fail "the stack is down after a report that failed"
# an old backup that cannot be removed is a failure (the disk fills), and the stack runs
mkdir "$t/norm" && printf '#!/bin/sh\ncase "$*" in *20*Z) exit 1 ;; esac\nexec %s "$@"\n' "$(command -v rm)" >"$t/norm/rm" && chmod +x "$t/norm/rm"
sleep 1; PATH="$t/norm:$PATH" "$here/backup.sh" >/dev/null 2>"$t/err" && fail "an old backup that stays is not a failure"
grep -q 'could not be removed' "$t/err" && running || fail "old backup kept: $(cat "$t/err")"
sleep 1; "$here/backup.sh" >/dev/null || fail "no backup after one whose clean-up failed"
b=$(newest)
out=$("$here/restore.sh" "$b" --yes 2>&1) || fail "restore with a settings volume failed: $out"
grep -q 'LeakRadar daily cap set to 0' <<<"$out" || fail "the cap reset was not reported: $out"
[ "$("${c[@]}" exec -T app cat /s/leakradar-spend.json)" = '{"daily_cap": 0}' ] || fail "a restore kept the LeakRadar cap"
[ "$("${c[@]}" exec -T app stat -c '%u %a' /s/leakradar-spend.json)" = "1234 600" ] || fail "the cap file lost its owner or mode"
"${c[@]}" exec -T app rm /s/leakradar-spend.json
sleep 1; "$here/backup.sh" >/dev/null # a backup without a cap file:
"$here/restore.sh" "$(newest)" --yes >/dev/null 2>&1 || fail "restore without a cap file failed"
"${c[@]}" exec -T app test ! -e /s/leakradar-spend.json || fail "a restore created a cap file"

"${c[@]}" stop >/dev/null; sleep 1; "$here/backup.sh" >/dev/null
[ -z "$("${c[@]}" ps --services --status running)" ] || fail "a stopped stack was started by backup"
echo "backup/restore: all tests passed"
