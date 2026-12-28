import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import order_state
import sandbox360

class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = patch.object(order_state, "DB", Path(self.tmp.name) / "test.sqlite")
        self.db.start()
        self.env = patch.dict(os.environ, MK_360_ENABLE="1", MK_360_KEY="fake",
                              MK_360_PATH="fake-secret", MK_360_KIND="to", MK_360_RECIPIENT="77000000000")
        self.env.start()
        self.client = TestClient(sandbox360.app)
        self.send = patch("sandbox360.httpx.post")
        self.post = self.send.start()
        self.post.return_value.status_code = 201
    def tearDown(self):
        self.send.stop()
        self.env.stop()
        self.db.stop()
        self.tmp.cleanup()
    def payload(self, ident="one", sender="77000000000", body="Привет", field="from"):
        return {"entry":[{"changes":[{"field":"messages","value":{"messages":[
            {field:sender,"id":ident,"type":"text","text":{"body":body}}]}}]}]}
    def call(self, payload, path="fake-secret"):
        return self.client.post("/sandbox360/"+path, json=payload)
    def test_reply_and_duplicate(self):
        self.assertEqual(self.call(self.payload()).status_code, 200)
        self.call(self.payload())
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.post.call_args.kwargs["json"]["to"], "77000000000")
        self.assertIn("Здравствуйте", self.post.call_args.kwargs["json"]["text"]["body"])
    def test_isolation(self):
        self.assertEqual(self.call(self.payload(), "wrong").status_code, 404)
        self.call(self.payload(sender="77000000001"))
        self.call(self.payload(body="START"))
        self.call({"entry":[None]})
        self.assertEqual(self.client.get("/web").status_code,404)
        self.post.assert_not_called()
    def test_quota(self):
        for i in range(15):
            self.call(self.payload(ident=str(i)))
        self.assertEqual(self.post.call_count, 12)
    def test_bsuid(self):
        with patch.dict(os.environ, MK_360_KIND="recipient", MK_360_RECIPIENT="KZ.example"):
            self.call(self.payload(sender="KZ.example",field="from_user_id"))
        self.assertEqual(self.post.call_args.kwargs["json"]["recipient"], "KZ.example")
        self.assertNotIn("to", self.post.call_args.kwargs["json"])
