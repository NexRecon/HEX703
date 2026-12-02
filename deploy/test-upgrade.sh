#!/usr/bin/env bash
# Offline tests for upgrade.sh (--plan: no OpenCTI, no Docker, no network; git on local repositories). Run by CI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
export HEX_DEPLOY_DIR="$t/deploy" HEX_UPGRADE_LOCK="$t/lock"
mkdir -p "$t/deploy/upgrade/request" "$t/deploy/upgrade/state" && printf 'HEX_UID=%s\n' "$(id -u)" >"$t/deploy/.env"
HEX_STATE_OWNER=$(id -u)
export HEX_STATE_OWNER HEX_LOCK_WAIT=5 # tests run unprivileged
export HEX_TEST_RUNNING=7.261109.0 HEX_TEST_NEWEST=7.261201.0
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
up() { "$here/upgrade.sh" --plan "$@"; }
code() { set +e; up "$@" >/dev/null 2>&1; echo $?; set -e; }

# real repositories: $t is the server's copy, $t/origin.git is GitHub; the update is main's newest commit (#294)
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.org GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.org
git init -q --bare -b main "$t/origin.git"
git clone -q "$t/origin.git" "$t/dev" 2>/dev/null
dev() { git -C "$t/dev" "$@"; }
commit() { # commit <OpenCTI version> [compose line]: a new commit on main -> its sha
  mkdir -p "$t/dev/deploy"
  printf 'OPENCTI_VERSION=%s\n' "$1" >"$t/dev/deploy/.env.example"
  printf '%s\n' "${2:-services: {}}" >"$t/dev/deploy/docker-compose.yml"
  dev add -A && dev commit -q --allow-empty -m "$1" && dev push -q origin HEAD:main && dev rev-parse HEAD
}
main_at() { dev push -q -f origin "$1:refs/heads/main"; } # GitHub's main points at commit $1
first=$(commit 7.261109.0)
git -C "$t" init -q -b main
git -C "$t" remote add origin "$t/origin.git"
git -C "$t" fetch -q origin main
git -C "$t" update-ref HEAD "$first"
grep -qx "running=7.261109.0 release=$first tested=7.261109.0 ready=false newest=7.261201.0" <<<"$(up check 2>/dev/null)" ||
  fail "check with main installed: $(up check 2>&1)"
out=$(up upgrade "$first" 2>&1) && fail "updated to the code already installed"
grep -q 'not newer than the installed code' <<<"$out" || fail "nothing new: $out"
sha=$(commit 7.261127.0)
R=$sha
refused() { # refused <what> <message>: nothing runs, the message says why, check does not offer it
  out=$(up upgrade "$R" 2>&1) && fail "updated to $1"
  grep -q "$2" <<<"$out" && ! grep -q '^run: ' <<<"$out" || fail "$1: $out"
  ! grep -q 'ready=true' <<<"$(up check 2>/dev/null)" || fail "check offers $1"
}
out=$(up upgrade "$first" 2>&1) && fail "updated to a commit that is not main's newest"
grep -q 'is not the newest commit on main' <<<"$out" && ! grep -q '^run: ' <<<"$out" || fail "an older commit: $out"
R=$(dev commit-tree -m side "$(dev rev-parse "$sha^{tree}")") && main_at "$R"
refused "a commit that does not follow the installed one" 'not newer than the installed code'
dev checkout -q --detach "$sha" && dev rm -q --cached deploy/.env.example && dev commit -q -m x
R=$(dev rev-parse HEAD) && main_at "$R" && dev checkout -qf main
refused "main without an OpenCTI version" 'could not read main'
R=$sha && main_at "$sha"
# GitHub not reached: what was fetched before is not offered
mv "$t/origin.git" "$t/gone.git" && refused "a commit that GitHub was not asked about" 'could not read main' && mv "$t/gone.git" "$t/origin.git"
out=$(HEX_TEST_RUNNING=7.261200.0 up upgrade "$R" 2>&1) && fail "downgraded OpenCTI"
grep -q 'older than the running' <<<"$out" || fail "downgrade: $out"
grep -q 'ready=false' <<<"$(HEX_TEST_RUNNING=7.261200.0 up check)" || fail "check offers a downgrade"

grep -qx "running=7.261109.0 release=$R tested=7.261127.0 ready=true newest=7.261201.0" <<<"$(up check)" || fail "check: $(up check)"

