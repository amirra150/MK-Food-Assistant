"""Per-request demo clock; ordinary and WhatsApp sessions use real time."""
from contextvars import ContextVar
from datetime import datetime
from zoneinfo import ZoneInfo

simulated = ContextVar("simulated_demo_time", default=False)

def now_local():
    now = datetime.now(ZoneInfo("Asia/Aqtobe"))
    return now.replace(hour=12, minute=0, second=0, microsecond=0) if simulated.get() else now
