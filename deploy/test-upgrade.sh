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
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null HEX_SIGNERS="$t/etc/release_signers"
up() { "$here/upgrade.sh" --plan "$@"; }
code() { set +e; up "$@" >/dev/null 2>&1; echo $?; set -e; }

# real repositories with signed tags: $t is the server's copy, $t/origin.git is GitHub
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.org GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.org
for k in good other; do ssh-keygen -q -t ed25519 -N '' -C "$k" -f "$t/$k"; done
install -d -m 755 "$t/etc"
printf 'hex703-release namespaces="git" %s\n' "$(cut -d' ' -f1,2 "$t/good.pub")" >"$HEX_SIGNERS"
chmod 644 "$HEX_SIGNERS"
git init -q --bare -b main "$t/origin.git"
git clone -q "$t/origin.git" "$t/dev" 2>/dev/null
dev() { git -C "$t/dev" "$@"; }
commit() { # commit <OpenCTI version> [compose line]: a new commit on main -> its sha
  mkdir -p "$t/dev/deploy"
  printf 'OPENCTI_VERSION=%s\n' "$1" >"$t/dev/deploy/.env.example"
  printf '%s\n' "${2:-services: {}}" >"$t/dev/deploy/docker-compose.yml"
  dev add -A && dev commit -q --allow-empty -m "$1" && dev push -q origin HEAD:main && dev rev-parse HEAD
}
put() { dev push -q origin "+refs/tags/release/$1"; } # (re)place the tag on GitHub
sign() { dev -c gpg.format=ssh -c user.signingkey="$t/$1" tag -f -s "release/$2" -m r "$3" >/dev/null 2>&1 && put "$2"; }
drop() { dev push -q origin ":refs/tags/release/$1" && dev tag -d "release/$1" >/dev/null; }
first=$(commit 7.261109.0)
git -C "$t" init -q -b main
git -C "$t" remote add origin "$t/origin.git"
git -C "$t" fetch -q origin main
git -C "$t" update-ref HEAD "$first"
grep -qx 'running=7.261109.0 release= tested= ready=false newest=7.261201.0' <<<"$(up check 2>/dev/null)" || fail "check without a release"
out=$(up upgrade 2020.01.01 2>&1) && fail "updated without any release"
grep -q 'no release is signed by a trusted key' <<<"$out" || fail "no release: $out"
R=2020.01.01
sha=$(commit 7.261127.0)
refused() { # refused <what> <message>: nothing runs, the message says why, check does not offer it
  out=$(up upgrade "$R" 2>&1) && fail "updated to $1"
  grep -q "$2" <<<"$out" && ! grep -q '^run: ' <<<"$out" || fail "$1: $out"
  ! grep -q 'ready=true' <<<"$(up check 2>/dev/null)" || fail "check offers $1"
}
dev tag "release/$R" "$sha" && put "$R"
refused "a plain tag" "'$R' refused: not signed"
dev tag -f -a "release/$R" -m r "$sha" >/dev/null && put "$R"
refused "an unsigned tag" "'$R' refused: not signed"
sign other "$R" "$sha"
refused "a tag signed by an unknown key" "'$R' refused: not signed"
sign good 2019.12.31 "$sha"
dev update-ref "refs/tags/release/$R" "$(dev rev-parse release/2019.12.31)" && put "$R" && drop 2019.12.31
refused "a signed tag under another name" "'$R' refused: it is signed as another tag"
sign good "$R" "$first"
refused "the code already installed" 'not newer than the installed code'
moved=$(dev cat-file tag "release/$R" | sed "s/^object .*/object $sha/" | dev hash-object -t tag -w --stdin)
dev update-ref "refs/tags/release/$R" "$moved" && put "$R"
refused "a tag moved to another commit" "'$R' refused: not signed"
sign good "$R" "$(dev rev-parse "$sha^{tree}")"
refused "a signed tag of something that is not a commit" "'$R' refused: it is signed as another tag"
sign good "$R" "$(dev commit-tree -m side "$(dev rev-parse "$sha^{tree}")")"
refused "a commit that does not follow the installed one" 'not newer than the installed code'
dev checkout -q --detach "$sha" && dev rm -q --cached deploy/.env.example && dev commit -q -m x
sign good "$R" "$(dev rev-parse HEAD)" && dev checkout -qf main
refused "a release without an OpenCTI version" "'$R' refused: no OpenCTI version"
# an OpenPGP signature, and a gpg in the server's git configuration that likes everything
printf '#!/bin/sh\ncat >/dev/null\necho "[GNUPG:] NEWSIG"; echo "[GNUPG:] GOODSIG 0123456789ABCDEF x"; echo "[GNUPG:] VALIDSIG x"; echo "[GNUPG:] TRUST_ULTIMATE 0 pgp"\n' >"$t/gpg" && chmod +x "$t/gpg"
for k in gpg.program gpg.openpgp.program; do git -C "$t" config "$k" "$t/gpg"; done
pgp=$(printf 'object %s\ntype commit\ntag release/%s\ntagger t <t@example.org> 1577836800 +0000\n\nr\n-----BEGIN PGP SIGNATURE-----\n\nx\n-----END PGP SIGNATURE-----\n' "$sha" "$R" | dev hash-object -t tag -w --stdin)
dev update-ref "refs/tags/release/$R" "$pgp" && put "$R"
git -C "$t" fetch -q origin "+refs/tags/release/$R:refs/hex703/release/$R" && git -C "$t" verify-tag "refs/hex703/release/$R" >/dev/null 2>&1 || fail "the stand-in gpg accepts nothing: this test shows nothing"
refused "an OpenPGP signature" "'$R' refused: not signed"
sign good "$R" "$sha"
# GitHub not reached: what was fetched before is not offered
mv "$t/origin.git" "$t/gone.git" && refused "a release that GitHub was not asked about" 'could not read the releases' && mv "$t/gone.git" "$t/origin.git"
bad_signers() { refused "$1" 'could not read the releases'; }
chmod 666 "$HEX_SIGNERS" && bad_signers "with a signers file anyone can write" && chmod 644 "$HEX_SIGNERS"
chmod 777 "$t/etc" && bad_signers "with a signers folder anyone can write" && chmod 755 "$t/etc"
[ "$(HEX_STATE_OWNER=root code check)" = 1 ] || fail "took a signers file that is not root's"
mv "$HEX_SIGNERS" "$t/kept" && refused "without a signers file" 'no release is trusted yet'
[ "$(code check)" = 0 ] || fail "a check before the first key is an error"
ln -s "$t/kept" "$HEX_SIGNERS" && bad_signers "with a signers link"
mv -f "$t/kept" "$HEX_SIGNERS"
out=$(HEX_TEST_RUNNING=7.261200.0 up upgrade "$R" 2>&1) && fail "downgraded OpenCTI"
grep -q 'older than the running' <<<"$out" || fail "downgrade: $out"
grep -q 'ready=false' <<<"$(HEX_TEST_RUNNING=7.261200.0 up check)" || fail "check offers a downgrade"

