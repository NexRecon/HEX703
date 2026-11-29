import json
import logging
from datetime import UTC, datetime

from connector_leakradar.__main__ import load_since, poll, warn_auto_unlock

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


class FakeClient:
    def __init__(self, runs, monitors=()):
        self.runs, self.monitors, self.asked = runs, list(monitors), []

    def notifications(self):
        return self.monitors

    def notification_runs(self, sent_after):
        self.asked.append(sent_after)
        return [r for r in self.runs if r["sent_at"] >= sent_after]

    def run_items(self, run_id):
        return [{"item_type": "raw", "entry_path": f"run{run_id}.txt", "seq": 1}]


def run(n, sent_at):
    return {"id": n, "sent_at": sent_at, "notification_value": "corp.example"}


def test_first_run_looks_back_the_set_days(tmp_path):
    assert load_since(tmp_path / "none.json", 60, NOW) == "2026-09-30T12:00:00Z"
    (tmp_path / "s.json").write_text(json.dumps({"since": "2026-11-05T00:00:00Z"}))
    assert load_since(tmp_path / "s.json", 60, NOW) == "2026-11-05T00:00:00Z"
    (tmp_path / "bad.json").write_text("{")
    assert load_since(tmp_path / "bad.json", 1, NOW) == "2026-11-28T12:00:00Z"


def test_poll_sends_each_run_oldest_first_and_moves_since():
    client = FakeClient([run(2, "2026-11-05T10:00:00Z"), run(1, "2026-11-04T10:00:00Z")])
    sent = []
    count, since = poll(client, sent.append, "2026-11-01T00:00:00Z")
    assert count == 2 and since == "2026-11-05T10:00:00Z"
    assert ["LeakRadar alert 1" in s for s in sent] == [True, False]
    assert client.asked == ["2026-11-01T00:00:00Z"]


def test_poll_passes_the_reveal_page_to_each_report():
    client = FakeClient([run(1, "2026-11-04T10:00:00Z")])
    client.run_items = lambda run_id: [{"item_type": "dark_web", "id": "p9", "title": "t"}]
    sent = []
    poll(client, sent.append, "2026-11-01T00:00:00Z", "http://r/post")
    assert "http://r/post?id=p9" in sent[0]


def test_poll_with_nothing_new_keeps_since():
    assert poll(FakeClient([]), [].append, "2026-11-05T00:00:00Z") == (0, "2026-11-05T00:00:00Z")


def test_auto_unlock_monitor_is_warned_about(caplog):
    client = FakeClient([], [{"id": 3, "auto_unlock": True, "max_points": 50}, {"id": 4}])
    with caplog.at_level(logging.WARNING):
        warn_auto_unlock(client)
    assert "monitor 3 has auto_unlock on" in caplog.text and "monitor 4" not in caplog.text
