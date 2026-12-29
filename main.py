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
    lang: str | None = Field(default=None, pattern="^(ru|kk)$")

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
from order_state import get_session, save_session, cart_reply, remember, connection
from customer_intents import money, budget_includes_delivery, explicit_budget, dietary, allergy_reply, contains_avoided, faq, repair_request, detail_reply, named_dishes, general_meal_request, refinement
from order_rules import total, reset_order, delivery_costs

@app.post("/chat")
def chat(data: Message, request: Request, response: Response):
    sid, state = get_session(request, response)
    try:
        if data.lang: state["lang"]=data.lang
        answer = process_message(state, data.message)
        if answer is not None:
            return {"reply": answer}
        return {"reply": "Уточните запрос."}
    finally:
        save_session(sid, state)

@app.post("/chat/reset")
def reset_chat(request: Request, response: Response):
    sid=request.cookies.get("mk_session","")
    if sid:
        with connection() as db:
            db.execute("DELETE FROM sessions WHERE id=?",(sid,))
    response.delete_cookie("mk_session")
    return {"reset": True}

def process_message(state, message, db=None):
    from dialogue import language, normalize_command, localize
    from operator_queue import enqueue, capture_order
    if not message.strip():
        return "Напишите сообщение."
    preferred = language(state,message)
    if preferred: return preferred
    address_stage=state.get("checkout",{}).get("stage")=="address"
    message = normalize_command(repair_request(message)) if not address_stage else message
    lower=message.lower().strip(" !?.")
    if lower in ("новый диалог","новый заказ","начать заново","жаңа тапсырыс","жаңа диалог"):
        reset_order(state)
        return "Жаңа диалог басталды. Не жегіңіз келеді?" if state.get("lang")=="kk" else "Начали новый диалог. Что хотите заказать?"
    if lower in ("оператор", "позовите оператора", "человек", "связаться с оператором", "оператормен сөйлесу", "оператор нужен"):
        identifier=enqueue("support",{"reason":"operator_requested","demo_only":True},db=db)
        return (f"Сынақ өтініші {identifier}. Нақты хабар жіберілмеді." if state.get("lang")=="kk" else f"Тестовое обращение {identifier}. Реальные сообщения оператору не отправлены.")
    if lower in ("спасибо","благодарю","рақмет","рахмет"):
        return "Оқасы жоқ! Тағы қандай тағам керек?" if state.get("lang")=="kk" else "Пожалуйста! Чем ещё могу помочь?"
    if lower in ("рестораны","список ресторанов","мейрамханалар"):
        from restaurant_hours import open_names
        available=open_names(restaurants)
        return "\n".join(f'{r["name"]} — '+(("ашық" if r["name"].lower() in available else "жабық") if state.get("lang")=="kk" else ("открыт" if r["name"].lower() in available else "закрыт")) for r in restaurants)
    if not address_stage:
        ctx=dietary(state,message)
        if ctx is not None:
            state.pop("checkout",None)
            return allergy_reply(state,message,menu,restaurants,db)
        if explicit_budget(message):
            b=money(message)
            if b is not None:
                state["budget_limit"]=b
                if budget_includes_delivery(message): state["budget_delivery"]=True
                elif "без доставки" in lower: state["budget_delivery"]=False
                state.pop("recommend_context",None); state.pop("recommend_pending",None);state["plans"]=[]
                return localize(state,f"Общий бюджет: {b} ₸. "+("Включая доставку." if state.get("budget_delivery") else "На блюда, доставка отдельно.")+(" Продолжайте оформление." if state.get("checkout") else " Что хотите заказать или изменить в корзине?"))
    answer=faq(state,message,restaurants,database["delivery"]) if not address_stage else None
    if answer: return answer
    detail=detail_reply(state,message,menu,restaurants) if not address_stage else None
    if detail: return detail
    if state.get("dietary_context",{}).get("allergy") and re.search(r"оформ|подтверд|заказать|выбираю|тапсырыс|растау|таңдай|добав",lower):
        return ("Аллергияны асүй растауы керек. «Оператор» деп жазыңыз." if state.get("lang")=="kk" else "Из-за указанной аллергии нельзя подтвердить заказ без проверки состава кухней. Напишите «Оператор».")
    if state.get("dietary_context",{}).get("allergy") and lower not in ("корзина","очисти корзину","отмена","спасибо"):
        return allergy_reply(state,message,menu,restaurants,db)
    from recommendations import handle
    if state.get("recommend_pending") and not state.get("checkout"):
        if message in ("отмена","корзина","очисти корзину","оформить заказ"):
            state.pop("recommend_pending",None)
        else:
            special = handle(state,message,menu,restaurants,database["delivery"])
            if special is not None:
                return localize(state,special)
    previous=state.get("last_demo_order",{}).get("id")
    answer = cart_reply(state, message, menu, restaurants, database["delivery"])
    if answer is not None:
        if state.get("last_demo_order",{}).get("id") != previous:
            capture_order(state,db=db)
        return localize(state,answer)
    from recommendations import handle
    special = handle(state, message, menu, restaurants,database["delivery"])
    if special is not None:
        return localize(state, special)
    state["selected"] = None
    state["results"] = []
    state["plans"] = []
    state["extras"] = []
    return localize(state,search_chat(Message(message=message), state)["reply"])