grep -qx "running=7.261109.0 release=$R tested=7.261127.0 ready=true newest=7.261201.0" <<<"$(up check)" || fail "check: $(up check)"
dev tag -a release/2020.01.09 -m r "$sha" && put 2020.01.09 # newer, unsigned
sign good zz "$sha" # signed, but no release name
grep -q "release=$R " <<<"$(up check 2>/dev/null)" || fail "an unsigned tag hides the signed release"
drop 2020.01.09 && drop zz

out=$(up upgrade "$R" 2>&1)
order=$(grep '^run: ' <<<"$out" | sed -E 's/^run: //')
grep -q "git -C .* merge -q --ff-only $sha" <<<"$(sed -n 1p <<<"$order")" || fail "the signed commit is not taken first: $order"
grep -q 'inventory.sh save' <<<"$(sed -n 2p <<<"$order")" || fail "the inventory is not saved before the backup"
grep -q 'backup.sh' <<<"$(sed -n 3p <<<"$order")" || fail "no backup before the bump"
grep -q 'OPENCTI_VERSION=7.261127.0' <<<"$out" || fail "the version is not set"
grep -q 'inventory.sh compare' <<<"$(grep '^run: ' <<<"$out" | tail -1)" || fail "no compare at the end"
grep -q 'up -d --wait' <<<"$out" && grep -q ' build' <<<"$out" || fail "no build and up"
# #228: a release of our own code on the same OpenCTI runs the same steps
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

