# Shared by deploy/*.sh (sourced, not run). Needs $deploy set to the deploy/ folder.

# Read KEY from .env the way compose does: last one wins; inline " # comment", surrounding
# whitespace and one pair of quotes are dropped. Prints $2 when KEY is unset or empty.
conf() {
  local v
  v=$(grep -E "^[[:space:]]*$1=" "$deploy/.env" | tail -1 | cut -d= -f2-) || true
  v=${v%%[[:space:]]#*}
  v=$(sed -E "s/^[[:space:]]+|[[:space:]]+\$//g; s/^\"(.*)\"\$/\\1/; s/^'(.*)'\$/\\1/" <<<"$v")
  echo "${v:-$2}"
}
