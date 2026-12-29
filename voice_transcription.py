"""Optional offline speech-to-text. Never downloads models automatically."""
import os
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

MAX_AUDIO=10*1024*1024
AUDIO_TYPES={"audio/ogg","audio/opus","audio/mpeg","audio/mp4","audio/wav","audio/x-wav","audio/webm","audio/aac","audio/amr","audio/x-m4a","audio/m4a"}

class VoiceUnavailable(Exception):
    pass

@lru_cache(maxsize=1)
def model(path):
    from faster_whisper import WhisperModel
    return WhisperModel(path,device="cpu",compute_type="int8",local_files_only=True)

def transcribe(data, content_type, language=None):
    if not data or len(data)>MAX_AUDIO or content_type.split(";")[0].lower() not in AUDIO_TYPES:
        raise VoiceUnavailable("Unsupported audio")
    path=os.getenv("MK_WHISPER_MODEL","")
    if not path or not Path(path).is_dir():
        raise VoiceUnavailable("Local Whisper model not configured")
    try:
        with NamedTemporaryFile(suffix=".audio") as f:
            f.write(data)
            f.flush()
            segments,info=model(path).transcribe(f.name,beam_size=1,vad_filter=True,language=language)
            if getattr(info,"duration",0)>120: raise VoiceUnavailable("Audio exceeds 120 seconds")
            pieces=[]
            length=0
            for segment in segments:
                if segment.end>120: raise VoiceUnavailable("Audio exceeds 120 seconds")
                pieces.append(segment.text)
                length+=len(segment.text)
                if length>4000: raise VoiceUnavailable("Transcript too long")
        result=" ".join(pieces).strip()
        if not result: raise VoiceUnavailable("No speech recognized")
        return result
    except VoiceUnavailable:
        raise
    except Exception:
        raise VoiceUnavailable("Audio recognition unavailable") from None
