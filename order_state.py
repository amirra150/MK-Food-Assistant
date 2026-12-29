
import json
import re
import secrets
import sqlite3
import os
from pathlib import Path
from order_rules import integer, budget_problem, reset_order, additions_problem

def is_open(item, restaurants, now=None):
    if restaurants is None: return True
    from restaurant_hours import open_names
    return item["restaurant"].lower().strip() in open_names(restaurants,now) if now is not None else item["restaurant"].lower().strip() in open_names(restaurants)

DB = Path(os.environ.get("MK_SESSION_DB", str(Path.home() / ".mk_food_sessions.sqlite3")))

def connection():
    db = sqlite3.connect(DB)
    db.execute(
        "CREATE TABLE IF NOT EXISTS sessions "
        "(id TEXT PRIMARY KEY, data TEXT NOT NULL)"
    )
    return db

def get_session(request, response):
    sid = request.cookies.get("mk_session", "")
    with connection() as db:
        row = db.execute(
            "SELECT data FROM sessions WHERE id=?",
            (sid,)
        ).fetchone()

    if row:
        return sid, json.loads(row[0])

    sid = secrets.token_urlsafe(24)
    response.set_cookie(
        "mk_session", sid,
        httponly=True, samesite="lax"
    )
    return sid, {
        "results": [], "selected": None, "cart": []
    }

def save_session(sid, state):
    with connection() as db:
        db.execute(
            "INSERT OR REPLACE INTO sessions VALUES (?, ?)",
            (sid, json.dumps(state, ensure_ascii=False))
        )

def remember(state, results):
    state["results"] = [
        {
            "name": i["name"],
            "restaurant": i["restaurant"],
            "price_kzt": i["price_kzt"]
        }
        for i in results
    ]

def cart_text(state):
    if not state["cart"]:
        return "Ваша корзина пока пуста."

    lines = ["Ваша корзина:"]
    total = 0

    for n, item in enumerate(state["cart"], 1):
        subtotal = item["price_kzt"] * item["qty"]
        total += subtotal
        lines.append(
            f'{n}. {item["name"]} x {item["qty"]}'
            f' = {subtotal} ₸ ({item["restaurant"]})'
        )

    lines.append(f"\nИтого: {total} ₸")
    return "\n".join(lines)


def suggest_extras(state, menu, restaurants=None, now=None, delivery=None):
    if not state["cart"]:
        return ""

    restaurant = state["cart"][-1]["restaurant"]
    state["extras"]=[]
    if state.get("dietary_context") or not is_open(state["cart"][-1],restaurants,now): return ""

    groups = [
        ["лимонад", "кола", "cola", "pepsi", "пепси",
         "айран", "чай", "сок", "вода", "фанта", "напиток"],
        ["соус", "кетчуп", "майонез"],
        ["фри", "наггетс", "картофель"]
    ]

    selected = []
    existing = {i["name"] for i in state["cart"]}

    for group in groups:
        candidates = [
            i for i in menu
            if i["restaurant"] == restaurant
            and i["name"] not in existing
            and 0 < i["price_kzt"]
            and (state.get("spicy_constraint") != "mild" or (i.get("spiciness")=="неострое" and not i.get("spiciness_note")))
            and any(w in i["name"].lower() for w in group)
        ]

        if candidates:
            item = min(candidates, key=lambda i: i["price_kzt"])
            selected.append({
                "name": item["name"],
                "restaurant": item["restaurant"],
                "price_kzt": item["price_kzt"]
            })

    limit = state.get("budget_limit")
    subtotal = sum(i["price_kzt"] * i["qty"] for i in state["cart"])
    if limit is not None:
        selected = [i for i in selected if not additions_problem(state,[dict(i,qty=1)],delivery)]
    selected = selected[:1]
    state["extras"] = selected

    if not selected:
        return ""

    result = "\n\nХотите дополнить заказ?\n"

    for n, i in enumerate(selected, 1):
        result += f'{n}. {i["name"]} — {i["price_kzt"]} ₸\n'

    result += 'Напишите «Добавь дополнение 1», если хотите его заказать.'
    return result


