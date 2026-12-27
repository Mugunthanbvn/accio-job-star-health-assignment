import re

import httpx
import pytest

from app.core_soap import CoreClient, CoreError


def reply(name, **values):
    inner = "".join(f"<core:{k}>{v}</core:{k}>" for k, v in values.items())
    return httpx.Response(200, text=f'<e:Envelope xmlns:e="http://schemas.xmlsoap.org/soap/envelope/" xmlns:core="x"><e:Body><core:{name}>{inner}</core:{name}></e:Body></e:Envelope>')


def fault(code):
    return httpx.Response(500, text=f'<e:Envelope xmlns:e="http://schemas.xmlsoap.org/soap/envelope/"><e:Body><e:Fault><faultstring>{code}</faultstring></e:Fault></e:Body></e:Envelope>')


class FakeCore:
    """Acts like the sandbox: short sessions, busy spells, and one result per RequestId."""
    def __init__(self, script=()):
        self.script, self.logins, self.seen = list(script), 0, {}

    def __call__(self, request):
        body = request.content.decode()
        if "<Login" in body:
            self.logins += 1
            return reply("LoginResponse", SessionToken=f"T{self.logins}")
        if self.script:
            step = self.script.pop(0)
            if step == "TIMEOUT_AFTER_SAVE":
                self.save(body)
                raise httpx.ReadTimeout("lost reply")
            if step:
                return fault(step)
        if "<SubmitClaimDecision" in body:
            return reply("R", ReferenceNumber=self.save(body), Status="RECEIVED")
        return reply("R", Plan="SMART")

    def save(self, body):
        key = re.search("<RequestId>(.*?)<", body)[1]
        return self.seen.setdefault(key, f"REF{len(self.seen) + 1}")


def client(core):
    return CoreClient(httpx.MockTransport(core), sleep=lambda s: None)


def test_expired_session_logs_in_again():
    core = FakeCore(["SESSION_EXPIRED"])
    assert client(core).get_policy("P")["Plan"] == "SMART"
    assert core.logins == 2


def test_busy_is_retried():
    core = FakeCore(["SYSTEM_BUSY", "SYSTEM_BUSY"])
    assert client(core).get_policy("P")["Plan"] == "SMART"


def test_unknown_policy_is_not_retried():
    core = FakeCore(["POLICY_NOT_FOUND", None])
    with pytest.raises(CoreError):
        client(core).get_policy("P")
    assert core.script == [None]


def test_new_session_before_the_25_call_limit():
    core = FakeCore()
    c = client(core)
    for _ in range(50):
        c.get_policy("P")
    assert core.logins == 3


def test_lost_reply_does_not_submit_twice():
    core = FakeCore(["TIMEOUT_AFTER_SAVE"])
    assert client(core).submit("C1", "approve", 100, "ok", "req-1")["ReferenceNumber"] == "REF1"
    assert len(core.seen) == 1
