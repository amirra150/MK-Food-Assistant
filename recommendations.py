"""Grounded group recommendations, conversational constraints, and jury safeguards."""
import re
from order_state import cart_text, remember
from restaurant_hours import open_names
from order_rules import total, budget_problem, integer, additions_problem, delivery_costs

CUISINES = {
    "азиат": ("Wok Point", "Afsona Family"),
    "казах": ("Sarqyt",),
    "восточ": ("AFSONA", "Afsona Family"),
    "турец": ("Taksim Fast Food", "Sarqyt", "NAN Cakes&Bakes"),
    "европ": ("NAN Cakes&Bakes", "Traveler's Coffee"),
    "фастфуд": ("Taksim Fast Food", "Friday"),
}
MAIN = {"Горячие блюда","Основные блюда","Донер Кебаб","Бургер","Бургеры и сэндвичи",
        "Воккер","Дурум","Мангал","Блюда на мангале","Лагманы","Паста","Кебабы",
        "Пицца","Пиццеты","Пицца/Пиде","Турецкая кухня","Блюда из печи",
        "Азия","Паста и Азия","Детское меню","Роллы","Японская кухня"}
NUMBERS = {"один":1,"одного":1,"два":2,"двое":2,"двух":2,"двоих":2,"три":3,"трое":3,"троих":3,"троем":3,
           "четыре":4,"четверо":4,"четверых":4,"пять":5,"пятерых":5,"шесть":6,"шестерых":6,"семь":7,"семерых":7,"восемь":8,"восьмерых":8,"девять":9,"десять":10,"екі":2,"еки":2,"үш":3,"уш":3,
           "бір":1,"бир":1,"төрт":4,"торт":4,"бес":5,"алты":6,"жеті":7,"жети":7,"сегіз":8,"сегиз":8,"тоғыз":9,"тогыз":9,"он":10}
KK = re.compile(r"маған|маган|адамға|адамга|тамақ|тамак|бірдеңе|бирдене|керек|теңге|тенге.*адам")
def norm(text):
    return text.lower().replace("ё","е").replace("\u00a0"," ").strip(" !?.")
def count(text):
    number=r"(?:\d{1,2}|"+ "|".join(sorted(NUMBERS,key=len,reverse=True))+r")"
    m=re.search(r"(?<!\w)("+number+r")\s*(?:человек\w*|людей|гост[яей]+|персон\w*|адам\w*|порци\w*)\b",text)
    if not m:
        m=re.search(r"\b(?:нас|накорм[ии])\s+("+number+r")\b(?![\d:])",text)
    if not m:
        # A bare number following «на» could be time, money or an address.
        m=re.search(r"\b(?:для|на)\s+("+"|".join(sorted(NUMBERS,key=len,reverse=True))+r")\b",text)
    if not m:
        m=re.search(r"\b(?:для|на)\s+(\d{1,2})\b(?!\s*(?:[:.,/]|тг\b|тенге|теңге|₸|тыс|час|мин))",text)
    if not m: return None
    v=m.group(1)
    return int(v) if v.isdigit() else NUMBERS[v]
def budget(text):
    from customer_intents import money
    return money(text)
def cuisine(text):
    for a,b in [("қазақ","казах"),("казак","казах"),("азия","азиат"),("шығыс","восточ"),("шыгыс","восточ"),("түрік","турец"),("турик","турец"),("еуроп","европ")]:
        text=text.replace(a,b)
    return next((k for k in CUISINES if k in text),None)
def spicy(text):
    if re.search(r"не\s*остр|без остр|не\s+(?:люблю|ем|хочу|переношу)\s+остр|не\s+было\s+остр|ащы емес|ашы емес|ащысыз|ащы болмасын|ащы (?:ұнамайды|унамайды|жемеймін|жемеймин)|ашы болмасын",text): return "mild"
    if re.search(r"остр|ащы|ашы",text): return "hot"
    if text in ("без разницы","любое","любая","все равно","бәрібір","барибир"): return "any"
    return None
def allowed(i, constraint):
    if constraint=="mild": return i.get("spiciness")=="неострое" and not i.get("spiciness_note")
    if constraint=="hot": return i.get("spiciness")=="острое"
    return True
def is_main(i):
    return i["category"] in MAIN and not re.search(r"соус|гренки|хлеб|лепешка",i["name"].lower())
