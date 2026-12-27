"""Runs one claim through every step. A background thread takes claims from the database queue."""
import hashlib
import ipaddress
import json
import re
import socket
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse

import httpx

from . import ai_reader, config, core_soap, db, extract, fraud, llm, ocr, rules

pool = ThreadPoolExecutor(config.PAGE_WORKERS, thread_name_prefix="page")
side = ThreadPoolExecutor(4, thread_name_prefix="side")
wake = threading.Event()


class BadInput(Exception):
    """Trying again will not help."""


# ---------- taking claims in ----------

def add_claim(claim_id: str, policy_number: str, network: bool | None, source: str, files: list[dict],
              received_at: str | None = None) -> str:
    """files: [{name, url}] to download later, or [{name, path, sha}] already saved."""
    ref = uuid.uuid4().hex[:16]
    with db.write() as con:
        con.execute("INSERT INTO claims(id,claim_id,policy_number,network,source,status,step,received_at) VALUES(?,?,?,?,?,?,?,?)",
                    (ref, claim_id, policy_number.strip().upper(), network, source, "queued", "Waiting", received_at or db.now()))
        for f in files:
            con.execute("INSERT INTO files(claim_ref,name,url,path,sha) VALUES(?,?,?,?,?)",
                        (ref, f["name"], f.get("url"), f.get("path"), f.get("sha")))
        db.audit(con, dict(id=ref, claim_id=claim_id), "system", "claim_received", dict(source=source, files=[f["name"] for f in files]))
    wake.set()
    return ref


def save_file(ref: str, data: bytes) -> tuple[str, str]:
    if len(data) > config.MAX_FILE_MB * 1024 * 1024:
        raise BadInput(f"A file is larger than {config.MAX_FILE_MB} MB")
    sha = hashlib.sha256(data).hexdigest()
    path = config.DATA_DIR / "files" / sha
    if not path.exists():
        partial = path.with_name(f"{sha}.{uuid.uuid4().hex}.part")
        partial.write_bytes(data)
        partial.replace(path)
    return str(path), sha


