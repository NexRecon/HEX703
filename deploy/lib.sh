# Shared by deploy/*.sh (sourced, not run). Needs $deploy set to the deploy/ folder.

# Read KEY from .env (or file $3) the way compose does: last one wins; inline " # comment",
# surrounding whitespace and one pair of quotes are dropped. Prints $2 when KEY is unset or empty.
conf() {
  local v
  v=$(grep -E "^[[:space:]]*$1=" "${3:-$deploy/.env}" | tail -1 | cut -d= -f2-) || true
  v=${v%%[[:space:]]#*}
  v=$(sed -E "s/^[[:space:]]+|[[:space:]]+\$//g; s/^\"(.*)\"\$/\\1/; s/^'(.*)'\$/\\1/" <<<"$v")
  echo "${v:-$2}"
}

# Where backups go (BACKUP_DIR, relative to deploy/), refusing a folder that must not get chmod 700.
backup_dir() {
  local dir
  dir=$(conf BACKUP_DIR ../backups)
  [[ $dir = /* ]] || dir="$deploy/$dir"
  dir=$(realpath -m "$dir")
  case $dir in
    / | "$deploy" | "$(dirname "$deploy")")
      echo "BACKUP_DIR must be its own folder, not '$dir' (it gets chmod 700)" >&2; return 1 ;;
  esac
  echo "$dir"
}

# How many backups stay: the Backups tab's choice (deploy/backup/state/schedule.json, #282),
# else BACKUP_KEEP.
backup_keep() {
  local keep
  keep=$(jq -r '.keep // empty' "$deploy/backup/state/schedule.json" 2>/dev/null) || keep=""
  [ -n "$keep" ] || keep=$(conf BACKUP_KEEP 7)
  [[ $keep =~ ^[1-9][0-9]*$ ]] || { echo "BACKUP_KEEP must be a positive integer, got '$keep'" >&2; return 1; }
  echo "$keep"
}

# OpenCTI's API as the admin (APP__ADMIN__TOKEN in secrets/opencti.env). api_init sets $url and
# $token for gql, then waits until the API answers (after the nightly cold backup OpenCTI is
# still starting). Callers set -e and inherit_errexit, so a failed call stops the script.
api_init() {
  url="http://127.0.0.1:$(conf OPENCTI_PORT 8080)/graphql"
  token=$(grep '^APP__ADMIN__TOKEN=' "$deploy/secrets/opencti.env" | cut -d= -f2-)
  [[ -n $token && $token != CHANGE_ME* ]] || { echo "APP__ADMIN__TOKEN is missing or a placeholder" >&2; exit 1; }
  local wait_s=${HEX_API_WAIT:-300}
  until (gql '{ about { version } }') >/dev/null 2>&1; do # subshell: gql's exit only ends the probe
    wait_s=$((wait_s - 5))
    [ "$wait_s" -gt 0 ] || { echo "OpenCTI API did not answer at $url" >&2; exit 1; }
    sleep 5
  done
}

gql() { # gql <query> [variables-json]; the token goes through a file descriptor, never argv
  local out
  out=$(jq -n --arg q "$1" --argjson v "${2:-"{}"}" '{query: $q, variables: $v}' |
    curl -fsS -H @<(printf 'Authorization: Bearer %s\n' "$token") -H 'Content-Type: application/json' "$url" -d @-) ||
    { echo "OpenCTI API call failed ($url)" >&2; exit 1; }
  if jq -e '.errors' <<<"$out" >/dev/null 2>&1; then jq -r '.errors[].message' <<<"$out" >&2; exit 1; fi
  jq -e '.data' <<<"$out" >/dev/null 2>&1 || { echo "OpenCTI API returned no data" >&2; exit 1; }
  echo "$out"
}

# The lock the nightly backup, the one-click update and deploys share (docs/START-HERE.md). The
# nightly unit (flock ... backup.sh) and upgrade.sh already hold it and pass its open file down:
# lock through that inherited descriptor (instant for the holder) rather than wait on our own
# parent; run by hand, take it here (#191).
take_stack_lock() {
  local lock fd="" f
  lock=$(realpath -m "${HEX_STACK_LOCK:-${HEX_UPGRADE_LOCK:-/run/hex703-stack.lock}}")
  for f in /proc/$$/fd/*; do
    [ "$(readlink "$f" 2>/dev/null)" = "$lock" ] && fd=${f##*/} && break
  done
  if [ -z "$fd" ]; then exec 8>"$lock"; fd=8; fi
  flock -w "${HEX_LOCK_WAIT:-7200}" "$fd" || { echo "the stack lock ($lock) is busy" >&2; exit 1; }
}

# Every volume of the stack, of every profile, active or not (#191). Fails on an empty list.
all_volumes() {
  local out
  out=$("${compose[@]}" --profile '*' config --volumes) || { echo "compose config failed" >&2; exit 1; }
  [ -n "$out" ] || { echo "the stack lists no volumes; nothing to do" >&2; exit 1; }
  echo "$out"
}

# Signed HEX703 releases (#228), for upgrade.sh and release.sh. Callers set git=(the git command).
release_ok() { [[ $1 =~ ^20[0-9]{2}\.[0-9]{2}\.[0-9]{2}(\.[0-9]{1,3})?$ ]]; } # a date, .2 for a second one that day
# The commit the tag in refs/hex703/release/<name $2> was signed for by a key in the file $1, or a
# failure that says why. The name is read from the signed text too (a signed tag can be copied under
# another name), and OpenPGP and X.509 signatures, which would be checked against other keys, never count.
signed_commit() {
  local obj tag
  release_ok "$2" || { echo "release tag '$2' ignored: not a release name" >&2; return 1; }
  obj=$("${git[@]}" rev-parse --verify -q "refs/hex703/release/$2") || return 1
  "${git[@]}" -c gpg.ssh.allowedSignersFile="$1" -c gpg.ssh.program=ssh-keygen \
    -c gpg.program=false -c gpg.openpgp.program=false -c gpg.x509.program=false \
    verify-tag "$obj" >/dev/null 2>&1 || { echo "release tag '$2' refused: not signed by a key in $1" >&2; return 1; }
  tag=$("${git[@]}" cat-file tag "$obj") || return 1
  tag=${tag%%$'\n\n'*} # the header: what the tag says it is
  [ "$(sed -n 's/^tag //p' <<<"$tag")" = "release/$2" ] && [ "$(sed -n 's/^type //p' <<<"$tag")" = commit ] ||
    { echo "release tag '$2' refused: it is signed as another tag" >&2; return 1; }
  sed -n 's/^object //p' <<<"$tag"
}
release_names() { # every fetched release tag, newest name first
  local refs
  refs=$("${git[@]}" for-each-ref --format='%(refname)' refs/hex703/release/) || return 1
  sed 's#^refs/hex703/release/##' <<<"$refs" | sort -rV
}