# #192: a key the tested compose file needs and .env lacks is refused before anything runs
sha2=$(commit 7.261127.0 'services: {a: {image: "x:${OPENCTI_VERSION:?}", environment: ["K=${NEW_KEY:?set NEW_KEY}"]}}')
sign good 2020.01.02 "$sha2"
out=$(up upgrade 2020.01.02 2>&1) && fail "updated with a missing .env key"
grep -q 'lacks NEW_KEY OPENCTI_VERSION' <<<"$out" && ! grep -q '^run: ' <<<"$out" || fail "missing-key refusal: $out"
printf 'HEX_UID=%s\nOPENCTI_VERSION=7.261109.0\nNEW_KEY=x\n' "$(id -u)" >"$t/deploy/.env"
up upgrade 2020.01.02 >/dev/null || fail "refused although every key is set"
[ "$(code upgrade "$R")" = 1 ] || fail "installed a release that is not the newest"
drop 2020.01.02
printf 'HEX_UID=%s\n' "$(id -u)" >"$t/deploy/.env"

# #192 (F27): a loss found by the inventory compare is a failed update, not done
out=$(HEX_TEST_COMPARE=1 up upgrade "$R" 2>&1) && fail "a loss in the compare exited 0"
grep -q 'status: failed | compare the inventory | upgraded to 2020.01.01, but data was lost' <<<"$out" || fail "a loss shows as: $out"
out=$(HEX_TEST_COMPARE=0 up upgrade "$R" 2>&1) || fail "a clean compare failed: $out"
grep -q 'status: done | upgraded to 2020.01.01 (OpenCTI 7.261127.0) | nothing was lost' <<<"$out" || fail "a clean compare shows as: $out"

for v in 7.261127.0 main 2020.01.1 2020.01.01.1234 ../x ''; do [ "$(code upgrade "$v")" = 1 ] || fail "accepted '$v' as a release"; done
[ "$(code)" = 2 ] && [ "$(code bogus)" = 2 ] && [ "$(code check extra)" = 2 ] || fail "accepted bad arguments"

[ "$(code --from-request)" = 0 ] || fail "no request is not a no-op"
printf 'upgrade 2020.01.01; rm -rf /\n' >"$t/deploy/upgrade/request/request"
[ "$(code --from-request)" = 2 ] || fail "accepted a request with extra text"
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
printf '{"state":"failed","step":"check: could not read the releases"}' >"$s"
[ "$(real check)" = 0 ] && [ "$(state)" = "idle/" ] || fail "a failed check stays after a good one: $(state)"
printf '{"state":"failed","step":"compare the inventory"}' >"$s"
[ "$(real check)" = 0 ] && [ "$(state)" = "failed/compare the inventory" ] || fail "a check hid a failed update: $(state)"
mv "$t/origin.git" "$t/gone.git"
[ "$(real check)" = 1 ] && [ "$(state)" = "failed/compare the inventory" ] || fail "a failed check hid a failed update: $(state)"
printf '{"state":"done","step":"x"}' >"$s"
[ "$(real check)" = 1 ] && [ "$(state)" = "failed/check: could not read the releases" ] || fail "a failed check is not shown: $(state)"
mv "$t/gone.git" "$t/origin.git"
# an update that stopped after taking the code can be run again; a finished one cannot
git -C "$t" update-ref HEAD "$sha"
grep -q 'ready=false' <<<"$(up check)" || fail "the installed release is offered"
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
[ "$(git -C "$t" rev-parse HEAD)" = "$sha" ] || fail "the release was not taken"
docker_exits 0
mv "$t/backups" "$t/backups.away" && [ "$(run_it)" = 1 ] && grep -q 'is gone' "$s" || fail "ran without the first inventory: $(cat "$s")"
mv "$t/backups.away" "$t/backups"
# it loses data and cannot look; run again, it is still compared with what there was at first
echo 60 >"$t/objects" && touch "$t/blind"
[ "$(run_it)" = 1 ] && [ "$(state)" = "failed/compare the inventory" ] && [ -e "$t/deploy/upgrade/state/unfinished" ] || fail "a compare that cannot look: $(state)"
rm "$t/blind"
newer=$(commit 7.261127.0) && sign good 2020.01.05 "$newer" # the next release, as a repair: the first inventory counts
R0=$R R=2020.01.05
[ "$(run_it)" = 1 ] && grep -q 'data was lost' "$s" || fail "a second run hides a loss: $(cat "$s")"
[ ! -e "$t/deploy/upgrade/state/unfinished" ] || fail "an update that runs, with a loss, is still unfinished"
R=$R0 && drop 2020.01.05
[ "$(HEX_TEST_RUNNING=x code upgrade "$R")" = 1 ] || fail "updated although OpenCTI's version is not known"
git -C "$t" update-ref HEAD "$first" && git -C "$t" read-tree "$first" && git -C "$t" checkout -qf HEAD -- deploy/.env.example deploy/docker-compose.yml
echo 100 >"$t/objects"
[ "$(run_it)" = 0 ] && [ "$(state)" = "done/upgraded to $R (OpenCTI 7.261127.0)" ] || fail "the update was not run again: $(state) $(tail -3 "$t/deploy/upgrade/state/upgrade.log")"
[ ! -e "$t/deploy/upgrade/state/unfinished" ] && [ "$(run_it)" = 1 ] || fail "a finished update runs again"
git -C "$t" update-ref HEAD "$first"
[ "$(HEX_STATE_OWNER=root real check)" = 2 ] || fail "ran with a deploy/upgrade not owned by root"

