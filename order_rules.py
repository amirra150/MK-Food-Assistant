"""Shared, deterministic order validation (no external calls)."""
import re
import unicodedata

def integer(text, max_digits=9):
    s=str(text)
    if not s.isdecimal() or len(s)>max_digits:
        return None
    return int(s)

def total(cart):
    return sum(i["price_kzt"]*i["qty"] for i in cart)

def budget_problem(state, extra=0):
    limit=state.get("budget_limit")
    amount=total(state["cart"])+extra
    if limit is not None and amount>limit:
        return f"Это выше общего бюджета {limit} ₸: блюда на {amount} ₸. Уменьшите количество или напишите «Бюджет {amount}»."
    return None

def norm(text):
    return " ".join(unicodedata.normalize("NFC",text).casefold().replace("ё","е").split())

def suburb(text, delivery):
    s=norm(text)
    # Common spelling and case variants; match whole words to avoid arbitrary substrings.
    if re.search(r"\b(?:н[уұ]р[\s\-‐‑–—]*сити|келеш[еэ]к\w*|заречн\w*|пригород\w*|қала\s+сыртын\w*|кала\s+сыртын\w*)\b",s):
        return True
    for name in delivery["suburb"]:
        pattern=r"[\s\-‐‑–—]*".join(re.escape(x) for x in re.split(r"[\s\-]+",norm(name)))
        if re.search(r"(?<!\w)"+pattern+r"(?!\w)",s): return True
    return False

def valid_address(text):
    s=norm(text)
    # A street, district or building name and a house number. Not geocoding.
    return 5<=len(s)<=300 and bool(re.search(r"[^\W\d_]{2,}",s,re.UNICODE)) and bool(re.search(r"\d",s))

def delivery_costs(cart, data, zone):
    threshold=data["free_from_city_kzt"] if zone=="city" else data["free_from_suburb_kzt"]
    sums={}
    for item in cart:
        name=item.get("restaurant","")
        sums[name]=sums.get(name,0)+item["price_kzt"]*item["qty"]
    return {name:0 if amount>=threshold else data["courier_from_kzt"] for name,amount in sums.items()}

def reset_order(state):
    for key in ("checkout","budget_limit","budget_delivery","search_context","recommend_context","recommend_pending","plans","spicy_constraint","dietary_context"):
        state.pop(key,None)
    state.update(cart=[],selected=None,results=[],extras=[])

def additions_problem(state, items, delivery=None):
    problem=budget_problem(state,total(items))
    if problem:return problem
    limit=state.get("budget_limit")
    if delivery and state.get("budget_delivery") and limit is not None:
        projected=state["cart"]+items
        c=state.get("checkout",{})
        zone=c.get("zone","city")
        fee=0 if c.get("mode")=="pickup" else sum(delivery_costs(projected,delivery,zone).values())
        amount=total(projected)+fee
        if amount>limit:
            return f"Минимальная сумма с доставкой {amount} ₸ выше бюджета {limit} ₸. Уменьшите количество или уточните новый бюджет."
    return None