def check_url(url: str):
    """Only public web addresses, so nobody can use us to read private servers."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BadInput("File links must start with http or https")
    if config.ALLOW_LOCAL_URLS:
        return
    for info in socket.getaddrinfo(parts.hostname, parts.port or 443):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise BadInput("This file link points to a private address")


def download(url: str) -> bytes:
    limit = config.MAX_FILE_MB * 1024 * 1024
    for attempt in range(1, 5):
        try:
            target = url
            for _ in range(5):   # follow redirects by hand, checking each address
                check_url(target)
                with httpx.stream("GET", target, timeout=40) as reply:
                    if reply.is_redirect:
                        target = urljoin(target, reply.headers["location"])
                        continue
                    if reply.status_code in (400, 401, 403, 404, 410):
                        raise BadInput(f"A file link returned {reply.status_code}")
                    reply.raise_for_status()
                    data = bytearray()
                    for chunk in reply.iter_bytes():
                        data += chunk
                        if len(data) > limit:
                            raise BadInput(f"A file is larger than {config.MAX_FILE_MB} MB")
                    return bytes(data)
            raise BadInput("Too many redirects")
        except (httpx.HTTPError, socket.gaierror):
            if attempt == 4:
                raise
            time.sleep(2 ** (attempt - 1))


# ---------- reading pages ----------

def flat(page: dict) -> dict:
    """One reading, reduced to the plain values the checks compare."""
    values = {k: v["value"] for k, v in page["fields"].items()}
    values["total"] = page["total"]["value"] if page["total"] else None
    values["sum"] = sum(i["amount"] for i in page["items"])
    return values


def read_page(image, everything: bool = False) -> dict:
    """Read a page up to three ways. Stop at the first clean reading unless `everything` is asked for."""
    image = ocr.straighten(image)
    best, reads = None, []
    for variant in range(3):
        lines = ocr.read_lines(image, variant)
        kind = extract.classify(lines)
        page = extract.parse_page(lines, kind)
        issues = extract.problems(page, kind)
        known = kind != "other" or extract.is_lab_report(lines)
        if known:
            reads.append((kind, flat(page)))
        score = (0 if known else 10) + len(issues)
        if best is None or score < best["score"]:
            best = dict(kind=kind, lines=lines, issues=issues, score=score, lab=extract.is_lab_report(lines), **page)
        if score == 0 and not everything:
            break
    best["reads"] = [values for kind, values in reads if kind == best["kind"]]
    better = ai_reader.improve(best, best["lines"])
    if better is not best:
        if better["kind"] != best["kind"]:
            better["reads"] = []
        if flat(better) != flat(best):   # the AI-assisted reading counts as one more reading in the fraud checks
            better["reads"] = better["reads"] + [flat(better)]
        best = better
    missing = [f for f in best["issues"] if f in extract.NEEDED[best["kind"]]]
    if missing and best["kind"] in ("bill", "discharge"):
        for name, value in llm.read_fields(image, missing).items():
            value = extract.parse_date(str(value)) if name.endswith("_date") else value
            if value:
                best["fields"][name] = dict(value=value, raw=str(value), box=None, conf=50, by="ai")
    best.update(size=list(image.size), full=everything or len(reads) == 3)
    return best


def read_file(file: dict, everything: bool = False) -> list[dict]:
    """Read all pages of a file. Results are kept by file content, so a retry never repeats finished work."""
    cached = {r["page"]: json.loads(r["reading"]) for r in db.rows("SELECT * FROM page_cache WHERE sha=?", file["sha"])}
    count = cached[0]["count"] if 0 in cached else None
    if count == len(cached) and (not everything or all(p["full"] for p in cached.values())):
        return [cached[i] for i in range(count)]
    try:
        images = list(ocr.load_pages(file["path"]))
    except Exception as error:
        raise BadInput(f"Cannot open {file['name']}: {type(error).__name__}")
    readings = [read_page(image, everything) for image in images]
    with db.write() as con:
        for number, reading in enumerate(readings):
            reading["count"] = len(readings)
            con.execute("INSERT OR REPLACE INTO page_cache VALUES(?,?,?)", (file["sha"], number, json.dumps(reading, ensure_ascii=False)))
    return readings


def number_pages(files: list[dict], readings: list[list[dict]]) -> list[dict]:
    pages = []
    names = dict(bill="Bill", discharge="Discharge summary", id="ID card", prescription="Prescription", other="Other page")
    for file, group in zip(files, readings):
        for index, page in enumerate(group):
            number = len(pages) + 1
            label = "Lab report" if page["lab"] and page["kind"] == "other" else names[page["kind"]]
            pages.append(dict(page, number=number, file_id=file["id"], file=file["name"], index=index, label=f"{label} (page {number})"))
    return pages


# ---------- putting the claim together ----------

def policy_for(number: str) -> dict:
    saved = db.one("SELECT * FROM policies WHERE policy_number=?", number)
    if saved and datetime.fromisoformat(saved["fetched_at"]) > datetime.now(timezone.utc) - timedelta(hours=24):
        return json.loads(saved["data"])
    try:
        policy = core_soap.client.get_policy(number)
    except core_soap.CoreError as error:
        if error.code in ("POLICY_NOT_FOUND", "INVALID_REQUEST"):
            raise BadInput(f"Policy {number} was not found in the core system")
        if saved:
            return json.loads(saved["data"])   # core is down: a day-old copy is better than nothing
        raise
    with db.write() as con:
        con.execute("INSERT OR REPLACE INTO policies VALUES(?,?,?)", (number, json.dumps(policy), db.now()))
    return policy


def age_on(day: date, birth: date) -> int:
    return day.year - birth.year - ((day.month, day.day) < (birth.month, birth.day))


def unique_bills(pages: list[dict]) -> list[dict]:
    """The same bill is often attached twice. Count it once, and keep its clearest copy."""
    chosen = {}
    for page in (p for p in pages if p["kind"] == "bill"):
        number = page["fields"].get("bill_no", {}).get("value")
        key = re.sub(r"\W", "", number).upper() if number else signature(page)
        if key not in chosen or len(page["issues"]) < len(chosen[key]["issues"]):
            chosen[key] = page
    seen, result = set(), []
    for page in chosen.values():
        if signature(page) not in seen:
            seen.add(signature(page))
            result.append(page)
    return result


def signature(page: dict) -> str:
    return json.dumps(sorted((i["name"], round(i["amount"])) for i in page["items"]))


def pick(pages: list[dict], name: str, kinds: list[str]) -> dict | None:
    """Take a field from the first kind of page that has it, and remember where it came from."""
    for kind in kinds:
        for page in pages:
            field = page["fields"].get(name) if page["kind"] == kind else None
            if field:
                return dict(value=field["value"], page=page["number"], box=field["box"], conf=field["conf"], by=field.get("by"))
    return None


def earlier_use(con, claim: dict, bill: dict, fields: dict) -> str | None:
    """Was this bill used in a claim that reached us first?"""
    first = first_received(con, claim)
    number = bill["fields"].get("bill_no", {}).get("value")
    for row in con.execute("SELECT * FROM bills WHERE claim_id != ? AND first_received < ? ORDER BY first_received", (claim["claim_id"], first)):
        same_number = number and clean_number(row["bill_no"]) == clean_number(number) and row["hospital"] == hospital_of(bill)
        same_content = (row["signature"] == signature(bill) and row["admission"] == fields["admission_date"]["value"]
                        and fraud.same_name(row["patient"], fields["patient_name"]["value"]))
        if same_number or same_content:
            return row["claim_id"]
    return None


def clean_number(text: str | None) -> str:
    return re.sub(r"\W", "", text or "").upper().replace("O", "0")


def first_received(con, claim: dict) -> str:
    """A claim sent again keeps its first arrival time, so a re-run does not flag the original."""
    return con.execute("SELECT MIN(received_at) t FROM claims WHERE claim_id=?", (claim["claim_id"],)).fetchone()["t"]


HOSPITAL_WORDS = r"hospital|clinic|centre|center|nursing home|medical|institute|healthcare"


def hospital_of(page: dict) -> str:
    for line in page["lines"][:4]:
        if re.search(HOSPITAL_WORDS, line["text"], re.I):
            return re.sub(r"\s+", " ", re.sub(r"[^A-Za-z&. ]", " ", line["text"])).strip()
    return ""


def all_flags(pages, policy, age) -> dict[str, list[str]]:
    return {"impossible_dates": fraud.date_flags(pages), "total_mismatch": fraud.total_flags(pages),
            "name_age_mismatch": fraud.name_age_flags(pages, policy["MemberName"], age)}


def assess(claim: dict, pages: list[dict], policy: dict) -> dict:
    """Fields -> fraud checks -> rules. Pure decisions; the slow work is already done."""
    bills = unique_bills(pages)
    kinds = ["bill", "discharge", "id", "prescription", "other"]
    fields = {name: pick(pages, name, order) for name, order in dict(
        patient_name=kinds, age=["bill", "discharge"], admission_date=kinds, discharge_date=kinds,
        diagnosis=["discharge", "bill"], procedure=["discharge", "bill"], bill_no=["bill"], policy_number=["id", "bill"]).items()}
    missing = [n for n in ("admission_date", "discharge_date", "diagnosis") if not fields[n]]
    if not bills:
        missing.append("bill")
    if fields["patient_name"]:
        name = fraud.tidy_name(fields["patient_name"]["value"])
        # Use the core system's spelling when the difference is only a reading slip.
        fields["patient_name"]["value"] = policy["MemberName"] if fraud.same_name(name, policy["MemberName"]) else name
    else:
        missing.append("patient_name")

    summary_text = " ".join(l["text"] for p in pages if p["kind"] == "discharge" for l in p["lines"])
    says_daycare = bool(re.search(r"\bday[\s-]*care\b", summary_text, re.I)) and not re.search(r"\bnot\s+(?:a\s+)?day[\s-]*care\b", summary_text, re.I)
    hospital = next((h for h in (hospital_of(b) for b in bills) if h), "")
    network, network_from = claim["network"], "claim"
    if network is None:
        known = db.one("SELECT * FROM hospitals WHERE name=?", hospital)
        network, network_from = (known["network"], f"hospital list, set by {known['set_by']}") if known else (None, "not known")
    items = [dict(i, page=b["number"]) for b in bills for i in b["items"]]
    base = dict(fields=fields, hospital=hospital, network=None if network is None else bool(network), network_from=network_from,
                plan=policy["Plan"].upper(), member={k: policy.get(k) for k in ("MemberName", "Age", "DateOfBirth", "SumInsured", "FirstPolicyStartDate")})

    if not fields["admission_date"] or not items:
        return dict(base, decision="query", payable_amount=0, total_billed=round(sum(i["amount"] for i in items)), claim_type="inpatient",
                    rules_version=None, lines=[], steps=[], clauses=["7.2"], flags={}, fraud_flags=[], notes=[],
                    reason=f"Could not find: {', '.join(missing)}. More documents are needed (clause 7.2)", facts={})

    admission = date.fromisoformat(fields["admission_date"]["value"])
    discharge = date.fromisoformat(fields["discharge_date"]["value"]) if fields["discharge_date"] else None
    age = age_on(admission, date.fromisoformat(policy["DateOfBirth"]))
    flags = all_flags(pages, policy, age)
    con = db.connect()
    try:
        reused = {earlier_use(con, claim, b, fields) for b in bills if fields["patient_name"]} - {None}
    finally:
        con.close()
    flags["duplicate_bill"] = [f"The bill was already sent with claim {other}" for other in sorted(reused)]
    flags = {k: v for k, v in flags.items() if v}

    room = next((b["fields"]["room"] for b in bills if "room" in b["fields"]), {})
    estimate = None
    if discharge and discharge < admission and room.get("days"):
        # The printed date cannot be right. The room days on the bill give the best estimate; the flag stays.
        printed, discharge = discharge, admission + timedelta(days=room["days"])
        estimate = f"Documents say discharged {printed}. {discharge} is an estimate from {room['days']} room day(s) on the bill"
        fields["discharge_date"] |= dict(value=str(discharge), estimated=True)
    facts = rules.ClaimFacts(
        plan=policy["Plan"], sum_insured=int(float(policy["SumInsured"])), policy_start=date.fromisoformat(policy["FirstPolicyStartDate"]),
        age=age, admission=admission, discharge=discharge,
        diagnosis=(fields["diagnosis"] or {}).get("value", ""), procedure=(fields["procedure"] or {}).get("value", ""),
        items=[dict(name=i["name"], amount=i["amount"]) for i in items], room_rate=room.get("rate"), room_days=room.get("days"),
        room_is_icu=bool(room.get("is_icu")), says_daycare=says_daycare, network=base["network"],
        fraud=[fraud.LABELS[f] for f in flags])
    result = rules.adjudicate(facts)
    for line, item in zip(result["lines"], items):
        line.update(page=item["page"], box=item["box"])

    by_ai = [n.replace("_", " ") for n, f in fields.items() if f and f.get("by") == "ai"] + [i["name"] for i in items if i.get("by") == "ai"]
    if by_ai:
        result["notes"].append(f"Read by AI, please check on the page: {', '.join(by_ai)}")

    doubts = [f"Could not read: {', '.join(missing)}"] if missing else []
    if "impossible_dates" not in flags:
        doubts += fraud.date_disagreement(pages)
    for bill in bills:
        if "sum" in bill["issues"] and "total_mismatch" not in flags:
            doubts.append(f"{bill['label']}: the bill lines could not be read reliably")
    if fields["policy_number"] and fields["policy_number"]["value"] != claim["policy_number"]:
        result["notes"].append(f"Documents show policy {fields['policy_number']['value']}, the claim says {claim['policy_number']}")
    if doubts and result["decision"] != "query":
        result["decision"] = "query"
        result["reason"] = "; ".join(doubts) + "; " + result["reason"]
    result["notes"] += doubts + ([estimate] if estimate else [])
    return dict(base, **result, flags=flags, fraud_flags=list(flags),
                facts=dict(diagnosis=facts.diagnosis, procedure=facts.procedure, age=age, admission=str(admission),
                           discharge=str(discharge), policy_start=str(facts.policy_start), sum_insured=facts.sum_insured,
                           room_rate=facts.room_rate, network=facts.network))


# ---------- running a claim ----------

class Timer:
    def __init__(self, ref):
        self.ref, self.name, self.start = ref, None, 0.0

    def step(self, name: str | None, progress: int = 0):
        if self.name:
            ms = round((time.monotonic() - self.start) * 1000)
            with db.write() as con:
                con.execute("INSERT INTO timings VALUES(?,?,?)", (self.ref, self.name, ms))
        self.name, self.start = name, time.monotonic()
        if name:
            with db.write() as con:
                con.execute("UPDATE claims SET step=?, progress=? WHERE id=?", (name, progress, self.ref))


def process(ref: str):
    claim = db.one("SELECT * FROM claims WHERE id=?", ref)
    timer = Timer(ref)
    timer.step("Getting files", 5)
    policy_job = side.submit(policy_for, claim["policy_number"])   # slow core system: ask while we read

    def fetch(file):
        if not file["path"]:
            file["path"], file["sha"] = save_file(ref, download(file["url"]))
            with db.write() as con:
                con.execute("UPDATE files SET path=?, sha=? WHERE id=?", (file["path"], file["sha"], file["id"]))
        return file

    files = list(side.map(fetch, db.rows("SELECT * FROM files WHERE claim_ref=? ORDER BY id", ref)))
    if not files:
        raise BadInput("The claim has no files")

    timer.step("Reading pages", 20)
    pages = number_pages(files, list(pool.map(read_file, files)))

    timer.step("Getting policy from core system", 70)
    policy = policy_job.result()

    timer.step("Checking and calculating", 80)
    result = assess(claim, pages, policy)
    if set(result["fraud_flags"]) - {"duplicate_bill"} or result["decision"] == "query":
        # Never accuse anyone on a single reading: read every page all three ways, then decide again.
        pages = number_pages(files, list(pool.map(lambda f: read_file(f, everything=True), files)))
        result = assess(claim, pages, policy)

    timer.step("Matching policy clauses", 90)
    if result["facts"] and claim["source"] != "sample pack":
        add_ai_note(result)
    else:   # samples get a note only when an officer asks, to save the free AI calls
        result["ai"] = dict(source="not asked", points=[], concerns=[], tokens=0)
    timer.step(None)

    with db.write() as con:
        con.execute("DELETE FROM bills WHERE claim_ref=?", (ref,))
        for bill in unique_bills(pages):
            if result["fields"]["patient_name"] and result["fields"]["admission_date"]:
                con.execute("INSERT INTO bills VALUES(?,?,?,?,?,?,?,?)", (
                    ref, claim["claim_id"], first_received(con, claim), bill["fields"].get("bill_no", {}).get("value"), hospital_of(bill),
                    result["fields"]["patient_name"]["value"], result["fields"]["admission_date"]["value"], signature(bill)))
        con.execute("UPDATE claims SET status='ready', step='Done', progress=100, result=?, hospital=?, finished_at=?, error=NULL WHERE id=?",
                    (json.dumps(result, ensure_ascii=False), result["hospital"], db.now(), ref))
        db.audit(con, claim, "system", "claim_assessed", {k: result[k] for k in (
            "decision", "payable_amount", "claim_type", "rules_version", "fraud_flags", "clauses", "reason", "network")})


def add_ai_note(result: dict):
    result["ai"] = llm.explain(result["plan"], result["facts"], result)
    result["notes"] += [f"AI suggests checking clause {c['clause']}: {c['text']}" for c in result["ai"]["concerns"]]


def recalculate(ref: str) -> dict:
    """Used when an officer sets the hospital's network status. Pages are not read again."""
    claim = db.one("SELECT * FROM claims WHERE id=?", ref)
    files = db.rows("SELECT * FROM files WHERE claim_ref=? ORDER BY id", ref)
    pages = number_pages(files, [read_file(f) for f in files])
    result = assess(claim, pages, policy_for(claim["policy_number"]))
    result["ai"] = json.loads(claim["result"])["ai"]
    with db.write() as con:
        con.execute("UPDATE claims SET result=? WHERE id=?", (json.dumps(result, ensure_ascii=False), ref))
    return result


