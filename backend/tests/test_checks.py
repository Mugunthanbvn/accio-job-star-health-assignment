import pytest

from app import fraud, llm
from app.extract import classify, parse_page


def lines(*texts):
    return [dict(text=t, box=[0, 0, 1, 1], conf=90) for t in texts]


def page(kind, *reads):
    return dict(kind=kind, label=kind, reads=list(reads))


def test_reads_a_bill():
    text = lines("FINAL BILL / INVOICE", "Bill No: X/1", "Admitted: 2026-10-01", "Room: ICU @ Rs 5,400/day x 2",
                 "Particulars Amount (Rs)", "Room rent 10,800.60", "Glcves 250.00", "TOTAL 11,050.00")
    assert classify(text) == "bill"
    bill = parse_page(text, "bill")
    assert [(i["name"], i["amount"]) for i in bill["items"]] == [("Room rent", 10800), ("Gloves", 250)]
    assert bill["fields"]["room"]["is_icu"] and bill["fields"]["room"]["rate"] == 5400


@pytest.mark.parametrize("a,b,same", [("Anita lyer", "Anita Iyer", True), ("Rekha Rao", "Rekha Bhatt", False),
                                      ("Anita Das", "Sunita Das", False), ("R. Pillai", "Ramesh Pillai", True)])
def test_names(a, b, same):
    assert fraud.same_name(a, b) is same


def test_one_bad_reading_does_not_raise_a_flag():
    assert not fraud.name_age_flags([page("bill", dict(age=2), dict(age=52))], "A B", 52)
    assert not fraud.total_flags([page("bill", dict(total=100, sum=90), dict(total=100, sum=100))])


def test_true_differences_are_flagged():
    assert fraud.name_age_flags([page("discharge", dict(patient_name="Rekha Rao"))], "Rekha Bhatt", 51)
    assert fraud.name_age_flags([page("discharge", dict(age=37), dict(age=37))], "Rekha Bhatt", 51)
    assert fraud.total_flags([page("bill", dict(total=97250, sum=57250), dict(total=97250, sum=57250))])
    assert fraud.date_flags([page("discharge", dict(admission_date="2026-10-16", discharge_date="2026-10-14"))])


def test_same_day_is_not_an_impossible_date():
    assert not fraud.date_flags([page("bill", dict(admission_date="2027-01-05", discharge_date="2027-01-05", bill_date="2027-01-05"))])


def test_ai_quotes_must_be_real():
    text = {"5.1": "Non-payable items. The following are not payable: admission kit."}
    good, bad = dict(text="t", clause="5.1", quote="following are not payable"), dict(text="t", clause="5.1", quote="gloves are fully covered")
    assert llm.check_quotes([good, bad, "junk"], text) == [good]
