"""The Guide tab (#118): the setup steps the page cannot or must not do (they need the server's
shell, OpenCTI's admin screens or a secret typed by hand), in order for a new machine, each
with its commands and, where it can be read safely, whether it is done.

Texts are locale keys (settings.guide.<step>.title / .body); commands are shell, shown as
they are. Statuses are read with the signed-in user's own token, so a user without the right
sees "cannot check" instead of a guess.
"""

from service_alerting.channels import ChannelError
from service_settings import opencti, setup

COMPOSE = "sudo docker compose -f deploy/docker-compose.yml"
OFFICIAL = "mitre kev epss cve otx virustotal ransomware datasets"
STREAM = "hex703 alerting"  # the name services/alerting looks for (stream.py)

# (step, commands); the step's texts are settings.guide.<step>.title and .body
STEPS = (
    ("machine", (
        "sudo apt install -y docker.io docker-compose-v2 jq",
        "sysctl vm.max_map_count   # 262144 or more",
        "echo 'vm.max_map_count=262144' | sudo tee /etc/sysctl.d/99-elasticsearch.conf"
        " && sudo sysctl --system",
    )),
    ("first", (
        "cp deploy/.env.example deploy/.env",
        'sed -i "s/^HEX_UID=.*/HEX_UID=$(id -u)/" deploy/.env',
        "deploy/init-secrets.sh",
        f"{COMPOSE} up -d --wait --wait-timeout 600",
        "grep APP__ADMIN__PASSWORD deploy/secrets/opencti.env",
    )),
    ("env", (
        "nano deploy/.env   # COMPOSE_PROFILES, sizing, first-import limits",
        "diff <(grep -o '^[A-Z_]*=' deploy/.env.example | sort)"
        " <(grep -o '^[A-Z_]*=' deploy/.env | sort)",
        f"{COMPOSE} up -d",
    )),
    ("users", (
        f"for c in {OFFICIAL}; do deploy/connector-user.sh --official $c; done",
        "deploy/connector-user.sh --confidence 100 nvd-kev exploit-public",
        "deploy/connector-user.sh --confidence 100 report-links",
        "deploy/connector-user.sh alerting hex-alert sev:critical sev:high sev:medium",
        "deploy/connector-user.sh monitor hex-alert sev:critical sev:high",
        "deploy/connector-user.sh telegram telegram asset-match",
        "deploy/connector-user.sh reporting && mkdir -p reports",
    )),
    ("keys", (
        "(umask 077; nano deploy/secrets/cve.env)   # CVE_API_KEY=...",
        "(umask 077; nano deploy/secrets/otx.env)   # ALIENVAULT_API_KEY=...",
        "(umask 077; nano deploy/secrets/virustotal.env)   # VIRUSTOTAL_TOKEN=...",
        "(umask 077; sed -n 's/^CVE_API_KEY=//p' deploy/secrets/cve.env"
        " > deploy/secrets/nvd_api_key)",
    )),
    ("telegram", (
        "printf 'CHANGE_ME' > deploy/secrets/telegram_api_hash"
        " && chmod 600 deploy/secrets/telegram_api_hash",
        "nano deploy/secrets/telegram_api_hash   # the hash replaces CHANGE_ME",
        "TELEGRAM_API_ID=<id> TELEGRAM_API_HASH_FILE=deploy/secrets/telegram_api_hash"
        " TELEGRAM_SESSION_FILE=deploy/secrets/telegram_session"
        " uv run python -m connector_telegram.login",
    )),
    ("stream", ()),
    ("alerts", (
        "install -m 600 /dev/null deploy/secrets/telegram_alerting_bot_token",
        "cp deploy/alert-channels.env.example deploy/alerts/alert-channels.env",
    )),
    ("monitor", (
        "nano deploy/.env   # MONITOR_CHANNELS=owner, add monitor to COMPOSE_PROFILES",
        f"{COMPOSE} up -d",
        f"{COMPOSE} logs monitor | grep HEALTH",
    )),
    ("bell", ()),
)  # fmt: skip

_CONNECTORS = "query GuideConnectors { connectors { name active built_in } }"
_STREAM = """query GuideStream($search: String) {
  streamCollections(first: 50, search: $search) { edges { node { name stream_live } } }
}"""


def connectors(api) -> tuple[str, str, dict]:
    """(good|bad|unknown, locale key, values). Built-ins (feeds, tasks) have no heartbeat."""
    try:
        nodes = opencti._q(api, _CONNECTORS)["connectors"]
    except opencti.OpenCTIError:  # the user may not see connectors
        return "unknown", "settings.guide.status.no_right", {}
    ours = [n for n in nodes if not n["built_in"]]
    down = sorted(n["name"] for n in ours if not n["active"])
    if not ours:
        return "bad", "settings.guide.status.connectors_none", {}
    if down:
        return "bad", "settings.guide.status.connectors_down", {"names": ", ".join(down)}
    return "good", "settings.guide.status.connectors_ok", {"n": len(ours)}


def stream(api) -> tuple[str, str, dict]:
    try:
        edges = opencti._q(api, _STREAM, {"search": STREAM})["streamCollections"]["edges"]
    except opencti.OpenCTIError:  # live streams are for admins
        return "unknown", "settings.guide.status.no_right", {}
    found = [e["node"] for e in edges if e["node"]["name"] == STREAM]
    if not found:
        return "bad", "settings.guide.status.stream_missing", {"name": STREAM}
    if not found[0]["stream_live"]:
        return "bad", "settings.guide.status.stream_stopped", {"name": STREAM}
    return "good", "settings.guide.status.stream_ok", {"name": STREAM}


def alerts(cfg: dict | None) -> tuple[str, str, dict]:
    """Channels set and a bot token present: read from the files the Setup tab edits."""
    if not cfg:
        return "unknown", "settings.guide.status.no_setup", {}
    try:
        current = setup.configured(cfg["channels"])
    except ChannelError:
        return "bad", "settings.guide.status.channels_broken", {}
    n = len(current)
    if not any("telegram:" in d for d in current.values()):  # no bot needed without Telegram
        return ("good" if n else "bad"), "settings.guide.status.alerts", {"n": n}
    if not setup.bot_is_set(cfg["bot"]):
        return "bad", "settings.guide.status.alerts_no_bot", {"n": n}
    return "good", "settings.guide.status.alerts_bot", {"n": n}


def monitor(state: dict | None, now: float, stale_checks: int) -> tuple[str, str, dict]:
    """The monitor writes its state after each check (#116): recent means it runs."""
    if not state:
        return "bad", "settings.guide.status.monitor_none", {}
    if stale(state, now, stale_checks):
        return "bad", "settings.guide.status.monitor_stale", {}
    return "good", "settings.guide.status.monitor_ok", {}


def stale(state: dict, now: float, checks: int) -> bool:
    """No check for `checks` intervals: the monitor may have stopped (Health tab too)."""
    return now - (state.get("checked") or 0) > checks * (state.get("interval") or 60)