def search_chat(data: Message, state):

    message = data.message.lower().strip().replace("ё", "е")

    if message.strip(" !?.") in ["сәлем", "салем", "сәлеметсіз бе","салеметсиз бе","ассалаумағалейкум","ассалаумагалейкум"]:
        return {"reply": "Сәлеметсіз бе! Қандай тағам іздейсіз?"}

    if message.strip(" !?.") in ["привет", "здравствуйте"]:
        return {"reply": "Здравствуйте! Какое блюдо хотите? Могу подобрать варианты по бюджету."}

    if "аллерг" in message or "аллергия" in message or "аллерген" in message:
        return {"reply": "Информацию об аллергенах необходимо уточнить у оператора."}

    from assistant_nlp import normalize_request
    chosen_restaurant = next((r["name"] for r in sorted(restaurants,key=lambda r:len(r["name"]),reverse=True) if r["name"].casefold() in message.casefold()),None)
    if chosen_restaurant:
        message = message.replace(chosen_restaurant.lower(), "").strip()
    named=named_dishes(message,menu)
    budget=money(message)
    message = normalize_request(message, menu)
    if budget is None: budget=money(message)
    if budget_includes_delivery(message): state["budget_delivery"]=True
    elif "без доставки" in message: state["budget_delivery"]=False

    from assistant_nlp import FOODS
    words = list(FOODS)

    keywords = [w for w in words if w in message]

    cheap = any(w in message for w in ["недорог", "дешев", "бюджетн", "арзан"])
    # Keep only positive constraints; ingredient exclusions require kitchen confirmation.
    if re.search(r"\b(?:без|исключить|алмаймын)\s+(?:лук|мяс|молок|орех|глютен|сыр|сахар|куриц|яйц|рыб)", message):
        return {"reply":"Состав и возможность исключить ингредиент нужно уточнить у оператора. Не могу гарантировать его отсутствие."}
    followup = refinement(message)
    generic=general_meal_request(message)
    previous = state.get("search_context",{}) if followup else {}
    if not keywords and previous.get("keywords"): keywords=previous["keywords"]
    if not chosen_restaurant and previous.get("restaurant"): chosen_restaurant=previous["restaurant"]
    if budget is None and followup and previous.get("budget"): budget=previous["budget"]
    if budget is None: budget=state.get("budget_limit")
    if followup and any(x in message for x in ("дешев","арзан")): cheap=True
    if followup and not budget: budget=state.get("budget_limit")
    if not followup and not generic and not named and not keywords and not chosen_restaurant and money(message) is None and not cheap and not any(w in message for w in ("остр","ащы")):
        # An unrelated message must not produce random food just because the previous search had a budget.
        budget=None
    state["search_context"]={"keywords":keywords,"restaurant":chosen_restaurant,"budget":budget}

    results = [i for i in menu if i["price_kzt"] > 0]

    if named:
        ids={i["id"] for i in named}
        results=[i for i in results if i["id"] in ids]
    elif keywords:
        results = [
            i for i in results
            if all(w in i["name"].lower().replace("ё", "е") or ("/" not in i["category"] and " и " not in i["category"] and w in i["category"].lower().replace("ё", "е")) for w in keywords)
        ]
    elif budget is None and not cheap and not chosen_restaurant and not generic and not any(w in message for w in ("остр", "ащы")):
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
        remaining=budget-total(state["cart"])
        results = [i for i in results if i["price_kzt"] <= remaining]
        if state.get("budget_delivery"):
            d=database["delivery"]
            results=[i for i in results if total(state["cart"])+i["price_kzt"]+sum(delivery_costs(state["cart"]+[dict(i,qty=1)],d,"city").values())<=budget]

    if not named and not keywords and (budget is not None or cheap or generic):
        meals = [
            i for i in results
            if any(w in i["name"].lower() for w in
                   ["донер", "бургер", "пицц", "плов",
                    "шашлык", "паст", "суп", "ролл"])
        ]
        if meals:
            results = meals

    from recommendations import spicy, allowed
    sp=spicy(message)
    if sp is None and followup: sp=state.get("spicy_constraint")
    if sp:
        state["spicy_constraint"]=sp
        results=[i for i in results if allowed(i,sp)]
    ctx=state.get("dietary_context")
    if ctx: results=[i for i in results if not contains_avoided(i,ctx)]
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
                            and (budget is None or i["price_kzt"]+total(state["cart"]) <= budget)
                            and (not ctx or not contains_avoided(i,ctx))
                            and allowed(i,sp)
                            and (not state.get("budget_delivery") or budget is None or total(state["cart"])+i["price_kzt"]+sum(delivery_costs(state["cart"]+[dict(i,qty=1)],database["delivery"],"city").values())<=budget)
                            and keywords and all(w in i["name"].lower().replace("ё","е") for w in keywords)]
            if alternatives:
                item = min(alternatives, key=lambda i:i["price_kzt"])
                remember(state,[item])
                return {"reply": f"В меню не нашла запрошенное сочетание. Реальная альтернатива: {item['name']} — {item['price_kzt']} ₸, ресторан {item['restaurant']}. Если подходит, напишите «Выбираю 1»."}
        return {"reply": "Не нашла подходящих блюд в базе. Могу подобрать по бюджету, кухне, названию или остроте. Например: «Что поесть за 3000 тенге?»"}

    reply = "Рекомендую следующие варианты:\n\n"

    remember(state, results[:5])
    for number, i in enumerate(results[:5], 1):
        reply += f'{number}. {i["name"]} — {i["price_kzt"]} ₸\nРесторан: {i["restaurant"]}\n\n'

    if budget is not None:
        reply += f"Бюджет на блюда: {budget} ₸. " + ("Доставка учитывается при оформлении." if state.get("budget_delivery") else "Доставка отдельно. Если бюджет включает её, уточните «Бюджет ... с доставкой».")+"\n"
    if ctx: reply+="Состав нужно уточнить у кухни; отсутствие ингредиента не гарантировано.\n"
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
<label for="language">Язык / Тіл:</label> <select id="language"><option value="ru-RU">Русский</option><option value="kk-KZ">Қазақша</option></select>
<button type="button" id="resetChat" title="Новый диалог / Жаңа диалог">Новый диалог</button>
<div>Ваш персональный помощник MK Family</div>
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
<button id="voice" type="button" title="Голосовой ввод / Дауыспен енгізу">🎙</button>
<button id="audioFileButton" type="button" hidden title="Загрузить аудио / Аудио жүктеу">📎</button>
<input id="audioFile" type="file" accept="audio/*" hidden>
<button id="send">Отправить</button>
</form>
<div id="voiceStatus" role="status" style="font-size:12px;padding:0 16px 8px"></div>
</div>

