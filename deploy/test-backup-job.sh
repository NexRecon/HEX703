#!/usr/bin/env bash
# The Backups tab's root job (#282): requests, the schedule, when a backup is due, what the page
# reads back. No docker; the backup itself is replaced by touching a file. Run by CI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
t=$(mktemp -d)
trap 'find "$t" -delete 2>/dev/null || rm -rf "$t"' EXIT
d="$t/deploy"
mkdir -p "$d/backup" "$t/bk/20261201T003000Z" "$t/bk/20261202T003000Z" "$t/bk/.partial-x"
printf 'BACKUP_DIR=../bk\nBACKUP_KEEP=5\nHEX_UID=%s\n' "$(id -u)" >"$d/.env"
echo data >"$t/bk/20261202T003000Z/a"
HEX_STATE_OWNER=$(id -un)
export HEX_DEPLOY_DIR="$d" HEX_STATE_OWNER HEX_BACKUP_START="touch $t/started"
job() { HEX_NOW="$1" "$here/backup-job.sh" "${@:2}"; }
started() { [ -e "$t/started" ] && rm "$t/started"; }
ask() { printf '%s\n' "$1" >"$d/backup/request/request"; }
st="$d/backup/state"

# installed before the time: that night's backup still runs (a fresh state of its own)
fresh=$(mktemp -d -p "$t") && mkdir "$fresh/backup" && cp "$d/.env" "$fresh/"
HEX_DEPLOY_DIR=$fresh job "2026-12-02 02:00" tick
! started || fail "backed up before the time on the first day"
[ "$(stat -c %a "$fresh/backup/request")" = 700 ] || fail "request/ not made for the page"
HEX_DEPLOY_DIR=$fresh job "2026-12-02 03:30" tick
started || fail "the first night after installing had no backup"

# 2026-12-02 is a Wednesday (day 3). No schedule saved: daily at 03:30, as the old timer.
job "2026-12-02 10:00" tick
! started || fail "the first tick backed up at once"
[ "$(jq -c 'del(.zone)' "$st/schedule.json")" = '{"on":true,"time":"03:30","days":"1234567","keep":5}' ] || fail "default: $(cat "$st/schedule.json")"
[[ $(jq -r .zone "$st/schedule.json") =~ ^[+-][0-9]{2}:[0-9]{2}$ ]] || fail "no time zone in the schedule"
job "2026-12-03 03:29" tick
! started || fail "backed up before 03:30"
job "2026-12-03 03:30" tick
started || fail "no backup at 03:30"
job "2026-12-03 03:31" tick
! started || fail "a second backup the same day"
job "2026-12-04 09:00" tick
started || fail "a backup missed while the PC was off did not run later that day"

# a schedule from the page: 02:00 on Monday, Wednesday, Friday, keep 3; days given in any order
ask "schedule on 02:00 5311 3"
job "2026-12-08 01:00" --from-request >/dev/null
[ ! -e "$d/backup/request/request" ] || fail "the request was left in the page's folder"
[ "$(jq -c 'del(.zone)' "$st/schedule.json")" = '{"on":true,"time":"02:00","days":"135","keep":3}' ] || fail "schedule: $(cat "$st/schedule.json")"
[ "$(stat -c %a "$st/schedule.json")" = 644 ] || fail "the page cannot read the schedule"
[ "$(deploy=$d; . "$here/lib.sh"; backup_keep)" = 3 ] || fail "backup.sh does not keep what the page set"
job "2026-12-08 02:00" tick # a Tuesday
! started || fail "backed up on a day not chosen"
job "2026-12-09 02:00" tick # Wednesday
started || fail "no backup on a chosen day"
ask "schedule on 01:00 1234567 3"
job "2026-12-10 05:00" --from-request >/dev/null
job "2026-12-10 05:01" tick
! started || fail "a schedule whose time has passed backed up at once"
ask "schedule off 01:00 1234567 3"
job "2026-12-11 00:00" --from-request >/dev/null
job "2026-12-11 01:00" tick
! started || fail "backed up while switched off"
[ "$(deploy=$d; . "$here/lib.sh"; backup_keep)" = 3 ] || fail "keep lost when switched off"

# back up now
ask now
job "2026-12-11 12:00" --from-request
started || fail "back up now did nothing"

# what the page must never get through
before=$(cat "$st/schedule.json")
for bad in "schedule on 24:00 1 3" "schedule on 02:00 8 3" "schedule on 02:00 1 0" "schedule on 02:00 1 100" \
  "now; reboot" "schedule on 02:00 1 3 x" "upgrade 2026.01.01" ""; do
  ask "$bad"
  ! job "2026-12-11 12:00" --from-request 2>/dev/null || fail "accepted '$bad'"
done
! started && [ "$(cat "$st/schedule.json")" = "$before" ] || fail "a refused request changed something"
echo precious >"$t/target"
ln -s "$t/target" "$d/backup/request/request"
! job "2026-12-11 12:00" --from-request 2>/dev/null || fail "followed a symlink"
[ "$(cat "$t/target")" = precious ] && [ ! -e "$d/backup/request/request" ] || fail "a symlink touched its target"
mkdir "$d/backup/request/request"
! job "2026-12-11 12:00" --from-request 2>/dev/null || fail "accepted a folder"
head -c 100 /dev/zero | tr '\0' n >"$d/backup/request/request"
! job "2026-12-11 12:00" --from-request 2>/dev/null || fail "accepted a long request"
job "2026-12-11 12:00" --from-request || fail "no request is not an error"

# what the page reads back
job now started
[ "$(jq -r .state "$st/status.json")" = running ] || fail "not shown as running"
SERVICE_RESULT=success job now finished
[ "$(jq -r .state "$st/status.json")" = "done" ] || fail "not shown as done"
[ "$(jq -c '[.[].name]' "$st/list.json")" = '["20261202T003000Z","20261201T003000Z"]' ] || fail "list: $(cat "$st/list.json")"
[ "$(jq '.[0].bytes > 0' "$st/list.json")" = true ] || fail "no size in the list"
SERVICE_RESULT=exit-code job now finished
[ "$(jq -r .state "$st/status.json")" = failed ] || fail "a failed backup not shown as failed"

# root's folder only: another owner's could swap state/ for a link
if [ "$(id -u)" != 0 ]; then
  ! HEX_STATE_OWNER=root job now tick 2>/dev/null || fail "used a folder that is not root's"
fi
echo "backup job: ok"
