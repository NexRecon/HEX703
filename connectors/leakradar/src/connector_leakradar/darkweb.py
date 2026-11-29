"""On-demand dark web search from inside OpenCTI (#149): Enrichment > LeakRadar dark web on a
Domain-Name, Email-Addr, Text or Organization searches LeakRadar's dark web index for its value
and sends back one Report on that entity. Free (a search unlocks nothing). Never for an entity
marked TLP:RED, TLP:AMBER+STRICT or PAP:RED. Setup: README.

uv run python -m connector_leakradar.darkweb
"""

import logging
from datetime import UTC, datetime

import pycti

from connector_leakradar import stix
from connector_leakradar.client import LeakRadarClient
from hex_common import settings

log = logging.getLogger("connector_leakradar.darkweb")
SCOPE = "Domain-Name,Email-Addr,Text,Organization"


def value_of(entity: dict) -> str:
    """What to search for: an observable's value, an organization's name."""
    return str(entity.get("observable_value") or entity.get("name") or "").strip()


NOT_SHARED = {"TLP:RED", "TLP:AMBER+STRICT", "PAP:RED"}  # markings that forbid sending outside


def not_shared(entity: dict) -> str:
    """The marking that keeps this entity's value from LeakRadar, or ""."""
    found = {m.get("definition") for m in entity.get("objectMarking") or ()}
    return min(found & NOT_SHARED, default="")


def handle(data: dict, client, send, reveal: str, limit: int, now: datetime) -> str:
    """One click: -> the status OpenCTI shows. TLP:RED never leaves for LeakRadar."""
    entity = data["enrichment_entity"]
    value = value_of(entity)
    if marking := not_shared(entity):
        return f"{marking}: not sent to LeakRadar"
    if not 2 <= len(value) <= 254:
        return "Nothing to search for"
    found = client.dark_web_search(value, limit)
    if not found.get("items"):
        return f"No dark web posts mention {value}"
    report = stix.search_report(value, entity["standard_id"], found, reveal,
                                now.strftime("%Y-%m-%d"))  # fmt: skip
    send(stix.bundle([report]))
    return f"{len(found['items'])} of {found.get('total')} dark web posts sent as a report"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    client = LeakRadarClient(settings.secret("LEAKRADAR_TOKEN"))
    helper = pycti.OpenCTIConnectorHelper(
        {
            # no token here: pycti reads OPENCTI_TOKEN (secrets/connector_leakradar-darkweb.env),
            # as for the official connectors: registering needs OpenCTI's Connectors group (#69)
            "opencti": {"url": settings.get("OPENCTI_URL", "http://127.0.0.1:8080")},
            "connector": {
                "id": settings.get("CONNECTOR_ID"),
                "type": "INTERNAL_ENRICHMENT",
                "name": "LeakRadar dark web",
                "scope": SCOPE,
                "auto": False,
                "log_level": "error",
            },
        }
    )
    reveal = settings.get("LEAKRADAR_REVEAL_URL", "")
    limit = min(settings.get_int("LEAKRADAR_DARKWEB_MAX", 25), 100)  # LeakRadar's page maximum

    def send(bundle_json: str) -> None:
        helper.send_stix2_bundle(bundle_json, update=True)

    helper.listen(lambda data: handle(data, client, send, reveal, limit, datetime.now(UTC)))


if __name__ == "__main__":
    main()
