#!/usr/bin/env bash
# Fail if Arabic script appears in tracked files outside locales/ (AGENTS.md rule 6).
set -euo pipefail
# Arabic, Arabic Supplement, Arabic Extended-A, Presentation Forms-A and -B (without U+FEFF, the BOM)
pattern='[\x{0600}-\x{06FF}\x{0750}-\x{077F}\x{08A0}-\x{08FF}\x{FB50}-\x{FDFF}\x{FE70}-\x{FEFC}]'
rc=0 # PCRE needs a UTF-8 locale for \x{...}; force it so the runner locale cannot matter
LC_ALL=C.UTF-8 git grep -nP "$pattern" -- . ':!locales/' || rc=$?
if [ "$rc" -eq 0 ]; then
  echo "Arabic script found outside locales/ - move user-facing text to locales/*.json" >&2
  exit 1
elif [ "$rc" -ne 1 ]; then
  echo "git grep failed (exit $rc); the guard could not run" >&2
  exit "$rc"
fi
unused_variable=1
