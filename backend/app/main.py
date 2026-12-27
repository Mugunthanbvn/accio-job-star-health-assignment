"""Web API: the test hook, the officer workbench and the numbers behind it."""
import io
import json
import statistics
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import PurePosixPath
from typing import Literal
from urllib.parse import unquote, urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import clauses, config, db, llm, ocr, pipeline, seed


@asynccontextmanager
async def lifespan(_):
    db.init()
    if config.SEED_DEMO:
        seed.load()
    pipeline.start()
    yield


app = FastAPI(title="Starr Claims Copilot", lifespan=lifespan)
OFFICERS = ["Officer 1", "Officer 2", "Officer 3", "Officer 4", "Officer 5"]   # the pilot team


def get_claim(ref: str) -> dict:
    claim = db.one("SELECT * FROM claims WHERE id=?", ref)
    if not claim:
        raise HTTPException(404, "Claim not found")
    return claim


@app.get("/api/health")
def health():
    waiting = db.one("SELECT COUNT(*) n FROM claims WHERE status IN ('queued','processing')")["n"]
    return dict(ok=True, waiting=waiting, ai=llm.enabled(), hook=config.EVAL_HOOK_ENABLED)


# ---------- test hook (keep exactly as the brief says) ----------

class HookClaim(BaseModel):
    claim_id: str = Field(min_length=1, max_length=100)
    policy_number: str = Field(min_length=1, max_length=50)
    files: list[str] = Field(min_length=1, max_length=config.MAX_FILES)
    network: bool | None = None


@app.post("/api/eval/claims")
def hook_add(body: HookClaim, request: Request):
    if not config.EVAL_HOOK_ENABLED:
        raise HTTPException(404, "Not found")
    files = [dict(name=PurePosixPath(unquote(urlparse(u).path)).name or f"file_{n}", url=u) for n, u in enumerate(body.files, 1)]
    ref = pipeline.add_claim(body.claim_id, body.policy_number, body.network, "test hook", files)
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0]
    base = config.PUBLIC_URL or f"{scheme}://{request.headers.get('x-forwarded-host', request.headers.get('host'))}"
    return {"status_url": f"{base}/api/eval/claims/{ref}"}


@app.get("/api/eval/claims/{ref}")
def hook_status(ref: str):
    if not config.EVAL_HOOK_ENABLED:
        raise HTTPException(404, "Not found")
    claim = get_claim(ref)
    if claim["status"] != "ready":
        return {"status": claim["status"], "result": None}
    result = json.loads(claim["result"])
    value = lambda name: (result["fields"].get(name) or {}).get("value")
    return {"status": "ready", "result": {
        "decision": result["decision"], "payable_amount": result["payable_amount"],
        "fields": {"patient_name": value("patient_name"), "admission_date": value("admission_date"),
                   "discharge_date": value("discharge_date"), "diagnosis": value("diagnosis"), "total_billed": result["total_billed"]},
        "fraud_flags": result["fraud_flags"], "claim_type": result["claim_type"]}}


# ---------- officer workbench ----------

@app.post("/api/claims")
def upload(claim_id: str = Form(min_length=1, max_length=100), policy_number: str = Form(min_length=1, max_length=50),
           network: Literal["yes", "no", "unknown"] = Form("unknown"), files: list[UploadFile] = File()):
    if len(files) > config.MAX_FILES:
        raise HTTPException(400, f"At most {config.MAX_FILES} files")
    saved = []
    for f in files:
        try:
            path, sha = pipeline.save_file("", f.file.read(config.MAX_FILE_MB * 1024 * 1024 + 1))
        except pipeline.BadInput as error:
            raise HTTPException(400, str(error))
        saved.append(dict(name=f.filename or "file", path=path, sha=sha))
    ref = pipeline.add_claim(claim_id.strip(), policy_number, dict(yes=True, no=False, unknown=None)[network], "upload", saved)
    return {"id": ref}


@app.get("/api/claims")
def queue():
    listed = []
    for c in db.rows("SELECT * FROM claims ORDER BY received_at DESC, claim_id LIMIT 500"):
        result = json.loads(c.pop("result") or "null") or {}
        c.update({k: result.get(k) for k in ("decision", "payable_amount", "total_billed", "claim_type", "fraud_flags", "rules_version", "network")})
        c["patient_name"] = ((result.get("fields") or {}).get("patient_name") or {}).get("value")
        listed.append(c)
    return listed


