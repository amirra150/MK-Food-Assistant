"""Opt-in local speech recognition for browser audio; no provider/API calls."""
import importlib.util
import os
import time
import threading
from collections import deque
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from voice_transcription import MAX_AUDIO, AUDIO_TYPES, transcribe, VoiceUnavailable

def make_router(public=False):
    router=APIRouter(prefix="/voice")
    lock=threading.Lock()
    recent=deque()
    def ready():
        feature="MK_PUBLIC_WEB_VOICE" if public else "MK_WEB_VOICE"
        path=os.getenv("MK_WHISPER_MODEL","")
        return (os.getenv(feature)=="1" and bool(path) and Path(path).is_dir()
                and importlib.util.find_spec("faster_whisper") is not None)

    @router.get("/status")
    def status():
        return {"local_audio":ready(),"max_bytes":MAX_AUDIO,"languages":["ru","kk"]}

    def recognize(data,ctype,lang):
        with lock:
            now=time.monotonic()
            while recent and now-recent[0]>60: recent.popleft()
            if len(recent)>=6:
                raise HTTPException(429,"Voice recognition temporarily busy")
            recent.append(now)
            try: return transcribe(data,ctype,language=lang)
            except VoiceUnavailable: raise HTTPException(422,"Speech could not be recognized") from None

    @router.post("/transcribe")
    async def speech(request: Request, lang: str="ru"):
        if not ready(): raise HTTPException(503,"Local speech recognition is disabled")
        if lang not in ("ru","kk"): raise HTTPException(400,"Unsupported language")
        ctype=request.headers.get("content-type","").split(";")[0].lower()
        if ctype not in AUDIO_TYPES: raise HTTPException(415,"Unsupported audio type")
        buf=bytearray()
        async for chunk in request.stream():
            if len(buf)+len(chunk)>MAX_AUDIO: raise HTTPException(413,"Audio too large")
            buf.extend(chunk)
        if not buf: raise HTTPException(400,"No audio")
        text=await run_in_threadpool(recognize,bytes(buf),ctype,lang)
        return {"transcript":text,"auto_sent":False}
    return router
