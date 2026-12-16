import json
import unittest
from unittest.mock import patch,MagicMock
from backend.app.ollama_client import ollama_chat
from backend.app.agent_settings import settings
from backend.app.agent_diagnostics import health,smoke


class OllamaProtocolTests(unittest.TestCase):
    def test_real_payload_uses_local_allowlist_and_automatic_gpu(self):
        cfg=settings()
        reply={"message":{"tool_calls":[{"function":{"name":"list_tables","arguments":{}}}]}}
        response=MagicMock()
        response.__enter__.return_value.read.return_value=json.dumps(reply).encode()
        opener=MagicMock()
        opener.open.return_value=response
        with patch("backend.app.ollama_client.urllib.request.build_opener",return_value=opener):
            self.assertEqual(ollama_chat(cfg["model"],[{"role":"user","content":"Test"}],5,cfg),reply)
        req=opener.open.call_args.args[0]
        body=json.loads(req.data)
        self.assertEqual(req.full_url,"http://127.0.0.1:11434/api/chat")
        self.assertEqual(body["model"],cfg["model"])
        self.assertEqual(body["options"]["num_ctx"],cfg["num_ctx"])
        self.assertNotIn("num_gpu",body["options"])
        self.assertIn("submit_table",[x["function"]["name"] for x in body["tools"]])
        with self.assertRaises(ValueError):
            ollama_chat("unlisted-model",[],5,cfg)

    def test_smoke_dispatches_real_evidence_tool_with_mocked_response(self):
        with patch("backend.app.agent_diagnostics.ollama_chat",return_value={"message":{"tool_calls":[
                {"function":{"name":"list_tables","arguments":{}}}]}}):
            self.assertEqual(smoke()["trace"],[{"tool":"list_tables","observation":[]}])
        with patch("backend.app.agent_diagnostics.ollama_chat",return_value={"message":{"content":"not a tool call"}}):
            self.assertEqual(smoke()["status"],"no_expected_tool_call")

    def test_health_does_not_infer_model_execution(self):
        with patch("backend.app.agent_diagnostics.request",side_effect=OSError("offline")):
            self.assertEqual(health()["status"],"unavailable")
        with patch("backend.app.agent_diagnostics.request",side_effect=[
                {"models":[{"name":settings()["model"]}]},{"models":[]},{"capabilities":["tools"]}]):
            h=health()
        self.assertEqual(h["status"],"reachable")
        self.assertTrue(h["model_installed"])
        self.assertEqual(h["loaded_models"],[])
        self.assertEqual(h["capabilities"],["tools"])