@app.get("/api/claims/{ref}")
def claim_view(ref: str):
    claim = get_claim(ref)
    claim["result"] = json.loads(claim["result"] or "null")
    files = db.rows("SELECT * FROM files WHERE claim_ref=? ORDER BY id", ref)
    claim["pages"] = []
    if claim["status"] == "ready":
        for page in pipeline.number_pages(files, [pipeline.read_file(f) for f in files]):
            claim["pages"].append({k: page[k] for k in ("number", "kind", "label", "file", "file_id", "index", "size")})
        plan, number_list = claim["result"]["plan"], set(claim["result"]["clauses"])
        number_list |= {l["clause"] for l in claim["result"]["lines"]} | {s["clause"] for s in claim["result"]["steps"]}
        number_list |= {p["clause"] for p in claim["result"]["ai"]["points"]}
        if claim["result"]["fraud_flags"]:
            number_list.add("7.4")
        claim["clause_text"] = {n: clauses.clause_text(plan, n) for n in sorted(number_list)}
    claim["timings"] = db.rows("SELECT step, ms FROM timings WHERE claim_ref=?", ref)
    claim["core"] = db.rows("SELECT * FROM outbox WHERE claim_ref=? ORDER BY created_at", ref)
    claim["audit"] = db.rows("SELECT at, actor, action, detail FROM audit WHERE claim_ref=? ORDER BY id", ref)
    return claim


@app.get("/api/page/{file_id}/{index}.jpg")
def page_image(file_id: int, index: int):
    """The straightened page, so the highlight boxes land on the right words."""
    file = db.one("SELECT * FROM files WHERE id=?", file_id)
    if not file or not file["path"]:
        raise HTTPException(404, "Page not found")
    for number, image in enumerate(ocr.load_pages(file["path"])):
        if number == index:
            buffer = io.BytesIO()
            ocr.straighten(image).save(buffer, "JPEG", quality=80)
            return Response(buffer.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
    raise HTTPException(404, "Page not found")


class Decision(BaseModel):
    officer: str
    action: Literal["approve", "override"]
    decision: Literal["approve", "partial", "reject", "query"] | None = None
    amount: int | None = Field(None, ge=0)
    reason: str = Field("", max_length=1000)


@app.post("/api/claims/{ref}/decision")
def decide(ref: str, body: Decision):
    if body.officer not in OFFICERS:
        raise HTTPException(400, "Choose an officer")
    claim = get_claim(ref)
    if claim["status"] != "ready":
        raise HTTPException(409, "This claim is not ready yet")
    result = json.loads(claim["result"])
    override = body.action == "override"
    decision, amount = (body.decision, body.amount) if override else (result["decision"], result["payable_amount"])
    if override and (len(body.reason.strip()) < 5 or decision is None or amount is None):
        raise HTTPException(400, "An override needs a decision, an amount and a reason")
    if amount > result["total_billed"]:
        raise HTTPException(400, "The amount cannot be more than the bill")
    if decision == "reject" and amount:
        raise HTTPException(400, "A rejected claim must have amount 0")
    if decision in ("approve", "partial") and not amount:
        raise HTTPException(400, "A paid claim needs an amount above 0")
    with db.write() as con:
        done = con.execute("UPDATE claims SET officer=?, final_decision=?, final_amount=?, final_reason=?, overridden=?, decided_at=? "
                           "WHERE id=? AND decided_at IS NULL", (body.officer, decision, amount, body.reason.strip(), override, db.now(), ref)).rowcount
        if not done:
            raise HTTPException(409, "Another officer already decided this claim")
        pipeline.queue_submission(con, claim, decision, amount, body.reason.strip() or result["reason"])
        db.audit(con, claim, body.officer, "override" if override else "approved_suggestion", dict(
            suggested=dict(decision=result["decision"], amount=result["payable_amount"]), final=dict(decision=decision, amount=amount), reason=body.reason.strip()))
    return {"ok": True}


class Network(BaseModel):
    officer: str
    network: bool
    remember: bool = False


@app.post("/api/claims/{ref}/network")
def set_network(ref: str, body: Network):
    if body.officer not in OFFICERS:
        raise HTTPException(400, "Choose an officer")
    claim = get_claim(ref)
    if claim["status"] != "ready" or claim["decided_at"]:
        raise HTTPException(409, "This claim can no longer be changed")
    with db.write() as con:
        con.execute("UPDATE claims SET network=? WHERE id=?", (body.network, ref))
        if body.remember and claim["hospital"]:
            con.execute("INSERT OR REPLACE INTO hospitals VALUES(?,?,?,?)", (claim["hospital"], body.network, body.officer, db.now()))
    result = pipeline.recalculate(ref)
    with db.write() as con:
        db.audit(con, claim, body.officer, "network_set", dict(network=body.network, remembered=body.remember, hospital=claim["hospital"],
                 before=json.loads(claim["result"])["payable_amount"], after=result["payable_amount"]))
    return {"ok": True}


@app.post("/api/claims/{ref}/note")
def ai_note(ref: str):
    claim = get_claim(ref)
    result = json.loads(claim["result"] or "null")
    if not result or not result["facts"]:
        raise HTTPException(409, "There is nothing to explain for this claim yet")
    if not llm.enabled():
        raise HTTPException(503, "The AI helper is not set up")
    if result["ai"]["source"] != "ai":
        pipeline.add_ai_note(result)
        if result["ai"]["source"] != "ai":
            raise HTTPException(502, "The AI helper did not answer. Please try again in a minute")
        with db.write() as con:
            con.execute("UPDATE claims SET result=? WHERE id=? AND result=?", (json.dumps(result, ensure_ascii=False), ref, claim["result"]))
            db.audit(con, claim, "system", "ai_note_added", dict(clauses=[p["clause"] for p in result["ai"]["points"]]))
    return {"ok": True}


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=500)


