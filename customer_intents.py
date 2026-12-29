"""Grounded multilingual client intents. Prices and dishes are never generated."""
import re
from order_rules import norm, integer, total, suburb

NUM_WORDS={"одна":1,"один":1,"две":2,"два":2,"три":3,"четыре":4,"пять":5,"шесть":6,"семь":7,"восемь":8,"девять":9,"десять":10,
           "бір":1,"бир":1,"екі":2,"еки":2,"үш":3,"уш":3,"төрт":4,"торт":4,"бес":5,"алты":6,"жеті":7,"жети":7,"сегіз":8,"сегиз":8,"тоғыз":9,"тогыз":9,"он":10}
INGREDIENTS={
    "лук":r"\b(?:лук\w*|пияз\w*|жуа\w*)\b",
    "орехи":r"\b(?:орех\w*|арахис\w*|фундук\w*|миндал\w*|кешью\w*|жаңғақ\w*|жангак\w*)\b",
    "молоко":r"\b(?:молок\w*|молоч\w*|сыр\w*|слив\w*|творог\w*|сметан\w*|сүт\w*|сут\w*|айран\w*)\b",
    "яйца":r"\b(?:яйц\w*|яич\w*|омлет\w*|жұмыртқа\w*|жумыртка\w*)\b",
    "рыба":r"\b(?:рыб\w*|лосос\w*|семг\w*|тунец\w*|форел\w*|балық\w*|балык\w*)\b",
    "морепродукты":r"\b(?:морепродукт\w*|кревет\w*|кальмар\w*|краб\w*|мидии\w*)\b",
    "глютен":r"\b(?:глютен\w*|пшенич\w*|мука|муки|хлеб\w*|лаваш\w*|тест[оа]|бидай\w*)\b",
    "мясо":r"\b(?:мяс\w*|говядин\w*|куриц\w*|баранин\w*|конин\w*|свинин\w*|фарш\w*|бекон\w*|колбас\w*|тауық\w*|тауы?к\w*)\b",
    "чеснок":r"\b(?:чеснок\w*|сарымсақ\w*|сарымсак\w*)\b",
    "грибы":r"\b(?:гриб\w*|шампиньон\w*|саңырауқұлақ\w*)\b",
    "помидоры":r"\b(?:помидор\w*|томат\w*|қызанақ\w*|кызанак\w*)\b",
    "кунжут":r"\b(?:кунжут\w*|сезам\w*|күнжіт\w*|кунжит\w*)\b",
    "соя":r"\b(?:со[яиею]\w*|соев\w*|тофу)\b",
    "горчица":r"\b(?:горчиц\w*|қыша\w*)\b",
    "мёд":r"\b(?:мед\w*|медов\w*|honey|бал)\b",
    "сельдерей":r"\b(?:сельдере\w*)\b",
    "цитрусовые":r"\b(?:цитрус\w*|лимон\w*|апельсин\w*|мандарин\w*)\b",
    "сахар":r"\b(?:сахар\w*|қант\w*|кант\w*)\b",
}