def cart_reply(state, text, menu, restaurants=None, delivery=None, now=None):
    msg = text.lower().strip().strip("!.?").replace("ё", "е")


    if restaurants is not None and delivery is not None:
        from checkout import reply
        answer = reply(state, msg, restaurants, delivery, now, original_text=text)
        if answer is not None:
            return answer

    if msg in ("нет", "не надо", "без дополнений", "жоқ", "жок"):
        state["extras"]=[]
        return "Хорошо, без дополнений. Для продолжения напишите «Оформить заказ»." if state["cart"] else None
    if msg in ["дополнения", "что добавить", "что посоветуешь"]:
        return (suggest_extras(state, menu, restaurants, now, delivery) or "Подходящих дополнений пока нет.") if state["cart"] else None

    extra = re.fullmatch(r"добав(?:ь|ить)\s+дополнение\s+(\d{1,3})", msg)

    if extra:
        n = int(extra.group(1))
        extras = state.get("extras", [])

        if not 1 <= n <= len(extras):
            return "Сначала запросите дополнения."

        item = extras[n - 1]
        problem=additions_problem(state,[dict(item,qty=1)],delivery)
        if problem: return problem
        if not is_open(item,restaurants,now):
            state["extras"]=[]
            return "Этот ресторан уже закрылся. Подберу другое блюдо из открытых ресторанов."
        state["extras"] = []

        if not any(i["restaurant"] == item["restaurant"] for i in state["cart"]):
            return "Сначала выберите основное блюдо."

        for existing in state["cart"]:
            if all(existing[k] == item[k] for k in item):
                existing["qty"] += 1
                break
        else:
            state["cart"].append(dict(item, qty=1))

        return "Дополнение добавлено!\n\n" + cart_text(state)

    if msg in ["корзина", "покажи корзину", "моя корзина"]:
        return cart_text(state)

    if msg in ["очисти корзину", "очистить корзину"]:
        dietary=state.get("dietary_context")
        reset_order(state)
        if dietary: state["dietary_context"]=dietary
        return "Корзина очищена."



    remove = re.fullmatch(r"(?:удали|убери)\s+(\d{1,3})", msg)
    if remove:
        n = int(remove.group(1))
        if 1 <= n <= len(state["cart"]):
            state["cart"].pop(n - 1)
            state["extras"]=[]
            return cart_text(state)
        return "Такого номера в корзине нет."

    numbers = {
        "один": 1, "одну": 1, "первый": 1,
        "два": 2, "две": 2, "второй": 2,
        "три": 3, "третий": 3, "первую":1, "первое":1, "вторую":2, "второе":2, "третью":3, "третье":3,
        "четыре": 4, "четвертый": 4,
        "пять": 5, "пятый": 5
    }

    choice = re.fullmatch(
        r"(?:выбираю|выбрать|вариант|номер)\s+№?\s*(\w+)|№\s*(\w+)", msg
    )

    if choice:
        value = choice.group(1) or choice.group(2)
        n = integer(value,3) if value.isdecimal() else numbers.get(value,0)
        n = n or 0

        if 1 <= n <= len(state["results"]):
            item=state["results"][n-1]
            if not is_open(item,restaurants,now):
                state.update(selected=None,results=[],extras=[])
                return "Этот ресторан уже закрылся. Сделайте новый поиск."
            state["selected"] = item
            return (
                f'Вы выбрали {state["selected"]["name"]}. '
                "Сколько порций?"
            )

        return "Выберите номер блюда из последнего списка."

    qty = re.fullmatch(
        r"(?:(?:возьму|добавь|беру|мне|давайте|хочу)\s+)?(\w+)"
        r"(?:\s+(?:порций|порции|порцию|штуки|штук|шт))?",
        msg
    )

    if qty:
        value = qty.group(1)
        n = integer(value,3) if value.isdecimal() else numbers.get(value)
        if value.isdigit() and n is None:
            return "Введите обычное число от 1 до 99."
        if n is not None:
            if not state["selected"]:
                if len(state["results"]) == 1:
                    state["selected"] = state["results"][0]
                else:
                    return "Сначала выберите блюдо: например, «Выбираю 1»."

            if not 1 <= n <= 99:
                return "Укажите количество от 1 до 99."

            item = state["selected"]
            if not is_open(item,restaurants,now):
                state.update(selected=None,results=[],extras=[])
                return "Этот ресторан уже закрылся. Сделайте новый поиск."
            problem=additions_problem(state,[dict(item,qty=n)],delivery)
            if problem: return problem + "\nВведите другое количество."
            state["selected"] = None

            for existing in state["cart"]:
                if all(existing[k] == item[k] for k in item):
                    existing["qty"] += n
                    break
            else:
                state["cart"].append(dict(item, qty=n))

            return "Добавлено в корзину!\n\n" + cart_text(state) + suggest_extras(state, menu, restaurants, now, delivery)

    return None
