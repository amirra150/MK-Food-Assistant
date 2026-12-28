import json
from pathlib import Path
from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="MK Food Assistant")

DB_PATH = Path(__file__).parent / "MK_Family_menu_database.json"

with open(DB_PATH, encoding="utf-8") as file:
    database = json.load(file)

menu = database["menu"]
restaurants = database["restaurants"]

class Message(BaseModel):
    message: str = Field(min_length=1, max_length=4000)

@app.get("/")
def home():
    return {
        "status": "online",
        "bot": "MK Food Assistant",
        "restaurants": len(restaurants),
        "menu_items": len(menu)
    }

@app.get("/restaurants")
def get_restaurants():
    return restaurants

@app.get("/menu")
def search_menu(query: str = "", max_price: int = 100000):
    results = [
        item for item in menu
        if query.lower() in item["name"].lower()
        and item["price_kzt"] <= max_price
    ]
    return results[:20]

import re

from fastapi import Request, Response
from order_state import get_session, save_session, cart_reply, remember

@app.post("/chat")
def chat(data: Message, request: Request, response: Response):
    sid, state = get_session(request, response)
    try:
        answer = process_message(state, data.message)
        if answer is not None:
            return {"reply": answer}
        return {"reply": "Уточните запрос."}
    finally:
        save_session(sid, state)

def process_message(state, message, db=None):
    from dialogue import language, normalize_command, localize
    from operator_queue import enqueue, capture_order
    if not message.strip():
        return "Напишите сообщение."
    preferred = language(state,message)
    if preferred: return preferred
    message = normalize_command(message) if not state.get("checkout",{}).get("stage") == "address" else message
    if any(w in message.lower() for w in ("аллерг", "аллерген", "жержаңғақ", "жержаңгак")):
        identifier=enqueue("allergy",{"reason":"allergen_question","demo_only":True},db=db)
        return localize(state,"Информацию об аллергенах необходимо уточнить у оператора. Без подтверждения кухни безопасность блюда не гарантируется.") + f" DEMO: {identifier}."
    if message.lower().strip(" !?.") in ("оператор", "позовите оператора", "человек", "связаться с оператором", "оператормен сөйлесу"):
        identifier=enqueue("support",{"reason":"operator_requested","demo_only":True},db=db)
        return f"Тестовое обращение {identifier} в локальной очереди. Реальные сообщения не отправлены."
    if message.lower() in ("спасибо","благодарю","рақмет"):
        return "Оқасы жоқ! Тағы қандай тағам керек?" if state.get("lang")=="kk" else "Пожалуйста! Чем ещё могу помочь?"
    if message.lower() in ("рестораны","список ресторанов","мейрамханалар"):
        from restaurant_hours import open_names
        available=open_names(restaurants)
        return "\n".join(f'{r["name"]} — '+("открыт" if r["name"].lower() in available else "закрыт") for r in restaurants)
    from recommendations import handle
    if state.get("recommend_pending") and not state.get("checkout"):
        if message in ("отмена","корзина","очисти корзину","оформить заказ"):
            state.pop("recommend_pending",None)
        else:
            special = handle(state,message,menu,restaurants)
            if special is not None:
                return localize(state,special)
    previous=state.get("last_demo_order",{}).get("id")
    answer = cart_reply(state, message, menu, restaurants, database["delivery"])
    if answer is not None:
        if state.get("last_demo_order",{}).get("id") != previous:
            capture_order(state,db=db)
        return localize(state,answer)
    from recommendations import handle
    special = handle(state, message, menu, restaurants)
    if special is not None:
        return localize(state, special)
    state["selected"] = None
    state["results"] = []
    return localize(state,search_chat(Message(message=message), state)["reply"])

