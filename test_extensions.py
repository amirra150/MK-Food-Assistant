import os
import unittest
from unittest.mock import patch,Mock
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
import main, order_state, whatsapp_media
from voice_transcription import VoiceUnavailable,transcribe
from test_bot import state, cart, NOW, R
from restaurant_hours import open_names

class ExtendedTests(unittest.TestCase):
    def test_kazakh_search_and_cart(self):
        s=state()
        with patch("restaurant_hours.open_names",return_value=open_names(R,NOW)):
            self.assertIn("Қазақ",main.process_message(s,"қазақша"))
            self.assertIn("Мейрамхана:",main.process_message(s,"пицца 3000 теңге"))
            self.assertTrue(s["results"])
            main.process_message(s,"Таңдаймын 1")
            main.process_message(s,"екі")
            self.assertFalse(s["cart"], "The quantity must not exceed the total budget")
            main.process_message(s,"бір")
            self.assertEqual(s["cart"][0]["qty"],1)
            self.assertIn("Себет",main.process_message(s,"себет"))
    def test_followup_budget(self):
        s=state()
        with patch("restaurant_hours.open_names",return_value=open_names(R,NOW)):
            main.process_message(s,"пицца до 4500")
            main.process_message(s,"до 3000")
            self.assertTrue(s["results"])
            self.assertTrue(all(i["price_kzt"]<=3000 and "пицц" in i["name"].lower() for i in s["results"]))
    def test_operator_authorization_and_queue(self):
        with TemporaryDirectory() as d, patch.object(order_state,"DB",Path(d)/"test.sqlite"), patch.dict(os.environ,{"MK_OPERATOR_TOKEN":"test-token"}):
            c=TestClient(main.app)
            self.assertEqual(c.get("/operator/queue").status_code,401)
            h={"Authorization":"Bearer test-token"}
            c.post("/chat",json={"message":"оператор"})
            c.post("/chat",json={"message":"аллергия"})
            tickets=c.get("/operator/queue",headers=h).json()["tickets"]
            self.assertEqual({t["kind"] for t in tickets},{"support","allergy"})
            id=tickets[0]["id"]
            self.assertEqual(c.post(f"/operator/queue/{id}/resolve",headers=h).json()["status"],"resolved")
            self.assertEqual(c.get("/operator/queue",headers=h).json()["tickets"][0]["status"],"resolved")
    def test_operator_disabled(self):
        with patch.dict(os.environ,{"MK_OPERATOR_TOKEN":""}):
            self.assertEqual(TestClient(main.app).get("/operator/queue").status_code,503)
    def test_media_default_no_network(self):
        with patch.dict(os.environ,{"MK_WHATSAPP_MEDIA_TEST":"0"}),patch("whatsapp_media.httpx.Client") as client:
            with self.assertRaises(VoiceUnavailable): whatsapp_media.recognize("123","111","222")
            client.assert_not_called()
    def test_media_allowlist(self):
        env={"MK_WHATSAPP_MEDIA_TEST":"1","MK_WHATSAPP_TEST_RECIPIENT":"111","MK_WHATSAPP_TEST_PHONE_ID":"222"}
        with patch.dict(os.environ,env):
            self.assertTrue(whatsapp_media.permitted("111","222"))
            self.assertFalse(whatsapp_media.permitted("112","222"))
            self.assertFalse(whatsapp_media.permitted("111","333"))
    def test_media_rejects_untrusted_url(self):
        env={"MK_WHATSAPP_MEDIA_TEST":"1","MK_WHATSAPP_TEST_RECIPIENT":"111","MK_WHATSAPP_TEST_PHONE_ID":"222","MK_META_GRAPH_VERSION":"v25.0","MK_WHATSAPP_ACCESS_TOKEN":"fake"}
        with patch.dict(os.environ,env),patch("whatsapp_media.httpx.Client") as factory:
            client=factory.return_value.__enter__.return_value
            client.get.return_value.json.return_value={"url":"https://example.org/audio"}
            with self.assertRaises(VoiceUnavailable): whatsapp_media.recognize("123","111","222")
            client.stream.assert_not_called()
    def test_media_success_mock(self):
        env={"MK_WHATSAPP_MEDIA_TEST":"1","MK_WHATSAPP_TEST_RECIPIENT":"111","MK_WHATSAPP_TEST_PHONE_ID":"222","MK_META_GRAPH_VERSION":"v25.0","MK_WHATSAPP_ACCESS_TOKEN":"fake"}
        with patch.dict(os.environ,env),patch("whatsapp_media.httpx.Client") as factory,patch("whatsapp_media.transcribe",return_value="Хочу пиццу") as stt:
            client=factory.return_value.__enter__.return_value
            client.get.return_value.json.return_value={"url":"https://lookaside.fbsbx.com/test"}
            response=client.stream.return_value.__enter__.return_value
            response.headers={"content-type":"audio/ogg"}
            response.iter_bytes.return_value=[b"audio"]
            self.assertEqual(whatsapp_media.recognize("123","111","222"),"Хочу пиццу")
            stt.assert_called_once_with(b"audio","audio/ogg")
    def test_voice_missing_model(self):
        with patch.dict(os.environ,{"MK_WHISPER_MODEL":""}):
            with self.assertRaises(VoiceUnavailable): transcribe(b"audio","audio/ogg")
    def test_voice_invalid_type(self):
        with self.assertRaises(VoiceUnavailable): transcribe(b"audio","text/plain")
