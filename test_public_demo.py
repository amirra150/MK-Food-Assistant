import unittest
from fastapi.testclient import TestClient
from public_demo import app, sessions, recent
from demo_clock import simulated

class PublicDemoTests(unittest.TestCase):
    def setUp(self):
        sessions.clear()
        recent.clear()
        self.client = TestClient(app, base_url="https://testserver")
    def test_isolated(self):
        self.assertIn("Демо-время 12:00", self.client.get("/web").text)
        for path in ("/operator", "/operator/queue", "/whatsapp/webhook", "/docs", "/menu"):
            self.assertEqual(self.client.get(path).status_code, 404)
    def test_health(self):
        self.assertEqual(self.client.get("/health").json(), {"status":"ok"})
    def test_simulated_search(self):
        r=self.client.post("/chat",json={"message":"пицца до 5000","demo_time":True})
        self.assertEqual(r.status_code,200)
        self.assertIn("₸",r.json()["reply"])
        self.assertFalse(simulated.get())
        self.assertEqual(len(sessions),1)
    def test_invalid(self):
        self.assertEqual(self.client.post("/chat",json={"message": " "}).status_code,400)
        self.assertEqual(self.client.post("/chat",json={"message":"x"*22000}).status_code,413)