# release.sh: tags only what CI passed, and what it makes can be installed (gh is a stand-in)
mkdir "$t/bin" && cp "$here/release.sh" "$here/lib.sh" "$t/dev/deploy/"
gh_says() { printf '#!/bin/sh\ncase "$*" in *total_count*) echo %s;; *) printf "%%s" "%s";; esac\n' "$1" "$2" >"$t/bin/gh" && chmod +x "$t/bin/gh"; }
made() { echo "${2:-yes}" | PATH="$t/bin:$PATH" "$t/dev/deploy/release.sh" "$t/${1:-good}" 2>&1; }
gh_says 5 lint-test && out=$(made) && fail "released a commit whose CI failed"
grep -q 'is not green: lint-test' <<<"$out" || fail "red CI: $out"
gh_says 0 "" && out=$(made) && fail "released a commit without checks"
gh_says 5 "" && out=$(made none) && fail "released without a key"
out=$(made good no) && fail "signed without a yes"
grep -q 'nothing was signed' <<<"$out" && grep -q '7.261127.0' <<<"$out" || fail "does not show what it signs: $out"
tip=$(dev rev-parse HEAD) && dev checkout -qf --detach "$first" && cp "$here/release.sh" "$here/lib.sh" "$t/dev/deploy/" # the clone is behind main
made >/dev/null || fail "release.sh: $(made)"
mv "$t/good.pub" "$t/good.pub.mine" && cp "$t/other.pub" "$t/good.pub"
made >/dev/null && fail "released with another key's .pub"
mv "$t/good.pub.mine" "$t/good.pub"
# a bad commit, hidden behind a tag its author pushed on it, with a subject that wipes the line
tip=$(printf 'looks fine\033[2K\033[1A' | dev commit-tree -p "$tip" "$(dev rev-parse "$tip^{tree}")")
dev push -q origin "$tip:refs/heads/main"
for v in 2099.01.01 zz; do dev tag -f "release/$v" "$tip" >/dev/null && put "$v"; done
out=$(made good no) && fail "signed without a yes"
grep -q 'looks fine' <<<"$out" && grep -q "Since release $(date -u +%Y.%m.%d):" <<<"$out" || fail "an unsigned tag hides a commit: $out"
! grep -q $'\033' <<<"$out" || fail "a commit subject reaches the terminal as it is"
# and by removing the releases there were, with many harmless commits after it
for v in $(git -C "$t/origin.git" for-each-ref --format='%(refname:lstrip=3)' refs/tags/release); do dev push -q origin ":refs/tags/release/$v"; done
for _ in $(seq 25); do tip=$(dev commit-tree -m chore -p "$tip" "$(dev rev-parse "$tip^{tree}")"); done
dev push -q origin "$tip:refs/heads/main"
dev for-each-ref --format='%(refname)' refs/hex703 refs/tags | while read -r r; do dev update-ref -d "$r"; done # a new clone
out=$(made good no) && fail "signed without a yes"
grep -q 'looks fine' <<<"$out" && grep -q 'No earlier release' <<<"$out" || fail "removed tags hide a commit: $out"
made >/dev/null || fail "release.sh: $(made)"
printf 'HEX_UID=%s\nOPENCTI_VERSION=7.261109.0\nNEW_KEY=x\n' "$(id -u)" >"$t/deploy/.env"
grep -q "release=$(date -u +%Y.%m.%d) .*ready=true" <<<"$(up check)" || fail "release.sh's tags are not offered: $(up check)"
grep -q "merge -q --ff-only $tip" <<<"$(up upgrade "$(date -u +%Y.%m.%d)")" || fail "release.sh signed something else than main"
echo "upgrade.sh: ok"
