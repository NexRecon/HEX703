#!/usr/bin/env bash
# Set an issue's status on the HEX703 project board (adds it to the board if missing).
# usage: .github/scripts/board.sh <issue-number> "Todo|In progress|Done|Skipped"
set -euo pipefail
[ $# -eq 2 ] || { echo "usage: $0 <issue-number> \"Todo|In progress|Done|Skipped\"" >&2; exit 2; }
issue=$1 status=$2 owner=HEX-TEAM703 project=1 repo=HEX-TEAM703/HEX703

item=$(gh project item-list "$project" --owner "$owner" --format json --limit 1000 \
  --jq ".items[] | select(.content.number == $issue) | .id")
[ -n "$item" ] || item=$(gh project item-add "$project" --owner "$owner" \
  --url "https://github.com/$repo/issues/$issue" --format json --jq .id)
pid=$(gh project view "$project" --owner "$owner" --format json --jq .id)
read -r fid opt < <(gh project field-list "$project" --owner "$owner" --format json --jq \
  ".fields[] | select(.name == \"Status\") | \"\(.id) \([.options[] | select(.name == \"$status\") | .id][0] // \"\")\"")
[ -n "${opt:-}" ] || { echo "unknown status: $status" >&2; exit 2; }
gh project item-edit --id "$item" --project-id "$pid" --field-id "$fid" --single-select-option-id "$opt" >/dev/null
echo "#$issue -> $status"
