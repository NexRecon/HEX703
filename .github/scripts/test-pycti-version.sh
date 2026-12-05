#!/usr/bin/env bash
# pycti-version.sh: equal pins pass; a different, loose or missing pin fails.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
mkdir -p "$t/deploy" "$t/a" "$t/b"
echo OPENCTI_VERSION=7.1.0 >"$t/deploy/.env.example"
echo 'dependencies = ["hex-common", "pycti==7.1.0", "stix2==3.0.2"]' >"$t/a/pyproject.toml"
check() { # <expected exit> <the other file's dependency>
  echo "dependencies = [\"$2\"]" >"$t/b/pyproject.toml"
  local rc=0
  "$here/pycti-version.sh" "$t" >/dev/null 2>&1 || rc=$?
  [ "$rc" -eq "$1" ] || { echo "FAIL: '$2': exit $rc, expected $1" >&2; exit 1; }
}
check 0 pycti==7.1.0
check 0 pytest==9.2.0
check 1 pycti==7.0.0
check 1 pycti==7.1.01
check 1 "pycti>=7.1.0"
check 1 pycti
check 1 "PyCTI==7.0.0" # another spelling of the same package (#249)
echo "dependencies = ['pycti==7.0.0']" >"$t/b/pyproject.toml" # single quotes (#249)
rc=0 && "$here/pycti-version.sh" "$t" >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 1 ] || { echo "FAIL: single-quoted pin: exit $rc, expected 1" >&2; exit 1; }
echo "dependencies = ['pycti==7.1.0']" >"$t/b/pyproject.toml"
"$here/pycti-version.sh" "$t" >/dev/null 2>&1 || { echo "FAIL: a good single-quoted pin" >&2; exit 1; }
mkdir -p "$t/.claude/worktrees/x" && echo 'dependencies = ["pycti==6.0.0"]' >"$t/.claude/worktrees/x/pyproject.toml"
check 0 pycti==7.1.0 # a worktree is not this checkout (#249)
rm "$t/a/pyproject.toml"
check 2 pytest==9.2.0 # no pin left: nothing checked is not a pass
echo "pycti-version: ok"
