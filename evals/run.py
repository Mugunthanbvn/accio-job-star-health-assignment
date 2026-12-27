"""Runs the evals from start to end with the real pipeline (OCR, checks, rules) and writes evals/results.json.

    python evals/run.py            normal run
    python evals/run.py --before   the same claims with only the old (2026) rules, for the before/after table

Policies come from the saved copy, so a run does not depend on the slow sandbox.
"""
import json
import os
import statistics
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "backend"), str(HERE)]
work = Path(tempfile.mkdtemp())
os.environ.update(DATA_DIR=str(work), SEED_DEMO="false")

import gzip

import new_cases
from app import config, db, pipeline, rules

FIELDS = ["patient_name", "admission_date", "discharge_date", "diagnosis", "total_billed"]
# Planted cases in the 60-claim pack. Found by comparing pages, then checked by eye. The gold set confirms the first two.
PLANTED = {"CLM008": ["total_mismatch"], "CLM016": ["impossible_dates"], "CLM023": ["name_age_mismatch"], "CLM032": ["duplicate_bill"],
           "CLM041": ["total_mismatch"], "CLM049": ["name_age_mismatch"], "CLM056": ["duplicate_bill"]}


def score(expected: list[dict], got: dict) -> dict:
    right = missing = wrong = 0
    for e in expected:
        for name in FIELDS:
            value = got[e["claim_id"]]["total_billed"] if name == "total_billed" else (got[e["claim_id"]]["fields"][name] or {}).get("value")
            if value is None:
                missing += 1
            elif str(value).lower() == str(e[name]).lower():
                right += 1
            else:
                wrong += 1
    precision, recall = right / max(right + wrong, 1), right / (right + wrong + missing)
    errors = [abs(got[e["claim_id"]]["payable_amount"] - e["payable_amount"]) for e in expected]
    return dict(claims=len(expected), field_f1=round(2 * precision * recall / max(precision + recall, 1e-9), 4),
                payable_exact=sum(x == 0 for x in errors), payable_average_error=round(statistics.mean(errors), 1),
                decision_right=sum(got[e["claim_id"]]["decision"] == e["decision"] for e in expected),
                misses=[dict(claim=e["claim_id"], expected=[e["decision"], e["payable_amount"]], got=[got[e["claim_id"]][k] for k in ("decision", "payable_amount")])
                        for e, x in zip(expected, errors) if x or got[e["claim_id"]]["decision"] != e["decision"]])


def main():
    before = "--before" in sys.argv
    if before:
        rules.VERSIONS[:] = rules.VERSIONS[:1]
    db.init()
    saved = json.loads(gzip.decompress(config.SEED_FILE.read_bytes()))
    with db.write() as con:
        con.executemany("INSERT INTO policies VALUES(?,?,?)", [(n, d, db.now()) for n, d in saved["policies"]])
    with zipfile.ZipFile(config.PACK_ZIP) as pack:
        index = json.loads(pack.read("claims_index.json"))
        gold = json.loads(pack.read("gold_set_20.json"))
        jobs = [(c["claim_id"], c["policy_number"], None, [(f, pack.read(f"claims/{c['claim_id']}/{f}")) for f in c["files"]]) for c in index]
    names = new_cases.build(work / "new")
    jobs += [(c["claim_id"], c["policy_number"], c["network"], [(f, (work / "new" / c["claim_id"] / f).read_bytes()) for f in names[c["claim_id"]]])
             for c in new_cases.CASES]
    refs = {}
    for claim_id, policy, network, files in jobs:
        saved_files = [dict(zip(("name", "path", "sha"), (name, *pipeline.save_file("", data)))) for name, data in files]
        refs[claim_id] = pipeline.add_claim(claim_id, policy, network, "eval", saved_files)
    # Claims run side by side to save time; duplicates are judged by arrival order, so all claims
    # with a shared bill must be saved first. A second look at the end settles those.
    with ThreadPoolExecutor(config.PAGE_WORKERS) as lanes:
        list(lanes.map(lambda ref: (db_mark(ref), pipeline.run_one(ref)), refs.values()))
    got = {}
    for claim_id, ref in refs.items():
        row = db.one("SELECT * FROM claims WHERE id=?", ref)
        if row["status"] != "ready":
            sys.exit(f"{claim_id} did not finish: {row['error']}")
        got[claim_id] = pipeline.recalculate(ref)

    new = new_cases.CASES
    planted = PLANTED | {c["claim_id"]: c["fraud_flags"] for c in new if c["fraud_flags"]}
    want, have = {(c, f) for c, fs in planted.items() for f in fs}, {(c, f) for c, r in got.items() for f in r["fraud_flags"]}
    groups = {g: [c for c in new if c["group"] == g] for g in dict.fromkeys(c["group"] for c in new)}
    tokens = sum(r["ai"]["tokens"] for r in got.values())
    report = dict(
        rules="2026 only" if before else "by admission date", gold=score(gold, got), new=score(new, got),
        new_by_group={g: f"{sum(got[c['claim_id']]['payable_amount'] == c['payable_amount'] and got[c['claim_id']]['decision'] == c['decision'] for c in cs)}/{len(cs)}" for g, cs in groups.items()},
        claim_type_right=sum(got[c["claim_id"]]["claim_type"] == c["claim_type"] for c in new),
        fraud=dict(planted=len(want), caught=len(want & have), false_alarms=sorted(have - want), missed=sorted(want - have), claims=len(got)),
        seconds_per_step={r["step"]: round(r["ms"] / 1000, 2) for r in db.rows("SELECT step, AVG(ms) ms FROM timings GROUP BY step ORDER BY MIN(rowid)")},
        rupees_per_claim_ai=round(tokens / 1000 * config.LLM_RUPEES_PER_1K_TOKENS / len(got), 4), ai_tokens=tokens)
    (HERE / ("results_before.json" if before else "results.json")).write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report, indent=1))


def db_mark(ref):
    with db.write() as con:
        con.execute("UPDATE claims SET status='processing', attempts=1 WHERE id=?", (ref,))


if __name__ == "__main__":
    main()
