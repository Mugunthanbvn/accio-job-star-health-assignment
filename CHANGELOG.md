# Changelog

## 27 Dec 2026: AI as a backup reader

- When our own code cannot read a page well, the AI helper points at the right lines of its text.
- Every value is checked against the page before it is used, and the officer sees which values came from the AI.
- Why: hospitals use many bill layouts, and fixed patterns cannot know them all.

## 27 Dec 2026: Starr Health change request for the 2027 policy year

Both changes apply to claims **admitted on or after 1 Jan 2027**. Earlier admissions keep the old rules.

**What changed**

- **Day-care claims.** A claim is day-care when the discharge summary says "day care" or "day-care", or when
  admission and discharge are on the same date. Room-rent capping and the linked deduction do not apply.
  Non-payables, waiting periods, the cataract limit and co-pay still do.
- **Non-network co-pay.** A hospital outside the network adds 15% to any age co-pay. The total never goes above 30%.
- The officer screen shows the claim type and the rule year. An officer can set the network status when it is not
  known, and can save it for that hospital.
- The test hook result has one new field, `claim_type`.
- Ten new test claims and tests for the 31 Dec / 1 Jan cut-off.

**Why**

Starr Health approved both changes for its new policy year.

**How it was rolled out without breaking waiting claims**

- Both rule versions sit side by side in `backend/app/rules.py`. The admission date picks one, never today's date.
- A claim already in the queue, or looked at again later, therefore gets the same amount as before.
- Every result stores the rule version it used.
- The 20 gold claims give the same answers before and after the change.
