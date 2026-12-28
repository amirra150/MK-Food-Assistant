import hashlib
import hmac
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi.testclient import TestClient
import order_state
import webhook_gateway

SECRET="gateway-test-secret"
ENV={"MK_WHATSAPP_APP_SECRET":SECRET,"MK_WHATSAPP_VERIFY_TOKEN":"verify-test",
     "MK_WHATSAPP_TEST_PHONE_ID":"123","MK_WHATSAPP_TEST_RECIPIENT":"77000000000",
     "MK_WHATSAPP_SEND_TEST":"0","MK_WHATSAPP_MEDIA_TEST":"0"}

class GatewayTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p=patch.object(order_state,"DB",Path(tmp.name)/"temp.sqlite")
        p.start();self.addCleanup(p.stop)
        p=patch.dict(os.environ,ENV)
        p.start();self.addCleanup(p.stop)
        self.client=TestClient(webhook_gateway.app)
    def signed(self,payload):
        body=json.dumps(payload).encode()
        sig="sha256="+hmac.new(SECRET.encode(),body,hashlib.sha256).hexdigest()
        return self.client.post("/whatsapp/webhook",content=body,headers={"X-Hub-Signature-256":sig})
    def payload(self,sender="77000000000",phone="123",id="demo"):
        return {"entry":[{"changes":[{"value":{"metadata":{"phone_number_id":phone},
                "messages":[{"id":id,"from":sender,"type":"text","text":{"body":"привет"}}]}}]}]}
    def test_no_public_ui_routes(self):
        for path in ("/","/web","/chat","/menu","/operator","/operator/queue","/operator/whatsapp/outbox","/docs","/openapi.json"):
            self.assertEqual(self.client.get(path).status_code,404,path)
            self.assertEqual(self.client.post(path).status_code,404,path)
    def test_verification(self):
        q={"hub.mode":"subscribe","hub.verify_token":"verify-test","hub.challenge":"12345"}
        self.assertEqual(self.client.get("/whatsapp/webhook",params=q).text,"12345")
        q["hub.verify_token"]="wrong"
        self.assertEqual(self.client.get("/whatsapp/webhook",params=q).status_code,403)
    def test_signed_test_number_only(self):
        with patch("whatsapp_outbox.httpx.Client") as network:
            self.assertEqual(self.signed(self.payload(sender="77000000001")).status_code,200)
            self.assertEqual(self.signed(self.payload(phone="124")).status_code,200)
            self.assertEqual(self.signed(self.payload()).status_code,200)
            self.assertEqual(self.signed(self.payload()).status_code,200)
            network.assert_not_called()
        with order_state.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sessions").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM whatsapp_demo").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM whatsapp_outbox").fetchone()[0],1)
    def test_unsigned_and_oversized_rejected(self):
        self.assertEqual(self.client.post("/whatsapp/webhook",json=self.payload()).status_code,403)
        self.assertEqual(self.client.post("/whatsapp/webhook",content=b"x"*1000001).status_code,413)
    def test_malformed_payload_does_not_crash(self):
        self.assertEqual(self.signed({"entry":[None,{"changes":[{"value":None}]}]}).status_code,200)
        self.assertEqual(self.signed([]).status_code,400)
