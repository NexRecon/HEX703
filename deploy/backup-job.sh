#!/usr/bin/env bash
# Backups set from the settings page's Backups tab (#282), in place of a fixed nightly timer. The
# page writes one line in deploy/backup/request/request (the one folder it can write); this root
# job takes it and reports in deploy/backup/state/ (root-owned, read-only for the page):
#   schedule.json  {on, time "HH:MM" (server time), days "1234567" (1 = Monday), keep, zone "+03:00"}
#   status.json    the last backup: {state running|done|failed, at (unix time)}
#   list.json      the backups kept, newest first: [{name, bytes}]
# The backup itself stays hex703-backup.service (backup.sh, then retention.sh).
# usage: sudo deploy/backup-job.sh --from-request | tick | started | finished
#   --from-request  "now" starts a backup; "schedule on|off HH:MM <days> <keep>" saves the schedule
#   tick            (each minute) starts the backup once a day, at or after the time, on its days;
#                   also after the time when the machine was off then (as Persistent=true did)
#   started         (ExecStartPre) status running;  finished (ExecStopPost) status and list
set -euo pipefail
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
# shellcheck source=deploy/lib.sh
. "$(dirname "$0")/lib.sh"
inbox="$deploy/backup/request"
dir="$deploy/backup/state"
owner=${HEX_STATE_OWNER:-root}
usage() { echo "usage: sudo deploy/backup-job.sh --from-request | tick | started | finished" >&2; exit 2; }
when=${HEX_NOW:-now} # tests set the clock
start_backup() { ${HEX_BACKUP_START:-systemctl start --no-block hex703-backup.service}; }

# deploy/backup/ and state/ root-owned: nobody else can swap state/ for a link. Made here when
# missing (also by compose, root-owned), with request/ for the page (HEX_UID, 700).
[ -e "$deploy/backup" ] || [ -L "$deploy/backup" ] || install -d -m 755 -o "$owner" "$deploy/backup"
[ "$(stat -c %u "$deploy/backup")" = "$(id -u "$owner")" ] && [ ! -L "$deploy/backup" ] ||
  { echo "deploy/backup must be a root-owned folder (docs/runbook.md, Backup)" >&2; exit 2; }
for d in "$dir" "$inbox"; do [ ! -L "$d" ] || { echo "$d is a link: refused" >&2; exit 2; }; done
install -d -m 755 -o "$owner" "$dir"
page_uid=$(conf HEX_UID 1000)
[[ $page_uid =~ ^[0-9]+$ ]] || { echo "HEX_UID must be a number, got '$page_uid'" >&2; exit 2; }
install -d -m 700 -o "$page_uid" "$inbox"

write() { # write <file> <jq filter> [jq args]: whole or not at all, readable by the page
  local f=$1
  shift
  jq -n "$@" >"$dir/.$f.new" && chmod 644 "$dir/.$f.new" && mv -f -T "$dir/.$f.new" "$dir/$f"
}
save_schedule() { # save_schedule on|off HH:MM <days> <keep>; the zone says what the time means
  write schedule.json '{on: ($on == "on"), time: $time, days: $days, keep: ($keep | tonumber), zone: $zone}' \
    --arg on "$1" --arg time "$2" --arg days "$3" --arg keep "$4" --arg zone "$(date -d "$when" +%:z)"
}
# Today's run is done (or not wanted any more) once its time has passed: a new or changed
# schedule starts at its next time, never at once.
mark_if_past() { [[ "$(date -d "$when" +%H:%M)" < "$1" ]] || date -d "$when" +%F >"$dir/last-day"; }

case ${1:-} in
  --from-request)
    [ $# -eq 1 ] || usage
    [ -e "$inbox/request" ] || [ -L "$inbox/request" ] || exit 0 # the path unit fires on delete too
    # Move it out of the page's folder first: rename never follows a link. Only a small regular
    # file is read.
    taken="$dir/.request.$$"
    mv -f -T "$inbox/request" "$taken" 2>/dev/null || exit 0
    if [ -L "$taken" ] || [ ! -f "$taken" ] || [ "$(stat -c %s "$taken")" -gt 64 ]; then
      rm -rf "$taken"
      echo "refused request: not a small regular file" >&2
      exit 2
    fi
    line=$(head -c 64 "$taken" | head -1 | tr -d '\r')
    rm -f "$taken"
    if [ "$line" = now ]; then
      start_backup
    elif [[ $line =~ ^schedule\ (on|off)\ (([01][0-9]|2[0-3]):[0-5][0-9])\ ([1-7]{1,7})\ ([1-9][0-9]?)$ ]]; then
      on=${BASH_REMATCH[1]} time=${BASH_REMATCH[2]} keep=${BASH_REMATCH[5]}
      days=$(grep -o . <<<"${BASH_REMATCH[4]}" | sort -u | tr -d '\n')
      save_schedule "$on" "$time" "$days" "$keep"
      mark_if_past "$time"
      echo "schedule saved: $line"
    else
      echo "refused request: '$line'" >&2
      exit 2
    fi
    ;;
  tick)
    [ $# -eq 1 ] || usage
    # none saved yet: what the old timer did, every day at 03:30
    [ -f "$dir/schedule.json" ] || save_schedule on 03:30 1234567 "$(backup_keep)"
    s=$(jq -c . "$dir/schedule.json")
    time=$(jq -r .time <<<"$s")
    # first run: today's time counts if it is still ahead; if it has passed, from tomorrow on
    [ -f "$dir/last-day" ] || { date -d "$when -1 day" +%F >"$dir/last-day"; mark_if_past "$time"; }
    [ "$(jq -r .on <<<"$s")" = true ] || exit 0
    [[ $(jq -r .days <<<"$s") == *"$(date -d "$when" +%u)"* ]] || exit 0
    [[ "$(date -d "$when" +%H:%M)" < "$time" ]] && exit 0
    [ "$(cat "$dir/last-day")" != "$(date -d "$when" +%F)" ] || exit 0
    date -d "$when" +%F >"$dir/last-day"
    start_backup
    ;;
  started)
    write status.json '{state: "running", at: (now | floor)}'
    ;;
  finished)
    # systemd sets SERVICE_RESULT for ExecStopPost: "success" only when backup and retention ran
    state=failed
    [ "${SERVICE_RESULT:-}" != success ] || state="done"
    write status.json '{state: $s, at: (now | floor)}' --arg s "$state"
    bdir=$(backup_dir)
    find "$bdir" -mindepth 1 -maxdepth 1 -type d -name '20*Z' -printf '%f\n' 2>/dev/null | sort -r |
      while read -r n; do
        jq -nc --arg n "$n" --arg b "$(du -sb "$bdir/$n" | cut -f1)" '{name: $n, bytes: ($b | tonumber)}'
      done >"$dir/.list"
    write list.json '[inputs]' <"$dir/.list"
    rm -f "$dir/.list"
    ;;
  *) usage ;;
esac
