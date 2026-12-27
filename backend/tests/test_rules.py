from datetime import date

import pytest

from app.rules import ClaimFacts, adjudicate, version_for

OLD, NEW = date(2026, 12, 31), date(2027, 1, 1)


def claim(**changes):
    base = dict(plan="SMART", sum_insured=500_000, policy_start=date(2020, 1, 1), age=40, admission=NEW, discharge=date(2027, 1, 5),
                diagnosis="Dengue fever", procedure="Medical management", items=[dict(name="Pharmacy", amount=50_000)], network=True)
    return ClaimFacts(**(base | changes))


ROOM = [dict(name="Room rent", amount=40_000), dict(name="Nursing charges", amount=10_000), dict(name="Pharmacy", amount=5_000)]


# ---------- which rules apply ----------

def test_cut_off_is_the_admission_date():
    assert version_for(OLD).name == "2026"
    assert version_for(NEW).name == "2027"


def test_claim_admitted_before_cut_off_and_discharged_after_keeps_old_rules():
    result = adjudicate(claim(admission=OLD, discharge=date(2027, 1, 3), network=False))
    assert (result["payable_amount"], result["rules_version"]) == (50_000, "2026")


def test_same_day_claim_before_cut_off_is_inpatient():
    result = adjudicate(claim(admission=OLD, discharge=OLD, items=ROOM, room_rate=40_000, room_days=1, says_daycare=True))
    assert result["claim_type"] == "inpatient" and "4.1" in result["clauses"]


# ---------- change 1: day care ----------

@pytest.mark.parametrize("changes", [dict(says_daycare=True), dict(discharge=NEW)])
def test_daycare_by_words_or_by_same_date(changes):
    result = adjudicate(claim(items=ROOM, room_rate=10_000, room_days=4, **changes))
    assert result["claim_type"] == "daycare"
    assert result["payable_amount"] == 55_000          # no room cap, no proportionate cut
    assert "day-care" in result["reason"]


def test_inpatient_next_to_it_is_still_capped():
    result = adjudicate(claim(items=ROOM, room_rate=10_000, room_days=4))
    assert result["payable_amount"] == 20_000 + 5_000 + 5_000


def test_daycare_keeps_the_other_rules():
    items = [dict(name="Surgeon fees", amount=60_000), dict(name="Gloves", amount=500)]
    result = adjudicate(claim(plan="SENIOR", age=70, diagnosis="Cataract", says_daycare=True, items=items))
    assert result["payable_amount"] == 24_000          # 30,000 cataract limit, then 20% co-pay
    assert {"4.3", "5.1", "6.1"} <= set(result["clauses"])
    waiting = adjudicate(claim(diagnosis="Cataract", says_daycare=True, policy_start=date(2026, 1, 1)))
    assert (waiting["decision"], waiting["clauses"]) == ("reject", ["3.2"])


# ---------- change 2: non-network co-pay ----------

def test_example_from_the_brief():
    result = adjudicate(claim(plan="SENIOR", age=70, network=False))
    assert result["payable_amount"] == 35_000 and "capped at 30%" in result["reason"]


@pytest.mark.parametrize("plan,age,network,paid", [
    ("FAMILY", 70, False, 42_500), ("SMART", 60, False, 42_500), ("SMART", 61, False, 37_500),
    ("SMART", 61, True, 45_000), ("SENIOR", 65, True, 40_000), ("FAMILY", 70, True, 50_000)])
def test_copay_table(plan, age, network, paid):
    assert adjudicate(claim(plan=plan, age=age, network=network))["payable_amount"] == paid


def test_non_network_copay_does_not_touch_old_claims():
    assert adjudicate(claim(admission=OLD, plan="SENIOR", network=False))["payable_amount"] == 40_000


def test_daycare_and_non_network_together():
    result = adjudicate(claim(discharge=NEW, items=ROOM, room_rate=40_000, room_days=1, network=False))
    assert result["payable_amount"] == round(55_000 * 0.85)


def test_unknown_network_goes_to_an_officer_only_under_new_rules():
    assert adjudicate(claim(network=None))["decision"] == "query"
    assert adjudicate(claim(network=None, admission=OLD))["decision"] == "approve"


# ---------- rules that did not change ----------

def test_waiting_period_edges():
    start = date(2024, 10, 16)
    assert adjudicate(claim(diagnosis="Cataract", policy_start=start, admission=date(2026, 10, 15)))["decision"] == "reject"
    assert adjudicate(claim(diagnosis="Cataract", policy_start=start, admission=date(2026, 10, 16)))["decision"] == "partial"
    assert adjudicate(claim(policy_start=date(2026, 12, 3)))["clauses"] == ["3.1"]      # day 29
    assert adjudicate(claim(policy_start=date(2026, 12, 2)))["decision"] == "approve"   # day 30
    assert adjudicate(claim(policy_start=date(2026, 12, 20), diagnosis="Fracture of radius"))["decision"] == "approve"


def test_icu_has_the_higher_limit():
    result = adjudicate(claim(items=ROOM, room_rate=10_000, room_days=4, room_is_icu=True))
    assert result["payable_amount"] == 55_000


def test_every_line_has_a_reason_and_a_clause():
    result = adjudicate(claim(items=ROOM + [dict(name="Attendant charges", amount=900)], room_rate=10_000, room_days=4))
    assert all(line["reason"] and line["clause"] for line in result["lines"])


def test_never_more_than_the_sum_insured():
    assert adjudicate(claim(items=[dict(name="Pharmacy", amount=900_000)]))["payable_amount"] == 500_000


def test_fraud_goes_to_an_officer_and_keeps_the_amount():
    result = adjudicate(claim(fraud=["Bill total does not match its line items"]))
    assert (result["decision"], result["payable_amount"]) == ("query", 50_000)
