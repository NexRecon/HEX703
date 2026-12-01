#!/usr/bin/env bash
# Make a signed HEX703 release, the only thing the one-click update installs (#228). Run on the PC
# that holds the release key, never on the server (docs/runbook.md, Signed releases):
#   deploy/release.sh [private-key-file]      default: ~/.ssh/hex703_release
# It tags origin/main as release/<today> (.2, .3 ... for another one that day) and pushes the tag,
# only when every CI check of that commit passed. ssh-keygen asks for the key's passphrase.
set -euo pipefail
key=${1:-$HOME/.ssh/hex703_release}
cd "$(dirname "$0")/.."
[ -f "$key" ] || { echo "no release key $key: docs/runbook.md, Signed releases" >&2; exit 1; }
git fetch -q --no-tags origin '+refs/heads/main:refs/remotes/origin/main' '+refs/tags/release/*:refs/hex703/release/*'
sha=$(git rev-parse origin/main)
bad=$(gh api --paginate "repos/{owner}/{repo}/commits/$sha/check-runs" \
  --jq '.check_runs[] | select(.conclusion != "success" and .conclusion != "skipped") | .name')
ran=$(gh api "repos/{owner}/{repo}/commits/$sha/check-runs" --jq '.total_count')
[ -z "$bad" ] && [ "$ran" -gt 0 ] || { echo "main ($sha) is not green: ${bad:-no checks ran}" >&2; exit 1; }
day=$(date -u +%Y.%m.%d) name=$day n=1
while git rev-parse -q --verify "refs/hex703/release/$name" >/dev/null || git rev-parse -q --verify "refs/tags/release/$name" >/dev/null; do
  n=$((n + 1)) name=$day.$n
done
git -c gpg.format=ssh -c user.signingkey="$key" tag -s "release/$name" -m "HEX703 release $name" "$sha"
git push -q origin "refs/tags/release/$name" || { git tag -d "release/$name" >/dev/null; echo "the tag was not pushed" >&2; exit 1; }
echo "release $name: $sha, signed with $key. Settings > Upgrade offers it after a check."
