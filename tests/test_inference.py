import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from disaster_app.inference import Inference
from disaster_app.budget import chat_budget
from rackroom_integration.rackroom import GatewayError


class InferenceTests(unittest.TestCase):
    def test_chat_fallback_leaves_embeddings_on_configured_backend(self):
        primary = Mock()
        primary.chat.side_effect = GatewayError("rate limited", status=429)
        local = Mock()
        local.chat.return_value = "local reply"
        provider = Inference(SimpleNamespace(chat_backend="rackroom", embedding_backend="rackroom",
                                            fallback_enabled=True),
                             remote=primary, local=local)
        messages = [{"role": "user", "content": "test"}]
        self.assertEqual(provider.chat(messages), "local reply")
        self.assertEqual(provider.chat(messages), "local reply")
        primary.chat.assert_called_once()
        provider.embed(["unchanged embedding space"])
        primary.embed.assert_called_once_with(["unchanged embedding space"])
        local.embed.assert_not_called()

    def test_local_chat_skips_remote(self):
        primary, local = Mock(), Mock()
        provider = Inference(SimpleNamespace(chat_backend="ollama", embedding_backend="rackroom"),
                             remote=primary, local=local)
        provider.chat([], response_format={"type": "json_object"})
        primary.chat.assert_not_called()
        local.chat.assert_called_once_with([], max_tokens=512, response_format={"type": "json_object"})

    def test_remote_error_does_not_fallback_by_default(self):
        primary, local = Mock(), Mock()
        primary.chat.side_effect = GatewayError("rate limited", status=429)
        provider = Inference(SimpleNamespace(chat_backend="rackroom", embedding_backend="rackroom"),
                             remote=primary, local=local)
        with self.assertRaises(GatewayError):
            provider.chat([])
        local.chat.assert_not_called()

    def test_enabled_fallback_requires_remaining_budget(self):
        primary, local = Mock(), Mock()
        primary.chat.side_effect = GatewayError("rate limited", status=429)
        provider = Inference(SimpleNamespace(chat_backend="rackroom", embedding_backend="rackroom",
                                            fallback_enabled=True), remote=primary, local=local)
        with chat_budget(1), self.assertRaises(GatewayError):
            provider.chat([])
        local.chat.assert_not_called()
