#!/usr/bin/env bash
# image-digests.sh: a new version with a new digest passes; a new version with the old digest,
# or an image without a digest, fails; OpenCTI's and our own images, and test scripts, are not checked.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
A=$(printf 'a%.0s' {1..64}) B=$(printf 'b%.0s' {1..64}) C=$(printf 'c%.0s' {1..64})
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.org GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.org
git init -q -b main "$t"
mkdir -p "$t/deploy" "$t/services/x"
write() { # write <redis version@digest> <python base> <busybox in a script> [test script line]
  printf 'services:\n  redis:\n    image: redis:%s # a note\n  opencti:\n    image: opencti/platform:${OPENCTI_VERSION:?}\n  ours:\n    image: hex703/x:${OPENCTI_VERSION:?}\n' "$1" >"$t/deploy/docker-compose.yml"
  printf 'FROM debian:13@sha256:%s AS fonts\nFROM python:%s\n' "$C" "$2" >"$t/services/x/Dockerfile"
  printf 'docker run --rm busybox:%s true\n' "$3" >"$t/deploy/backup.sh"
  printf 'docker run --rm %s true\n' "${4:-busybox:1.0}" >"$t/deploy/test-backup.sh"
}
write "8.10.3@sha256:$A" "3.12.16@sha256:$A" "1.37.0@sha256:$A"
git -C "$t" add -A && git -C "$t" commit -q -m base
check() { # check <expected exit> <what>
  local rc=0
  (cd "$t" && "$here/image-digests.sh" main) >/dev/null 2>&1 || rc=$?
  [ "$rc" -eq "$1" ] || { echo "FAIL: $2: exit $rc, expected $1" >&2; exit 1; }
}
check 0 "nothing changed"
write "8.10.4@sha256:$B" "3.12.16@sha256:$A" "1.37.0@sha256:$A"
check 0 "a new version with a new digest"
write "8.10.4@sha256:$A" "3.12.16@sha256:$A" "1.37.0@sha256:$A"
check 1 "a new version that keeps the old digest (compose)"
write "8.10.3@sha256:$A" "3.12.17@sha256:$A" "1.37.0@sha256:$A"
check 1 "a new version that keeps the old digest (Dockerfile)"
write "8.10.3@sha256:$A" "3.12.16@sha256:$A" "1.38.0@sha256:$A"
check 1 "a new version that keeps the old digest (a deploy script)"
write "8.10.3" "3.12.16@sha256:$A" "1.37.0@sha256:$A"
check 1 "an image without a digest"
write "8.10.3@sha256:$A" "3.12.16@sha256:$B" "1.37.0@sha256:$A" "busybox:9.9"
check 0 "a rebuild under the same version, and an unpinned image in a test script"
(cd "$t" && "$here/image-digests.sh" nonexistent-ref) >/dev/null 2>&1 && { echo "FAIL: an unknown base ref passed" >&2; exit 1; }
echo "image-digests: ok"
