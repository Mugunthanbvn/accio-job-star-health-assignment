"""One 2027 day-care claim from upload to the core system, with a stand-in core."""
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evals"))
import new_cases
from app import config, core_soap, db, llm, main

POLICY = dict(PolicyNumber="STH2400814", Plan="SENIOR", MemberName="Lalitha Joshi", Age="68", Gender="F",
              DateOfBirth="1958-03-01", SumInsured="1000000", FirstPolicyStartDate="2023-04-29")


class StandInCore:
    def __init__(self):
        self.sent = {}

    def get_policy(self, number):
        return POLICY

    def submit(self, claim_id, decision, amount, remarks, request_id):
        self.sent.setdefault(request_id, (claim_id, decision, amount))
        return dict(ReferenceNumber="REF1", Status="RECEIVED")

    def status(self, claim_id):
        return dict(ReferenceNumber="REF1", PayableAmount=str(list(self.sent.values())[-1][2]))


def wait_for(check, seconds=40):
    for _ in range(seconds * 5):
        if value := check():
            return value
        time.sleep(0.2)
    raise AssertionError("took too long")


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    core_soap.client = StandInCore()
    with TestClient(main.app) as client:
        folder = tmp_path_factory.mktemp("claims")
        new_cases.build(folder)
        client.folder = folder / "NEW05"
        yield client


def test_upload_to_core(web):
    files = [("files", (f.name, f.read_bytes())) for f in sorted(web.folder.iterdir())]
    ref = web.post("/api/claims", data=dict(claim_id="T1", policy_number="STH2400814", network="unknown"), files=files).json()["id"]
    view = lambda: web.get(f"/api/claims/{ref}").json()
    claim = wait_for(lambda: (c := view())["status"] in ("ready", "failed") and c)
    assert claim["result"]["decision"] == "query" and claim["result"]["claim_type"] == "daycare"      # network not known yet

    assert web.post(f"/api/claims/{ref}/network", json=dict(officer="Officer 1", network=False, remember=True)).status_code == 200
    assert (view()["result"]["decision"], view()["result"]["payable_amount"]) == ("partial", 21000)

    override = dict(officer="Officer 1", action="override", decision="partial", amount=20000, reason="")
    assert web.post(f"/api/claims/{ref}/decision", json=override).status_code == 400                   # no reason given
    assert web.post(f"/api/claims/{ref}/decision", json=override | dict(reason="Agreed with hospital")).status_code == 200
    assert web.post(f"/api/claims/{ref}/decision", json=dict(officer="Officer 2", action="approve")).status_code == 409

    done = wait_for(lambda: (c := view())["core"][0]["status"] == "confirmed" and c)
    assert done["final_amount"] == 20000 and len(core_soap.client.sent) == 1
    assert [a["action"] for a in done["audit"]] == ["claim_received", "claim_assessed", "network_set", "override", "core_confirmed"]
    assert web.get("/api/audit").json()["intact"]


def test_audit_cannot_be_edited(web):
    with pytest.raises(Exception, match="append-only"), db.write() as con:
        con.execute("UPDATE audit SET actor='x'")


def test_hook_result_has_exactly_the_agreed_fields(web):
    ref = db.one("SELECT id FROM claims")["id"]
    reply = web.get(f"/api/eval/claims/{ref}").json()
    assert set(reply) == {"status", "result"}
    assert set(reply["result"]) == {"decision", "payable_amount", "fields", "fraud_flags", "claim_type"}
    assert set(reply["result"]["fields"]) == {"patient_name", "admission_date", "discharge_date", "diagnosis", "total_billed"}


def test_ai_cannot_change_the_result_and_may_fail(monkeypatch):
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.setattr(config, name, "x")
    result = dict(rules_version="2027", decision="partial", payable_amount=5, lines=[], steps=[], claim_type="inpatient")
    seen = []
    monkeypatch.setattr(llm, "chat", lambda messages: seen.append(messages) or (
        dict(payable_amount=999, points=[dict(text="t", clause="6.1", quote="A co-payment of 20% applies"), dict(text="t", clause="6.1", quote="made up words here")]), 7))
    note = llm.explain("SENIOR", {}, result)
    assert result["payable_amount"] == 5 and len(note["points"]) == 1
    monkeypatch.setattr(llm, "chat", lambda messages: 1 / 0)
    assert llm.explain("SENIOR", {}, result)["source"] == "failed"
