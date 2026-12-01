#!/usr/bin/env bash
# Make a signed HEX703 release, the only thing the one-click update installs (#228). Run on the PC
# that holds the release key, never on the server (docs/runbook.md, Signed releases):
#   deploy/release.sh [private-key-file]      default: ~/.ssh/hex703_release
# It tags origin/main as release/<today> (.2, .3 ... for another one that day) and pushes the tag,
# only when every CI check of that commit passed and you typed yes after reading what it contains.
# ssh-keygen asks for the key's passphrase. Needs gh (signed in) and a git name and e-mail.
set -euo pipefail
export LC_ALL=C
key=$(realpath -m "${1:-$HOME/.ssh/hex703_release}")
deploy=$(cd "$(dirname "$0")" && pwd -P)
# shellcheck source=deploy/lib.sh
. "$deploy/lib.sh"
cd "$deploy/.."
git=(git)
[ -f "$key" ] && [ -f "$key.pub" ] || { echo "no release key $key (and $key.pub): docs/runbook.md, Signed releases" >&2; exit 1; }
git fetch -q --no-tags origin '+refs/heads/main:refs/remotes/origin/main' '+refs/tags/release/*:refs/hex703/release/*'
sha=$(git rev-parse origin/main)
repo=$(git remote get-url origin | sed -E 's#^(git@[^:]+:|ssh://[^/]+/|https?://[^/]+/)##; s#\.git$##')
bad=$(gh api --paginate "repos/$repo/commits/$sha/check-runs" \
  --jq '.check_runs[] | select(.conclusion != "success" and .conclusion != "skipped") | .name')
ran=$(gh api "repos/$repo/commits/$sha/check-runs" --jq '.total_count')
[ -z "$bad" ] && [ "$ran" -gt 0 ] || { echo "main ($sha) is not green: ${bad:-no checks ran}" >&2; exit 1; }

# What is new since the last release this key signed: anybody who can push may make other tags.
signers=$(mktemp)
trap 'rm -f "$signers"' EXIT
echo "hex703-release namespaces=\"git\" $(cut -d' ' -f1,2 "$key.pub")" >"$signers"
last="" from=""
names=$(release_names)
for name in $names; do
  from=$(signed_commit "$signers" "$name" 2>/dev/null) && git merge-base --is-ancestor "$from" "$sha" && last=$name && break
done
shown() { git --no-pager "$@" | cat -v; } # cat -v: nothing in it can move the cursor
if [ -n "$last" ]; then
  echo "Since release $last:"
  shown log --no-color --format='%h %an %s' "$from..$sha"
  shown diff --no-color --stat "$from" "$sha" -- deploy .github
  echo "Read the changes: git diff $from $sha"
else
  echo "No earlier release by this key is on GitHub (the first one, or its tags were removed). Everything:"
  shown log --no-color --format='%h %an %s' "$sha"
  shown ls-tree -r --name-only "$sha" -- deploy .github
fi
echo "The names are what each author wrote."
read -rp "The server will run $sha as root. Type yes to sign it: " answer
[ "$answer" = yes ] || { echo "nothing was signed" >&2; exit 1; }
day=$(date -u +%Y.%m.%d) name=$day n=1
while git rev-parse -q --verify "refs/hex703/release/$name" >/dev/null || git rev-parse -q --verify "refs/tags/release/$name" >/dev/null; do
  n=$((n + 1)) name=$day.$n
done
git -c gpg.format=ssh -c user.signingkey="$key" tag -s "release/$name" -m "HEX703 release $name" "$sha"
git push -q --no-follow-tags origin "refs/tags/release/$name" || { git tag -d "release/$name" >/dev/null; echo "the tag was not pushed" >&2; exit 1; }
echo "release $name: $sha, signed with $key. Settings > Upgrade offers it after a check."
