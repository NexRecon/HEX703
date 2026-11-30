import json
from datetime import UTC, datetime

import pytest

from service_settings import unlock
from service_settings.rules import FormError

KEY = "lr_test_key_not_real_0123456789abcdef"
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


class LeakRadar:
    """Stands in for requests: points go down by the number unlocked; every call is recorded."""

    def __init__(self, points=100, unlockable=3):
        self.points, self.unlockable, self.calls = points, unlockable, []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw.get("json")))
        if url.endswith("/profile"):
            body = {"subscription_points": self.points, "extra_points": 0}
        elif "/unlock" in url:
            n = min(int(url.rsplit("max=", 1)[1]), self.unlockable)
            self.points -= n
            body = [{"id": str(i), "username": f"u{i}@corp.example", "password": "pw",
                     "unlocked": True} for i in range(n)]  # fmt: skip
        elif "light=false" in url:
            body = {"employees_compromised": 5, "customers_compromised": 2,
                    "third_parties_compromised": 0}  # fmt: skip
        else:
            body = {"items": [{"username_masked": "u***@corp.example"}], "total": 5,
                    "total_unlocked": 2}  # fmt: skip

        class R:
            status_code = 200

            def json(_):
                return body

        return R()

    def spent(self):
        return [c for c in self.calls if "/unlock" in c[1]]


def test_targets_are_a_domain_or_one_login():
    assert unlock.target_kind("Corp.Example") == "domain"
    assert unlock.target_kind("ceo@corp.example") == "email"
    assert unlock.target_kind("jdoe") == "email"
    for bad in ["", "a b", "x" * 300]:
        with pytest.raises(FormError):
            unlock.target_kind(bad)


def test_searching_never_unlocks():
    lr = LeakRadar()
    assert unlock.counts(KEY, "corp.example", session=lr) == {
        "employees": 5, "customers": 2, "third_parties": 0}  # fmt: skip
    found = unlock.logins(KEY, "corp.example", "employees", session=lr)
    assert unlock.locked(found) == 3
    unlock.logins(KEY, "ceo@corp.example", "", session=lr)
    assert lr.spent() == [] and not any("auto_unlock" in c[1] for c in lr.calls)
    assert lr.calls[1][1].endswith("/search/domain/corp.example/employees?page=1&page_size=25")
    assert lr.calls[2][2] == {"email": "ceo@corp.example"}


def test_no_spend_while_the_cap_is_zero(tmp_path):
    lr = LeakRadar()
    with pytest.raises(FormError, match="off"):
        unlock.unlock(KEY, "corp.example", "employees", 1, str(tmp_path), "boss", NOW, session=lr)
    assert lr.spent() == [] and unlock.read_cap(str(tmp_path)) == 0


def test_an_unlock_spends_within_the_cap_and_ledgers_the_real_points(tmp_path):
    state, lr = str(tmp_path), LeakRadar(points=100, unlockable=3)
    unlock.set_cap(state, "10")
    items, spent = unlock.unlock(
        KEY, "corp.example", "employees", 5, state, "boss", NOW, session=lr
    )
    assert len(items) == 3 and spent == 3
    assert lr.spent()[0][1].endswith("/search/domain/corp.example/employees/unlock?max=5")
    (row,) = unlock.ledger(state)
    assert row["points"] == 3 and row["points_before"] == 100 and row["points_after"] == 97
    assert row["reserved"] == 5  # reserved before the call, settled after
    assert row["user"] == "boss" and row["max"] == 5 and row["at"].startswith("2026-11-30")
    assert unlock.spent_today(state, NOW) == 3
    with pytest.raises(FormError, match="over_cap"):  # 3 spent + 8 > 10
        unlock.unlock(KEY, "corp.example", "employees", 8, state, "boss", NOW, session=lr)
    assert len(lr.spent()) == 1
    tomorrow = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)
    unlock.unlock(KEY, "ceo@corp.example", "", 8, state, "boss", tomorrow, session=lr)  # new day
    assert lr.spent()[1][2] == {"email": "ceo@corp.example"}