out=$(up upgrade "$R" 2>&1)
order=$(grep '^run: ' <<<"$out" | sed -E 's/^run: //')
grep -q "git -C .* merge -q --ff-only $sha" <<<"$(sed -n 1p <<<"$order")" || fail "main's commit is not taken first: $order"
grep -q 'inventory.sh save' <<<"$(sed -n 2p <<<"$order")" || fail "the inventory is not saved before the backup"
grep -q 'backup.sh' <<<"$(sed -n 3p <<<"$order")" || fail "no backup before the bump"
grep -q 'OPENCTI_VERSION=7.261127.0' <<<"$out" || fail "the version is not set"
grep -q 'inventory.sh compare' <<<"$(grep '^run: ' <<<"$out" | tail -1)" || fail "no compare at the end"
grep -q 'up -d --wait' <<<"$out" && grep -q ' build' <<<"$out" || fail "no build and up"
# #228: new code of our own on the same OpenCTI runs the same steps
plain() { grep '^run: ' | sed -E 's/before-[0-9TZ]+//'; }
[ "$(HEX_TEST_RUNNING=7.261127.0 up upgrade "$R" 2>/dev/null | plain)" = "$(plain <<<"$out")" ] || fail "the same OpenCTI runs other steps"

# #192: images are pulled and built for the new version before .env changes
n_build=$(grep -n ' build' <<<"$order" | head -1 | cut -d: -f1)
n_bump=$(grep -n 'OPENCTI_VERSION=7.261127.0' <<<"$order" | grep -v ' build\| pull' | head -1 | cut -d: -f1)
[ -n "$n_build" ] && [ -n "$n_bump" ] && [ "$n_build" -lt "$n_bump" ] || fail ".env is bumped before the images are built: $order"
grep ' pull' <<<"$order" | grep -q 'OPENCTI_VERSION=7.261127.0' || fail "images are not pulled for the new version"
grep ' build' <<<"$order" | grep -q 'OPENCTI_VERSION=7.261127.0' || fail "images are not built for the new version"

# #192: no update without backups, nothing done
printf 'HEX_UID=%s\nBACKUP_ENABLED=false\n' "$(id -u)" >"$t/deploy/.env"
out=$(up upgrade "$R" 2>&1) && fail "updated with BACKUP_ENABLED=false"
grep -q 'backups are off' <<<"$out" && ! grep -q '^run: ' <<<"$out" || fail "no-backup refusal: $out"
printf 'HEX_UID=%s\n' "$(id -u)" >"$t/deploy/.env"

# #192: a key the new compose file needs and .env lacks is refused before anything runs
sha2=$(commit 7.261127.0 'services: {a: {image: "x:${OPENCTI_VERSION:?}", environment: ["K=${NEW_KEY:?set NEW_KEY}"]}}')
out=$(up upgrade "$sha2" 2>&1) && fail "updated with a missing .env key"
grep -q 'lacks NEW_KEY OPENCTI_VERSION' <<<"$out" && ! grep -q '^run: ' <<<"$out" || fail "missing-key refusal: $out"
printf 'HEX_UID=%s\nOPENCTI_VERSION=7.261109.0\nNEW_KEY=x\n' "$(id -u)" >"$t/deploy/.env"
up upgrade "$sha2" >/dev/null || fail "refused although every key is set"
[ "$(code upgrade "$R")" = 1 ] || fail "installed a commit that is not main's newest"
dev reset -q --hard "$sha" && main_at "$sha"
printf 'HEX_UID=%s\n' "$(id -u)" >"$t/deploy/.env"

# #192 (F27): a loss found by the inventory compare is a failed update, not done
out=$(HEX_TEST_COMPARE=1 up upgrade "$R" 2>&1) && fail "a loss in the compare exited 0"
grep -q "status: failed | compare the inventory | upgraded to ${R:0:12}, but data was lost" <<<"$out" || fail "a loss shows as: $out"
out=$(HEX_TEST_COMPARE=0 up upgrade "$R" 2>&1) || fail "a clean compare failed: $out"
grep -q "status: done | upgraded to ${R:0:12} (OpenCTI 7.261127.0) | nothing was lost" <<<"$out" || fail "a clean compare shows as: $out"

