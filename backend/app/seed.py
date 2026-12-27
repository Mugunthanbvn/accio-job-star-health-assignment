"""Loads the 60 sample claims so the demo is never empty, and so a hidden claim that
reuses one of their bills is caught. Page readings were made once with the normal OCR code."""
import gzip
import json
import zipfile
from datetime import datetime, timedelta, timezone

from . import config, db, pipeline


def load():
    if db.one("SELECT id FROM claims LIMIT 1") or not config.PACK_ZIP.exists():
        return
    saved = json.loads(gzip.decompress(config.SEED_FILE.read_bytes())) if config.SEED_FILE.exists() else dict(pages=[], policies=[])
    with db.write() as con:
        con.executemany("INSERT OR IGNORE INTO page_cache VALUES(?,?,?)", saved["pages"])
        con.executemany("INSERT OR IGNORE INTO policies VALUES(?,?,?)", [(n, d, db.now()) for n, d in saved["policies"]])
    start = datetime.now(timezone.utc) - timedelta(hours=2)
    with zipfile.ZipFile(config.PACK_ZIP) as pack:
        for order, claim in enumerate(json.loads(pack.read("claims_index.json"))):
            files = []
            for name in claim["files"]:
                path, sha = pipeline.save_file("", pack.read(f"claims/{claim['claim_id']}/{name}"))
                files.append(dict(name=name, path=path, sha=sha))
            when = (start + timedelta(seconds=order)).isoformat(timespec="milliseconds")
            pipeline.add_claim(claim["claim_id"], claim["policy_number"], None, "sample pack", files, when)


def export():
    """Save page readings and policies from the current database: python -m app.seed"""
    data = dict(pages=[tuple(r.values()) for r in db.rows("SELECT * FROM page_cache ORDER BY sha, page")],
                policies=[(r["policy_number"], r["data"]) for r in db.rows("SELECT * FROM policies ORDER BY policy_number")])
    config.SEED_FILE.parent.mkdir(exist_ok=True)
    config.SEED_FILE.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False).encode(), mtime=0))


if __name__ == "__main__":
    export()
