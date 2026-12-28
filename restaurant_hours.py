
from datetime import datetime
from zoneinfo import ZoneInfo
from demo_clock import now_local

def minutes(t):
    h, m = map(int, t.split(":"))
    return h * 60 + m

def schedules(obj):
    if isinstance(obj, dict):
        if "opens" in obj and "closes" in obj:
            yield minutes(obj["opens"]), minutes(obj["closes"])
        for value in obj.values():
            yield from schedules(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from schedules(value)

def open_names(restaurants, now=None):
    now = now or now_local()
    t = now.hour * 60 + now.minute
    names = set()
    for r in restaurants:
        for start, end in schedules(r):
            if start < end:
                opened = start <= t < end
            else:
                opened = t >= start or t < end
            if opened:
                names.add(r["name"].lower().strip())
    return names