for v in 7.261127.0 main 2020.01.01 "${R:0:12}" "${R^^}" ../x ''; do [ "$(code upgrade "$v")" = 1 ] || fail "accepted '$v' as a commit"; done
[ "$(code)" = 2 ] && [ "$(code bogus)" = 2 ] && [ "$(code check extra)" = 2 ] || fail "accepted bad arguments"

[ "$(code --from-request)" = 0 ] || fail "no request is not a no-op"
printf 'upgrade %s; rm -rf /\n' "$R" >"$t/deploy/upgrade/request/request"
[ "$(code --from-request)" = 2 ] || fail "accepted a request with extra text"
printf 'upgrade 2020.01.01\n' >"$t/deploy/upgrade/request/request"
[ "$(code --from-request)" = 2 ] || fail "accepted a release name as a request"
printf 'reboot\n' >"$t/deploy/upgrade/request/request"
[ "$(code --from-request)" = 2 ] || fail "accepted an unknown request"
printf 'check\n' >"$t/deploy/upgrade/request/request"
grep -q '^running=' <<<"$(up --from-request)" || fail "a check request did not run the check"
printf 'upgrade %s\n' "$R" >"$t/deploy/upgrade/request/request"
grep -q 'inventory.sh compare' <<<"$(up --from-request)" || fail "an upgrade request did not plan the upgrade"

