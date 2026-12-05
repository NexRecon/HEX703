#!/usr/bin/env bash
# Fail unless every pycti pin equals OPENCTI_VERSION (deploy/.env.example, D12).
# uv.lock follows the pins: CI's `uv sync --locked` fails when it does not.
# usage: .github/scripts/pycti-version.sh [root]
set -euo pipefail
cd "${1:-$(dirname "$0")/../..}"
version=$(sed -n 's/^OPENCTI_VERSION=//p' deploy/.env.example)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "no OPENCTI_VERSION in deploy/.env.example" >&2; exit 2; }
# either quote, any case (PyPI names ignore case); worktrees and venvs are not this checkout (#249)
pins=$(grep -rnoiE "[\"']pycti\b[^\"']*[\"']" --include=pyproject.toml --exclude-dir=.venv --exclude-dir=.claude .) ||
  { echo "no pycti pin found in any pyproject.toml" >&2; exit 2; }
if wrong=$(grep -viE ":[\"']pycti==${version//./\\.}[\"']$" <<<"$pins"); then
  printf 'not pycti==%s (OPENCTI_VERSION):\n%s\n' "$version" "$wrong" >&2
  exit 1
fi
echo "pycti pins equal OPENCTI_VERSION $version"