def search_chat(data: Message, state):

    message = data.message.lower().strip().replace("ё", "е")

    if message.strip(" !?.") in ["сәлем", "салем", "сәлеметсіз бе"]:
        return {"reply": "Сәлеметсіз бе! Қандай тағам іздейсіз?"}

    if message.strip(" !?.") in ["привет", "здравствуйте"]:
        return {"reply": "Здравствуйте! Какое блюдо хотите? Могу подобрать варианты по бюджету."}

    if "аллерг" in message or "аллергия" in message or "аллерген" in message:
        return {"reply": "Информацию об аллергенах необходимо уточнить у оператора."}

    from assistant_nlp import normalize_request
    chosen_restaurant = next((r["name"] for r in sorted(restaurants,key=lambda r:len(r["name"]),reverse=True) if r["name"].casefold() in message.casefold()),None)
    if chosen_restaurant:
        message = message.replace(chosen_restaurant.lower(), "").strip()
    message = normalize_request(message, menu)

    budget = None
    match = re.search(r"(\d[\d ]*)\s*(тенге|теңге|тг|₸)", message)

    if not match:
        match = re.search(r"до\s+(\d[\d ]*)", message)

    if match:
        budget = int(match.group(1).replace(" ", ""))

    from assistant_nlp import FOODS
    words = list(FOODS)

    keywords = [w for w in words if w in message]

    cheap = any(w in message for w in ["недорог", "дешев", "бюджетн", "арзан"])
    # Keep only positive constraints; ingredient exclusions require kitchen confirmation.
    if re.search(r"\b(?:без|исключить|алмаймын)\s+(?:лук|мяс|молок|орех|глютен|сыр|сахар|куриц|яйц|рыб)", message):
        return {"reply":"Состав и возможность исключить ингредиент нужно уточнить у оператора. Не могу гарантировать его отсутствие."}
    followup = bool(re.fullmatch(r"(?:до|на|за)\s+\d[\d ]*(?:\s*(?:тенге|тг|₸))?|подешевле|дешевле|арзан",message))
    previous = state.get("search_context",{}) if followup else {}
    if not keywords and previous.get("keywords"): keywords=previous["keywords"]
    if not chosen_restaurant and previous.get("restaurant"): chosen_restaurant=previous["restaurant"]
    if budget is None and followup and previous.get("budget"): budget=previous["budget"]
    if followup: cheap=True
    state["search_context"]={"keywords":keywords,"restaurant":chosen_restaurant,"budget":budget}

    results = [i for i in menu if i["price_kzt"] > 0]

    if keywords:
        results = [
            i for i in results
            if all(w in i["name"].lower().replace("ё", "е") or ("/" not in i["category"] and " и " not in i["category"] and w in i["category"].lower().replace("ё", "е")) for w in keywords)
        ]
    elif budget is None and not cheap and not chosen_restaurant and not any(w in message for w in ("остр", "ащы")):
        results = [
            i for i in results
            if message in i["name"].lower()
        ]

    if chosen_restaurant:
        results = [i for i in results if i["restaurant"] == chosen_restaurant]
    for ingredient in ("ананас", "гриб", "лосос", "кревет", "бекон"):
        if ingredient in message:
            results = [i for i in results if ingredient in (i["name"]+" "+(i.get("description") or "")+" "+(i.get("composition") or "")).lower()]
    if budget is not None:
        state["budget_limit"] = budget
        results = [i for i in results if i["price_kzt"] <= budget]

    if not keywords and (budget is not None or cheap):
        meals = [
            i for i in results
            if any(w in i["name"].lower() for w in
                   ["донер", "бургер", "пицц", "плов",
                    "шашлык", "паст", "суп", "ролл"])
        ]
        if meals:
            results = meals

    if any(w in message for w in ["неостр", "не остр", "без остр", "ащы емес"]):
        results = [i for i in results if i.get("spiciness") == "неострое" and not i.get("spiciness_note")]
    elif any(w in message for w in ["острое", "острый", "ащы"]):
        results = [i for i in results if i.get("spiciness") == "острое"]
    from restaurant_hours import open_names
    available = open_names(restaurants)
    if results:
        results = [i for i in results if i["restaurant"].lower().strip() in available]
        if not results:
            return {"reply": "Подходящие рестораны сейчас закрыты. Попробуйте в часы их работы."}

    results.sort(key=lambda i: i["price_kzt"],
                 reverse=budget is not None and not cheap)

    if not results:
        # Give honest alternatives from the source; never claim an unavailable combination exists.
        if chosen_restaurant or keywords:
            alternatives = [i for i in menu if i["price_kzt"] > 0 and i["restaurant"].lower() in available
                            and (budget is None or i["price_kzt"] <= budget)
                            and keywords and all(w in i["name"].lower().replace("ё","е") for w in keywords)]
            if alternatives:
                item = min(alternatives, key=lambda i:i["price_kzt"])
                remember(state,[item])
                return {"reply": f"В меню не нашла запрошенное сочетание. Реальная альтернатива: {item['name']} — {item['price_kzt']} ₸, ресторан {item['restaurant']}. Если подходит, напишите «Выбираю 1»."}
        return {"reply": "Не нашла подходящих блюд в базе. Уточните название или бюджет."}

    reply = "Рекомендую следующие варианты:\n\n"

    remember(state, results[:5])
    for number, i in enumerate(results[:5], 1):
        reply += f'{number}. {i["name"]} — {i["price_kzt"]} ₸\nРесторан: {i["restaurant"]}\n\n'

    reply += "Выберите блюдо: например, «Выбираю 1»."
    return {"reply": reply}


