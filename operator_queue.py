"""Authenticated local demo operator queue; never dispatches real orders."""
import os
import secrets
import json
from datetime import datetime, timezone
from uuid import uuid4
from pathlib import Path
from fastapi.responses import HTMLResponse
from fastapi import APIRouter, Depends, HTTPException, Header
from order_state import connection

router=APIRouter(prefix="/operator", tags=["operator demo"])

def authorize(authorization: str | None = Header(default=None)):
    token=os.getenv("MK_OPERATOR_TOKEN","")
    if not token:
        raise HTTPException(503, "Operator demo is disabled")
    if not secrets.compare_digest((authorization or "").encode(), ("Bearer "+token).encode()):
        raise HTTPException(401, "Operator authorization required")

def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS operator_demo (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,
        created_at TEXT NOT NULL, payload TEXT NOT NULL)""")

def enqueue(kind, payload, identifier=None, db=None):
    identifier=identifier or "DEMO-"+uuid4().hex[:8].upper()
    def insert(conn):
        ensure(conn)
        conn.execute("INSERT OR IGNORE INTO operator_demo VALUES (?,?,?,?,?)",
                     (identifier,kind,"pending",datetime.now(timezone.utc).isoformat(),
                      json.dumps(payload,ensure_ascii=False)))
    if db is not None: insert(db)
    else:
        with connection() as conn: insert(conn)
    return identifier

def capture_order(state, db=None):
    order=state.get("last_demo_order")
    if order:
        # Only demo items and fulfilment details. No phone/address retained in queue.
        details=order["details"]
        enqueue("order",{"items":order["items"],"mode":details.get("mode"),"zone":details.get("zone"),
                         "time":details.get("time"),"payment":details.get("payment"),"demo_only":True},
                identifier=order["id"],db=db)

@router.get("/queue", dependencies=[Depends(authorize)])
def queue():
    with connection() as db:
        ensure(db)
        rows=db.execute("SELECT id,kind,status,created_at,payload FROM operator_demo ORDER BY created_at DESC LIMIT 100").fetchall()
    return {"mode":"demo","tickets":[dict(id=a,kind=b,status=c,created_at=d,payload=json.loads(e)) for a,b,c,d,e in rows]}

@router.post("/queue/{ticket_id}/resolve",dependencies=[Depends(authorize)])
def resolve(ticket_id: str):
    with connection() as db:
        ensure(db)
        row=db.execute("UPDATE operator_demo SET status='resolved' WHERE id=?", (ticket_id,))
        if not row.rowcount: raise HTTPException(404)
    return {"id":ticket_id,"status":"resolved","mode":"demo"}

@router.get("", response_class=HTMLResponse)
def dashboard():
    return HTMLResponse(Path(__file__).with_name("operator_dashboard.html").read_text(encoding="utf-8"),
                        headers={"Cache-Control":"no-store", "Referrer-Policy":"no-referrer",
                                 "X-Frame-Options":"DENY", "X-Content-Type-Options":"nosniff",
                                 "Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'"})
