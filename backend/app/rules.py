"""The rules engine. Plain arithmetic, no AI: the same input always gives the same rupees.

Two rule versions live side by side. The ADMISSION DATE picks the version, never today's date,
so a claim already in the queue keeps the rules it was admitted under.
"""
import calendar
import re
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction


@dataclass(frozen=True)
class RuleVersion:
    name: str
    starts: date
    daycare: bool               # day-care claim type exists
    non_network_copay: int      # extra co-pay in percent
    max_copay: int              # highest total co-pay in percent


VERSIONS = [
    RuleVersion("2026", date(2000, 1, 1), daycare=False, non_network_copay=0, max_copay=100),
    RuleVersion("2027", date(2027, 1, 1), daycare=True, non_network_copay=15, max_copay=30),
]


def version_for(admission: date) -> RuleVersion:
    return [v for v in VERSIONS if v.starts <= admission][-1]


@dataclass(frozen=True)
class Plan:
    room_limit: int | None      # rupees per day; None means a percent of the sum insured
    icu_limit: int | None
    cataract_limit: int
    copay: int                  # percent
    copay_from_age: int         # co-pay applies from this age


PLANS = {
    "SMART": Plan(None, None, 40_000, 10, 61),
    "FAMILY": Plan(6_000, 12_000, 35_000, 0, 0),
    "SENIOR": Plan(5_000, 10_000, 30_000, 20, 0),
}

NON_PAYABLE = ["admission kit", "toiletr", "attendant", "documentation charge", "glove", "telephone", "cosmetic"]
PROPORTIONATE = ["nursing", "doctor", "surgeon", "anaesthe", "anesthe", "ot charge", "operation theatre"]
KNOWN_PAYABLE = ["pharmacy", "medicine", "implant", "consumable", "diagnostic", "investigation", "lab"]
WAIT_24_MONTHS = {
    "cataract": r"cataract",
    "inguinal hernia": r"inguinal|hernia",
    "knee replacement": r"knee (?:joint )?replacement|\btkr\b|knee arthroplasty",
    "hysterectomy": r"hysterectomy",
    "kidney stones": r"kidney stone|renal (?:stone|calcul)|ureteric (?:stone|calcul)|nephrolithiasis|urolithiasis|lithotripsy",
}
ACCIDENT = r"fracture|accident|injury|trauma|burn|dislocation"

# A claim that loses 5% or less, only to non-payable items, is still "approve".
# The gold set does this: 1.5% lost = approve, 9.1% lost = partial.
APPROVE_TOLERANCE = Fraction(5, 100)


@dataclass
class ClaimFacts:
    plan: str
    sum_insured: int
    policy_start: date
    age: int                    # at admission
    admission: date
    discharge: date | None
    diagnosis: str
    procedure: str
    items: list[dict]           # [{name, amount}]
    room_rate: float | None = None
    room_days: int | None = None
    room_is_icu: bool = False   # the bill's Room line says ICU
    says_daycare: bool = False  # the discharge summary says "day care"
    network: bool | None = None # None = not known
    fraud: list[str] = field(default_factory=list)


def add_months(day: date, months: int) -> date:
    years, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + years, month + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def rupees(value) -> int:
    """Round half up to whole rupees."""
    return int(Fraction(value) + Fraction(1, 2))


def show(value) -> str:
    """Indian comma style: 1,03,700"""
    digits = str(rupees(value))
    head, tail = digits[:-3], digits[-3:]
    head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head)
    return f"₹{head},{tail}" if head else f"₹{tail}"


def claim_type(facts: ClaimFacts, version: RuleVersion) -> str:
    same_day = facts.discharge is not None and facts.discharge == facts.admission
    return "daycare" if version.daycare and (facts.says_daycare or same_day) else "inpatient"


def waiting_period(facts: ClaimFacts) -> tuple[str, str] | None:
    """Return (clause, reason) if the claim falls inside a waiting period."""
    treatment = f"{facts.diagnosis} {facts.procedure}".lower()
    if facts.admission < facts.policy_start:
        return "3.1", "Admission is before the policy started"
    for name, pattern in WAIT_24_MONTHS.items():
        if re.search(pattern, treatment) and facts.admission < add_months(facts.policy_start, 24):
            return "3.2", f"{name.capitalize()} is covered only after 24 months; the policy started on {facts.policy_start}"
    if (facts.admission - facts.policy_start).days < 30 and not re.search(ACCIDENT, treatment):
        return "3.1", f"Illness within 30 days of the policy start on {facts.policy_start}"
    return None


