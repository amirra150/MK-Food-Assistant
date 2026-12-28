"""WhatsApp webhook in safe dry-run mode; no outbound Meta calls."""
import hashlib
import hmac
import json
import os
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from order_state import connection

router = APIRouter()
def signature_ok(body, supplied, secret):
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return bool(secret and hmac.compare_digest(expected, supplied or ""))

@router.get("/whatsapp/webhook")
def verify(request: Request):
    token = os.environ.get("MK_WHATSAPP_VERIFY_TOKEN", "")
    query = request.query_params
    if not token or query.get("hub.mode") != "subscribe" or not hmac.compare_digest(token,query.get("hub.verify_token","")):
        raise HTTPException(403)
    return PlainTextResponse(query.get("hub.challenge",""))

def inbound(payload):
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []):
                if msg.get("id") and msg.get("from"):
                    yield msg

@router.post("/whatsapp/webhook")
async def receive(request: Request):
    secret = os.environ.get("MK_WHATSAPP_APP_SECRET", "")
    body = await request.body()
    if len(body) > 1_000_000:
        raise HTTPException(413)
    if not signature_ok(body, request.headers.get("X-Hub-Signature-256"), secret):
        raise HTTPException(403)
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400)
    from main import process_message
    # The sender is represented by a keyed hash, not a raw personal number.
    with connection() as db:
        db.execute("CREATE TABLE IF NOT EXISTS whatsapp_demo (id TEXT PRIMARY KEY, reply TEXT NOT NULL)")
        for msg in inbound(payload):
            sid = "wa_" + hmac.new(secret.encode(), msg["from"].encode(), hashlib.sha256).hexdigest()
            if db.execute("SELECT 1 FROM whatsapp_demo WHERE id=?", (msg["id"],)).fetchone():
                continue
            row = db.execute("SELECT data FROM sessions WHERE id=?", (sid,)).fetchone()
            state = json.loads(row[0]) if row else {"results":[], "cart":[], "selected":None}
            if msg.get("type") == "text":
                answer = process_message(state, msg.get("text",{}).get("body","")[:4000])
            elif msg.get("type") == "audio":
                answer = "Голосовое сообщение получено. Распознавание WhatsApp ещё не подключено; напишите текстом."
            else:
                answer = "Пожалуйста, напишите текстом."
            db.execute("INSERT INTO whatsapp_demo VALUES (?,?)",(msg["id"],answer))
            db.execute("INSERT OR REPLACE INTO sessions VALUES (?,?)",(sid,json.dumps(state,ensure_ascii=False)))
    # No replies, orders, or payment requests leave this process.
    return {"status":"accepted","mode":"dry_run"}