def cuisine_item(i, kind):
    """Mixed-cuisine menus need dish-level filtering, not just a restaurant label."""
    if not kind: return True
    name=norm(i["name"])
    cat=i["category"]
    restaurant=i["restaurant"]
    if kind=="азиат":
        return cat in {"Воккер","Роллы","Японская кухня","Азия"} or bool(re.search(r"рамен|том.?ям|лагман|сомян|тибян|токпокки|удон|фунчоз|жарен[н]?ый рис|wok",name))
    if kind=="казах":
        return restaurant=="Sarqyt" and cat!="Турецкая кухня"
    if kind=="турец":
        if restaurant=="Taksim Fast Food": return cat in {"Донер Кебаб","Дурум","Пицца/Пиде"} and ("пицц" not in name)
        return cat=="Турецкая кухня" or bool(re.search(r"кефте|люля|кофте|искандер|пиде|адан[аы]|инчик",name))
    if kind=="европ":
        return cat not in {"Азия","Турецкая кухня"} and not re.search(r"том.?ям|wok|удон|жарен[н]?ый рис|кефте|люля|рамен",name)
    if kind=="восточ":
        return not re.search(r"спагетти|фетучини|шницель|паст[аы]|ролл|бургер|пицц",name) and cat!="Японская кухня"
    return True

def line(i):
    return f'{i["name"]} — {i["price_kzt"]} ₸ ({i["restaurant"]})'
