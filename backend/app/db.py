"""SQLite storage: claims, page readings, audit trail and the outbox for the core system."""
import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims(
  id TEXT PRIMARY KEY, claim_id TEXT, policy_number TEXT, network INTEGER, source TEXT,
  status TEXT, step TEXT, progress INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0, next_try TEXT, error TEXT,
  received_at TEXT, finished_at TEXT, hospital TEXT, result TEXT,
  officer TEXT, final_decision TEXT, final_amount INTEGER, final_reason TEXT, overridden INTEGER, decided_at TEXT);
CREATE INDEX IF NOT EXISTS claims_status ON claims(status);
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY, claim_ref TEXT, name TEXT, url TEXT, path TEXT, sha TEXT);
CREATE TABLE IF NOT EXISTS page_cache(sha TEXT, page INTEGER, reading TEXT, PRIMARY KEY(sha, page));
CREATE TABLE IF NOT EXISTS bills(
  claim_ref TEXT, claim_id TEXT, first_received TEXT, bill_no TEXT, hospital TEXT, patient TEXT,
  admission TEXT, signature TEXT);
CREATE INDEX IF NOT EXISTS bills_no ON bills(bill_no);
CREATE TABLE IF NOT EXISTS policies(policy_number TEXT PRIMARY KEY, data TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS hospitals(name TEXT PRIMARY KEY, network INTEGER, set_by TEXT, set_at TEXT);
CREATE TABLE IF NOT EXISTS timings(claim_ref TEXT, step TEXT, ms INTEGER);
CREATE TABLE IF NOT EXISTS outbox(
  request_id TEXT PRIMARY KEY, claim_ref TEXT, claim_id TEXT, decision TEXT, amount INTEGER, remarks TEXT,
  status TEXT, reference TEXT, attempts INTEGER DEFAULT 0, next_try TEXT, error TEXT, created_at TEXT, confirmed_at TEXT);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, at TEXT, claim_ref TEXT, claim_id TEXT, actor TEXT, action TEXT, detail TEXT,
  previous TEXT, hash TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
"""

write_lock = threading.RLock()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(config.DATA_DIR / "claims.db", timeout=30)
    con.row_factory = sqlite3.Row
    return con


def init():
    (config.DATA_DIR / "files").mkdir(parents=True, exist_ok=True)
    con = connect()
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    con.close()


@contextmanager
def write():
    """One writer at a time; commit at the end or undo everything on error."""
    with write_lock:
        con = connect()
        try:
            with con:
                yield con
        finally:
            con.close()


def rows(sql: str, *args) -> list[dict]:
    con = connect()
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


def one(sql: str, *args) -> dict | None:
    found = rows(sql, *args)
    return found[0] if found else None


def audit(con, claim: dict | None, actor: str, action: str, detail: dict):
    """Each entry carries the hash of the one before it, so a changed or missing entry shows up."""
    last = con.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
    previous = last["hash"] if last else ""
    entry = [now(), claim and claim["id"], claim and claim["claim_id"], actor, action,
             json.dumps(detail, ensure_ascii=False, sort_keys=True, default=str)]
    digest = hashlib.sha256((previous + json.dumps(entry, ensure_ascii=False)).encode()).hexdigest()
    con.execute("INSERT INTO audit(at,claim_ref,claim_id,actor,action,detail,previous,hash) VALUES(?,?,?,?,?,?,?,?)",
                (*entry, previous, digest))


def audit_is_intact() -> bool:
    previous = ""
    for r in rows("SELECT * FROM audit ORDER BY id"):
        entry = [r["at"], r["claim_ref"], r["claim_id"], r["actor"], r["action"], r["detail"]]
        if r["previous"] != previous or r["hash"] != hashlib.sha256(
                (previous + json.dumps(entry, ensure_ascii=False)).encode()).hexdigest():
            return False
        previous = r["hash"]
    return True