def test_no_spend_beyond_the_points_left_or_for_nothing(tmp_path):
    state = str(tmp_path)
    unlock.set_cap(state, "1000")
    lr = LeakRadar(points=2)
    with pytest.raises(FormError, match="points"):
        unlock.unlock(KEY, "corp.example", "employees", 5, state, "boss", NOW, session=lr)
    with pytest.raises(FormError):
        unlock.unlock(KEY, "corp.example", "employees", 0, state, "boss", NOW, session=lr)
    with pytest.raises(FormError):
        unlock.unlock(KEY, "corp.example", "everyone", 1, state, "boss", NOW, session=lr)
    assert lr.spent() == [] and unlock.ledger(state) == []


@pytest.mark.parametrize("bad", ["-1", "1.5", "abc", "100001", ""])
def test_the_cap_is_a_whole_number_in_range(tmp_path, bad):
    with pytest.raises(FormError):
        unlock.set_cap(str(tmp_path), bad)


def test_a_broken_cap_file_means_spending_is_off(tmp_path):
    (tmp_path / unlock.CAP_FILE).write_text(json.dumps({"daily_cap": "lots"}))
    assert unlock.read_cap(str(tmp_path)) == 0


def test_a_failure_after_the_charge_counts_the_whole_reservation(tmp_path):
    state = str(tmp_path)
    unlock.set_cap(state, "10")

    class Timeout(LeakRadar):
        def request(self, method, url, **kw):
            if "/unlock" in url:
                super().request(method, url, **kw)  # LeakRadar charged...
                raise unlock.leakradar.requests.ConnectionError("timeout")  # ...but we never heard
            return super().request(method, url, **kw)

    lr = Timeout(points=100, unlockable=3)
    with pytest.raises(unlock.leakradar.LeakRadarError):
        unlock.unlock(KEY, "corp.example", "employees", 6, state, "boss", NOW, session=lr)
    assert unlock.spent_today(state, NOW) == 6  # the reservation, not 0
    with pytest.raises(FormError, match="over_cap"):  # a retry cannot go past the cap
        unlock.unlock(KEY, "corp.example", "employees", 5, state, "boss", NOW, session=lr)


def test_a_broken_ledger_line_stops_spending_but_not_the_page(tmp_path):
    state = str(tmp_path)
    unlock.set_cap(state, "10")
    (tmp_path / unlock.LEDGER).write_text(
        '{"id": "a", "at": "2026-11-30T09:00:00Z", "reserved": 4}\n{"id": "b", "at"'
    )
    with pytest.raises(FormError, match="ledger"):
        unlock.unlock(KEY, "corp.example", "employees", 1, state, "boss", NOW, session=LeakRadar())
    assert (
        unlock.spent_today(state, NOW) == 4 and len(unlock.ledger(state)) == 1
    )  # shown, bad line skipped


def test_points_bought_meanwhile_never_settle_an_unlock_below_the_logins_returned(tmp_path):
    state = str(tmp_path)
    unlock.set_cap(state, "5")

    class TopUp(LeakRadar):
        def request(self, method, url, **kw):
            r = super().request(method, url, **kw)
            if "/unlock" in url:
                self.points += 50  # points bought while the unlock ran
            return r

    items, spent = unlock.unlock(KEY, "corp.example", "employees", 3,
                                 state, "boss", NOW, session=TopUp())  # fmt: skip
    assert len(items) == 3 and spent == 3 and unlock.spent_today(state, NOW) == 3


def test_a_repaired_ledger_keeps_spending_off_until_tomorrow(tmp_path):
    state = str(tmp_path)
    unlock.set_cap(state, "10")
    (tmp_path / unlock.LEDGER).write_text(
        '{"id": "a", "at": "2026-11-30T09:00:00Z", "reserved": 4, "points": 2}\n{"id": "b", "at"'
    )
    assert unlock.repair(state, "boss", NOW) == 1
    broken = tmp_path / (unlock.LEDGER + ".broken")
    assert broken.read_text() == '{"id": "b", "at"\n' and broken.stat().st_mode & 0o077 == 0
    assert unlock.ledger(state, strict=True)[0]["points"] == 2  # good rows kept
    with pytest.raises(FormError, match="over_cap"):  # the torn line counts as the most a day may
        unlock.unlock(KEY, "corp.example", "employees", 1, state, "boss", NOW, session=LeakRadar())
    tomorrow = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)
    _, spent = unlock.unlock(KEY, "corp.example", "employees", 1, state, "boss", tomorrow,
                             session=LeakRadar())  # fmt: skip
    assert spent == 1 and unlock.repair(state, "boss", NOW) == 0
