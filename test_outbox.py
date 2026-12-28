"""All Meta calls are mocked. No test can send a real WhatsApp message."""
import hashlib
import hmac
import json
import os
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
import main
import order_state

SECRET="unit-test-secret"
TARGET="77000000000"
PHONE="123456"
ENV={"MK_WHATSAPP_APP_SECRET":SECRET,"MK_OPERATOR_TOKEN":"operator-test",
     "MK_WHATSAPP_TEST_RECIPIENT":TARGET,"MK_WHATSAPP_TEST_PHONE_ID":PHONE,
     "MK_META_GRAPH_VERSION":"v25.0","MK_WHATSAPP_ACCESS_TOKEN":"fake-test-token",
     "MK_WHATSAPP_SEND_TEST":"0","MK_WHATSAPP_MEDIA_TEST":"0"}
AUTH={"Authorization":"Bearer operator-test"}

class OutboxTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        db=patch.object(order_state,"DB",Path(self.temp.name)/"db.sqlite")
        env=patch.dict(os.environ,ENV)
        self.addCleanup(db.stop);db.start()
        self.addCleanup(env.stop);env.start()
        self.client=TestClient(main.app)
        self.network=patch("whatsapp_outbox.httpx.Client")
        self.mock_client=self.network.start()
        self.addCleanup(self.network.stop)
        self.remote=self.mock_client.return_value.__enter__.return_value
        self.remote.post.return_value.json.return_value={"messages":[{"id":"wamid.fake"}]}
    def webhook(self, identifier="test-1", sender=TARGET, phone=PHONE, body="привет"):
        data={"entry":[{"changes":[{"value":{"metadata":{"phone_number_id":phone},"messages":[{"from":sender,"id":identifier,"type":"text","text":{"body":body}}]}}]}]}
        raw=json.dumps(data).encode()
        sig="sha256="+hmac.new(SECRET.encode(),raw,hashlib.sha256).hexdigest()
        return self.client.post("/whatsapp/webhook",content=raw,headers={"X-Hub-Signature-256":sig})
    def drafts(self):
        return self.client.get("/operator/whatsapp/outbox",headers=AUTH).json()["drafts"]
    def send(self,id="test-1"):
        return self.client.post(f"/operator/whatsapp/outbox/{id}/send",headers=AUTH)
    def test_dashboard_public_shell_but_data_protected(self):
        r=self.client.get("/operator")
        self.assertEqual(r.status_code,200)
        self.assertIn("Очередь обращений",r.text)
        self.assertIn("no-store",r.headers["cache-control"])
        self.assertNotIn(ENV["MK_OPERATOR_TOKEN"],r.text)
        self.assertEqual(self.client.get("/operator/whatsapp/outbox").status_code,401)
    def test_default_never_sends_and_dedupes(self):
        for _ in range(2):
            self.assertEqual(self.webhook().status_code,200)
        self.assertEqual(len(self.drafts()),1)
        self.assertIn("DEMO",self.drafts()[0]["reply"])
        self.assertEqual(self.send().status_code,503)
        self.mock_client.assert_not_called()
    def test_other_sender_or_phone_does_not_stage(self):
        self.webhook(sender="77000000001")
        self.webhook(identifier="test-2",phone="777")
        self.assertEqual(self.drafts(),[])
        self.mock_client.assert_not_called()
    def test_manual_confirmation_only_once(self):
        os.environ["MK_WHATSAPP_SEND_TEST"]="1"
        self.webhook()
        self.mock_client.assert_not_called()
        self.assertEqual(self.client.post("/operator/whatsapp/outbox/test-1/send").status_code,401)
        self.assertEqual(self.send().json()["status"],"accepted_by_meta")
        self.assertEqual(self.send().status_code,409)
        self.remote.post.assert_called_once()
        url=self.remote.post.call_args.args[0]
        self.assertEqual(url,"https://graph.facebook.com/v25.0/123456/messages")
        self.assertEqual(self.remote.post.call_args.kwargs["json"]["to"],TARGET)
    def test_changed_target_blocks_send(self):
        self.webhook()
        os.environ["MK_WHATSAPP_TEST_RECIPIENT"]="77000000001"
        os.environ["MK_WHATSAPP_SEND_TEST"]="1"
        self.assertEqual(self.send().status_code,403)
        self.mock_client.assert_not_called()
    def test_expired_reply_blocks_send(self):
        self.webhook()
        os.environ["MK_WHATSAPP_SEND_TEST"]="1"
        with order_state.connection() as db:
            db.execute("UPDATE whatsapp_outbox SET created_at=?",((datetime.now(timezone.utc)-timedelta(minutes=16)).isoformat(),))
        self.assertEqual(self.send().status_code,409)
        self.mock_client.assert_not_called()
    def test_timeout_no_retry(self):
        self.webhook()
        os.environ["MK_WHATSAPP_SEND_TEST"]="1"
        self.remote.post.side_effect=httpx.ReadTimeout("mock timeout")
        self.assertEqual(self.send().json()["status"],"unknown")
        self.assertEqual(self.send().status_code,409)
        self.remote.post.assert_called_once()
    def test_no_plain_phone_in_outbox(self):
        self.webhook()
        with order_state.connection() as db:
            row=db.execute("SELECT binding,reply FROM whatsapp_outbox").fetchone()
        self.assertNotIn(TARGET,str(row))
        self.assertNotIn(SECRET,str(row))
