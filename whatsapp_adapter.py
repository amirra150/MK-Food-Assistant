"""WhatsApp webhook in safe dry-run mode; no outbound messages; optional allowlisted test media retrieval."""
import hashlib
import hmac
import json
import os
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from order_state import connection
from whatsapp_outbox import stage, target_matches

router = APIRouter()
def signature_ok(body, supplied, secret):
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return bool(secret and hmac.compare_digest(expected.encode(), (supplied or "").encode()))

@router.get("/whatsapp/webhook")
def verify(request: Request):
    token = os.environ.get("MK_WHATSAPP_VERIFY_TOKEN", "")
    query = request.query_params
    if not token or query.get("hub.mode") != "subscribe" or not hmac.compare_digest(token.encode(),query.get("hub.verify_token","").encode()):
        raise HTTPException(403)
    return PlainTextResponse(query.get("hub.challenge",""))

def dicts(value):
    return (v for v in value if isinstance(v, dict)) if isinstance(value, list) else ()

def inbound(payload):
    for entry in dicts(payload.get("entry")):
        for change in dicts(entry.get("changes")):
            value = change.get("value")
            if not isinstance(value, dict):
                continue
            metadata = value.get("metadata")
            phone_id = metadata.get("phone_number_id", "") if isinstance(metadata, dict) else ""
            if not isinstance(phone_id, str):
                continue
            for msg in dicts(value.get("messages")):
                if (isinstance(msg.get("id"), str) and 0 < len(msg["id"]) <= 512
                    and isinstance(msg.get("from"), str) and 0 < len(msg["from"]) <= 32):
                    yield msg, phone_id

@router.post("/whatsapp/webhook")
async def receive(request: Request):
    secret = os.environ.get("MK_WHATSAPP_APP_SECRET", "")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 1_000_000:
            raise HTTPException(413)
        body.extend(chunk)
    body = bytes(body)
    if not signature_ok(body, request.headers.get("X-Hub-Signature-256"), secret):
        raise HTTPException(403)
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict): raise ValueError("expected object")
    except ValueError:
        raise HTTPException(400)
    from main import process_message
    # The sender is represented by a keyed hash, not a raw personal number.
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS whatsapp_demo (id TEXT PRIMARY KEY, reply TEXT NOT NULL)")
        for msg, phone_id in inbound(payload):
            if getattr(request.app.state, "public_webhook", False) and not target_matches(msg["from"], phone_id):
                continue
            sid = "wa_" + hmac.new(secret.encode(), msg["from"].encode(), hashlib.sha256).hexdigest()
            if db.execute("SELECT 1 FROM whatsapp_demo WHERE id=?", (msg["id"],)).fetchone():
                continue
            row = db.execute("SELECT data FROM sessions WHERE id=?", (sid,)).fetchone()
            state = json.loads(row[0]) if row else {"results":[], "cart":[], "selected":None}
            if msg.get("type") == "text":
                text_data = msg.get("text")
                raw = text_data.get("body", "") if isinstance(text_data, dict) else ""
                answer = process_message(state, raw[:4000] if isinstance(raw, str) else "", db=db)
            elif msg.get("type") == "audio":
                from whatsapp_media import recognize
                from voice_transcription import VoiceUnavailable
                try:
                    audio = msg.get("audio")
                    media_id = audio.get("id", "") if isinstance(audio, dict) else ""
                    transcript = recognize(media_id if isinstance(media_id, str) else "",msg["from"],phone_id)
                    # Voice cannot confirm an order; review and explicitly confirm in text.
                    from dialogue import normalize_command
                    if state.get("checkout",{}).get("stage") == "confirm" or normalize_command(transcript) in ("подтвердить","да","подтверждаю","подтвердить заказ"):
                        answer = "Для подтверждения тестового заказа напишите «Подтвердить» текстом."
                    else:
                        answer = process_message(state,transcript,db=db)
                except VoiceUnavailable:
                    answer = "Распознавание голосового недоступно. Напишите текстом."
            else:
                answer = "Пожалуйста, напишите текстом."
            db.execute("INSERT INTO whatsapp_demo VALUES (?,?)",(msg["id"],answer))
            stage(db,msg["id"],msg["from"],phone_id,answer)
            db.execute("INSERT OR REPLACE INTO sessions VALUES (?,?)",(sid,json.dumps(state,ensure_ascii=False)))
    # No replies, orders, or payment requests leave this process.
    return {"status":"accepted","mode":"dry_run"}
