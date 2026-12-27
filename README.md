# Starr Health claims copilot

Reads health-insurance claim papers, works out the payable amount with a reason for every bill line, points out possible
fraud, and sends the officer's decision to the core system.

- [ARCHITECTURE.md](ARCHITECTURE.md): how it works, the choices made, data in India, and the pilot plan
- [CHANGELOG.md](CHANGELOG.md): the 2027 change request
- [WALKTHROUGH.md](docs/WALKTHROUGH.md): a plain-words guide to the code

## Results

Made with `python evals/run.py`. The run uses the real page reading, checks and rules on all 60 sample claims plus 10 new
claims for the 2027 rules.

| | Gold set (20) | New claims (10) |
|---|---|---|
| Field score (F1) | 1.00 | 1.00 |
| Payable amount exactly right | 20 / 20 | 10 / 10 |
| Average amount error | ₹0 | ₹0 |
| Decision right | 20 / 20 | 10 / 10 |

**Fraud:** 8 of 8 planted cases caught, 0 false alarms across 70 claims.
Only 2 of the planted cases are confirmed by the gold set. We found 5 more by comparing the pages, and planted 1 ourselves.

**Cost:** ₹0 per claim for reading and rules, as they run on our own server. The AI note was off in this run.

**Change request, before and after** (same 10 new claims):

| Group | Old rules only | With the 2027 rules |
|---|---|---|
| Day-care | 2 / 4 | 4 / 4 |
| Non-network hospital | 0 / 2 | 2 / 2 |
| Both together | 0 / 2 | 2 / 2 |
| Admitted 31 Dec 2026 (must not change) | 2 / 2 | 2 / 2 |
| **Average amount error** | **₹3,319** | **₹0** |

**What these numbers do not show.** We built the reader while looking at the sample pages, and we drew the 10 new claims
ourselves in the same style. Real bills will vary more.

Average time per step is in `evals/results.json`. That run reads several claims at once on 4 cores, so one claim alone is faster.

## Run it

```bash
docker compose up -d --build
```

Open http://localhost:8000. The 60 sample claims load by themselves.

Without Docker you need Python 3.12+, Node 22 and Tesseract 5:

```bash
pip install -r backend/requirements.txt
```
```bash
cd frontend && npm ci && npm run build
```
```bash
cd backend && SEED_DEMO=true EVAL_HOOK_ENABLED=true uvicorn app.main:app
```

Settings are listed in [.env.example](.env.example).

## Check it

```bash
pip install -r backend/requirements-dev.txt
```
```bash
cd backend && python -m pytest
```
```bash
python evals/run.py && python evals/run.py --before
```

## Test hook

Turned on with `EVAL_HOOK_ENABLED=true`.

```bash
curl -X POST http://localhost:8000/api/eval/claims -H 'Content-Type: application/json' \
  -d '{"claim_id": "T1", "policy_number": "STH2400074", "files": ["https://..."], "network": true}'
```

It returns `{"status_url": "..."}`. Ask that address until `status` is `ready` or `failed`.
