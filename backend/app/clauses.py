"""Policy wording split into numbered clauses, so every reason can quote the real text."""
import re
from functools import lru_cache
from pathlib import Path

FOLDER = Path(__file__).parent / "policies"

# Client change request, valid for admissions from 1 Jan 2027. Not in the policy PDFs yet.
CHANGE_REQUEST = {
    "CR-1": "Day-care claims. For admissions on or after 1 Jan 2027, room-rent capping and its proportionate "
            "deduction do not apply to day-care claims. Non-payables, waiting periods, the cataract "
            "sub-limit and co-pay still apply.",
    "CR-2": "Non-network co-pay. For admissions on or after 1 Jan 2027, a claim from a non-network hospital "
            "carries a 15% co-pay, added to any age co-pay, never above 30% in total.",
}


@lru_cache
def policy_clauses(plan: str) -> dict[str, str]:
    text = (FOLDER / f"{plan.lower()}.txt").read_text()
    text = re.sub(r"\s+", " ", text)
    parts = re.split(r"(?<![\d.])(?=[1-7]\.\d\s[A-Z])", text)
    clauses = {}
    for part in parts:
        match = re.match(r"([1-7]\.\d)\s(.*)", part)
        if match:
            # Drop the next section's heading if it was glued to the end ("... 5. Exclusions")
            clauses[match.group(1)] = re.sub(r"\s[1-7]\. [A-Z][a-z ]+$", "", match.group(2).strip())
    return clauses


def clause_text(plan: str, number: str) -> str:
    return CHANGE_REQUEST.get(number) or policy_clauses(plan).get(number, "")
