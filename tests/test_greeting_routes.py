"""Real Flask greeting/SSE routes, with every heavy/model path forbidden."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "core" / "05_webui"
sys.path.insert(0, str(WEB))


class GreetingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # ignore_cleanup_errors: the app's evaluation store (core/eval/storage.py) keeps
        # its SQLite file open for the life of the process; Windows cannot delete an
        # open file, so the temp folder is left for the OS to clear there.
        cls.tmp = tempfile.TemporaryDirectory(prefix="chat-greetings-", ignore_cleanup_errors=True)
        cls.environment = patch.dict(os.environ, RAG_DATA_ROOT=cls.tmp.name, PIPELINE="fg2")
        cls.environment.start()
        spec = importlib.util.spec_from_file_location("greeting_webui", WEB / "app.py")
        cls.web = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.web)
        cls.web.app.config["TESTING"] = True

    @classmethod
    def tearDownClass(cls):
        cls.environment.stop()
        cls.tmp.cleanup()

    def setUp(self):
        self.client = self.web.app.test_client()
        # Even rewriting the follow-up or discovering the model is forbidden.
        for name in ("_load_rag_module", "_chat_context", "retrieve_context", "_load_thinking_module"):
            guard = patch.object(self.web, name, side_effect=AssertionError(f"unexpected {name}"))
            guard.start()
            self.addCleanup(guard.stop)

    def test_pure_greetings_bypass_every_rag_path_in_both_modes(self):
        for query in ("hi", "hii", "HELLO!", "Hey 👋", "good morning", "नमस्ते", "नमस्कार!", "hi hello"):
            for thinking in (False, True):
                with self.subTest(query=query, thinking=thinking):
                    response = self.client.post("/api/query", json={"query": query, "thinking": thinking,
                        "history": [{"question": "Pension rules?", "answer": "Previous answer [1]"}]})
                    self.assertEqual(response.status_code, 200)
                    body = response.get_json()
                    self.assertTrue(body["success"])
                    self.assertEqual(body["results"], [])
                    self.assertEqual(body["result_count"], 0)
                    self.assertNotIn("Sources", body["answer"])
                    self.assertNotIn("[1]", body["answer"])
                    self.assertIn("नमस्ते" if "नम" in query else "Hello", body["answer"])

    def test_streaming_greeting_sends_token_and_done_without_retrieval(self):
        for thinking in (False, True):
            response = self.client.post("/api/query/stream", json={"query": "hii", "thinking": thinking,
                "history": [{"question": "Old question", "answer": "Old answer"}]})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "text/event-stream")
            events = [json.loads(line[6:]) for line in response.get_data(as_text=True).splitlines()
                      if line.startswith("data: ")]
            self.assertEqual([e["type"] for e in events], ["token", "done"])
            self.assertEqual(events[0]["text"], events[1]["answer"])
            self.assertEqual(events[1]["results"], [])
            self.assertEqual(events[1]["trace"], [])
            self.assertTrue(events[1]["success"])

    def test_greeting_plus_document_question_is_not_short_circuited(self):
        for query in ("Hi, what is the pension rule?", "Hello eligibility criteria", "high court order",
                      "नमस्ते, पेंशन नियम क्या हैं?", "hi 500 crore", "What does HI mean?"):
            self.assertIsNone(self.web._greeting_result(query))
        for endpoint in ("/api/query", "/api/query/stream"):
            with patch.object(self.web, "_load_rag_module", return_value=None) as loader:
                response = self.client.post(endpoint, json={"query": "Hi, what is the pension rule?"})
                self.assertEqual(response.status_code, 503)
                loader.assert_called_once()

    def test_empty_query_validation_still_works_without_loading_models(self):
        for endpoint in ("/api/query", "/api/query/stream"):
            self.assertEqual(self.client.post(endpoint, json={"query": " "}).status_code, 400)

    def test_batch_greeting_does_not_discover_or_call_the_model(self):
        for mode in ("normal", "thinking"):
            result = self.web._batch_answer("hello", mode)
            self.assertEqual(result["sources"], [])
            self.assertEqual(result["retrieved"], [])
            self.assertIsNone(result["model"])
            body, status, hits = self.web._query_result("hello", [], "hello", mode == "thinking", 8)
            self.assertEqual(status, 200)
            self.assertEqual(hits, [])
            self.assertTrue(body["success"])


if __name__ == "__main__":
    unittest.main()