def money(text):
    s=norm(text)
    # 3 000, 3,000, 3.000, 3 тыс, үш мың, 3000 теңгеге, informal currency variants.
    s=re.sub(r"(?<=\d)[,.](?=\d{3}(?:\D|$))","",s)
    decimal=re.search(r"(?<!\d)(\d{1,3})[,.](\d{1,2})\s*(?:тыс\w*|тыщ\w*|мы[ңн]\w*)",s)
    if decimal: return int(decimal[1])*1000+int(decimal[2].ljust(3,"0"))
    m=re.search(r"\b(полторы|полтора)\s+тыс\w*",s)
    if m:return 1500
    words="|".join(NUM_WORDS)
    m=re.search(r"\b("+words+r")\s+(?:с половиной|жарым)\s+(?:тыс\w*|мы[ңн]\w*)\b",s)
    if m:return NUM_WORDS[m[1]]*1000+500
    m=re.search(r"\b("+words+r")\s+(?:тыс\w*|тыщ\w*|косар\w*|мы[ңн]\w*)\b",s)
    if m: return NUM_WORDS[m[1]]*1000
    m=re.search(r"(?<!\d)(\d[\d ]{0,12})\s*(тыс\w*|тыщ\w*|мы[ңн]\w*|тенг\w*|теңг\w*|тг\b|₸|kzt\b)",s)
    if m:
        val=integer(m[1].replace(" ",""))
        if val is not None: return min(100000000,val*(1000 if m[2].startswith(("тыс","тыщ","мы")) else 1))
    m=re.search(r"(?:\bбюджет\w*\s*[:=]?\s*|\bбюджетім\s*)(\d[\d ]{0,12})",s)
    if m:return integer(m[1].replace(" ",""))
    m=re.search(r"(?:\bдо\s+|\bза\s+|\bна\s+|\bу меня\s+|\bменде\s+)(\d[\d ]{2,12})",s)
    if m:
        digits=m[1].replace(" ","")
        if len(digits)>=3:return integer(digits)
    m=re.search(r"\b(\d{1,2})\s*[кk]\b",s)
    if m and re.search(r"бюджет|за |на |до |есть |менде|маған|маган|не бар|что",s):return int(m[1])*1000
    m=re.search(r"\b(\d{3,8})(?:-?ға|-?ге|-?қа|-?ке)\b",s)
    return integer(m[1]) if m else None

def budget_includes_delivery(text):
    return bool(re.search(r"(?:с|включая|вместе с|учитывая)\s+доставк|доставка\s+включ|жеткізумен|жеткизумен|жеткізуді қоса|доставкасымен",norm(text)))

def explicit_budget(text):
    return bool(re.fullmatch(r"(?:мой\s+|общий\s+|новый\s+)?бюджет\s*[:=]?\s*\d[\d ,.]*\s*(?:тенге|тг|₸)?(?:\s+(?:с доставкой|включая доставку|без доставки))?",norm(text)))

def dietary(state,text):
    s=norm(text)
    allergy=bool(re.search(r"аллерг|алерг|аллергиям|аллергиясы|аллергия бар",s))
    restriction=allergy or bool(re.search(r"\b(?:без|не ем|не люблю|исключить|не переношу|не могу есть|мне нельзя|вегетариан\w*|етсіз|етсиз|сүтсіз|пи[яа]зсыз|жемеймін|жемеймин|болмасын|ұнатпаймын|унатпаймын|жақтырмаймын|жактырмаймын|болмайды)\b",s))
    ctx=state.get("dietary_context")
    # Follow-up naming an allergen after the bot asked for it.
    if not restriction and not (ctx and ctx.get("awaiting")): return None
    found=[name for name,pat in INGREDIENTS.items() if re.search(pat,s) or name=="лук" and "пиязсыз" in s]
    if "вегетариан" in s or "етсіз" in s or "етсиз" in s or re.search(r"\bет\s+(?:жемеймін|жемеймин)",s): found.extend(["мясо","рыба","морепродукты"])
    if "сүтсіз" in s: found.append("молоко")
    if not allergy and not found and not(ctx and ctx.get("awaiting")): return None
    ctx={"allergy":allergy or bool(ctx and ctx.get("allergy")),
         "avoid":list(dict.fromkeys((ctx or {}).get("avoid",[])+found)),
         "awaiting":not found and not (ctx or {}).get("avoid")}
    state["dietary_context"]=ctx
    state.update(results=[],selected=None,extras=[],plans=[])
    state.pop("recommend_pending",None)
    return ctx

def contains_avoided(item,ctx):
    text=norm(" ".join(str(item.get(k) or "") for k in ("name","description","composition","main_protein_auto")))
    return any(re.search(INGREDIENTS[k],text) for k in ctx.get("avoid",[]) if k in INGREDIENTS)

