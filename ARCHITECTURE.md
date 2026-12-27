# Architecture and rollout plan

## The problem

Starr Health handles 40,000 claims a month. An officer reads 10 to 40 pages for each one, and a decision takes 4 days.
The copilot reads the pages, applies the policy rules, points out anything odd and suggests an amount.
**The officer always makes the decision.**

## How a claim moves through the system

```
files (upload or test hook)
   │  saved in a queue in the database
   ▼
1 Read pages      straighten, OCR (Tesseract), decide page type, pick out fields with their position
   │              ◄── at the same time: member details from the SOAP core system
   ▼
2 Fraud checks    reused bill, impossible dates, wrong total, name or age mismatch
   ▼
3 Rules engine    plain Python; the admission date picks the 2026 or 2027 rules
   ▼
4 AI note         explains the clauses, with quotes that are checked against the policy text
   ▼
5 Officer screen  approve or override with a reason
   ▼
6 Outbox          sends the decision to the core system, then reads it back to confirm
```

Every automatic and human step is written to the audit log.

| Part | File | Job |
|---|---|---|
| Page reading | `ocr.py`, `extract.py` | Text with positions, page type, fields |
| Rules | `rules.py`, `clauses.py` | Amounts, reasons, clause text |
| Fraud | `fraud.py` | Four checks |
| AI helper | `llm.py`, `ai_reader.py` | Notes, chat, and a backup reader for unclear pages |
| Core system | `core_soap.py` | Sessions, retries, safe repeats |
| Flow | `pipeline.py` | Queue, retries, outbox |
| Web API | `main.py` | Test hook and officer screen |
| Storage | `db.py` | SQLite tables and audit log |

## Main choices

**What we kept away from the AI.** Every rupee, every date rule and every fraud flag. These need the same answer every
time and must be explainable to a regulator. The AI explains a result and may point out a clause to look at.
It cannot change an amount. A quote that is not word for word in the policy is thrown away.

**AI as a backup reader.** Our own patterns read every page first, up to three times. Only if a needed field is missing, the
bill does not add up, or the page type is unclear, the page's text goes to the AI. It may only copy: a value that is not
printed on the line it names is dropped. It can add a missed line but not change or remove one we read, so it cannot hide
a wrong total. The officer sees which values the AI read. `LLM_STRUCTURE=false` turns this off.

**How an officer can trust a number.** Each bill line shows its amount, the reason and the clause. Clicking a value
shows the exact spot on the page. If something could not be read, the claim goes to an officer instead of being guessed.

**Few false alarms.** Before raising a name, age, date or total flag, the page is read three different ways.
If any reading explains the difference, there is no flag. This matters because OCR can read "52" as "2".

**Reused bills.** A bill is compared with claims that arrived earlier, by bill number and hospital, or by the same
patient, date and items. Only the later claim is flagged.

**Failures.** A claim that hits an error is tried up to 3 times with longer waits. Pages already read are kept.
After a restart, unfinished claims go back in the queue.

**Core system.** Sessions are renewed before the 5-minute and 25-call limits. Each decision has one fixed `RequestId`,
so sending it again after a lost reply cannot create a second payment. The decision and its outbox entry are saved
together. After sending, the status is read back and compared.

**Why SQLite.** One small server is enough for a 5-officer pilot and is easy to install. For all 40,000 claims a month we
would move to PostgreSQL and run several readers side by side.

## Readings of the brief that we chose

These should be confirmed with Starr Health.

- **Approve or part-pay.** The gold set says "approve" when only small non-payable items are removed (up to 1.5%), and
  "partial" at 9.1%. We draw the line at 5%.
- **Total billed** is the sum of the bill lines, as in the gold set, even when the printed total differs.
- **Waiting period** ends on the 24-month date itself, as in gold claim CLM016.
- **Age** is worked out from the date of birth on the admission date, as clause 6.1 says.
- **Impossible discharge date.** We show an estimate from the room days on the bill, marked as an estimate, and flag the claim.
- **Network not known** (2027 claims): the claim goes to an officer, who sets it.

## Keeping data in India

- The app, database and files run on one server, meant for an Indian region or Starr's own data centre
  (`docker compose up`).
- OCR runs on that same server. Page images are not sent anywhere unless `LLM_VISION` is turned on.
- The AI helper is optional. For the notes it gets the diagnosis, ages, dates and bill lines, but no name or policy number.
  The officer chat and the backup reader send page text, which includes the name. `LLM_VISION` sends page images.
  **With real claims, all of these must use a model hosted in India.**
- The public demo uses made-up claims only. If it runs on a host outside India, that is acceptable for the demo and not
  for real claims.

## Not ready for real claims yet

- **No sign-in.** Officers pick their name from a list. Production needs Starr's own sign-in and roles.
- Files and the database are not encrypted by the app. Use an encrypted disk.
- There is no rule for deleting old data yet.
- Earlier payments in the same policy year are not known to us, so the sum insured is checked per claim only.

## Rollout plan: 5 officers, 6 weeks

| Weeks | What happens | Move on when |
|---|---|---|
| 1 | Set up in India, connect the core test system, train the officers | Sign-in, backup and security checks pass |
| 2–3 | **Silent run.** Officers work as usual; the copilot's answers are compared afterwards | 95% of amounts match on 500 claims |
| 4–5 | **Side by side.** Officers see suggestions and decide each claim | Override rate under 10%, no wrong payment caused by the tool |
| 6 | Review with Starr's claims and compliance teams | Go or no-go for the next 25 officers |

To stop at any time, officers go back to the current way of working. Decisions already sent stay in the core system.

**Success numbers**

| Measure | Today | Pilot goal |
|---|---|---|
| Time from received to decided | 4 days | Under 1 day |
| Officer time per claim | Measure in week 1 | Half |
| Amount matches the final decision | – | 95% or more |
| Planted or known fraud caught | – | 90% or more, with under 5% false alarms |

**Main risks**

| Risk | What we do |
|---|---|
| A page is read wrongly | Second and third reading, totals checked against lines, doubt goes to an officer |
| Officers click "accept" without looking | Override rate is tracked; recheck a random 5% of accepted claims |
| Real bills look different from the samples | Silent run first; add new layouts and item names before going live |
| Core system is slow or down | Saved member details, outbox with retries |
| Rules change again | A new dated rule version with its own tests |
| Text in a document tries to steer the AI | The AI cannot change amounts, and its quotes are checked |