<script>
const messages = document.getElementById("messages");
const input = document.getElementById("message");
const send = document.getElementById("send");
const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const voice = document.getElementById("voice");
const voiceStatus = document.getElementById("voiceStatus");
const language = document.getElementById("language");
const resetChat = document.getElementById("resetChat");
const audioFile = document.getElementById("audioFile");
const audioFileButton = document.getElementById("audioFileButton");
let explicitLanguage = null, localAudio = false, recorder = null, recordingTimer = null, recognition = null;
language.onchange = () => { explicitLanguage = language.value.slice(0,2); };
const sayStatus = (ru,kk) => { voiceStatus.textContent = language.value.startsWith("kk") ? kk : ru; };
fetch("/voice/status").then(r=>r.json()).then(data=>{
    localAudio=!!data.local_audio;
    audioFileButton.hidden=!localAudio;
    if (!localAudio && !SpeechRecognition) sayStatus("Диктовка недоступна в этом браузере. Введите текст вручную.", "Бұл браузерде диктовка қолжетімсіз. Мәтінді теріңіз.");
}).catch(()=>{});
async function transcribeAudio(blob){
    if (!blob || !blob.size) {sayStatus("Аудио пустое.", "Аудио бос."); return;}
    if (blob.size>10*1024*1024) {sayStatus("Аудио больше 10 МБ.", "Аудио 10 МБ-тан үлкен."); return;}
    voice.disabled=true;
    sayStatus("Распознаю запись…","Аудионы танудамын…");
    try {
        const response=await fetch("/voice/transcribe?lang="+language.value.slice(0,2),{method:"POST",headers:{"Content-Type":blob.type||"audio/mp4"},body:blob});
        if (!response.ok) throw new Error("voice unavailable");
        const data=await response.json();
        input.value=data.transcript;
        sayStatus("Проверьте текст и нажмите «Отправить».","Мәтінді тексеріп, «Жіберу» түймесін басыңыз.");
        input.focus();
    } catch {
        sayStatus("Не удалось распознать запись. Попробуйте ещё раз или введите текст.", "Аудионы тану мүмкін болмады. Қайта көріңіз немесе мәтін теріңіз.");
    } finally { voice.disabled=false; }
}
audioFileButton.onclick=()=>audioFile.click();
audioFile.onchange=()=>{ if(audioFile.files[0]) transcribeAudio(audioFile.files[0]); audioFile.value=""; };
voice.onclick=async()=>{
    if(recorder && recorder.state==="recording"){ recorder.stop();return; }
    if(localAudio && navigator.mediaDevices?.getUserMedia && window.MediaRecorder){
        try{
            const stream=await navigator.mediaDevices.getUserMedia({audio:true});
            try{
                recorder=new MediaRecorder(stream);const chunks=[];
                recorder.ondataavailable=e=>{ if(e.data.size) chunks.push(e.data); };
                recorder.onerror=()=>{stream.getTracks().forEach(t=>t.stop());clearTimeout(recordingTimer);voice.textContent="🎙";sayStatus("Ошибка записи.","Жазу қатесі.");};
                recorder.onstop=()=>{
                    clearTimeout(recordingTimer);
                    stream.getTracks().forEach(t=>t.stop());
                    const blob=new Blob(chunks,{type:recorder.mimeType||chunks[0]?.type||"audio/webm"});
                    voice.textContent="🎙";transcribeAudio(blob);
                };
                recorder.start();voice.textContent="■";
                sayStatus("Говорите. Нажмите ещё раз для остановки.","Сөйлеңіз. Тоқтату үшін қайта басыңыз.");
                recordingTimer=setTimeout(()=>{if(recorder.state==="recording") recorder.stop();},60000);
            }catch(error){stream.getTracks().forEach(t=>t.stop());throw error;}
        }catch{sayStatus("Нет доступа к микрофону. Разрешите его или загрузите аудио.", "Микрофонға рұқсат беріңіз немесе аудио жүктеңіз.");}
        return;
    }
    if(!SpeechRecognition){
        sayStatus(localAudio?"Загрузите аудиофайл через 📎.":"Диктовка недоступна. Введите текст или используйте диктовку клавиатуры.",localAudio?"📎 арқылы аудио жүктеңіз.":"Диктовка қолжетімсіз. Мәтін теріңіз.");
        return;
    }
    if(recognition){recognition.stop();return;}
    // Browser recognition can use the device/browser provider. No recording is auto-submitted.
    recognition=new SpeechRecognition();
    recognition.lang=language.value;recognition.interimResults=false;
    recognition.onstart=()=>{voice.textContent="■";sayStatus("Говорите. Диктовка может использовать сервис браузера.","Сөйлеңіз. Браузер диктовка қызметін пайдалануы мүмкін.");};
    recognition.onresult=e=>{input.value=e.results[0][0].transcript;input.focus();sayStatus("Проверьте текст перед отправкой.","Жібермес бұрын мәтінді тексеріңіз.");};
    recognition.onerror=()=>sayStatus("Браузер не распознал речь. Проверьте разрешение микрофона или язык. При наличии локального режима загрузите запись.","Браузер сөзді танымады. Микрофон рұқсатын және тілді тексеріңіз.");
    recognition.onend=()=>{recognition=null;voice.textContent="🎙";};
    try{recognition.start();}catch{recognition=null;sayStatus("Диктовка недоступна.","Диктовка қолжетімсіз.");}
};
async function newDialog(){
    if(send.disabled)return;
    send.disabled=true;resetChat.disabled=true;
    try{
        const response=await fetch("/chat/reset",{method:"POST"});
        if(!response.ok) throw new Error("reset failed");
        messages.replaceChildren();input.value="";
        addMessage(language.value.startsWith("kk")?"Жаңа диалог. Не жегіңіз келеді?":"Новый диалог. Что хотите заказать?");
    }catch{addMessage("Не удалось начать новый диалог. Попробуйте ещё раз.");}
    finally{send.disabled=false;resetChat.disabled=false;}
}
resetChat.onclick=newDialog;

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
            body: JSON.stringify({message: message, lang: explicitLanguage})
        });

        if (response.status===429) {
            const detail=await response.json();
            addMessage(detail.detail==="Session limit reached"?"Лимит диалога исчерпан. Нажмите «Новый диалог».":"Слишком много запросов. Попробуйте через минуту.");
            return;
        }
        if (!response.ok) throw new Error("Request failed");
        const data = await response.json();
        addMessage(data.reply);
        explicitLanguage=null;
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

from web_voice import make_router
app.include_router(make_router())