def allergy_reply(state,text,menu,restaurants,db=None):
    from restaurant_hours import open_names
    from operator_queue import enqueue
    from recommendations import is_main
    ctx=state["dietary_context"]
    kk=state.get("lang")=="kk"
    if ctx["awaiting"]:
        if ctx["allergy"]: enqueue("allergy",{"reason":"allergen_question","demo_only":True},db=db)
        return "Қай өнімге аллергияңыз бар? Атын жазыңыз." if kk else "На какой продукт аллергия или какой ингредиент нужно исключить? Назовите его, пожалуйста. Без подтверждения кухни оператором безопасность не гарантируется."
    b=money(text)
    if b is not None: state["budget_limit"]=b
    limit=state.get("budget_limit")
    opened=open_names(restaurants)
    simple_categories={"Гарнир","Гарниры","Хлеб","Салаты","Салат"}
    candidates=[i for i in menu if i["price_kzt"]>0 and i["restaurant"].lower() in opened and
        i.get("description") and (is_main(i) or i["category"] in simple_categories) and not contains_avoided(i,ctx) and (limit is None or i["price_kzt"]+total(state["cart"])<=limit)]
    # This is screening, never verified allergen-free food. Never add allergy candidates directly.
    from assistant_nlp import FOODS, normalize_request
    normalized=normalize_request(text,menu)
    food=[k for k in FOODS if k in normalized]
    if food:
        matching=[i for i in candidates if any(k in norm(i["name"]+" "+i["category"]) for k in food)]
        if matching: candidates=matching
    candidates.sort(key=lambda i:(i["category"] not in simple_categories, i["category"] in ("Комбо","Донер Кебаб","Бургер","Бургеры и сэндвичи"), i["price_kzt"],i["name"]))
    distinct=[]
    for item in candidates:
        if item["restaurant"] not in {x["restaurant"] for x in distinct}: distinct.append(item)
        if len(distinct)==3: break
    if ctx["allergy"]:
        enqueue("allergy",{"reason":"ingredient_check_requested","demo_only":True},db=db)
        intro=("Аллергия кезінде асүй растауы міндетті. Мәзір сипаттамасында көрсетілген ингредиенттер бойынша ғана іріктедім; құрамда немесе айқаспалы жанасуда болуы мүмкін. Бұларды қауіпсіз деп есептемеңіз." if kk else
            "При аллергии безопасность должен подтвердить сотрудник кухни. Я исключила блюда, где ингредиент прямо указан, но описание может быть неполным: возможны скрытые ингредиенты и перекрёстный контакт. Это НЕ гарантированно безопасные блюда.")
    else:
        intro=("Мәзір сипаттамасы бойынша алдын ала іріктедім. Толық құрамын асүйден нақтылау қажет." if kk else
            "Предварительно исключила блюда, где нежелательный ингредиент прямо указан. Полный состав и возможность приготовить без него нужно уточнить у кухни.")
    label=("Тексеруге болатын нұсқалар:" if kk else "Варианты, которые можно попросить кухню проверить:")
    if distinct:
        lines=[intro,label]+[f"• {x['name']} — {x['price_kzt']} ₸ ({x['restaurant']})" for x in distinct]
    else: lines=[intro,"Мәзірде тексеруге болатын нұсқа табылмады." if kk else "В этом бюджете не нашла кандидатов с описанным составом."]
    lines.append("«Оператор» деп жазыңыз. Демо нақты хабар жібермейді." if kk else "Напишите «Оператор», чтобы запросить уточнение состава. В демо реальные сообщения не отправляются.")
    return "\n".join(lines)

