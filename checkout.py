"""Deterministic checkout. No external submissions or payments."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from uuid import uuid4
from restaurant_hours import schedules

TZ = ZoneInfo("Asia/Aqtobe")
from demo_clock import now_local

def fits(obj, start, end):
    """One branch must cover the full interval, including overnight hours."""
    for a, b in schedules(obj):
        for shift in (-1, 0, 1, 2):
            midnight = start.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=shift)
            opening = midnight + timedelta(minutes=a)
            closing = midnight + timedelta(minutes=b + (1440 if b <= a else 0))
            if opening <= start <= end <= closing:
                return True
    return False

def available_at(cart, restaurants, delivery, target, now, mode):
    lead = timedelta(minutes=delivery["min_minutes"])
    start = max(now, target - lead)
    if target < now + lead:
        return False
    names = {x["restaurant"] for x in cart}
    if not all(any(r["name"] == name and fits(r, start, target) for r in restaurants) for name in names):
        return False
    return mode != "delivery" or fits(delivery, start, target)

def earliest(cart, restaurants, delivery, now, mode):
    target = (now + timedelta(minutes=delivery["min_minutes"] + 5)).replace(second=0, microsecond=0)
    if target < now + timedelta(minutes=delivery["min_minutes"]):
        target += timedelta(minutes=1)
    for _ in range(48 * 60 + 1):
        if available_at(cart, restaurants, delivery, target, now, mode):
            return target
        target += timedelta(minutes=1)
    return None

def parse_time(msg, now):
    if msg in ("как можно скорее", "сейчас", "побыстрее", "ближайшее", "асап", "тезірек"):
        return "earliest"
    match = re.fullmatch(r"(?:(сегодня|завтра|бүгін|ертең)\s*)?(?:к\s*|в\s*)?(\d{1,2}):(\d{2})", msg)
    if not match:
        relative=re.fullmatch(r"(?:привезите\s+)?через\s+(\d{1,3})\s*мин(?:ут[уы]?)?",msg)
        return now+timedelta(minutes=int(relative[1])) if relative else None
    day, h, m = match.groups()
    if int(h) > 23 or int(m) > 59:
        return None
    return (now + timedelta(days=day in ("завтра", "ертең"))).replace(hour=int(h), minute=int(m), second=0, microsecond=0)

def total(cart):
    return sum(i["price_kzt"] * i["qty"] for i in cart)

def delivery_quote(cart, data, zone):
    threshold = data["free_from_city_kzt"] if zone == "city" else data["free_from_suburb_kzt"]
    names = {i.get("restaurant","") for i in cart}
    def quote(items):
        return "бесплатно" if total(items) >= threshold else f'от {data["courier_from_kzt"]} ₸ (точную стоимость уточнит оператор)'
    if len(names)<=1: return quote(cart)
    return "; ".join(f"{name}: {quote([i for i in cart if i.get('restaurant','')==name])}" for name in sorted(names))

def summary(state, delivery):
    c = state["checkout"]
    lines = ["Проверьте тестовый заказ:"]
    for item in state["cart"]:
        lines.append(f'{item["name"]} × {item["qty"]} — {item["price_kzt"] * item["qty"]} ₸ ({item["restaurant"]})')
    lines += [f'Блюда: {total(state["cart"])} ₸', 'Получение: ' + ("доставка" if c["mode"] == "delivery" else "самовывоз")]
    if c["mode"] == "delivery":
        lines += [f'Адрес: {c["address"]}', 'Зона: ' + ("город" if c["zone"] == "city" else "пригород"), 'Доставка: ' + delivery_quote(state["cart"], delivery, c["zone"])]
    else:
        lines += [f'Точка самовывоза: {c["pickup"]}']
    lines += [f'Время: {datetime.fromisoformat(c["time"]).strftime("%d.%m %H:%M")}', f'Оплата: {c["payment"]}', 'Итоговую цену подтверждает оператор. Напишите «Подтвердить» или «Отмена».']
    return "\n".join(lines)

def reply(state, msg, restaurants, delivery, now=None, original_text=None):
    now = now or now_local()
    start = bool(re.fullmatch(r"(?:хочу\s+)?(?:оформить заказ|оформи заказ|оформляем заказ|можно заказать|это все|заказды рәсімдеу|тапсырыс беру)", msg))
    c = state.get("checkout")
    if msg in ("отмена", "отменить заказ", "назад", "болдырмау") and c:
        state.pop("checkout", None)
        return "Оформление отменено. Корзина сохранена."
    if start:
        if not state["cart"]:
            return "Корзина пуста. Сначала выберите блюдо."
        state["checkout"] = {"stage": "mode"}
        state["selected"] = None
        return "Вам удобнее доставка или самовывоз? / Жеткізу ме, әлде алып кету ме?"
    if not c:
        return None
    if msg in ("корзина","покажи корзину","моя корзина","себет"):
        from order_state import cart_text
        return cart_text(state)+"\nЧтобы продолжить, ответьте на предыдущий вопрос."
    stage = c["stage"]
    if stage == "mode":
        if msg in ("доставка", "доставку", "с доставкой", "жеткізу"):
            c.update(mode="delivery", stage="zone")
            return "Доставка по городу или в пригород (Нур-Сити, Келешек, Заречный)?"
        if msg in ("самовывоз", "самовывозом", "заберу сам", "заберу сама", "алып кету"):
            names = {x["restaurant"] for x in state["cart"]}
            choices = sorted({f'{r["name"]}: {b["address"]}' for r in restaurants if r["name"] in names for b in r["branches"]})
            if len(names) != 1:
                return "В корзине блюда из нескольких ресторанов. Выберите доставку либо отмените оформление и оставьте один ресторан."
            c.update(mode="pickup", stage="pickup", choices=choices)
            return "Выберите точку самовывоза:\n" + "\n".join(f'{i}. {s}' for i,s in enumerate(choices,1))
        return "Ответьте «Доставка» или «Самовывоз»."
    if stage == "pickup":
        if not msg.isdigit() or not 1 <= int(msg) <= len(c["choices"]):
            return "Введите номер точки самовывоза."
        c.update(pickup=c["choices"][int(msg)-1], stage="time")
        return "На какое время? Например, «завтра 12:30» или «как можно скорее»."
    if stage == "zone":
        if msg in ("город", "по городу", "в городе", "қала"):
            zone = "city"
        elif msg in ("пригород", "за город", "за городом", "қала сыртында") or any(x.casefold() in msg for x in delivery["suburb"]):
            zone = "suburb"
        else:
            return "Уточните: город или пригород?"
        c.update(zone=zone, stage="address")
        return "Доставка: " + delivery_quote(state["cart"], delivery, zone) + ". Введите адрес (улица, дом). Для демо используйте вымышленный адрес."
    if stage == "address":
        if len(msg) < 5 or not any(ch.isdigit() for ch in msg):
            return "Уточните улицу и номер дома."
        if c["zone"] == "city" and any(x.casefold() in msg for x in delivery["suburb"]):
            c["zone"] = "suburb"
            c.update(address=(original_text or msg).strip(), stage="time")
            return "Адрес относится к пригороду. Доставка: " + delivery_quote(state["cart"], delivery, "suburb") + ". На какое время?"
        c.update(address=(original_text or msg).strip(), stage="time")
        return "На какое время? Например, «завтра 12:30» или «как можно скорее»."
    if stage == "time":
        t = parse_time(msg, now)
        # Pickup must fit selected branch, not merely another branch of same chain.
        rs = restaurants
        if c["mode"] == "pickup":
            rs = [{**r, "branches": [b for b in r["branches"] if f'{r["name"]}: {b["address"]}' == c["pickup"]]} for r in restaurants]
        if t is None:
            return "Введите время ЧЧ:ММ, «завтра ЧЧ:ММ» или «как можно скорее»."
        near = earliest(state["cart"], rs, delivery, now, c["mode"])
        if t == "earliest":
            t = near
        if t is None or not available_at(state["cart"], rs, delivery, t, now, c["mode"]):
            return "К этому времени заказ не успеет или ресторан/доставка закрыты. " + (f'Ближайшее доступное: {near.strftime("%d.%m %H:%M")}. Напишите «как можно скорее» или выберите другое время.' if near else "Нет общего времени в ближайшие 48 часов. Измените корзину или способ получения.")
        c.update(time=t.isoformat(), stage="payment")
        return "Как оплатите? Наличными, картой или Kaspi? (Оплата не списывается.)"
    if stage == "payment":
        methods = {"наличными":"наличные","наличные":"наличные","картой":"карта","карта":"карта","kaspi":"Kaspi","каспи":"Kaspi","қолма-қол":"наличные"}
        if msg not in methods:
            return "Выберите: наличными, картой или Kaspi."
        c.update(payment=methods[msg], stage="confirm")
        return summary(state, delivery)
    if stage == "confirm":
        if msg not in ("подтвердить", "подтверждаю", "подтвердить заказ", "растау"):
            return "Напишите «Подтвердить» или «Отмена»."
        rs = restaurants
        if c["mode"] == "pickup":
            rs = [{**r, "branches": [b for b in r["branches"] if f'{r["name"]}: {b["address"]}' == c["pickup"]]} for r in restaurants]
        if not state["cart"] or not available_at(state["cart"], rs, delivery, datetime.fromisoformat(c["time"]), now, c["mode"]):
            c["stage"] = "time"
            return "Время уже недоступно. Выберите новое, например «как можно скорее»."
        identifier = "DEMO-" + uuid4().hex[:8].upper()
        state["last_demo_order"] = {"id":identifier, "items":[dict(i) for i in state["cart"]], "details":dict(c), "status":"demo_only"}
        state.update(cart=[], selected=None, results=[], extras=[])
        state.pop("checkout", None)
        return f"Тестовый заказ {identifier} сохранён. В ресторан НЕ отправлен, оплата НЕ списана. Для реального заказа потребуется оператор."
    return None
