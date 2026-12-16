import math
from dataclasses import dataclass, field
from os import environ
from pathlib import Path
from urllib.parse import urlsplit


from dotenv import dotenv_values




@dataclass(frozen=True)
class GatewayConfig:
    base_url: str
    api_key: str = field(repr=False)
    chat_model: str = "qwen3-vl-32b-instruct"
    embedding_model: str = "bge-m3"
    timeout: float = 90
    allow_http: bool = False
    disable_thinking: bool = False

    def __post_init__(self):
        url = urlsplit(self.base_url)
        loopback = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment or not url.path.rstrip("/").endswith("/v1")
            or (url.scheme != "https" and not (url.scheme == "http" and (loopback or self.allow_http)))
        ):
            raise ValueError("Set GATEWAY_BASE_URL to a permitted API URL ending in /v1")
        if not self.api_key or not self.api_key.isascii() or any(c.isspace() for c in self.api_key):
            raise ValueError("Set GATEWAY_KEY to your RackRoom API key")
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("GATEWAY_TIMEOUT_SECONDS must be finite and positive")

    @classmethod
    def from_env(cls, env_file: Path = Path(__file__).resolve().with_name(".env")):
        values = {**dotenv_values(env_file, interpolate=False), **environ}
        return cls(
            base_url=values.get("GATEWAY_BASE_URL") or "",
            api_key=values.get("GATEWAY_KEY") or "",
            chat_model=values.get("GATEWAY_CHAT_MODEL") or "qwen3-vl-32b-instruct",
            embedding_model=values.get("GATEWAY_EMBEDDING_MODEL") or "bge-m3",
            timeout=float(values.get("GATEWAY_TIMEOUT_SECONDS") or 90),
            allow_http=values.get("GATEWAY_ALLOW_HTTP", "").strip().lower() == "true",
        )