def faq(state,text,restaurants,delivery):
    s=norm(text); kk=state.get("lang")=="kk"
    question=bool(re.search(r"сколько|цена|стоим|когда|как|можно|услови|работа|график|есть ли|вы доставл|доставляете|жеткіз|жеткиз|қанша|канша|қалай|калай|қашан|кашан|бар ма|жұмыс|жумыс",s))
    if not question:return None
    if re.search(r"достав|курьер|жеткіз|жеткиз",s) and (re.search(r"сколько|цен|стоим|бесплат|услови|курьер|қанша|канша|тегін|тегин|жеткізес|жеткизес",s) or suburb(s,delivery)):
        city=delivery["free_from_city_kzt"]; outside=delivery["free_from_suburb_kzt"]; fee=delivery["courier_from_kzt"]
        prefix=("Иә, бұл қала сыртындағы аймақ. " if kk else "Да, это пригород. ") if suburb(s,delivery) else ""
        return prefix+(f"Қала ішінде {city} ₸-ден, қала сыртында {outside} ₸-ден тегін. Одан төмен — {fee} ₸-ден; нақты бағаны оператор айтады." if kk else f"По городу бесплатно от {city} ₸, в пригород от {outside} ₸ (Нур-Сити, Келешек, Заречный). Ниже порога — от {fee} ₸, точную стоимость уточняет оператор.")
    if re.search(r"достав|курьер|жеткіз|жеткиз",s) and re.search(r"когда|время|минут|час|қашан|кашан|уақыт|уакыт",s):
        return (f"Жеткізу {delivery['opens']}–{delivery['closes']}, кемінде {delivery['min_minutes']} минут. Мейрамхана кестесіне де байланысты." if kk else f"Доставка ежедневно {delivery['opens']}–{delivery['closes']}, минимум {delivery['min_minutes']} минут. Также учитываю график кухни.")
    if re.search(r"как оплат|способ.*оплат|можно.*(?:каспи|kaspi|картой|наличными)|төлем|толем|қалай төл|калай тол",s):
        return "Kaspi, картамен немесе қолма-қол. Демо ақша алмайды." if kk else "Можно выбрать Kaspi, наличные или карту. В демо деньги не списываются."
    if re.search(r"график|час[ыа] работ|до скольки|когда откры|когда закры|когда работ|жұмыс уақыт|жумыс уакыт|нешеге дейін",s):
        matched=[r for r in restaurants if r["name"].lower() in s]
        return "\n".join(f"{r['name']}: "+", ".join(f"{b['opens']}–{b['closes']}" for b in r["branches"]) for r in (matched or restaurants))
    return None

def repair_request(text):
    """Conservative normalization of common free-form words; never invent a dish."""
    s=norm(text)
    words={"пасаветуеш":"посоветуешь","посаветуеш":"посоветуешь","посаветуешь":"посоветуешь","посоветуш":"посоветуешь","посаветуии":"посоветуй","посаветуй":"посоветуй","пасаветуй":"посоветуй","посоветуйтe":"посоветуйте","порикамендуй":"порекомендуй","скажи те":"скажите",
        "парекомендуй":"порекомендуй","што":"что","скока":"сколько","сколька":"сколько","скок":"сколько","дешовле":"дешевле","дешовый":"дешевый","падешевле":"подешевле","зделай":"сделай","алергия":"аллергия","алиргия":"аллергия","чево":"чего","хачу":"хочу","хачю":"хочу","пажалуйста":"пожалуйста","пожалуста":"пожалуйста",
        "теньге":"тенге","тенгэ":"тенге","тинге":"тенге","доставкa":"доставка","даставка":"доставка","даставку":"доставку",
        "алуга":"алуға","болама":"бола ма","жегим":"жегім","маган":"маған","канша":"қанша","калай":"қалай","усынасын":"ұсынасың","усыншы":"ұсыншы","тамак":"тамақ","жеймин":"жеймін",
        "жейсем":"жесем","тенгеге":"теңгеге","тенгеge":"теңгеге","пиццуга":"пиццаға","каспи":"kaspi","пице":"пицце","даннер":"донер","бугер":"бургер","бургерр":"бургер",
        "уш":"үш","мын":"мың","мыңга":"мыңға","устынасын":"ұсынасың","усынасыз":"ұсынасыз","усын":"ұсын","усынайшы":"ұсынашы","усинизши":"ұсыныңызшы","не жесем":"не жесем",
        "таксим":"taksim fast food","афсона":"afsona","афсоне":"afsona","саркыт":"sarqyt","сарқыт":"sarqyt","вок поинт":"wok point","вок пойнт":"wok point","фрайдей":"friday","афсона фэмили":"afsona family","тревелерс кофе":"traveler's coffee"}
    for a in sorted(words,key=len,reverse=True):
        b=words[a]
        s=re.sub(r"\b"+re.escape(a)+r"\b",b,s)
    return s