def take_next() -> str | None:
    with db.write() as con:
        row = con.execute("SELECT id FROM claims WHERE status='queued' AND (next_try IS NULL OR next_try <= ?) "
                          "ORDER BY received_at LIMIT 1", (db.now(),)).fetchone()
        if row:
            con.execute("UPDATE claims SET status='processing', attempts=attempts+1 WHERE id=?", (row["id"],))
        return row["id"] if row else None


def run_one(ref: str):
    try:
        process(ref)
    except Exception as error:
        claim = db.one("SELECT * FROM claims WHERE id=?", ref)
        final = isinstance(error, BadInput) or claim["attempts"] >= config.MAX_ATTEMPTS
        if not isinstance(error, (BadInput, core_soap.CoreError, httpx.HTTPError)):
            traceback.print_exc()
        message = str(error) if isinstance(error, BadInput) else f"{type(error).__name__}: {str(error)[:200]}"
        later = (datetime.now(timezone.utc) + timedelta(seconds=3 * 2 ** claim["attempts"])).isoformat(timespec="milliseconds")
        with db.write() as con:
            con.execute("UPDATE claims SET status=?, step=?, error=?, next_try=?, finished_at=? WHERE id=?",
                        ("failed" if final else "queued", "Failed" if final else "Waiting to try again", message, later,
                         db.now() if final else None, ref))
            db.audit(con, claim, "system", "claim_failed" if final else "claim_retry", dict(error=message, attempt=claim["attempts"]))