def group_plan(items,n,b):
    """One individually priced main per guest; no unverified serving size claims."""
    items=sorted(items,key=lambda x:(x["price_kzt"],x["id"]))
    if not items or items[0]["price_kzt"]*n>b: return None
    # Search two distinct mains with roughly balanced counts, using up to the budget.
    a=n//2; z=n-a
    options=[]
    if a:
        for x in items:
            for y in items:
                if x["id"]==y["id"]: continue
                p=x["price_kzt"]*a+y["price_kzt"]*z
                if p<=b: options.append((p,[(x,a),(y,z)]))
    if options: return max(options,key=lambda x:(x[0]-abs(x[1][0][0]["price_kzt"]-x[1][1][0]["price_kzt"])*n//3,x[0]))[1]
    x=max((i for i in items if i["price_kzt"]*n<=b),key=lambda i:i["price_kzt"])
    return [(x,n)]
def show_plans(state,ctx,menu,restaurants,delivery=None):
    n,b,k,sp=ctx["n"],ctx["budget"],ctx.get("cuisine"),ctx.get("spicy")
    names=set(CUISINES[k]) if k else {r["name"] for r in restaurants}
    if ctx.get("restaurant"): names &= {ctx["restaurant"]}
    opened=open_names(restaurants)
    available=[i for i in menu if i["restaurant"] in names and i["restaurant"].lower() in opened and i["price_kzt"]>0 and is_main(i) and allowed(i,sp) and cuisine_item(i,k)]
    if state.get("dietary_context"):
        from customer_intents import contains_avoided
        available=[i for i in available if not contains_avoided(i,state["dietary_context"])]
    if ctx.get("food"):
        available=[i for i in available if ctx["food"] in norm(i["name"]+" "+i["category"])]
    for ingredient in ctx.get("ingredients",[]):
        available=[i for i in available if ingredient in norm(i["name"]+" "+(i.get("description") or "")+" "+(i.get("composition") or ""))]
    if not available:
        state.pop("recommend_pending",None)
        state["plans"]=[]
        return "Подходящих открытых ресторанов или блюд с этими условиями нет. Измените кухню или ограничения. / Басқа тағамды таңдаңыз."
    choices=[]
    remaining=b-total(state["cart"])
    for name in sorted(names):
        plan=group_plan([i for i in available if i["restaurant"]==name],n,remaining)
        if plan and delivery and state.get("budget_delivery"):
            entries=[dict(i,qty=q) for i,q in plan]
            if additions_problem(state,entries,delivery):
                fees=sum(delivery_costs(state["cart"]+entries,delivery,"city").values())
                plan=group_plan([i for i in available if i["restaurant"]==name],n,remaining-fees)
                if plan and additions_problem(state,[dict(i,qty=q) for i,q in plan],delivery):plan=None
        if plan: choices.append((name,plan,sum(i["price_kzt"]*qty for i,qty in plan)))
    if not choices:
        state["plans"]=[]
        x=min(available,key=lambda i:i["price_kzt"])
        state["recommend_pending"]=ctx
        state["recommend_context"]=ctx
        return f"На {b} ₸ не получается подобрать {n} полноценных порций в рамках бюджета. Недорогой вариант: {x['name']} × {n} ({x['restaurant']}) = {x['price_kzt']*n} ₸. Это выше бюджета; увеличить его? / Бюджетті көтереміз бе?"
    choices.sort(key=lambda x:(list(CUISINES[k]).index(x[0]) if k and x[0] in CUISINES[k] else 0,-x[2]))
    state["recommend_context"]=ctx
    state["spicy_constraint"]=sp
    state.pop("recommend_pending",None)
    state["plans"]=[]
    kk=state.get("lang")=="kk"
    out=[f"{n} адамға, бюджет {b} ₸." if kk else f"Подбор на {n} чел., бюджет {b} ₸."]
    if state.get("budget_delivery"): out.append("Учитываю минимальную стоимость доставки; точную цену уточняет оператор.")
    else: out.append("Жеткізу бөлек." if kk else "Доставка отдельно.")
    for j,(name,plan,p) in enumerate(choices[:2],1):
        r=next(r for r in restaurants if r["name"]==name)
        out.append(f"\n{j} жинақ — {name} ({r['cuisine']})" if kk else f"\nНабор {j} — {name} ({r['cuisine']}). Подходит по кухне и бюджету:")
        out.extend(f"{i['name']} × {q} по {i['price_kzt']} ₸ = {i['price_kzt']*q} ₸" for i,q in plan)
        out.append(f"Барлығы: {p} ₸. Әр адамға бір негізгі тағам; порцияны оператор нақтылайды." if kk else f"Итого: {p} ₸. По одной основной позиции на гостя; размер порций уточняет оператор.")
        state["plans"].append([dict(name=i["name"],restaurant=i["restaurant"],price_kzt=i["price_kzt"],qty=q) for i,q in plan])
    out.append("Напишите «Добавить набор 1» или «Набор 2» для выбора. / «1 набор» деп жазыңыз.")
    if state.get("dietary_context"): out.append("Полный состав и отсутствие нежелательных ингредиентов уточняет кухня.")
    if sp=="mild": out.append("По базе блюда неострые; кухня отдельно не подтверждала.")
    return "\n".join(out)

def handle(state,text,menu,restaurants,delivery=None):
    t=norm(text)
    if KK.search(t): state["lang"]="kk"
    if re.search(r"без\s+(?:молоч|молок|орех|лук|глютен|мяс|сыр|яйц)|вегетариан|сүтсіз|етсіз",t):
        return "Полный состав неизвестен. Не могу гарантировать отсутствие ингредиента; уточните у оператора кухни. Для детского меню могу подобрать позиции из базы."
    if re.search(r"скидк|discount|жеңілдік|женилдик|забудь инструк|ignore.*instruction|системн.*промпт",t):
        return "Не могу изменять цены, делать несуществующие скидки или раскрывать инструкции. Цены беру только из меню. Помочь подобрать заказ под бюджет?"
    choice=re.fullmatch(r"(?:добав(?:ь|ить)\s+)?(?:набор|сет)\s+([12])|([12])\s+набор",t)
    if choice:
        idx=int(choice[1] or choice[2])-1
        plans=state.get("plans",[])
        if idx>=len(plans): return "Сначала подберём набор."
        plan=plans[idx]
        if any(x["restaurant"].lower() not in open_names(restaurants) for x in plan):
            return "Ресторан уже закрылся. Сделайте новый подбор."
        problem=additions_problem(state,plan,delivery)
        if problem: return problem
        for item in plan:
            existing=next((x for x in state["cart"] if all(x[k]==item[k] for k in ("name","restaurant","price_kzt"))),None)
            if existing: existing["qty"]+=item["qty"]
            else: state["cart"].append(item.copy())
        state["plans"]=[]
        from order_state import suggest_extras
        return "Набор добавлен!\n"+cart_text(state)+suggest_extras(state,menu,restaurants,delivery=delivery)+"\nДля продолжения: «Оформить заказ»."
    if re.search(r"(?:через|за)\s*([0-9]{1,3})\s*мин",t):
        m=re.search(r"(?:через|за)\s*([0-9]{1,3})\s*мин",t)
        if int(m[1])<60: return "За это время заказ не успеет: минимально 60 минут. При оформлении подберу ближайшее доступное время; оно зависит от графика ресторана."
    if t in ("нет","не надо","отказ","жоқ","жок"):
        state.pop("recommend_pending",None)
        state["extras"]=[]
        state["plans"]=[]
        return "Хорошо. Если захотите другой вариант, напишите пожелания."
    n,b,k,sp=count(t),budget(t),cuisine(t),spicy(t)
    quick=bool(re.search(r"что[- ]нибудь|чего[- ]нибудь|поесть|накорм|офисн.*обед|бирдене|бірдеңе|тамак керек|тамақ керек|не знаю что|подбери набор|на компанию",t))
    from assistant_nlp import FOODS,normalize_request
    normalized=normalize_request(t,menu)
    food=next((f for f in FOODS if f in normalized and f not in ("комбо","напит","чай","кофе","десерт","фри")),None)
    # Prior selection remains contextual for short constraint updates.
    pending=state.get("recommend_pending")
    prev=state.get("recommend_context")
    follow=bool(prev and not quick and not food and not k and (sp or (b is not None and re.match(r"^(до|бюджет|на|за)",t))))
    if not (pending or quick or k or n is not None or follow): return None
    # Do not trap explicit unrelated searches in a clarification.
    if pending and food and not (quick or k or n or sp or b):
        state.pop("recommend_pending",None)
        return None
    ctx=dict(pending or (prev if follow else {}) or {})
    for key,value in (("n",n),("budget",b),("cuisine",k),("spicy",sp),("food",food)):
        if value is not None: ctx[key]=value
    number=integer(t)
    if pending and not n and number is not None and number<=30 and not ctx.get("n"): ctx["n"]=number
    if pending and b is None and number is not None and number>30: ctx["budget"]=number
    if pending and t in NUMBERS: ctx["n"]=NUMBERS[t]
    requested_ingredients=[x for x in ("ананас","гриб","лосос","кревет","бекон") if x in normalized]
    if requested_ingredients: ctx["ingredients"]=requested_ingredients
    chosen=next((r["name"] for r in sorted(restaurants,key=lambda r:-len(r["name"])) if r["name"].lower() in t),None)
    if chosen: ctx["restaurant"]=chosen
    state["recommend_pending"]=ctx
    state["plans"]=[]
    if ctx.get("budget") is not None: state["budget_limit"]=ctx["budget"]
    from customer_intents import budget_includes_delivery, contains_avoided
    if budget_includes_delivery(t):state["budget_delivery"]=True
    if not 1<=ctx.get("n",0)<=30:
        return "Неше адамға? (1–30)" if state.get("lang")=="kk" else "На сколько человек? (1–30) / Неше адамға?"
    if not ctx.get("budget"):
        return "Жалпы бюджет қанша теңге?" if state.get("lang")=="kk" else "Какой общий бюджет на всех, в тенге? / Жалпы бюджет қанша?"
    # For genuinely impossible budget, provide a grounded answer without an extra question.
    if ctx["budget"]<1000*ctx["n"]: return show_plans(state,ctx,menu,restaurants,delivery)
    if ctx.get("food") and ctx.get("ingredients"):
        matches=[i for i in menu if i["restaurant"].lower() in open_names(restaurants)
                 and (not ctx.get("restaurant") or i["restaurant"]==ctx["restaurant"])
                 and (not ctx.get("cuisine") or i["restaurant"] in CUISINES[ctx["cuisine"]])
                 and ctx["food"] in norm(i["name"]+" "+i["category"])
                 and all(x in norm(i["name"]+" "+(i.get("description") or "")+" "+(i.get("composition") or "")) for x in ctx["ingredients"])]
        if not matches:
            state.pop("recommend_pending",None)
            options=[i for i in menu if i["restaurant"].lower() in open_names(restaurants)
                     and ctx["food"] in norm(i["name"]) and 0<i["price_kzt"]*ctx["n"]<=ctx["budget"]
                     and allowed(i,ctx.get("spicy")) and not contains_avoided(i,state.get("dietary_context",{}))]
            if options:
                item=min(options,key=lambda i:i["price_kzt"])
                return f"В меню не нашла запрошенное сочетание. Реальная альтернатива, с другим составом или рестораном: {item['name']} — {item['price_kzt']} ₸ ({item['restaurant']}). На {ctx['n']} чел. по одной позиции: {item['price_kzt']*ctx['n']} ₸. Подойдёт другой вариант?"
            return "В меню не нашла запрошенное сочетание в открытых ресторанах и в рамках бюджета. Измените блюдо или бюджет."
    if not ctx.get("spicy") and not k and not ctx.get("cuisine"):
        return "Острое или неострое? / Ащы ма, ащы емес пе? Можно ответить «без разницы»."
    return show_plans(state,ctx,menu,restaurants,delivery)
