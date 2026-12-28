import unittest
from datetime import datetime
from unittest.mock import patch
import main
from checkout import TZ, reply, delivery_quote, available_at
from restaurant_hours import open_names
from order_state import remember, cart_reply

D = main.database["delivery"]
R = main.restaurants
M = main.menu
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=TZ)

def state():
    return {"results": [], "selected":None, "cart":[]}
def cart(qty=2):
    s = state()
    item = next(i for i in M if i["restaurant"]=="Taksim Fast Food" and i["name"]=="Пицца «Маргарита»")
    remember(s,[item])
    cart_reply(s,"выбираю 1",M,R,D,NOW)
    cart_reply(s,str(qty),M,R,D,NOW)
    return s

class BotTests(unittest.TestCase):
    def send(self,s,msg,now=NOW):
        return cart_reply(s,msg,M,R,D,now)
    def test_database(self):
        self.assertEqual(main.home()["restaurants"],8)
        self.assertEqual(main.home()["menu_items"],763)
    def test_search_and_typo(self):
        with patch("restaurant_hours.open_names",return_value= open_names(R,NOW)):
            for query in ("Хочу пиццу","хочу пи́цу".replace("́",""),"пицца до 3000"):
                s=state()
                self.assertIn("Ресторан:",main.process_message(s,query))
                self.assertTrue(s["results"])
            self.assertTrue(all(i["price_kzt"]<=3000 for i in s["results"]))
    def test_cart(self):
        s=cart()
        self.assertEqual(s["cart"][0]["qty"],2)
        self.assertIn("5380",self.send(s,"корзина"))
        self.assertIn("дополн",self.send(s,"дополнения").lower())
        self.assertIn("добавлено",self.send(s,"добавь дополнение 1").lower())
        self.assertEqual(len(s["cart"]),2)
        self.send(s,"удали 2")
        self.assertEqual(len(s["cart"]),1)
    def test_empty(self):
        self.assertIn("пуста",self.send(state(),"хочу оформить заказ"))
    def test_delivery_cheap_city(self):
        s=cart()
        self.assertIn("самовывоз",self.send(s,"хочу оформить заказ").lower())
        self.send(s,"доставка")
        self.assertIn("600",self.send(s,"город"))
        self.assertIn("время",self.send(s,"Тестовая 10"))
        self.assertIn("не успеет",self.send(s,"12:10"))
        self.assertIn("оплат",self.send(s,"13:30").lower())
        self.assertIn("600",self.send(s,"Kaspi"))
        out=self.send(s,"подтвердить")
        self.assertIn("НЕ отправлен",out)
        self.assertEqual(s["last_demo_order"]["status"],"demo_only")
        self.assertEqual(s["cart"],[])
    def test_thresholds(self):
        for sum_,zone,expected in [(6999,"city","600"),(7000,"city","бесплатно"),(14999,"suburb","600"),(15000,"suburb","бесплатно")]:
            self.assertIn(expected,delivery_quote([{"price_kzt":sum_,"qty":1}],D,zone))
    def test_suburb_correction(self):
        s=cart(3)
        for msg in ("оформить заказ","доставка","город"):
            self.send(s,msg)
        self.assertIn("600",self.send(s,"Нур-Сити 12"))
        self.assertEqual(s["checkout"]["zone"],"suburb")
    def test_pickup(self):
        s=cart()
        for msg in ("оформить заказ","самовывоз","1","14:00","наличными"):
            out=self.send(s,msg)
        self.assertIn("Точка самовывоза",out)
        self.assertIn("НЕ отправлен",self.send(s,"подтвердить"))
    def test_cancel_preserves_cart(self):
        s=cart()
        self.send(s,"оформить заказ")
        self.send(s,"отмена")
        self.assertEqual(s["cart"][0]["qty"],2)
        self.assertNotIn("checkout",s)
    def test_closed_and_overnight(self):
        s=cart()
        n=datetime(2026,12,28,23,0,tzinfo=TZ)
        self.assertFalse(available_at(s["cart"],R,D,n.replace(hour=23,minute=50),n,"delivery"))
        n=datetime(2026,12,28,23,30,tzinfo=TZ)
        self.assertFalse(available_at(s["cart"],R,D,datetime(2026,12,29,0,30,tzinfo=TZ),n,"delivery"))
        self.assertIn("afsona",open_names(R,datetime(2026,12,29,1,0,tzinfo=TZ)))
    def test_allergy(self):
        with patch("operator_queue.enqueue",return_value="DEMO-TEST"):
            self.assertIn("оператор",main.process_message(state(),"У меня аллергия"))
    def test_confirmation_time_recheck(self):
        s=cart()
        for msg in ("оформить заказ","доставка","город","Тест 10","13:00","карта"):
            self.send(s,msg)
        self.assertIn("недоступно",self.send(s,"подтвердить",NOW.replace(minute=1)))


class WebhookTests(unittest.TestCase):
    def test_signature_dry_run_and_duplicate(self):
        import hashlib, hmac, json, os
        import tempfile
        from pathlib import Path
        from fastapi.testclient import TestClient
        import order_state
        with tempfile.TemporaryDirectory() as d, patch.object(order_state,"DB",Path(d)/"test.sqlite"), patch.dict(os.environ,{"MK_WHATSAPP_APP_SECRET":"unit-test","MK_WHATSAPP_VERIFY_TOKEN":"test-token"}):
            c=TestClient(main.app)
            response=c.get("/whatsapp/webhook",params={"hub.mode":"subscribe","hub.verify_token":"test-token","hub.challenge":"42"})
            self.assertEqual(response.text,"42")
            payload={"entry":[{"changes":[{"value":{"messages":[{"id":"demo123","from":"0000000","type":"text","text":{"body":"привет"}}]}}]}]}
            body=json.dumps(payload).encode()
            sig="sha256="+hmac.new(b"unit-test",body,hashlib.sha256).hexdigest()
            self.assertEqual(c.post("/whatsapp/webhook",content=body).status_code,403)
            for _ in range(2):
                r=c.post("/whatsapp/webhook",content=body,headers={"X-Hub-Signature-256":sig})
                self.assertEqual(r.json()["mode"],"dry_run")
            with order_state.connection() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM whatsapp_demo").fetchone()[0],1)
    def test_web_session(self):
        from fastapi.testclient import TestClient
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import order_state
        with TemporaryDirectory() as d, patch.object(order_state,"DB",Path(d)/"test.sqlite"):
            c=TestClient(main.app)
            self.assertEqual(c.get("/web").status_code,200)
            self.assertIn("Здравствуйте",c.post("/chat",json={"message":"привет"}).json()["reply"])
            self.assertIn("пуста",c.post("/chat",json={"message":"хочу оформить заказ"}).json()["reply"])

if __name__=="__main__":
    unittest.main()