def adjudicate(facts: ClaimFacts) -> dict:
    version = version_for(facts.admission)
    plan = PLANS[facts.plan.upper()]
    kind = claim_type(facts, version)
    billed = sum(Fraction(str(i["amount"])) for i in facts.items)
    lines, steps, clauses, reasons, notes = [], [], set(), [], []

    def cite(number):
        clauses.add(number)
        return number

    # 1. Waiting period: nothing is payable.
    wait = waiting_period(facts)
    if wait:
        clause, reason = wait
        lines = [dict(name=i["name"], billed=rupees(Fraction(str(i["amount"]))), payable=0, clause=clause, reason=reason) for i in facts.items]
        reasons.append(f"{reason} (clause {clause})")
        return finish(facts, version, kind, billed, Fraction(0), lines, steps, [clause], reasons, notes)

    # 2. Room rent limit and the share it leaves.
    normal = plan.room_limit or Fraction(facts.sum_insured, 100)
    icu = plan.icu_limit or Fraction(facts.sum_insured * 2, 100)
    share = Fraction(1)
    room_payable = {}
    for index, item in enumerate(facts.items):
        name = item["name"].lower()
        is_icu = "icu" in name or "intensive" in name or ("room" in name and facts.room_is_icu)
        if not (is_icu or "room" in name):
            continue
        amount = Fraction(str(item["amount"]))
        days = facts.room_days
        if not days and facts.discharge:
            days = max((facts.discharge - facts.admission).days, 1)
        days = days or 1
        rate = Fraction(str(facts.room_rate)) if facts.room_rate and "room" in name else amount / days
        limit = icu if is_icu else normal
        if kind == "daycare":
            room_payable[index] = (amount, cite("CR-1"), "Day-care claim: no room-rent limit")
        elif rate > limit:
            share = min(share, limit / rate)
            room_payable[index] = (min(amount, limit * days), cite("4.1"),
                f"Limit is {show(limit)} a day; {show(rate)} was charged. {show(limit)} × {days} days")
        else:
            room_payable[index] = (amount, "4.1", f"Within the limit of {show(limit)} a day")

    # 3. Each bill line.
    total = Fraction(0)
    for index, item in enumerate(facts.items):
        name, amount = item["name"].lower(), Fraction(str(item["amount"]))
        if any(word in name for word in NON_PAYABLE):
            paid, clause, reason = Fraction(0), cite("5.1"), "Listed as a non-payable item"
        elif index in room_payable:
            paid, clause, reason = room_payable[index]
        elif any(word in name for word in PROPORTIONATE) and share < 1:
            paid, clause = Fraction(rupees(amount * share)), cite("4.2")  # whole rupees per line
            reason = f"Reduced in the same share as the room rent ({float(share) * 100:.2f}%)"
        else:
            paid, clause, reason = amount, "2.1", "Covered hospital expense"
            if not any(word in name for word in PROPORTIONATE + KNOWN_PAYABLE):
                reason = "Not in the known item list; paid, but please check"
                notes.append(f"Please check the item '{item['name']}'")
        total += paid
        lines.append(dict(name=item["name"], billed=rupees(amount), payable=rupees(paid), clause=clause, reason=reason))
    steps.append(dict(label="Total of payable lines", amount=rupees(total), clause="2.1"))
    if share < 1:
        reasons.append("Room rent above the limit, so linked charges are reduced (clauses 4.1, 4.2)")

    # 4. Cataract sub-limit.
    if re.search(WAIT_24_MONTHS["cataract"], f"{facts.diagnosis} {facts.procedure}".lower()) and total > plan.cataract_limit:
        total = Fraction(plan.cataract_limit)
        steps.append(dict(label=f"Cataract limit {show(total)} per eye", amount=rupees(total), clause=cite("4.3")))
        reasons.append(f"Cataract sub-limit INR {plan.cataract_limit:,} (clause 4.3)")
        if re.search(r"both eyes|bilateral", f"{facts.diagnosis} {facts.procedure}".lower()):
            notes.append("Both eyes may be treated; the limit is per eye")

    # 5. Never more than the sum insured.
    if total > facts.sum_insured:
        total = Fraction(facts.sum_insured)
        steps.append(dict(label="Limited to the sum insured", amount=rupees(total), clause=cite("1.3")))
        reasons.append("Limited to the sum insured (clause 1.3)")

    # 6. Co-pay, last of all. Percentages are added first, then capped.
    age_copay = plan.copay if facts.age >= plan.copay_from_age else 0
    extra = version.non_network_copay if facts.network is False else 0
    copay = min(age_copay + extra, version.max_copay)
    if copay:
        total = total * (100 - copay) / 100
        parts = []
        if age_copay:
            parts.append(f"{age_copay}% (clause {cite('6.1')})")
        if extra:
            parts.append(f"{extra}% non-network hospital (clause {cite('CR-2')})")
        text = "Co-pay " + " + ".join(parts)
        if age_copay + extra > copay:
            text += f", capped at {copay}%"
        steps.append(dict(label=text, amount=rupees(total), clause="CR-2" if extra else "6.1"))
        reasons.append(text)

    if version.non_network_copay and facts.network is None:
        notes.append("NETWORK_UNKNOWN")
    return finish(facts, version, kind, billed, total, lines, steps, sorted(clauses), reasons, notes)


def finish(facts, version, kind, billed, total, lines, steps, clauses, reasons, notes) -> dict:
    payable = rupees(total)
    small_items_only = not (set(clauses) - {"5.1", "CR-1"})
    if facts.fraud:
        decision = "query"
        reasons = [f"{f} (clause 7.4)" for f in facts.fraud] + reasons
    elif payable == 0:
        decision = "reject"
    elif "NETWORK_UNKNOWN" in notes:
        decision = "query"
        reasons = ["Is this a network hospital? An officer must set it (clause CR-2)"] + reasons
    elif small_items_only and billed - total <= billed * APPROVE_TOLERANCE:
        decision = "approve"
    else:
        decision = "partial"
    if not reasons:
        reasons = ["Payable as per policy"]
    if version.daycare:
        reasons = [f"Claim type: {'day-care' if kind == 'daycare' else 'inpatient'}"] + reasons
    return dict(decision=decision, payable_amount=payable, total_billed=rupees(billed), claim_type=kind,
                rules_version=version.name, lines=lines, steps=steps, clauses=clauses,
                reason="; ".join(reasons), notes=[n for n in notes if n != "NETWORK_UNKNOWN"])
