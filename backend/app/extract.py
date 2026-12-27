"""Decide what each page is and pull the claim fields out of its text lines."""
import re
from difflib import SequenceMatcher, get_close_matches

DATE = re.compile(r"(\d{4})\s*[-/.]\s*(\d{2})\s*[-/.]\s*(\d{2})|(\d{2})\s*[-/.]\s*(\d{2})\s*[-/.]\s*(\d{4})")
AMOUNT = re.compile(r"(?:Rs\.?|INR|₹)?\s*(\d[\d,. ]*[.,]\s?\d{2}|\d[\d,]*)\s*$")

# Every item name seen on the bills, used to repair small OCR slips.
KNOWN_ITEMS = [
    "Room rent", "ICU charges", "Nursing charges", "Doctor visit charges", "Surgeon fees",
    "Anaesthetist fees", "OT charges", "Pharmacy", "Medicines", "Implants", "Consumables", "Diagnostics",
    "Admission kit", "Toiletries", "Attendant charges", "Documentation charges", "Gloves",
    "Diet charges for attendant", "Telephone charges", "Cosmetic charges",
]

LABELS = {
    "bill_no": ["bill no"], "bill_date": ["bill date"],
    "patient_name": ["patient", "name", "member"], "age": ["age / sex", "age"],
    "policy_number": ["policy no"],
    "admission_date": ["admitted", "date of admission"],
    "discharge_date": ["discharged", "date of discharge"],
    "room": ["room"], "diagnosis": ["diagnosis"], "procedure": ["procedure"],
    "dob": ["dob"], "sum_insured": ["sum insured"], "plan": ["plan"], "date": ["date"],
}


def similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def parse_date(text: str) -> str | None:
    match = DATE.search(text)
    if not match:
        return None
    y, m, d, d2, m2, y2 = match.groups()
    y, m, d = (y, m, d) if y else (y2, m2, d2)
    return f"{y}-{m}-{d}" if 1 <= int(m) <= 12 and 1 <= int(d) <= 31 else None


def parse_amount(text: str) -> float | None:
    match = AMOUNT.search(text)
    if not match:
        return None
    digits = match.group(1).replace(" ", "")
    if re.search(r"[.,]\d{2}$", digits):
        return int(re.sub(r"\D", "", digits)) / 100
    return float(re.sub(r"\D", "", digits))


def classify(lines: list[dict]) -> str:
    text = "\n".join(l["text"] for l in lines).upper()
    if re.search(r"INVOICE|FINAL BILL|PARTICULARS", text) or ("BILL NO" in text and "TOTAL" in text):
        return "bill"
    if re.search(r"DISCHARGE SUMMARY|ARGE SUMMARY|DATE OF DISCHARGE|COURSE IN HOSPITAL", text):
        return "discharge"
    if re.search(r"SUM INSURED|HEALTH INSURANCE|\bDOB\b", text) or re.search(r"\bPLAN\b.*STARR", text):
        return "id"
    if re.search(r"\bRX\b|\bR[xX]\b|MBBS|\bTAB\b|\bCAP\b", text):
        return "prescription"
    return "other"


def is_lab_report(lines: list[dict]) -> bool:
    return bool(re.search(r"HAEMOGLOBIN|PLATELETS|CREATININE|DIAGNOSTICS LAB", "\n".join(l["text"] for l in lines).upper()))


def label_value(text: str) -> tuple[str, str] | None:
    """'Date of admission: 2026-10-08' -> ('admission_date', '2026-10-08')"""
    if ":" not in text:
        return None
    label, value = text.split(":", 1)
    label = re.sub(r"[^a-z/ ]", "", label.lower()).strip()
    best, score = None, 0.0
    for field, names in LABELS.items():
        for name in names:
            s = similar(label, name)
            if s > score:
                best, score = field, s
    return (best, value.strip(" |:~=_-.‘'\"")) if score >= 0.8 else None


