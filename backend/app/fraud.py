"""Fraud and quality checks. A flag is raised only when no reading of the page explains the difference away."""
import re
from datetime import date

from .extract import similar

LABELS = {
    "duplicate_bill": "This bill was already used in another claim",
    "impossible_dates": "Dates on the documents are impossible",
    "total_mismatch": "Bill total does not match its line items",
    "name_age_mismatch": "Name or age differs between documents",
}


def tidy_name(name: str) -> str:
    """OCR often reads a capital I as a small l: 'lyer' -> 'Iyer'."""
    return " ".join("I" + w[1:] if re.match(r"[l1|][a-z]", w) else w for w in name.split())


def same_name(a: str, b: str, strict: bool = True) -> bool:
    """Compare word by word, so 'Anita Das' and 'Anita Rao' do not pass as close enough."""
    first, second = (re.sub(r"[^a-z ]", "", tidy_name(n).lower().replace("ly", "iy")).split() for n in (a, b))
    if not first or not second:
        return True
    limit = 0.75 if strict else 0.5   # handwriting is read less reliably
    short, long = sorted((first, second), key=len)
    return all(max(similar(w, other) for other in long) >= limit or
               (len(w) == 1 and any(o.startswith(w) for o in long)) for w in short)


def name_age_flags(pages: list[dict], member: str, age: int) -> list[str]:
    found = []
    for page in pages:
        names = [r["patient_name"] for r in page["reads"] if r.get("patient_name")]
        handwritten = page["kind"] == "prescription"
        if names and not any(same_name(n, member, strict=not handwritten) for n in names):
            found.append(f"{page['label']} is for '{tidy_name(names[0])}', but the policy member is '{member}'")
        ages = [r["age"] for r in page["reads"] if r.get("age") is not None]
        # Two readings must agree, and none may show an age close to the right one.
        if len(ages) >= 2 and max(ages.count(a) for a in ages) >= 2 and not any(abs(a - age) <= 1 for a in ages):
            found.append(f"{page['label']} shows age {max(ages, key=ages.count)}, but the member is {age}")
    return found


def date_flags(pages: list[dict]) -> list[str]:
    found = []
    for page in pages:
        pairs = [(r["admission_date"], r["discharge_date"]) for r in page["reads"]
                 if r.get("admission_date") and r.get("discharge_date")]
        if pairs and all(date.fromisoformat(d) < date.fromisoformat(a) for a, d in pairs):
            found.append(f"{page['label']}: discharge {pairs[0][1]} is before admission {pairs[0][0]}")
        bills = [(r["admission_date"], r["bill_date"]) for r in page["reads"] if r.get("admission_date") and r.get("bill_date")]
        if page["kind"] == "bill" and bills and all(b < a for a, b in bills):
            found.append(f"{page['label']}: bill date {bills[0][1]} is before admission {bills[0][0]}")
    return found


def date_disagreement(pages: list[dict]) -> list[str]:
    """Bill and discharge summary give different stays, in every reading."""
    def stays(kind):
        return {(r["admission_date"], r["discharge_date"]) for p in pages if p["kind"] == kind for r in p["reads"]
                if r.get("admission_date") and r.get("discharge_date")}
    bill, summary = stays("bill"), stays("discharge")
    if bill and summary and not bill & summary:
        return [f"Bill says {' to '.join(sorted(bill)[0])}, discharge summary says {' to '.join(sorted(summary)[0])}"]
    return []


def total_flags(pages: list[dict]) -> list[str]:
    found = []
    for page in pages:
        if page["kind"] != "bill":
            continue
        pairs = [(r["total"], r["sum"]) for r in page["reads"] if r.get("total") is not None and r.get("sum")]
        # A true mismatch reads the same way twice. A misread digit does not.
        if len(pairs) >= 2 and all(abs(t - s) > 1 for t, s in pairs) and max(pairs.count(p) for p in pairs) >= 2:
            total, lines = max(pairs, key=pairs.count)
            found.append(f"{page['label']}: printed total is {total:,.0f}, lines add up to {lines:,.0f}")
    return found
