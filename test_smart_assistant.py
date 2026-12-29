import re
import unittest
from datetime import datetime
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from checkout import TZ, delivery_quote, summary, parse_time
from main import database, menu
from public_demo import app,sessions,recent
from order_rules import total,suburb,valid_address
from customer_intents import money

class SmartWebTests(unittest.TestCase):
    def setUp(self):
        sessions.clear();recent.clear()
        self.c=TestClient(app,base_url="https://testserver",raise_server_exceptions=False)
    def tearDown(self):
        self.c.close()
    def send(self,text,mode=True,lang=None):
        r=self.c.post("/chat",json={"message":text,"demo_time":mode,"lang":lang})
        self.assertEqual(r.status_code,200,(text,r.text))
        return r.json()["reply"]
    def state(self):
        return sessions[self.c.cookies["mk_public_demo"]]["state"]
    def reset(self):
        self.assertEqual(self.c.post("/chat/reset").status_code,200)
    def add_pizza(self,qty=2):
        self.send("Хочу пиццу")
        self.send("Выбираю 1")
        self.send(str(qty))
    def start_delivery(self,qty=2,address="Тестовая 10",zone="Город"):
        self.add_pizza(qty)
        for m in ("Оформить заказ","Доставка",zone,address):self.send(m)
    def test_budget_paraphrases(self):
        cases=[
          ("Что ты мне можешь посоветовать за три тысячи тенге?",3000,"ru"),
          ("што ты мне посаветуеш за 3000 теньге",3000,"ru"),
          ("мне бы чё нибудь поесть за 3к",3000,"ru"),
          ("что выбрать за 2,5 тысячи?",2500,"ru"),
          ("Маған үш мың теңгеге не ұсынасың?",3000,"kk"),
          ("маган уш мын тенгеге не усыншы?",3000,"kk"),
          ("Менде 3000 теңге, не жесем болады?",3000,"kk"),
          ("Үш мыңым бар, не алсам болады?",3000,"kk"),
          ("Маған үш мың теңге ұсынасың?",3000,"kk"),
          ("3000 тг не алуга болады?",3000,"kk"),
          ("3000 теңгеге не алуға болады?",3000,"kk"),
          ("3000 тг не жеуге болады?",3000,"kk"),
        ]
        for question,budget,lang in cases:
            with self.subTest(question=question):
                self.reset()
                result=self.send(question)
                self.assertEqual(self.state().get("budget_limit"),budget)
                self.assertEqual(self.state().get("lang","ru"),lang)
                if self.state().get("recommend_pending"):  # legitimate clarification for group vs single
                    self.send("1")
                    self.send("без разницы")
                    self.assertTrue(self.state().get("plans"))
                else:
                    self.assertTrue(self.state()["results"],result)
                    self.assertTrue(all(i["price_kzt"]<=budget for i in self.state()["results"]))
    def test_colloquial_full_kazakh(self):
        self.send("Пицца жегім келеді")
        self.assertTrue(self.state()["results"])
        self.send("Біріншісін алайын")
        self.send("екі дана")
        self.assertEqual(self.state()["cart"][0]["qty"],2)
        for m in ("Тапсырыс берейін","Үйге жеткізу","Қала ішінде","Сынақ 12","тезірек","Каспи арқылы"):
            self.send(m)
        self.assertEqual(self.state()["checkout"]["stage"],"confirm")
        self.send("Растаймын")
        self.assertEqual(self.state()["last_demo_order"]["status"],"demo_only")
        self.assertFalse(self.state()["cart"])
    def test_colloquial_typo_food_and_detail(self):
        response=self.send("Хачу питсу пажалуйста")
        self.assertTrue(self.state()["results"],response)
        self.send("мне первый вариант")
        reply=self.send("из чего она состоит?")
        self.assertIn("По меню:",reply)
        self.assertIn("кухни",reply)
        self.assertIsNotNone(self.state()["selected"])
    def test_natural_restaurant_query(self):
        response=self.send("скока стоит пицца Маргарита из таксим?")
        self.assertIn("2690",response)
        self.assertTrue(all(i["restaurant"]=="Taksim Fast Food" for i in self.state()["results"]))
        self.assertIn("10:00",self.send("до скольки работает таксим"))
    def test_refinement_keeps_food(self):
        self.send("пиццу до 4500")
        reply=self.send("а можно подешевле?")
        self.assertTrue(self.state()["results"],reply)
        self.assertTrue(all("пицц" in i["name"].lower() for i in self.state()["results"]))
    def test_kazakh_refinement(self):
        self.send("Маған пицца 4000 теңгеге керек")
        reply=self.send("Арзанырақ бар ма?")
        self.assertTrue(self.state()["results"],reply)
        self.assertTrue(all("пицц" in i["name"].lower() for i in self.state()["results"]))
    def test_allergy_never_confirms(self):
        reply=self.send("У меня аллергия на лук, что ты мне посоветуешь из меню?")
        self.assertIn("НЕ гарантированно безопасные",reply)
        self.assertIn("проверить",reply)
        self.assertIn("лук",self.state()["dietary_context"]["avoid"])
        self.assertFalse(self.state()["results"])
        self.assertIn("кухней",self.send("Выбираю 1"))
        self.assertFalse(self.state().get("last_demo_order"))
        self.send("Очисти корзину")
        self.assertTrue(self.state()["dietary_context"]["allergy"])
    def test_allergy_kazakh(self):
        reply=self.send("Пиязға аллергиям бар, не жеуге болады?")
        self.assertIn("асүй",reply)
        self.assertIn("лук",self.state()["dietary_context"]["avoid"])
    def test_allergy_unknown_ask(self):
        self.assertIn("На какой продукт",self.send("у меня аллергия"))
        self.assertIn("проверить",self.send("орехи"))
        self.assertIn("орехи",self.state()["dietary_context"]["avoid"])
    def test_address_alias_and_min_total(self):
        self.start_delivery(3,"Нур Сити 12")
        self.assertEqual(self.state()["checkout"]["zone"],"suburb")
        self.send("как можно скорее")
        reply=self.send("Kaspi")
        self.assertIn("Итого с доставкой: от 8670 ₸",reply)
    def test_address_rejected(self):
        self.start_delivery(2,"12345")
        self.assertEqual(self.state()["checkout"]["stage"],"address")
        self.send("Тестовая 10")
        self.assertEqual(self.state()["checkout"]["stage"],"time")
    def test_budget_qty_rejected(self):
        self.send("Хочу пиццу, общий бюджет 3000 тенге")
        self.send("Выбираю 1")
        self.assertIn("выше общего бюджета",self.send("2"))
        self.assertFalse(self.state()["cart"])
        self.send("одну")
        self.assertEqual(total(self.state()["cart"]),2690)
    def test_budget_includes_delivery(self):
        result=self.send("Что посоветуешь за 3000 с доставкой?")
        self.assertTrue(self.state()["results"],result)
        self.assertTrue(all(i["price_kzt"]<=2400 for i in self.state()["results"]))
        self.send("Выбираю 1")
        self.send("1")
        for m in ("Оформить заказ","Доставка","Город","Тестовая 10","13:30"):self.send(m)
        self.assertIn("Итого с доставкой",self.send("Kaspi"))
    def test_group_add_budget(self):
        self.add_pizza(1)
        self.send("Хочу азиатское, нас двое, общий бюджет 7000 тенге")
        if self.state().get("plans"):
            self.send("Набор 1")
        self.assertLessEqual(total(self.state()["cart"]),7000)
    def test_stale_choice(self):
        with patch("restaurant_hours.now_local",return_value=datetime(2026,12,29,23,55,tzinfo=TZ)):
            self.send("Хочу пиццу",False)
        with patch("restaurant_hours.now_local",return_value=datetime(2026,12,30,0,5,tzinfo=TZ)):
            self.assertIn("закрылся",self.send("выбираю 1",False))
            self.assertFalse(self.state()["cart"])
    def test_stale_quantity(self):
        with patch("restaurant_hours.now_local",return_value=datetime(2026,12,29,23,55,tzinfo=TZ)):
            self.send("Хочу пиццу",False)
            self.send("Выбираю 1",False)
        with patch("restaurant_hours.now_local",return_value=datetime(2026,12,30,0,5,tzinfo=TZ)):
            self.assertIn("закрылся",self.send("2",False))
            self.assertFalse(self.state()["cart"])
    def test_bad_unicode_number(self):
        self.send("Хочу пиццу")
        self.assertIn("номер",self.send("выбираю ²"))
        self.send("выбираю 1")
        self.assertIn("число",self.send("²"))
    def test_session_reset_after_limit(self):
        for _ in range(80): self.send("привет")
        self.assertEqual(self.c.post("/chat",json={"message":"привет"}).status_code,429)
        self.reset()
        self.assertIn("Здравствуйте",self.send("привет"))
    def test_delivery_faq_while_at_time_step(self):
        self.start_delivery()
        self.assertIn("7000",self.send("Сколько доставка по городу?"))
        self.assertEqual(self.state()["checkout"]["stage"],"time")
        self.send("к 13.30 пожалуйста")
        self.assertEqual(self.state()["checkout"]["stage"],"payment")
    def test_edit_before_confirmation(self):
        self.start_delivery()
        self.send("13:30")
        self.send("Kaspi")
        self.send("изменить адрес")
        self.send("Нур Сити 12")
        self.assertEqual(self.state()["checkout"]["zone"],"suburb")
        self.send("14:30")
        self.send("наличными")
        self.assertEqual(self.state()["checkout"]["stage"],"confirm")
    def test_voice_disabled_default(self):
        with patch.dict("os.environ",{"MK_PUBLIC_WEB_VOICE":"0"}):
            self.assertFalse(self.c.get("/voice/status").json()["local_audio"])
            self.assertEqual(self.c.post("/voice/transcribe",content=b"audio",headers={"Content-Type":"audio/wav"}).status_code,503)
    def test_voice_mock_transcript_not_order(self):
        with TemporaryDirectory() as d,patch.dict("os.environ",{"MK_PUBLIC_WEB_VOICE":"1","MK_WHISPER_MODEL":d}),patch("web_voice.importlib.util.find_spec",return_value=object()),patch("web_voice.transcribe",return_value="Маған пицца керек") as decode:
            self.assertTrue(self.c.get("/voice/status").json()["local_audio"])
            r=self.c.post("/voice/transcribe?lang=kk",content=b"fake audio",headers={"Content-Type":"audio/wav"})
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.json(),{"transcript":"Маған пицца керек","auto_sent":False})
            decode.assert_called_once_with(b"fake audio","audio/wav",language="kk")
            self.assertFalse(sessions)
            self.assertEqual(self.c.post("/voice/transcribe",content=b"fake",headers={"Content-Type":"text/plain"}).status_code,415)
    def test_switch_language_naturally(self):
        self.assertIn("Мына тағамдарды",self.send("Маған 3000 теңгеге не ұсынасың?"))
        self.assertIn("Рекомендую следующие",self.send("Что ещё можно заказать за 3000 тенге?"))
    def test_nonspicy_colloquial(self):
        self.send("Хочу пиццу, я не люблю острое")
        self.assertTrue(self.state()["results"])
        for result in self.state()["results"]:
            self.assertTrue(any(all(i[k]==result[k] for k in ("name","restaurant","price_kzt")) and i.get("spiciness")=="неострое" and not i.get("spiciness_note") for i in menu))
    def test_short_delivery_before_midnight(self):
        from checkout import earliest
        cart=[dict(restaurant="Taksim Fast Food",price_kzt=2690,qty=1)]
        from main import restaurants
        now=datetime(2026,12,29,22,59,tzinfo=TZ)
        self.assertEqual(earliest(cart,restaurants,database["delivery"],now,"delivery"),now.replace(hour=23,minute=59))
    def test_voice_page_and_reset(self):
        html=self.c.get("/web").text
        for value in ('id="resetChat"','id="voice"','id="audioFile"','/voice/transcribe?lang=','demo_time:','/chat/reset'):
            self.assertIn(value,html)
    def test_money_words(self):
        for q,b in [("за 3 тыщи",3000),("екі жарым мың теңге",2500),("за полторы тысячи",1500),("до 3,000 тенге",3000),("на троих за 6 тыс",6000),("на 2 человека",None)]:
            self.assertEqual(money(q),b,q)
    def test_zone_variants(self):
        for a in ("Нур Сити 12","Нурсити 2","Нұр-Сити 2","Заречном 3","Келешеке 8"):
            self.assertTrue(suburb(a,database["delivery"]),a)
        self.assertFalse(valid_address("12345"))
        self.assertFalse(suburb("улица Тестовая 12",database["delivery"]))

if __name__=="__main__":unittest.main()
