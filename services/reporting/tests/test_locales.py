import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_every_report_string_has_an_english_text():
    src = "".join(p.read_text() for p in (ROOT / "services/reporting/src").rglob("*.py"))
    used = set(re.findall(r'"(report\.[a-z0-9_.]+|app\.name)"', src))
    en = json.loads((ROOT / "locales/en.json").read_text())
    assert used and used <= en.keys(), sorted(used - en.keys())
