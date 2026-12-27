import pytest

from app import ai_reader, config, extract, llm


def setup_page(*texts):
    lines = [dict(text=t, box=[0, n * 40, 100, 30], conf=90) for n, t in enumerate(texts)]
    kind = extract.classify(lines)
    page = dict(kind=kind, lab=False, **extract.parse_page(lines, kind))
    return page | dict(issues=extract.problems(page, kind)), lines


@pytest.fixture
def ai(monkeypatch):
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.setattr(config, name, "x")
    calls = []

    def reply_with(answer):
        ai_reader.ask.cache_clear()
        monkeypatch.setattr(llm, "chat", lambda messages: calls.append(1) or (answer, 1))
        return calls
    return reply_with


NEW_LAYOUT = ["City Hospital INVOICE", "Pt. Rekha Bhatt", "In 05-Oct-2026 Out 09-Oct-2026", "Bed charges 4 x 2,100 8,400.00", "Medicines 1,500.00", "Net payable 9,900.00"]


def test_reads_a_new_layout(ai):
    page, lines = setup_page(*NEW_LAYOUT)
    ai(dict(kind="bill", fields=dict(patient_name=dict(value="Rekha Bhatt", line=1), admission_date=dict(value="2026-10-05", line=2),
                                    discharge_date=dict(value="2026-10-09", line=2)),
            items=[dict(name="Bed charges", amount=8400, line=3), dict(name="Medicines", amount=1500, line=4)], total=dict(amount=9900, line=5)))
    better = ai_reader.improve(page, lines)
    assert better["fields"]["admission_date"]["value"] == "2026-10-05" and better["fields"]["patient_name"]["by"] == "ai"
    assert [i["amount"] for i in better["items"]] == [8400, 1500] and "sum" not in better["issues"]


def test_made_up_values_are_dropped(ai):
    page, lines = setup_page(*NEW_LAYOUT)
    ai(dict(kind="bill", fields=dict(patient_name=dict(value="Someone Else", line=1), admission_date=dict(value="2026-11-05", line=2),
                                    age=dict(value=52, line=1), discharge_date=dict(value="2026-10-09", line=99)),
            items=[dict(name="Medicines", amount=500, line=4), dict(name="Net payable", amount=12, line=5)], total=dict(amount=1, line=5)))
    better = ai_reader.improve(page, lines)
    assert not better["fields"] and not better["items"] and not better["total"]


WRONG_TOTAL = ["FINAL BILL / INVOICE", "Particulars Amount (Rs)", "Pharmacy 5,000.00", "Gloves 200.00", "TOTAL 9,200.00"]


def test_cannot_hide_a_wrong_total(ai):
    page, lines = setup_page(*WRONG_TOTAL)
    ai(dict(kind="bill", items=[dict(name="Pharmacy", amount=9000, line=2), dict(name="Gloves", amount=200, line=3)], total=dict(amount=5200, line=4)))
    better = ai_reader.improve(page, lines)
    assert [i["amount"] for i in better["items"]] == [5000, 200] and better["total"]["value"] == 9200 and "sum" in better["issues"]


def test_clean_page_is_never_sent(ai):
    calls = ai({})
    page, lines = setup_page("DISCHARGE SUMMARY", "Name: Rekha Bhatt", "Age: 51 years", "Date of admission: 2026-10-05",
                             "Date of discharge: 2026-10-09", "Diagnosis: Typhoid fever")
    assert ai_reader.improve(page, lines) is page and not calls


def test_strange_answers_and_errors_are_harmless(ai, monkeypatch):
    page, lines = setup_page(*WRONG_TOTAL)
    for answer in ([], dict(items="x", fields=[]), dict(items=[None, 5]), dict(fields=dict(age=dict(value=None, line=0)))):
        ai(answer)
        assert ai_reader.improve(page, lines)["items"] == page["items"]
    ai_reader.ask.cache_clear()
    monkeypatch.setattr(llm, "chat", lambda messages: 1 / 0)
    assert ai_reader.improve(page, lines) is page
