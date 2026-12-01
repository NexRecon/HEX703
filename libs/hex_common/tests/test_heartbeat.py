import json
import os
import subprocess
import sys

import pytest

from hex_common import heartbeat

DAY = 86400.0


@pytest.fixture
def clock(tmp_path, monkeypatch):
    """The file's path, with time.time() under the test's control."""
    path = tmp_path / "heartbeat.json"
    monkeypatch.setenv("HEARTBEAT_FILE", str(path))
    now = [1_000_000.0]
    monkeypatch.setattr(heartbeat.time, "time", lambda: now[0])
    return path, now


def test_one_missed_pass_is_not_overdue_the_second_is(clock):
    _, now = clock
    heartbeat.beat(300)
    now[0] += 2 * 300 + heartbeat.GRACE
    assert heartbeat.overdue() == ""
    now[0] += 1
    assert "last completed pass 1970-01-12" in heartbeat.overdue()
    heartbeat.beat(300)
    assert heartbeat.overdue() == ""


def test_a_first_pass_that_never_completes_is_overdue(clock):
    _, now = clock
    heartbeat.start(300)
    assert heartbeat.overdue() == ""
    now[0] += 2 * 300 + heartbeat.GRACE + 1
    assert heartbeat.overdue() == "overdue: last completed pass -"


def test_daily_restarts_do_not_hide_a_daily_pass_that_always_fails(clock):
    path, now = clock
    heartbeat.beat(DAY)
    seen = []
    for _ in range(4):
        now[0] += DAY
        heartbeat.start(DAY)  # the nightly backup restarts it; its pass then fails
        assert heartbeat.overdue() == ""  # time for one pass first
        now[0] += heartbeat.GRACE + 1
        seen.append(heartbeat.overdue() != "")
    assert json.loads(path.read_text())["last"] == 1_000_000.0  # kept for the message
    assert seen == [False, True, True, True]  # the second missed pass, and it stays


def test_a_start_does_not_keep_a_due_time_far_ahead(clock):
    path, now = clock
    path.write_text(json.dumps({"last": now[0], "due": now[0] + 100 * DAY}))
    heartbeat.start(300)
    assert json.loads(path.read_text())["due"] == now[0] + 600 + heartbeat.GRACE


def test_a_broken_file_fails_the_check_and_the_next_start_replaces_it(clock):
    path, _ = clock
    for broken in ("", "{", "[]", '{"last": null}', '{"last": null, "due": null}'):
        path.write_text(broken)
        assert "not readable" in heartbeat.overdue()
    heartbeat.start(60)
    assert heartbeat.overdue() == ""


def test_without_a_file_nothing_is_kept_and_nothing_fails(tmp_path, monkeypatch):
    monkeypatch.delenv("HEARTBEAT_FILE", raising=False)
    heartbeat.start(60)
    heartbeat.beat(60)
    assert heartbeat.overdue() == ""
    monkeypatch.setenv("HEARTBEAT_FILE", str(tmp_path / "never-written.json"))
    assert heartbeat.overdue() == ""  # the same image, another command


def test_a_file_that_cannot_be_written_does_not_stop_the_add_on(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("HEARTBEAT_FILE", str(tmp_path / "missing" / "h.json"))
    heartbeat.beat(60)
    assert "heartbeat not written" in caplog.text


@pytest.mark.parametrize(("due", "code"), [(4e9, 0), (1.0, 1)])
def test_the_health_check_command(tmp_path, due, code):
    path = tmp_path / "h.json"
    path.write_text(json.dumps({"last": 1.0, "due": due}))
    done = subprocess.run([sys.executable, "-m", "hex_common.heartbeat"],
                          env=os.environ | {"HEARTBEAT_FILE": str(path)})  # fmt: skip
    assert done.returncode == code
