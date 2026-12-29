"""Public jury demo: only chat, bounded in-memory state, no secrets or operator routes."""
import json
import os
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict, deque
from contextlib import closing

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from demo_clock import simulated
from main import process_message, web_chat

os.environ["MK_ENABLE_OLLAMA"] = "0"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
sessions = OrderedDict()
recent = deque()
lock = threading.Lock()
TTL = 1800
MAX_SESSIONS = 128
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'",
}

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/", response_class=HTMLResponse)
@app.get("/web", response_class=HTMLResponse)
def page():
    html = web_chat().replace(
        "Ваш персональный помощник MK Family",
        'Демонстрация · реальные заказы не отправляются.<br>Используйте только вымышленные данные.<br>'
        '<label><input type="checkbox" id="demoTime" checked style="width:auto"> Демо-время 12:00 (Актобе)</label>'
    ).replace(
        "JSON.stringify({message: message, lang: explicitLanguage})",
        'JSON.stringify({message: message, lang: explicitLanguage, demo_time: document.getElementById("demoTime").checked})'
    ).replace(
        'document.getElementById("chatForm").onsubmit',
        'document.getElementById("demoTime").onchange = () => { if(send.disabled){document.getElementById("demoTime").checked=!document.getElementById("demoTime").checked;return;} newDialog(); };\n'
        'document.getElementById("chatForm").onsubmit'
    )
    return HTMLResponse(html, headers=HEADERS)

def answer(sid, text, demo_time, lang=None):
    with lock:
        now = time.monotonic()
        while recent and recent[0] < now - 60:
            recent.popleft()
        if len(recent) >= 180:
            raise HTTPException(429, "Demo temporarily busy")
        recent.append(now)
        for old in list(sessions):
            if now - sessions[old]["at"] > TTL:
                sessions.pop(old)
        if sid not in sessions:
            sid = secrets.token_urlsafe(24)
            if len(sessions) >= MAX_SESSIONS:
                sessions.popitem(last=False)
            sessions[sid] = {"at": now, "count": 0, "mode": demo_time,
                             "state": {"results": [], "selected": None, "cart": []}}
        sess = sessions[sid]
        if sess["count"] >= 80:
            raise HTTPException(429, "Session limit reached")
        if sess["mode"] != demo_time:
            sess["state"] = {"results": [], "selected": None, "cart": []}
            sess["mode"] = demo_time
        if lang: sess["state"]["lang"]=lang
        sess.update(at=now, count=sess["count"] + 1)
        sessions.move_to_end(sid)
        token = simulated.set(demo_time)
        try:
            # Any local operator ticket is transactional but discarded after this request.
            with closing(sqlite3.connect(":memory:")) as db:
                reply = process_message(sess["state"], text, db=db) or "Уточните запрос."
        finally:
            simulated.reset(token)
        return sid, reply

@app.post("/chat")
async def chat(request: Request, response: Response):
    buf = bytearray()
    async for chunk in request.stream():
        buf.extend(chunk)
        if len(buf) > 20000:
            raise HTTPException(413)
    try:
        data = json.loads(buf)
        if not isinstance(data, dict):
            raise ValueError
        text = data["message"]
        mode = data.get("demo_time", True)
        lang=data.get("lang")
        if lang not in (None,"ru","kk"): raise ValueError
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 4000 or type(mode) is not bool:
            raise ValueError
    except (ValueError, KeyError, UnicodeError):
        raise HTTPException(400)
    sid, reply = await run_in_threadpool(answer, request.cookies.get("mk_public_demo", ""), text, mode, lang)
    response.set_cookie("mk_public_demo", sid, httponly=True, secure=True, samesite="strict", max_age=TTL)
    response.headers.update(HEADERS)
    return {"reply": reply}

@app.post("/chat/reset")
def reset_chat(request: Request, response: Response):
    with lock:
        now=time.monotonic()
        while recent and recent[0]<now-60: recent.popleft()
        if len(recent)>=180: raise HTTPException(429,"Demo temporarily busy")
        recent.append(now)
        sessions.pop(request.cookies.get("mk_public_demo",""),None)
    response.delete_cookie("mk_public_demo",secure=True,httponly=True,samesite="strict")
    response.headers.update(HEADERS)
    return {"reset":True}

from web_voice import make_router
app.include_router(make_router(public=True))
