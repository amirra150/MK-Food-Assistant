"""Isolated, bounded, single-recipient 360dialog sandbox. No production sends."""
import hashlib
import hmac
import json
import os
from contextlib import closing

import httpx
from fastapi import FastAPI, Request, HTTPException
from starlette.concurrency import run_in_threadpool

from main import process_message
from order_state import connection

BASE = "https://waba-sandbox.360dialog.io/v1"
LIMIT = 12
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

def objects(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []

def messages(payload):
    if not isinstance(payload, dict):
        return
    for entry in objects(payload.get("entry")):
        for change in objects(entry.get("changes")):
            value = change.get("value")
            if change.get("field") == "messages" and isinstance(value, dict):
                yield from objects(value.get("messages"))

def handle(payload):
    target = os.environ["MK_360_RECIPIENT"]
    kind = os.environ["MK_360_KIND"]
    sender_field = "from" if kind == "to" else "from_user_id"
    sid = "sandbox360:" + hashlib.sha256(target.encode()).hexdigest()
    with closing(connection()) as db:
        db.execute("CREATE TABLE IF NOT EXISTS sandbox360_attempts (id TEXT PRIMARY KEY, account TEXT NOT NULL)")
        db.commit()
        for message in messages(payload):
            if message.get(sender_field) != target or message.get("type") != "text":
                continue
            ident = message.get("id")
            content = message.get("text")
            body = content.get("body") if isinstance(content, dict) else None
            if not isinstance(ident, str) or not 0 < len(ident) <= 256:
                continue
            if not isinstance(body, str) or not 0 < len(body.strip()) <= 4000:
                continue
            if body.strip().upper() in {"START", "NEW KEY", "STOP"}:
                continue
            with db:
                db.execute("BEGIN IMMEDIATE")
                count = db.execute("SELECT count(*) FROM sandbox360_attempts WHERE account=?", (sid,)).fetchone()[0]
                if count >= LIMIT:
                    continue
                inserted = db.execute("INSERT OR IGNORE INTO sandbox360_attempts VALUES (?, ?)", (ident, sid))
                if not inserted.rowcount:
                    continue
                row = db.execute("SELECT data FROM sessions WHERE id=?", (sid,)).fetchone()
                state = json.loads(row[0]) if row else {"results": [], "selected": None, "cart": []}
                reply = process_message(state, body, db=db) or "Уточните запрос."
                db.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?)", (sid, json.dumps(state, ensure_ascii=False)))
            data = {"messaging_product": "whatsapp", kind: target, "type": "text",
                    "text": {"body": ("DEMO · MK Food Assistant\n" + reply)[:4096]}}
            if kind == "to":
                data["recipient_type"] = "individual"
            try:
                result = httpx.post(BASE + "/messages", headers={"D360-API-KEY": os.environ["MK_360_KEY"]},
                                    json=data, timeout=10, follow_redirects=False)
                print(f"Sandbox reply attempt {count + 1}/{LIMIT}: HTTP {result.status_code}", flush=True)
            except httpx.HTTPError:
                print(f"Sandbox reply attempt {count + 1}/{LIMIT}: network error (not retried)", flush=True)

@app.post("/sandbox360/{token}")
async def webhook(token: str, request: Request):
    expected = os.environ.get("MK_360_PATH", "")
    if not expected or not hmac.compare_digest(token.encode(), expected.encode()) or os.environ.get("MK_360_ENABLE") != "1":
        raise HTTPException(404)
    buf = bytearray()
    async for chunk in request.stream():
        buf.extend(chunk)
        if len(buf) > 65536:
            raise HTTPException(413)
    try:
        payload = json.loads(buf)
    except (ValueError, UnicodeError):
        raise HTTPException(400)
    await run_in_threadpool(handle, payload)
    return {"ok": True}
