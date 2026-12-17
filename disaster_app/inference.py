"""Keep the embedding space fixed while allowing chat inference to fail over."""

import logging
import math
from contextlib import closing
from time import monotonic
from urllib.parse import urlsplit

import httpx

from rackroom_integration.rackroom import GatewayError, RackRoom
from .budget import chat_budget, remaining

log = logging.getLogger(__name__)
FALLBACK_MIN_SECONDS = 15
FALLBACK_RESPONSE_MARGIN = 1


def validate_ollama_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.username is not None or parsed.password is not None
            or parsed.path.rstrip("/") or parsed.query or parsed.fragment):
        raise ValueError("Ollama must use a loopback URL")
    return url.rstrip("/")


class Ollama:
    def __init__(self, settings, *, transport=None):
        self.settings = settings
        self.client = httpx.Client(base_url=validate_ollama_url(settings.ollama_url),
                                   timeout=settings.ollama_timeout, trust_env=False, transport=transport)

    def request(self, route, payload=None, *, timeout=None):
        timeout = remaining(min(self.settings.ollama_timeout, timeout)
                            if timeout is not None else self.settings.ollama_timeout)
        started = monotonic()
        try:
            response = self.client.request("GET" if payload is None else "POST", route, json=payload,
                                           timeout=httpx.Timeout(timeout, connect=min(5, timeout)))
            response.raise_for_status()
            body = response.json()
            if route == "/api/chat":
                log.info("Ollama latency_ms=%d prompt_tokens=%s generated_tokens=%s evaluation_ns=%s",
                         (monotonic() - started) * 1000,
                         *(body.get(key) if type(body.get(key)) is int else None
                           for key in ("prompt_eval_count", "eval_count", "eval_duration")))
            return body
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            raise GatewayError(f"Ollama returned HTTP {status}", status=status) from None
        except httpx.TimeoutException:
            raise GatewayError("Local Ollama request timed out", status=504) from None
        except (httpx.RequestError, ValueError):
            raise GatewayError("Local Ollama inference request failed") from None

    def chat(self, messages, *, max_tokens=512, response_format=None):
        payload = {"model": self.settings.ollama_chat_model, "messages": messages, "stream": False,
                   "options": {"num_predict": max_tokens, "num_ctx": 8192,
                               "temperature": self.settings.temperature}}
        if response_format and response_format.get("type") == "json_object":
            payload["format"] = "json"
        try:
            content = self.request("/api/chat", payload, timeout=self.settings.request_timeout)["message"]["content"]
            if isinstance(content, str) and content.strip():
                return content
        except (KeyError, TypeError):
            pass
        raise GatewayError("Ollama returned an invalid chat response")

    def embed(self, texts):
        try:
            vectors = self.request("/api/embed", {"model": self.settings.ollama_embedding_model,
                                                   "input": texts, "truncate": False})["embeddings"]
            if len(vectors) == len(texts) and all(
                len(vector) == 1024 and all(math.isfinite(value) for value in vector)
                for vector in vectors
            ):
                return vectors
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
        raise GatewayError("Ollama did not return the expected 1024-dimensional embeddings")

    def models(self):
        try:
            return [item["name"] for item in self.request("/api/tags")["models"]]
        except (KeyError, TypeError):
            raise GatewayError("Ollama returned an invalid model list") from None


class Inference:
    def __init__(self, settings, *, remote=None, local=None):
        self.settings = settings
        self.remote = remote or RackRoom(settings.gateway)
        chat_gateway = getattr(settings, "chat_gateway", None)
        self.remote_chat = RackRoom(chat_gateway) if chat_gateway else self.remote
        self.local = local or (Ollama(settings) if settings.ollama_url else None)
        self.remote_retry_at = 0.0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.remote.close()
        if self.remote_chat is not self.remote:
            self.remote_chat.close()
        if self.local:
            self.local.client.close()

    def embed(self, texts):
        backend = self.local if self.settings.embedding_backend == "ollama" else self.remote
        timeout = remaining()
        if backend is self.remote and timeout is not None:
            return backend.embed(texts, timeout=min(timeout, self.settings.gateway.timeout))
        return backend.embed(texts)

    def chat(self, messages, *, max_tokens=512, response_format=None):
        options = {"max_tokens": max_tokens, "response_format": response_format}
        if self.settings.chat_backend == "ollama":
            return self.local.chat(messages, **options)
        allow_fallback = self.local and getattr(self.settings, "fallback_enabled", False)
        available = remaining()
        has_fallback_time = allow_fallback and (
            available is None or available >= FALLBACK_MIN_SECONDS + FALLBACK_RESPONSE_MARGIN
        )
        if has_fallback_time and monotonic() < self.remote_retry_at:
            return self._fallback_chat(messages, options, available)
        try:
            timeout = getattr(self.settings, "request_timeout", 30)
            if available is not None:
                reserve = FALLBACK_MIN_SECONDS + FALLBACK_RESPONSE_MARGIN if has_fallback_time else 0
                timeout = min(timeout, max(0.1, available - reserve))
            temperature = getattr(self.settings, "temperature", 0.1)
            remote_end = monotonic() + timeout

            def check_stream_deadline():
                remaining()
                if monotonic() >= remote_end:
                    raise GatewayError("RackRoom stream timed out", status=504)

            if getattr(self.settings, "streaming_enabled", False):
                with closing(self.remote_chat.stream_chat(
                    messages, **options, timeout=timeout, temperature=temperature,
                    include_usage=True, check_deadline=check_stream_deadline,
                )) as stream:
                    content = "".join(stream)
            else:
                content = self.remote_chat.chat(
                    messages, **options, timeout=timeout, temperature=temperature, retry_format=False,
                )
            if not isinstance(content, str) or not content.strip():
                raise GatewayError("RackRoom returned an empty answer")
            return content
        except GatewayError as error:
            if (not allow_fallback
                    or (error.status is not None and error.status not in (401, 403, 404, 408, 429)
                        and error.status < 500)):
                raise
            available = remaining()
            if available is not None and available < FALLBACK_MIN_SECONDS:
                raise
            self.remote_retry_at = monotonic() + 60
            log.warning("RackRoom chat unavailable; using local Ollama (status=%s)", error.status)
            return self._fallback_chat(messages, options, available)

    def _fallback_chat(self, messages, options, available):
        if available is None:
            return self.local.chat(messages, **options)
        with chat_budget(available - FALLBACK_RESPONSE_MARGIN):
            return self.local.chat(messages, **options)

    def models(self):
        if self.settings.chat_backend == "ollama":
            return self.local.models()
        return self.remote_chat.models()
