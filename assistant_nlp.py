
import re
import os
import httpx
from difflib import get_close_matches

FOODS = {
    "донер": ["донер", "данер", "донар", "шаурма", "дөнер"],
    "бургер": ["бургер", "гамбургер", "бургерчик"],
    "пицц": ["пицца", "пица", "пицу", "питца", "пиццу"],
    "суши": ["суши", "суси"],
    "ролл": ["ролл", "роллы"],
    "салат": ["салат"],
    "суп": ["суп", "сорпа"],
    "паст": ["паста"],
    "стейк": ["стейк"],
    "куриц": ["курица", "курицы", "тауық"],
    "плов": ["плов", "палау"],
    "шашлык": ["шашлык", "кәуап"],
    "кофе": ["кофе", "кофэ"],
    "завтрак": ["завтрак", "таңғы ас", "тангы ас"],
    "напит": ["напиток", "напитки", "сусын", "сусындар"],
    "десерт": ["десерт", "тәтті", "тәттілер"],
    "комбо": ["комбо", "набор", "сет"],
    "манты": ["манты", "мәнті"],
    "лагман": ["лагман", "лағман"],
    "баурсак": ["баурсак", "бауырсақ"],
    "чай": ["чай", "шай"],
    "вок": ["вок", "wok"],
    "фри": ["фри", "картошка фри"],
    "рыб": ["рыба", "балық"],
    "баранин": ["баранина", "қой еті"],
    "говядин": ["говядина", "говядины", "сиыр еті"]
}

def normalize_request(message, menu):
    message = message.lower().strip().replace("ё","е")

    message = re.sub(
        r"(\d+)\s*(?:тысяч[а-я]*|тыс\.?|тыщ[а-я]*|мың)",
        lambda m: str(int(m.group(1)) * 1000) + " тенге",
        message
    )

    message = re.sub(
        r"\b(?:за|на)\s+(\d{3,})\b",
        lambda m: "до " + m.group(1),
        message
    )

    for food, aliases in FOODS.items():
        for alias in aliases:
            message = re.sub(
                r"\b" + re.escape(alias) + r"\b",
                food, message
            )

    if any(food in message for food in FOODS):
        return message

    aliases = {
        alias: food
        for food, names in FOODS.items()
        for alias in names
    }

    if any(message in i["name"].lower() for i in menu):
        return message

    for word in re.findall(r"\w+", message):
        if len(word) < 4:
            continue
        matches = get_close_matches(
            word, aliases, n=1, cutoff=0.82
        )
        if matches:
            return message + " " + aliases[matches[0]]

    if any(w in message for w in [
        "поесть", "бюджет", "недорог", "дешев"
    ]) and re.search(r"\d", message):
        return message

    if os.environ.get("MK_ENABLE_OLLAMA") != "1":
        return message

    try:
        response = httpx.post(
            "http://127.0.0.1:11434/api/generate",
            json={
                "model": "qwen3:1.7b",
                "system": (
                    "Ты классификатор запросов ресторана "
                    "MK Family в Казахстане. Определи "
                    "явно запрошенное блюдо. "
                    "Ответь JSON. Если блюдо не указано, "
                    "верни пустую категорию. Не угадывай."
                ),
                "prompt": message[:1000],
                "format": {
                    "type": "object",
                    "properties": {
                        "category": {
                            "type": "string",
                            "enum": [""] + list(FOODS)
                        }
                    },
                    "required": ["category"]
                },
                "stream": False,
                "think": False,
                "options": {
                    "temperature": 0,
                    "num_ctx": 2048,
                    "num_predict": 64
                }
            },
            timeout=5
        )
        response.raise_for_status()
        import json
        result = json.loads(response.json()["response"])
        category = result.get("category", "")

        if category in FOODS:
            return message + " " + category

    except Exception:
        pass

    return message
