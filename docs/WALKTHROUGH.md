# Walkthrough guide

A short guide to help you explain the code. Read each file next to its section here.

## The story in one minute

A claim comes in with files. A background thread takes it from the queue. It straightens each page and reads the text.
Simple patterns pick out the fields. At the same time we ask the core system about the member. Fraud checks run, then the
rules engine works out the amount. An officer approves or overrides, and the decision goes to the core system.

## Read the code in this order

1. **`rules.py`**: start here. `VERSIONS` holds the two rule years. `adjudicate()` goes in this order: waiting period, room
   limit, each line, cataract limit, sum insured, co-pay.
2. **`ocr.py`**: `straighten()` cuts off the table around a photo and fixes the tilt. `read_lines()` runs Tesseract.
3. **`extract.py`**: `classify()` finds the page type. `parse_page()` picks out fields and bill lines. `problems()` says what is
   missing, which decides if the page is read again.
   If that fails, **`ai_reader.py`** asks the AI to point at the right lines. `is_printed()` drops anything not on the page.
4. **`fraud.py`**: four checks, each needing proof from every reading.
5. **`pipeline.py`**: `process()` runs the steps. `assess()` joins fields, checks and rules. `run_one()` handles retries.
   `push_one()` sends a decision and checks it.
6. **`core_soap.py`**: `_session()` logs in, `call()` retries.
7. **`main.py`** and **`frontend/src/ClaimView.jsx`**: the web side.

## Work one example by hand: CLM008

- Smart plan, sum insured ₹5,00,000, so the room limit is 1% = ₹5,000 a day.
- The room cost ₹7,000 for 5 days. We pay 5 × 5,000 = ₹25,000.
- The share is 5,000 / 7,000 = 71.43%. Nursing 4,000 becomes 2,857. Doctor 6,000 becomes 4,286.
- Pharmacy, tests and consumables are paid in full: 3,100 + 4,400 + 4,100.
- Cosmetic and telephone charges are not payable.
- Total: **₹43,743**. The printed total is ₹97,250 but the lines add up to ₹57,250, so it goes to an officer.

## Questions you may get

**What did you keep out of the AI, and why?** Amounts, dates and fraud flags. The same claim must give the same answer
every time, and we must be able to show why.

**How can an officer trust a number?** Each line has a reason and a clause. One click shows the place on the page.

**How did you roll out the change without breaking waiting claims?** Two rule versions side by side, picked by admission date.
A claim admitted on 31 Dec 2026 gets the old rules even if we process it in February.

**Why cap after adding?** 20% + 15% = 35%, and the client said never above 30%. On ₹50,000 we pay ₹35,000.

**What if the core system's reply is lost?** We send again with the same `RequestId`. It returns the first result.

**What if two officers decide at once?** The database update only works if the claim is undecided. The second officer gets a message.

**How do you avoid false fraud alarms?** Three readings of the page. One reading that fits is enough to drop the flag.

**What does the AI do?** It is a backup reader for pages our code cannot make sense of, and it can only copy what is
printed. It also explains the clauses and answers questions about one claim. Its quotes are checked against
the policy text.

**What is weakest?** No real sign-in yet, and it was only tested on bills in this style. The 5% line between "approve" and
"partial" is our reading of the gold set.

## Small changes to practise

- Change the non-network co-pay to 20% and see which tests fail.
- Add a 2028 rule version with a 35% cap.
- Add "parking charges" to the non-payable list.
