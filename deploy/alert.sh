#!/usr/bin/env bash
# Sends one short Telegram message when a HEX703 systemd unit fails (OnFailure=, see
# deploy/systemd/hex703-alert@.service and docs/runbook.md, Alerts). The message holds only
# the unit name and time, never logs or data. usage: alert.sh <unit> | alert.sh --test
# Bot token: deploy/secrets/telegram_alert_token (raw value); chat: TELEGRAM_ALERT_CHAT_ID in .env.
set -euo pipefail
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
# shellcheck source=deploy/lib.sh
. "$(dirname "$0")/lib.sh"

[ $# -eq 1 ] || { echo "usage: $0 <unit> | --test" >&2; exit 2; }
if [ "$1" = --test ]; then
  text="HEX703 alert test: failure alerts reach this chat."
else
  text="HEX703: $1 failed at $(date '+%Y-%m-%d %H:%M %Z'). The stack may be down. On the server: journalctl -u $1 -n 50"
fi

chat=$(conf TELEGRAM_ALERT_CHAT_ID "")
[[ $chat =~ ^-?[0-9]+$ ]] || { echo "TELEGRAM_ALERT_CHAT_ID in deploy/.env is not set to a chat id: no alert sent" >&2; exit 1; }
f="$deploy/secrets/telegram_alert_token"
token=$(cat "$f" 2>/dev/null) || { echo "cannot read $f: no alert sent" >&2; exit 1; }
token=${token//[[:space:]]/}
[[ -n $token && $token != CHANGE_ME* ]] || { echo "$f is empty or a placeholder: no alert sent" >&2; exit 1; }

# The URL (it holds the token) goes to curl on stdin, never on the command line.
printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$token" |
  curl -K - -fsS -o /dev/null --max-time 30 --retry 3 \
    --data-urlencode "chat_id=$chat" --data-urlencode "text=$text" ||
  { echo "Telegram did not accept the alert" >&2; exit 1; }
echo "alert sent"
