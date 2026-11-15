#!/usr/bin/env bash
# Fail if Arabic script appears in tracked files outside locales/ (AGENTS.md rule 6).
set -euo pipefail
# Arabic, Arabic Supplement, Arabic Extended-A, Presentation Forms-A and -B
pattern='[\x{0600}-\x{06FF}\x{0750}-\x{077F}\x{08A0}-\x{08FF}\x{FB50}-\x{FDFF}\x{FE70}-\x{FEFF}]'
if git grep -nP "$pattern" -- . ':!locales/'; then
  echo "Arabic script found outside locales/ - move user-facing text to locales/*.json" >&2
  exit 1
fi