@app.post("/api/claims/{ref}/chat")
def chat(ref: str, body: Question):
    claim = get_claim(ref)
    if claim["status"] != "ready":
        raise HTTPException(409, "This claim is not ready yet")
    if not llm.enabled():
        raise HTTPException(503, "The AI helper is not set up")
    files = db.rows("SELECT * FROM files WHERE claim_ref=? ORDER BY id", ref)
    pages = [dict(number=p["number"], kind=p["kind"], text="\n".join(l["text"] for l in p["lines"]))
             for p in pipeline.number_pages(files, [pipeline.read_file(f) for f in files])]
    result = json.loads(claim["result"])
    try:
        answer = llm.ask(body.question, result["plan"], pages, {k: result[k] for k in ("decision", "payable_amount", "reason", "lines", "steps", "flags")})
    except Exception:
        raise HTTPException(502, "The AI helper did not answer. Please try again")
    with db.write() as con:
        db.audit(con, claim, "officer", "chat", dict(question=body.question, pages=answer["pages"]))
    return answer


@app.get("/api/metrics")
def metrics():
    claims = db.rows("SELECT * FROM claims")
    seconds = lambda a, b: (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds()
    middle = lambda values: round(statistics.median(values), 1) if values else None
    decided = [c for c in claims if c["decided_at"]]
    work = db.rows("SELECT claim_ref, SUM(ms) ms FROM timings GROUP BY claim_ref")
    suggested = {}
    for c in claims:
        if c["result"]:
            d = json.loads(c["result"])["decision"]
            suggested[d] = suggested.get(d, 0) + 1
    return dict(
        total=len(claims), waiting=sum(c["status"] in ("queued", "processing") for c in claims),
        failed=sum(c["status"] == "failed" for c in claims), ready=sum(c["status"] == "ready" and not c["decided_at"] for c in claims),
        decided=len(decided), overridden=sum(bool(c["overridden"]) for c in decided),
        machine_seconds=middle([w["ms"] / 1000 for w in work]),
        turnaround_minutes=middle([seconds(c["received_at"], c["decided_at"]) / 60 for c in decided]),
        suggested=suggested, steps=db.rows("SELECT step, ROUND(AVG(ms)) ms FROM timings GROUP BY step ORDER BY MIN(rowid)"),
        core=db.rows("SELECT status, COUNT(*) n FROM outbox GROUP BY status"), officers=OFFICERS, ai=llm.enabled())


@app.get("/api/audit")
def audit_log():
    return dict(intact=db.audit_is_intact(), entries=db.rows("SELECT id, at, claim_id, actor, action, detail FROM audit ORDER BY id DESC LIMIT 300"))


# ---------- the web page ----------

if config.FRONTEND.exists():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND / "assets"), name="assets")

    @app.get("/{path:path}")
    def page(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        return FileResponse(config.FRONTEND / "index.html")