def named_dishes(text,menu):
    def clean(v): return " ".join(re.findall(r"[^\W_]+",norm(v)))
    q=" "+clean(text)+" "
    hits=[]
    for x in menu:
        name=clean(x["name"])
        if len(name)>=5 and " "+name+" " in q: hits.append((len(name),x))
    if not hits: return []
    best=max(n for n,_ in hits)
    return [x for n,x in hits if n==best]

def detail_reply(state,text,menu,restaurants):
    s=norm(text);kk=state.get("lang")=="kk"
    detail=bool(re.search(r"состав|что входит|из чего|что внутри|ингредиент|сколько грамм|вес порц|какой размер|қандай құрам|құрамында|курамында|неден|құрамы|курамы|неше грамм",s))
    location=bool(re.search(r"где наход|адрес|қайда орналас|кайда орналас|мекенжай",s))
    if location and not state.get("checkout"):
        matched=[r for r in restaurants if r["name"].lower() in s]
        if matched:return "\n".join(f"{r['name']}: "+", ".join(b["address"] for b in r["branches"]) for r in matched)
    if not detail:return None
    selected=state.get("selected")
    hits=named_dishes(text,menu)
    if not hits and selected:
        hits=[i for i in menu if all(i[k]==selected[k] for k in ("name","restaurant","price_kzt"))]
    if not hits:
        idx=re.search(r"(?:номер|вариант|№|нұсқа)\s*(\d{1,2})",s)
        if idx and 1<=int(idx[1])<=len(state.get("results",[])):
            item=state["results"][int(idx[1])-1]
            hits=[i for i in menu if all(i[k]==item[k] for k in ("name","restaurant","price_kzt"))]
    if not hits: return "Қай тағамның құрамын білгіңіз келеді? Атауын жазыңыз." if kk else "Состав какого блюда вас интересует? Напишите название."
    lines=[]
    for item in hits[:3]:
        lines.append(f"{item['name']} — {item['price_kzt']} ₸ ({item['restaurant']})")
        description=item.get("composition") or item.get("description")
        if description:lines.append(("Мәзірде көрсетілген: " if kk else "По меню: ")+description)
        else:lines.append("Толық құрамы көрсетілмеген." if kk else "Полный состав не указан.")
        if item.get("portion"):lines.append(("Порция: ")+str(item["portion"]))
    lines.append("Аллергендер мен толық құрамды асүйден нақтылау керек." if kk else "Полный состав и аллергены необходимо уточнять у кухни.")
    return "\n".join(lines)

def general_meal_request(text):
    return bool(re.search(r"посовет|порекоменд|предлож|подобра|подбер|хочется|перекус|поесть|покуш|что (?:взять|заказать|съесть|есть|можно|выбрать|у вас)|голод|вкусненьк|вкусное|сытное|обед|ужин|завтрак|ұсын|усын|не (?:жеп|жесем|жеймін|жеймин|жеуге|алсам|алам|алуға|алуга|бар|жеуге)|тамақ|тамак|қарным|карным|ашпын|дәмді|дамди|тойымды|арзандау|арзанырақ",norm(text)))

def refinement(text):
    return bool(re.fullmatch(r"(?:а\s+)?(?:можно\s+)?(?:подешевле|дешевле|арзан|арзанырақ|арзандау|неострое|не острое|без острого|ащы емес|ащысыз|острое|ащы)(?:\s+бар ма)?",norm(text)) or
                re.match(r"^(?:а\s+)?(?:до|за|на)\s+\d",norm(text)))