# ---------- sending decisions to the core system ----------

def queue_submission(con, claim: dict, decision: str, amount: int, remarks: str) -> str:
    """Saved in the same transaction as the officer's decision, so neither can exist without the other."""
    request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"starr/{claim['id']}/{decision}/{amount}"))
    con.execute("INSERT OR IGNORE INTO outbox(request_id,claim_ref,claim_id,decision,amount,remarks,status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (request_id, claim["id"], claim["claim_id"], decision, amount, remarks, "waiting", db.now()))
    return request_id


def push_one(row: dict):
    """Send, then read back from the core system to be sure it holds the same thing."""
    try:
        reference = row["reference"]
        if not reference:
            reference = core_soap.client.submit(row["claim_id"], row["decision"], row["amount"], row["remarks"], row["request_id"])["ReferenceNumber"]
            with db.write() as con:
                con.execute("UPDATE outbox SET status='sent', reference=? WHERE request_id=?", (reference, row["request_id"]))
        held = core_soap.client.status(row["claim_id"])
        matches = held.get("ReferenceNumber") == reference and rules.rupees(held.get("PayableAmount") or 0) == row["amount"]
        status, error = ("confirmed", None) if matches else ("mismatch", f"Core holds {held.get('ReferenceNumber')} / {held.get('PayableAmount')}")
        with db.write() as con:
            con.execute("UPDATE outbox SET status=?, error=?, confirmed_at=? WHERE request_id=?", (status, error, db.now(), row["request_id"]))
            db.audit(con, dict(id=row["claim_ref"], claim_id=row["claim_id"]), "system", f"core_{status}", dict(reference=reference, held=held))
    except Exception as error:
        attempts = row["attempts"] + 1
        permanent = isinstance(error, core_soap.CoreError) and error.code == "INVALID_REQUEST" or attempts >= 10
        later = (datetime.now(timezone.utc) + timedelta(seconds=min(5 * 2 ** attempts, 900))).isoformat(timespec="milliseconds")
        with db.write() as con:
            con.execute("UPDATE outbox SET status=CASE WHEN ? THEN 'failed' ELSE status END, attempts=?, next_try=?, error=? WHERE request_id=?",
                        (permanent, attempts, later, str(error)[:200], row["request_id"]))


# ---------- background threads ----------

def claim_loop():
    while True:
        ref = take_next()
        if ref:
            run_one(ref)
        else:
            wake.wait(1)
            wake.clear()


def outbox_loop():
    while True:
        due = db.rows("SELECT * FROM outbox WHERE status IN ('waiting','sent') AND (next_try IS NULL OR next_try <= ?) ORDER BY created_at LIMIT 5", db.now())
        for row in due:
            push_one(row)
        time.sleep(1 if due else 2)


def start():
    with db.write() as con:   # a restart in the middle of a claim puts it back in the queue
        con.execute("UPDATE claims SET status='queued', step='Waiting' WHERE status='processing'")
    for loop in (claim_loop, outbox_loop):
        threading.Thread(target=loop, daemon=True, name=loop.__name__).start()
