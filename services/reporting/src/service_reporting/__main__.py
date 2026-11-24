"""Make a PDF report from OpenCTI data (#18). Setup: README.md.

uv run python -m service_reporting vulnerabilities
uv run python -m service_reporting vulnerabilities-detail
uv run python -m service_reporting asset example.com
"""

import argparse
import logging
import re
from datetime import UTC, datetime
from pathlib import Path

import pycti

from hex_common import settings
from service_reporting import reports


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("api", "worker"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    p = argparse.ArgumentParser(prog="service_reporting")
    p.add_argument("kind", choices=["vulnerabilities", "vulnerabilities-detail", "asset"])
    p.add_argument("term", nargs="?", help="the watchlist term, for an asset report")
    p.add_argument("--lang", default=settings.get("REPORT_LANG", "en"), choices=["en", "ar"])
    args = p.parse_args(argv)
    if args.kind == "asset" and not args.term:
        p.error("an asset report needs a term, e.g. example.com")
    api = pycti.OpenCTIApiClient(
        settings.get("OPENCTI_URL", "http://127.0.0.1:8080"),
        settings.secret("OPENCTI_TOKEN"),
        log_level="error",
    )
    if args.kind == "vulnerabilities":
        report = reports.vulnerabilities(api, args.lang, settings.get_int("REPORT_TOP", 25))
        name = "vulnerabilities"
    elif args.kind == "vulnerabilities-detail":
        top = settings.get_int("REPORT_DETAIL_TOP", 10)
        report = reports.vulnerabilities(api, args.lang, top, detail=True)
        name = "vulnerabilities-detail"
    else:
        report = reports.asset(api, args.term, args.lang, settings.get_int("REPORT_DAYS", 30))
        name = "asset-" + (re.sub(r"[^\w.-]+", "_", args.term)[:60] or "term")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = Path(settings.get("REPORT_DIR", "reports")) / f"{name}-{args.lang}-{stamp}.pdf"
    logging.info("report written: %s", report.save(out))


if __name__ == "__main__":
    main()
