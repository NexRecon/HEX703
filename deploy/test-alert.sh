#!/usr/bin/env bash
# Tests for alert.sh with a stub curl (no network): refuses a missing chat id or token,
# keeps the token off the command line, sends the unit name, reports a refused send.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
mkdir -p "$d/deploy/secrets" "$d/bin"
cp "$here/alert.sh" "$here/lib.sh" "$d/deploy/"
cat >"$d/bin/curl" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$@" >"$STUB_DIR/args"; cat >"$STUB_DIR/stdin"; exit "${STUB_RC:-0}"
STUB
chmod +x "$d/bin/curl"
export PATH="$d/bin:$PATH" STUB_DIR="$d"
run() { "$d/deploy/alert.sh" "$@" >/dev/null 2>&1 && echo 0 || echo $?; }
token="123456:secret-Token_x"

echo "TELEGRAM_ALERT_CHAT_ID=" >"$d/deploy/.env"
printf '%s\n' "$token" >"$d/deploy/secrets/telegram_alert_token"
[ "$(run --test)" = 1 ] || fail "sent without a chat id"
echo "TELEGRAM_ALERT_CHAT_ID=-1001234 # group" >"$d/deploy/.env"
printf 'CHANGE_ME' >"$d/deploy/secrets/telegram_alert_token"
[ "$(run --test)" = 1 ] || fail "sent with a placeholder token"
rm "$d/deploy/secrets/telegram_alert_token"
[ "$(run --test)" = 1 ] || fail "sent without a token file"
[ ! -e "$d/args" ] || fail "curl ran although the alert was refused"

printf '%s\n' "$token" >"$d/deploy/secrets/telegram_alert_token"
[ "$(run hex703-backup.service)" = 0 ] || fail "a valid alert was not sent"
grep -qF -- "$token" "$d/args" && fail "token on curl's command line"
grep -qF "bot$token/sendMessage" "$d/stdin" || fail "token URL not passed on stdin"
grep -qx "chat_id=-1001234" "$d/args" || fail "chat id not sent"
grep -q "^text=HEX703: hex703-backup.service failed" "$d/args" || fail "unit name not in the message"
[ "$(STUB_RC=22 run --test)" = 1 ] || fail "a refused send was not reported"
echo "alert: all tests passed"
