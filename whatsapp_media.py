"""Opt-in, allowlisted Meta test audio retrieval; no outbound message sender."""
import os
import re
from urllib.parse import urlsplit
import httpx
from voice_transcription import MAX_AUDIO,AUDIO_TYPES,VoiceUnavailable,transcribe

def permitted(sender,phone_id):
    test_sender=os.getenv("MK_WHATSAPP_TEST_RECIPIENT","")
    test_phone=os.getenv("MK_WHATSAPP_TEST_PHONE_ID","")
    return (os.getenv("MK_WHATSAPP_MEDIA_TEST")=="1" and bool(test_sender and test_phone)
            and sender==test_sender and phone_id==test_phone)

def recognize(media_id,sender,phone_id):
    if not permitted(sender,phone_id): raise VoiceUnavailable("Test media disabled")
    token=os.getenv("MK_WHATSAPP_ACCESS_TOKEN","")
    version=os.getenv("MK_META_GRAPH_VERSION","")
    if not token or not re.fullmatch(r"v\d+\.\d+",version) or not re.fullmatch(r"\d{1,32}",media_id):
        raise VoiceUnavailable("Test media configuration incomplete")
    try:
        with httpx.Client(timeout=15,follow_redirects=False,trust_env=False) as client:
            headers={"Authorization":"Bearer "+token}
            meta=client.get(f"https://graph.facebook.com/{version}/{media_id}",headers=headers,
                            params={"phone_number_id":phone_id})
            meta.raise_for_status()
            url=meta.json()["url"]
            parsed=urlsplit(url)
            if (parsed.scheme!="https" or parsed.hostname not in {"lookaside.fbsbx.com","graph.facebook.com"}
                or parsed.username or parsed.password or parsed.port not in (None,443)):
                raise VoiceUnavailable("Invalid media URL")
            with client.stream("GET",url,headers=headers) as response:
                response.raise_for_status()
                typ=response.headers.get("content-type","").split(";")[0].lower()
                if typ not in AUDIO_TYPES: raise VoiceUnavailable("Unsupported audio")
                chunks=bytearray()
                for chunk in response.iter_bytes():
                    chunks.extend(chunk)
                    if len(chunks)>MAX_AUDIO: raise VoiceUnavailable("Audio too large")
        return transcribe(bytes(chunks),typ)
    except VoiceUnavailable: raise
    except Exception: raise VoiceUnavailable("Media retrieval failed") from None
