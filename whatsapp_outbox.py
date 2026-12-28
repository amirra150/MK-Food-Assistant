"""Manually approved replies to one configured WhatsApp test phone. Disabled by default."""
import hashlib
import hmac
import os
import re
import sqlite3
from datetime import datetime, timezone, timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException
from operator_queue import authorize
from order_state import connection

router = APIRouter(prefix="/operator/whatsapp", tags=["WhatsApp test"])

def target_matches(sender, phone_id):
    target = os.getenv("MK_WHATSAPP_TEST_RECIPIENT", "")
    phone = os.getenv("MK_WHATSAPP_TEST_PHONE_ID", "")
    return bool(re.fullmatch(r"[1-9]\d{6,14}", target)
                and re.fullmatch(r"\d{1,32}", phone)
                and sender == target and phone_id == phone)

def target_binding(sender, phone_id):
    secret = os.getenv("MK_WHATSAPP_APP_SECRET", "")
    return hmac.new(secret.encode(), f"{sender}:{phone_id}".encode(), hashlib.sha256).hexdigest() if secret else ""

def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS whatsapp_outbox (
        id TEXT PRIMARY KEY, binding TEXT NOT NULL, reply TEXT NOT NULL,
        status TEXT NOT NULL, created_at TEXT NOT NULL, remote_id TEXT)""")

def stage(db, message_id, sender, phone_id, reply):
    if not target_matches(sender, phone_id):
        return
    binding = target_binding(sender, phone_id)
    if not binding:
        return
    ensure(db)
    db.execute("INSERT OR IGNORE INTO whatsapp_outbox VALUES (?,?,?,?,?,NULL)",
               (message_id, binding, ("[DEMO — не реальный заказ]\n" + reply)[:4096],
                "draft", datetime.now(timezone.utc).isoformat()))

def configured():
    sender = os.getenv("MK_WHATSAPP_TEST_RECIPIENT", "")
    phone = os.getenv("MK_WHATSAPP_TEST_PHONE_ID", "")
    version = os.getenv("MK_META_GRAPH_VERSION", "")
    token = os.getenv("MK_WHATSAPP_ACCESS_TOKEN", "")
    secret = os.getenv("MK_WHATSAPP_APP_SECRET", "")
    enabled = (os.getenv("MK_WHATSAPP_SEND_TEST") == "1" and
               target_matches(sender, phone) and bool(token and secret)
               and bool(re.fullmatch(r"v\d+\.\d+", version)))
    return enabled, sender, phone, version, token

@router.get("/outbox", dependencies=[Depends(authorize)])
def outbox():
    with connection() as db:
        ensure(db)
        rows = db.execute("SELECT id,reply,status,created_at FROM whatsapp_outbox ORDER BY created_at DESC LIMIT 100").fetchall()
    return {"mode": "test_only", "send_enabled": configured()[0],
            "drafts": [dict(id=a, reply=b, status=c, created_at=d) for a,b,c,d in rows]}

@router.post("/outbox/{message_id}/send", dependencies=[Depends(authorize)])
def approve(message_id: str):
    enabled, sender, phone, version, token = configured()
    if not enabled:
        raise HTTPException(503, "Test sending disabled or not configured")
    # Claim once before network I/O. After ambiguous failure, do not retry automatically.
    with connection() as db:
        ensure(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT binding,reply,status,created_at FROM whatsapp_outbox WHERE id=?",(message_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        binding, reply, status, created_at = row
        if status != "draft":
            raise HTTPException(409, "Already attempted")
        if not hmac.compare_digest(binding, target_binding(sender, phone)):
            raise HTTPException(403, "Test target has changed")
        age = datetime.now(timezone.utc) - datetime.fromisoformat(created_at)
        if age > timedelta(minutes=15) or age < timedelta(0):
            raise HTTPException(409, "Draft expired; send a new test message")
        db.execute("UPDATE whatsapp_outbox SET status='sending' WHERE id=?", (message_id,))
    remote_id = None
    outcome = "unknown"
    try:
        with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
            response = client.post(
                f"https://graph.facebook.com/{version}/{phone}/messages",
                headers={"Authorization": "Bearer " + token},
                json={"messaging_product":"whatsapp", "recipient_type":"individual",
                      "to":sender, "type":"text", "text":{"preview_url":False,"body":reply}})
            response.raise_for_status()
            remote_id = response.json()["messages"][0]["id"]
            if isinstance(remote_id, str) and remote_id.startswith("wamid"):
                outcome = "accepted_by_meta"
            else:
                remote_id = None
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        # No automatic retry: a timeout can mean Meta accepted the message.
        pass
    with connection() as db:
        db.execute("UPDATE whatsapp_outbox SET status=?,remote_id=? WHERE id=?", (outcome,remote_id,message_id))
    return {"id": message_id, "status": outcome, "mode":"test_only"}