def clean_name(text: str) -> str:
    text = re.split(r"\s+(?:Collected|Age|Date|Sex)\b", text)[0]
    return re.sub(r"\s+", " ", re.sub(r"[^A-Za-z .']", " ", text)).strip(" .'")


def parse_page(lines: list[dict], kind: str) -> dict:
    """Return {fields: {name: {value, box, conf}}, items: [...], total}"""
    fields, items, total = {}, [], None
    in_table = False
    for line in lines:
        text = line["text"]
        where = dict(box=line["box"], conf=line["conf"])
        if kind == "bill":
            first_word = re.sub(r"[^A-Za-z]", "", text.split()[0]) if text.split() else ""
            if re.search(r"particulars", text, re.I) or similar(text[:11], "Particulars") > 0.75:
                in_table = True
                continue
            if similar(first_word, "TOTAL") >= 0.8 and parse_amount(text) is not None:
                total = dict(value=parse_amount(text), **where)
                in_table = False
                continue
            amount = parse_amount(text) if in_table else None
            if amount is not None:
                name = AMOUNT.sub("", text).strip(" .|-_:")
                close = get_close_matches(name.lower(), [k.lower() for k in KNOWN_ITEMS], 1, 0.72)
                if close:
                    name = next(k for k in KNOWN_ITEMS if k.lower() == close[0])
                if re.search(r"[A-Za-z]{3}", name):
                    items.append(dict(name=name, amount=amount, **where))
                continue
        pair = label_value(text)
        if not pair or pair[0] in fields:
            continue
        name, raw = pair
        value = raw
        if name in ("admission_date", "discharge_date", "bill_date", "dob", "date"):
            value = parse_date(raw)
        elif name == "patient_name":
            value = clean_name(raw)
        elif name == "age":
            match = re.match(r"\D{0,2}(\d{1,3})\b", raw)
            value = int(match.group(1)) if match else None
        elif name == "policy_number":
            match = re.search(r"STH\s?(\d{7})", raw.upper().replace("O", "0"))
            value = "STH" + match.group(1) if match else None
        elif name == "sum_insured":
            value = parse_amount(raw)
        elif name == "diagnosis":
            value = re.sub(r"\s*\(.*$", "", raw).strip()
        if value not in (None, ""):
            fields[name] = dict(value=value, raw=raw, **where)
    # ".00" is sometimes read as ".60". If the total has no paise and all lines agree with it
    # to within a rupee or two, the stray paise are reading slips.
    if total and total["value"] == int(total["value"]):
        whole = [int(i["amount"]) for i in items]
        if sum(whole) == total["value"]:
            for item, amount in zip(items, whole):
                item["amount"] = float(amount)
    if kind == "bill" and "room" in fields:
        rate = re.search(r"@\s*(?:Rs\.?|INR|₹)?\s*([\d,.]+)\s*/", fields["room"]["raw"])
        days = re.search(r"/\s*day\s*[xX×*]\s*(\d+)", fields["room"]["raw"])
        fields["room"]["rate"] = float(re.sub(r"\D", "", rate.group(1))) if rate else None
        fields["room"]["days"] = int(days.group(1)) if days else None
        fields["room"]["is_icu"] = bool(re.match(r"\W*(?:[I1l]CU|intensive)", fields["room"]["raw"], re.I))
    return dict(fields=fields, items=items, total=total)


NEEDED = {
    "bill": ["bill_no", "patient_name", "age", "admission_date", "discharge_date"],
    "discharge": ["patient_name", "age", "admission_date", "discharge_date", "diagnosis"],
    "id": ["patient_name", "policy_number", "dob"],
    "prescription": ["patient_name"], "other": [],
}


def problems(page: dict, kind: str) -> list[str]:
    """What is missing or does not add up on this page? Used to decide on a second reading."""
    found = [f for f in NEEDED[kind] if f not in page["fields"]]
    if kind == "bill":
        if not page["total"]:
            found.append("total")
        elif abs(sum(i["amount"] for i in page["items"]) - page["total"]["value"]) > 1:
            found.append("sum")
        if not page["items"]:
            found.append("items")
    return found