# real runs (no --plan): the request is moved out and checked, status.json is written for the page
real() { set +e; "$here/upgrade.sh" "$@" >/dev/null 2>&1; echo $?; set -e; }
rm -f "$t/deploy/upgrade/request/request" # --plan copies the request instead of moving it
echo "precious" >"$t/target"
ln -s "$t/target" "$t/deploy/upgrade/request/request"
[ "$(real --from-request)" = 2 ] || fail "a symlinked request was accepted"
[ "$(cat "$t/target")" = precious ] && [ ! -e "$t/deploy/upgrade/request/request" ] || fail "a symlink touched its target"
mkdir "$t/deploy/upgrade/request/request"
[ "$(real --from-request)" = 2 ] && [ -z "$(ls -A "$t/deploy/upgrade/state")" ] || fail "a folder request was not refused and cleaned"
mkfifo "$t/deploy/upgrade/request/request"
[ "$(real --from-request)" = 2 ] || fail "a pipe as request was accepted"
head -c 200 /dev/zero | tr '\0' 'a' >"$t/deploy/upgrade/request/request"
[ "$(real --from-request)" = 2 ] || fail "a long request was accepted"
printf '{"state":"running","step":"back up"}' >"$t/deploy/upgrade/state/status.json"
printf 'check\n' >"$t/deploy/upgrade/request/request"
[ "$(real --from-request)" = 0 ] || fail "a real check request failed"
s="$t/deploy/upgrade/state/status.json"
[ "$(jq -r .running "$s")/$(jq -r .tested "$s")/$(jq -r .newest "$s")/$(jq -r .release "$s")/$(jq -r .ready "$s")" = "7.261109.0/7.261127.0/7.261201.0/$R/true" ] || fail "status: $(cat "$s")"
[ "$(jq -r .state "$s")" = failed ] && jq -r .step "$s" | grep -q 'interrupted during: back up' || fail "a killed run still shows running"
[ "$(stat -c %a "$s")" = 644 ] || fail "status.json is not readable by the page"
# a failed check is cleared by the next good one; the result of an update stays
state() { jq -r '"\(.state)/\(.step)"' "$s"; }
printf '{"state":"failed","step":"check: could not read main"}' >"$s"
[ "$(real check)" = 0 ] && [ "$(state)" = "idle/" ] || fail "a failed check stays after a good one: $(state)"
printf '{"state":"failed","step":"compare the inventory"}' >"$s"
[ "$(real check)" = 0 ] && [ "$(state)" = "failed/compare the inventory" ] || fail "a check hid a failed update: $(state)"
mv "$t/origin.git" "$t/gone.git"
[ "$(real check)" = 1 ] && [ "$(state)" = "failed/compare the inventory" ] || fail "a failed check hid a failed update: $(state)"
printf '{"state":"done","step":"x"}' >"$s"
[ "$(real check)" = 1 ] && [ "$(state)" = "failed/check: could not read main" ] || fail "a failed check is not shown: $(state)"
mv "$t/gone.git" "$t/origin.git"
# an update that stopped after taking the code can be run again; a finished one cannot
git -C "$t" update-ref HEAD "$sha"
grep -q 'ready=false' <<<"$(up check)" || fail "the installed commit is offered"
echo "$sha" >"$t/deploy/upgrade/state/unfinished"
grep -q 'ready=true' <<<"$(up check)" && grep -q '^run: ' <<<"$(up upgrade "$R")" || fail "an unfinished update cannot be run again"
echo "$first" >"$t/deploy/upgrade/state/unfinished"
grep -q 'ready=false' <<<"$(up check)" || fail "another unfinished update offers this one"
rm "$t/deploy/upgrade/state/unfinished"
# for real, with stand-ins for the steps: what is left behind
cp "$here/lib.sh" "$t/deploy/" && mkdir -p "$t/sbin" "$t/backups"
printf '#!/bin/sh\nexit 0\n' >"$t/deploy/backup.sh"
# what there is: the number in $t/objects; compare: 0 the same, 1 lost, 2 cannot look ($t/blind)
printf '#!/bin/sh\nif [ "$1" = save ]; then cp %s "$2"; exit; fi\n[ ! -e %s ] || exit 2\ncmp -s %s "$2" || { echo lost; exit 1; }\n' "$t/objects" "$t/blind" "$t/objects" >"$t/deploy/inventory.sh"
chmod +x "$t/deploy/backup.sh" "$t/deploy/inventory.sh"
echo 100 >"$t/objects"
docker_exits() { printf '#!/bin/sh\ncase "$*" in *build*) exit %s;; esac\n' "$1" >"$t/sbin/docker" && chmod +x "$t/sbin/docker"; }
run_it() { set +e; PATH="$t/sbin:$PATH" "$here/upgrade.sh" upgrade "$R" >/dev/null 2>&1; echo $?; set -e; }
git -C "$t" update-ref HEAD "$first" && git -C "$t" read-tree "$first"
git -C "$t" update-index -q --refresh || true
git -C "$t" checkout -qf HEAD -- deploy/.env.example deploy/docker-compose.yml
docker_exits 1
[ "$(run_it)" = 1 ] && [ "$(state)" = "failed/build our images" ] && [ "$(cut -d' ' -f1 "$t/deploy/upgrade/state/unfinished")" = "$sha" ] || fail "a failed build: $(state)"
[ "$(git -C "$t" rev-parse HEAD)" = "$sha" ] || fail "the new code was not taken"
docker_exits 0
mv "$t/backups" "$t/backups.away" && [ "$(run_it)" = 1 ] && grep -q 'is gone' "$s" || fail "ran without the first inventory: $(cat "$s")"
mv "$t/backups.away" "$t/backups"
# it loses data and cannot look; run again, it is still compared with what there was at first
echo 60 >"$t/objects" && touch "$t/blind"
[ "$(run_it)" = 1 ] && [ "$(state)" = "failed/compare the inventory" ] && [ -e "$t/deploy/upgrade/state/unfinished" ] || fail "a compare that cannot look: $(state)"
rm "$t/blind"
newer=$(commit 7.261127.0) # the next commit on main, as a repair: the first inventory counts
R0=$R R=$newer
[ "$(run_it)" = 1 ] && grep -q 'data was lost' "$s" || fail "a second run hides a loss: $(cat "$s")"
[ ! -e "$t/deploy/upgrade/state/unfinished" ] || fail "an update that runs, with a loss, is still unfinished"
R=$R0 && dev reset -q --hard "$R0" && main_at "$R0"
[ "$(HEX_TEST_RUNNING=x code upgrade "$R")" = 1 ] || fail "updated although OpenCTI's version is not known"
git -C "$t" update-ref HEAD "$first" && git -C "$t" read-tree "$first" && git -C "$t" checkout -qf HEAD -- deploy/.env.example deploy/docker-compose.yml
echo 100 >"$t/objects"
[ "$(run_it)" = 0 ] && [ "$(state)" = "done/upgraded to ${R:0:12} (OpenCTI 7.261127.0)" ] || fail "the update was not run again: $(state) $(tail -3 "$t/deploy/upgrade/state/upgrade.log")"
[ ! -e "$t/deploy/upgrade/state/unfinished" ] && [ "$(run_it)" = 1 ] || fail "a finished update runs again"
git -C "$t" update-ref HEAD "$first"
[ "$(HEX_STATE_OWNER=root real check)" = 2 ] || fail "ran with a deploy/upgrade not owned by root"
echo "upgrade.sh: ok"
