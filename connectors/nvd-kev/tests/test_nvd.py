import pytest
import requests

from connector_nvd_kev import nvd


class Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


class Session:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def get(self, url, params, headers, timeout):
        self.calls.append({"params": params, "headers": headers})
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def client(session, key="k"):
    waits = []
    return nvd.NvdClient(key, session=session, sleep=waits.append), waits


def test_found_record_and_key_header():
    s = Session(Resp(200, {"vulnerabilities": [{"cve": {"id": "CVE-2020-0001"}}]}))
    c, _ = client(s)
    assert c.cve("CVE-2020-0001") == {"id": "CVE-2020-0001"}
    assert s.calls[0] == {"params": {"cveId": "CVE-2020-0001"}, "headers": {"apiKey": "k"}}


def test_no_key_no_header_and_slower_pace():
    c, _ = client(Session(), key=None)
    assert c.headers == {} and c.gap > nvd.GAP_WITH_KEY * 5


def test_unknown_cve_is_none():
    c, _ = client(Session(Resp(200, {"vulnerabilities": []}), Resp(404)))
    assert c.cve("CVE-2099-0001") is None
    assert c.cve("CVE-2099-0002") is None


def test_busy_nvd_is_retried_then_answers():
    s = Session(
        Resp(503),
        requests.ConnectionError("reset"),
        Resp(200, {"vulnerabilities": [{"cve": {"id": "x"}}]}),
    )
    c, waits = client(s)
    assert c.cve("CVE-2020-0001") == {"id": "x"}
    assert waits.count(nvd.RETRY_WAIT) == 2


def test_gives_up_after_the_retries():
    c, _ = client(Session(Resp(403), Resp(429), Resp(500)))
    with pytest.raises(nvd.NvdError, match="500"):
        c.cve("CVE-2020-0001")


def test_unreadable_answer_is_retried():
    class Bad(Resp):
        def json(self):
            raise ValueError("not json")

    c, waits = client(Session(Bad(200), Resp(200, {"vulnerabilities": [{"cve": {"id": "x"}}]})))
    assert c.cve("CVE-2020-0001") == {"id": "x"} and waits.count(nvd.RETRY_WAIT) == 1
