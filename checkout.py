"""Deterministic checkout. No external submissions or payments."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from uuid import uuid4
from restaurant_hours import schedules
from order_rules import integer, total, suburb, valid_address, delivery_costs, budget_problem, reset_order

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
    earliest_target=now+timedelta(minutes=delivery["min_minutes"])
    target=earliest_target.replace(second=0,microsecond=0)
    if target<earliest_target:target+=timedelta(minutes=1)
    buffered=target+timedelta(minutes=5)
    for _ in range(48 * 60 + 1):
        if available_at(cart,restaurants,delivery,target,now,mode):
            # Prefer a grace period for confirmation, but do not skip today's
            # last valid slot merely because the buffer crosses closing time.
            if target<buffered and available_at(cart,restaurants,delivery,buffered,now,mode):
                return buffered
            return target
        target+=timedelta(minutes=1)
    return None

def parse_time(msg, now):
    msg = re.sub(r"[,.!?]+$", "", msg.strip().lower())
    msg = re.sub(r"^(?:привезите|привези|доставьте|доставить|жеткізіңіз)\s+", "", msg)
    msg = re.sub(r"\s+(?:пожалуйста|өтінемін|керек)$", "", msg)
    if msg in ("как можно скорее", "сейчас", "побыстрее", "ближайшее", "асап", "тезірек", "тезирек", "поскорее", "пораньше"):
        return "earliest"
    match = re.fullmatch(r"(?:(сегодня|завтра|бүгін|ертең|бугин|ертен)\s*)?(?:к\s*|в\s*)?(\d{1,2})[:.](\d{2})", msg)
    if match:
        day,h,m=match.groups()
        if int(h)>23 or int(m)>59: return None
        return (now+timedelta(days=day in ("завтра","ертең","ертен"))).replace(hour=int(h),minute=int(m),second=0,microsecond=0)
    relative=re.fullmatch(r"(?:через\s+)?(\d{1,3})\s*(?:мин(?:ут[уы]?)?|минуттан кейін|минуттан кейiн|минуттан кеиін)",msg)
    if relative: return now+timedelta(minutes=int(relative[1]))
    if msg in ("через час","бір сағаттан кейін","бир сагаттан кейин"): return now+timedelta(hours=1)
    if msg in ("через полтора часа","через полтора","бір жарым сағаттан кейін"): return now+timedelta(minutes=90)
    relative=re.fullmatch(r"через\s+(\d{1,2})\s*час(?:а|ов)?(?:\s+(\d{1,2})\s*мин(?:ут[уы]?)?)?",msg)
    if relative: return now+timedelta(hours=int(relative[1]),minutes=int(relative[2] or 0))
    return None

def delivery_quote(cart, data, zone):
    costs=delivery_costs(cart,data,zone)
    def label(cost):
        return "бесплатно" if not cost else f"от {cost} ₸ (точную стоимость уточнит оператор)"
    if len(costs)<=1: return label(next(iter(costs.values()),0))
    return "; ".join(f"{name}: {label(costs[name])}" for name in sorted(costs))

def order_minimum(state,delivery):
    c=state.get("checkout",{})
    fees=sum(delivery_costs(state["cart"],delivery,c["zone"]).values()) if c.get("mode")=="delivery" and c.get("zone") else 0
    return total(state["cart"])+fees, fees

def checkout_budget_problem(state,delivery):
    if not state.get("budget_delivery"): return budget_problem(state)
    amount,_=order_minimum(state,delivery)
    limit=state.get("budget_limit")
    if limit is not None and amount>limit:
        return f"Минимальная сумма с доставкой {amount} ₸ выше бюджета {limit} ₸. Укажите новый бюджет («Бюджет {amount}»), измените способ получения или отмените оформление."
    return None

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
    amount,fee=order_minimum(state,delivery)
    lines.append(f"Итого с доставкой: {'от ' if fee else ''}{amount} ₸" if c["mode"]=="delivery" else f"Итого: {amount} ₸")
    if fee and state.get("budget_delivery") and state.get("budget_limit") is not None:
        lines.append("Точная стоимость курьера неизвестна: оператор должен проверить, что итог укладывается в бюджет.")
    lines += [f'Время: {datetime.fromisoformat(c["time"]).strftime("%d.%m %H:%M")}', f'Оплата: {c["payment"]}', 'Итоговую цену подтверждает оператор. Напишите «Подтвердить» или «Отмена».']
    return "\n".join(lines)

def reply(state, msg, restaurants, delivery, now=None, original_text=None):
    now = now or now_local()
    start = bool(re.fullmatch(r"(?:хочу\s+)?(?:оформить заказ|оформи заказ|оформляем заказ|можно заказать|это все|заказды рәсімдеу|тапсырыс беру)", msg))
    c = state.get("checkout")
    if msg in ("отмена", "отменить заказ", "назад", "болдырмау") and c:
        state.pop("checkout", None)
        return "Оформление отменено. Корзина сохранена."
    if c:
        edits={"изменить адрес":"address","сменить адрес":"address","изменить время":"time","сменить время":"time","изменить оплату":"payment","сменить оплату":"payment","изменить способ получения":"mode","изменить зону":"zone"}
        if msg in edits:
            target=edits[msg]
            if target in ("address","zone") and c.get("mode")!="delivery":
                return "Для самовывоза адрес доставки не нужен. Напишите «Изменить способ получения»."
            if target=="payment" and not c.get("time"):
                return "Сначала выберите время получения."
            if target=="time" and not (c.get("address") or c.get("pickup")):
                return "Сначала выберите адрес или точку самовывоза."
            if target=="mode":
                state["checkout"]={"stage":"mode"}
            else:
                c["stage"]=target
            return {"address":"Введите новый адрес (улица, дом).","zone":"Город или пригород?","mode":"Доставка или самовывоз?","time":"На какое время?","payment":"Как оплатите: наличными, картой или Kaspi?"}[target]
    if start:
        if state.get("dietary_context",{}).get("allergy"):
            return "При указанной аллергии сначала необходимо подтверждение состава кухней. Напишите «Оператор»."
        if not state["cart"]:
            return "Корзина пуста. Сначала выберите блюдо."
        problem=budget_problem(state)
        if problem: return problem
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
        n=integer(msg,3)
        if n is None or not 1<=n<=len(c["choices"]):
            return "Введите номер точки самовывоза."
        c.update(pickup=c["choices"][n-1], stage="time")
        return "На какое время? Например, «завтра 12:30» или «как можно скорее»."
    if stage == "zone":
        if msg in ("город", "по городу", "в городе", "қала"):
            zone = "city"
        elif msg in ("пригород", "за город", "за городом", "қала сыртында") or suburb(msg,delivery):
            zone = "suburb"
        else:
            return "Уточните: город или пригород?"
        c.update(zone=zone, stage="address")
        return "Доставка: " + delivery_quote(state["cart"], delivery, zone) + ". Введите адрес (улица, дом). Для демо используйте вымышленный адрес."
    if stage == "address":
        if not valid_address(msg):
            return "Уточните улицу и номер дома."
        if c["zone"] == "city" and suburb(msg,delivery):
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
        problem=checkout_budget_problem(state,delivery)
        if problem: return problem
        c.update(time=t.isoformat(), stage="payment")
        return "Как оплатите? Наличными, картой или Kaspi? (Оплата не списывается.)"
    if stage == "payment":
        methods = {"наличными":"наличные","наличные":"наличные","картой":"карта","карта":"карта","kaspi":"Kaspi","каспи":"Kaspi","қолма-қол":"наличные"}
        if msg not in methods:
            return "Выберите: наличными, картой или Kaspi."
        problem=checkout_budget_problem(state,delivery)
        if problem: return problem
        c.update(payment=methods[msg], stage="confirm")
        return summary(state, delivery)
    if stage == "confirm":
        if state.get("dietary_context",{}).get("allergy"):
            return "При указанной аллергии сначала необходимо подтверждение состава кухней. Напишите «Оператор»."
        if msg not in ("подтвердить", "подтверждаю", "подтвердить заказ", "растау"):
            return "Напишите «Подтвердить» или «Отмена»."
        rs = restaurants
        if c["mode"] == "pickup":
            rs = [{**r, "branches": [b for b in r["branches"] if f'{r["name"]}: {b["address"]}' == c["pickup"]]} for r in restaurants]
        if not state["cart"] or not available_at(state["cart"], rs, delivery, datetime.fromisoformat(c["time"]), now, c["mode"]):
            c["stage"] = "time"
            return "Время уже недоступно. Выберите новое, например «как можно скорее»."
        problem=checkout_budget_problem(state,delivery)
        if problem: return problem
        identifier = "DEMO-" + uuid4().hex[:8].upper()
        state["last_demo_order"] = {"id":identifier, "items":[dict(i) for i in state["cart"]], "details":dict(c), "status":"demo_only"}
        reset_order(state)
        return f"Тестовый заказ {identifier} сохранён. В ресторан НЕ отправлен, оплата НЕ списана. Для реального заказа потребуется оператор."
    return None
