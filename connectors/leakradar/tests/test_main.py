import json
import logging
from datetime import UTC, datetime

import pytest

import connector_leakradar.__main__ as app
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


def test_a_run_that_cannot_become_a_report_does_not_block_the_runs_after_it(monkeypatch, caplog):
    from connector_leakradar import __main__ as main

    real = main.stix.report

    def report(run, items, reveal):
        if run["id"] == 1:
            raise ValueError("bad data in run 1")
        return real(run, items, reveal)

    monkeypatch.setattr(main.stix, "report", report)
    client = FakeClient([run(1, "2026-11-04T10:00:00Z"), run(2, "2026-11-05T10:00:00Z"),
                         {"id": 3, "notification_value": "no sent_at"}])  # fmt: skip
    client.notification_runs = lambda sent_after: client.runs  # run 3 has no sent_at
    sent = []
    with caplog.at_level(logging.ERROR):
        count, since = poll(client, sent.append, "2026-11-01T00:00:00Z")
    assert count == 1 and since == "2026-11-05T10:00:00Z"  # moved past run 1
    assert "LeakRadar alert 2" in sent[0]
    assert "run 1 skipped: cannot build its report (ValueError)" in caplog.text


def test_an_outage_still_stops_the_pass_so_nothing_is_lost():
    import pytest

    from connector_leakradar.client import LeakRadarError

    client = FakeClient([run(1, "2026-11-04T10:00:00Z")])

    def down(run_id):
        raise LeakRadarError("LeakRadar GET /notification_runs/1/items failed after 3 tries")

    client.run_items = down
    with pytest.raises(LeakRadarError):
        poll(client, [].append, "2026-11-01T00:00:00Z")


@pytest.mark.parametrize("fails", [False, True])
def test_only_a_completed_pass_is_a_heartbeat(fails, tmp_path, monkeypatch):
    secret = tmp_path / "secret"
    secret.write_text("x")
    for name in ("LEAKRADAR_TOKEN_FILE", "OPENCTI_TOKEN_FILE"):
        monkeypatch.setenv(name, str(secret))
    monkeypatch.setenv("LEAKRADAR_STATE_FILE", str(tmp_path / "s.json"))
    client = FakeClient([])
    if fails:
        client.notifications = None  # calling it raises
    monkeypatch.setattr(app, "LeakRadarClient", lambda token: client)
    monkeypatch.setattr(app.pycti, "OpenCTIApiClient", lambda *a, **k: None)

    class Stop(Exception):
        pass

    def sleep(_):
        raise Stop

    done = []
    monkeypatch.setattr(app.heartbeat, "beat", done.append)
    started = []
    monkeypatch.setattr(app.heartbeat, "start", started.append)
    monkeypatch.setattr(app.time, "sleep", sleep)
    with pytest.raises(Stop):
        app.main()
    assert done == ([] if fails else [3600])
    assert started == [3600]