from fastapi.responses import HTMLResponse

@app.get("/web", response_class=HTMLResponse)
def web_chat():
    return """
<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MK Food Assistant</title>
<style>
* { box-sizing: border-box; }
body {
    margin: 0;
    font-family: Arial, sans-serif;
    background: #f5f3ee;
    color: #26372e;
}
.chat {
    max-width: 800px;
    height: 100dvh;
    margin: auto;
    display: flex;
    flex-direction: column;
    background: white;
}
header {
    background: #174c37;
    color: white;
    padding: 22px;
}
h2 { margin: 0 0 6px; }
#messages {
    flex: 1;
    overflow-y: auto;
    padding: 20px;
}
.message {
    padding: 14px;
    margin-bottom: 12px;
    border-radius: 14px;
    background: #edf0e9;
    max-width: 85%;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
.user {
    background: #174c37;
    color: white;
    margin-left: auto;
}
form {
    display: flex;
    gap: 10px;
    padding: 16px;
    border-top: 1px solid #eee;
}
input {
    flex: 1;
    min-width: 0;
    padding: 14px;
    font-size: 16px;
    border: 1px solid #ccc;
    border-radius: 12px;
}
button {
    background: #174c37;
    color: white;
    border: none;
    border-radius: 12px;
    padding: 14px;
    cursor: pointer;
}
button:disabled { opacity: 0.5; }
</style>
</head>
<body>
<div class="chat">
<header>
<h2>MK Food Assistant</h2>
<label for="language">Язык диктовки / Тіл:</label> <select id="language"><option value="ru-RU">Русский</option><option value="kk-KZ">Қазақша</option></select>
Ваш персональный помощник MK Family
</header>

<div id="messages" aria-live="polite">
<div class="message">
Здравствуйте! Сәлеметсіз бе! 👋
Какое блюдо вы ищете?
</div>
</div>

<form id="chatForm">
<input id="message" placeholder="Напишите сообщение..."
aria-label="Сообщение" autocomplete="off" required>
<button id="voice" type="button" hidden title="Диктовка">🎙</button>
<button id="send">Отправить</button>
</form>
</div>

<script>
const messages = document.getElementById("messages");
const input = document.getElementById("message");
const send = document.getElementById("send");
const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const voice = document.getElementById("voice");
if (SpeechRecognition) {
    voice.hidden = false;
    voice.onclick = () => {
        const recognition = new SpeechRecognition();
        recognition.lang = document.getElementById("language").value;
        recognition.onresult = event => { input.value = event.results[0][0].transcript; input.focus(); };
        recognition.onerror = () => addMessage("Диктовка недоступна. Введите текст вручную.");
        try { recognition.start(); } catch { addMessage("Не удалось включить микрофон."); }
    };
}

function addMessage(text, type = "") {
    const div = document.createElement("div");
    div.className = "message " + type;
    div.textContent = text;
    messages.appendChild(div);
    messages.scrollTop = messages.scrollHeight;
}

document.getElementById("chatForm").onsubmit = async (e) => {
    e.preventDefault();
    const message = input.value.trim();
    if (!message || send.disabled) return;

    addMessage(message, "user");
    input.value = "";
    send.disabled = true;

    try {
        const response = await fetch("/chat", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({message: message})
        });

        if (!response.ok) throw new Error("Request failed");
        const data = await response.json();
        addMessage(data.reply);
    } catch (error) {
        addMessage("Не удалось получить ответ. Попробуйте ещё раз.");
    } finally {
        send.disabled = false;
        input.focus();
    }
};
</script>
</body>
</html>
"""
from operator_queue import router as operator_router
app.include_router(operator_router)
from whatsapp_adapter import router as whatsapp_router
app.include_router(whatsapp_router)

from whatsapp_outbox import router as outbox_router
app.include_router(outbox_router)
