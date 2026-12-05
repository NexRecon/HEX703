#!/usr/bin/env bash
# Image references are `name:version@sha256:digest` (#249) and Docker runs the digest, not the
# version. Fail when (1) an image has no digest, or (2) its version changed against <base ref> but
# its digest did not: the file would name a new version while the old build keeps running (#317).
# OpenCTI's images (tag ${OPENCTI_VERSION}, changed by the one-click update) and ours (hex703/)
# carry no digest. Run from anywhere in the repo.
# usage: .github/scripts/image-digests.sh [base ref, default origin/main]
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
base=${1:-origin/main}
git rev-parse --verify -q "$base^{commit}" >/dev/null || { echo "cannot read $base" >&2; exit 2; } # nothing compared is no pass

files() { # the files that name images, at <ref> (or the working tree when empty)
  if [ -n "$1" ]; then
    git ls-tree -r --name-only "$1" -- deploy services connectors
  else
    git ls-files deploy services connectors
  fi | grep -E '^(deploy/docker-compose\.yml|deploy/[^/]+\.sh|(services|connectors)/[^/]+/Dockerfile)$' |
    grep -v '^deploy/test-' || true
}
show() { if [ -n "$1" ]; then git show "$1:$2"; else cat "$2"; fi; }
refs() { # "<file> <name> <version> <digest or ->" for each image reference at <ref>
  local f
  for f in $(files "$1"); do
    show "$1" "$f" | {
      case $f in
        *docker-compose.yml) sed -nE 's/^[[:space:]]*image:[[:space:]]*([^[:space:]#]+).*/\1/p' ;;
        *Dockerfile) sed -nE 's/^FROM[[:space:]]+([^[:space:]]+).*/\1/p' ;;
        *) grep -oE '[a-z0-9.-]+(/[a-z0-9._-]+)*:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}' || true ;;
      esac
    } | while read -r ref; do
      case $ref in *'${'* | hex703/*) continue ;; esac
      local image=${ref%%@*} digest=-
      [ "$image" = "$ref" ] || digest=${ref#*@}
      echo "$f ${image%:*} ${image##*:} $digest"
    done
  done
}

now=$(refs "")
was=$(refs "$base" 2>/dev/null) || { echo "cannot read $base" >&2; exit 2; }
failed=0
while read -r f name version digest; do
  [ -n "$f" ] || continue
  if [ "$digest" = - ]; then
    echo "FAIL: $f: $name:$version has no digest (name:version@sha256:...)" >&2
    failed=1
  elif awk -v n="$name" -v v="$version" -v d="$digest" '$2 == n && $4 == d && $3 != v {found = 1} END {exit !found}' <<<"$was"; then
    echo "FAIL: $f: $name is now $version but keeps the digest of an older version; take the new one (CONTRIBUTING)" >&2
    failed=1
  fi
done <<<"$now"
[ "$failed" = 1 ] || echo "image digests: ok ($(grep -c . <<<"$now") references)"
exit "$failed"
