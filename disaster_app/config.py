import os
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from rackroom_integration.rackroom_config import GatewayConfig


@dataclass(frozen=True)
class Settings:
    dsn: str = field(repr=False)
    admin_token: str = field(repr=False)
    gateway: GatewayConfig = field(repr=False)
    storage: Path = Path("disaster-data")
    max_upload: int = 25 * 1024 * 1024
    ocr_command: str = ""
    emergency_text: str = ""
    development: bool = False
    conversation_days: int = 7
    tokenizer_path: str = ""
    qdrant_url: str = ""
    qdrant_collection: str = "disaster_passages"
    qdrant_key: str = field(default="", repr=False)

    @property
    def embedding_identity(self):
        endpoint = hashlib.sha256(self.gateway.base_url.rstrip("/").encode()).hexdigest()[:16]
        return f"{self.gateway.embedding_model}@{endpoint}"

    @classmethod
    def from_env(cls):
        env = os.environ
        development = env.get("DISASTER_DEVELOPMENT") == "true"
        gateway = GatewayConfig(
            base_url=env["DISASTER_GATEWAY_URL"],
            api_key=env["DISASTER_GATEWAY_KEY"],
            chat_model=env.get("DISASTER_CHAT_MODEL", "qwen3-vl-32b-instruct"),
            embedding_model=env.get("DISASTER_EMBEDDING_MODEL", "bge-m3"),
            timeout=float(env.get("DISASTER_GATEWAY_TIMEOUT", "45")),
            allow_http=development,
        )
        if not development and urlsplit(gateway.base_url).scheme != "https":
            raise ValueError("Production inference requires a verified HTTPS endpoint")
        token = env["DISASTER_ADMIN_TOKEN"]
        if len(token) < 32:
            raise ValueError("DISASTER_ADMIN_TOKEN must contain at least 32 characters")
        days = int(env.get("DISASTER_CONVERSATION_DAYS", "7"))
        if not 1 <= days <= 90:
            raise ValueError("DISASTER_CONVERSATION_DAYS must be between 1 and 90")
        return cls(
            dsn=env["DISASTER_DATABASE_URL"], admin_token=token, gateway=gateway,
            storage=Path(env.get("DISASTER_STORAGE", "disaster-data")).resolve(),
            max_upload=int(env.get("DISASTER_MAX_UPLOAD", str(25 * 1024 * 1024))),
            ocr_command=env.get("DISASTER_OCR_COMMAND", ""),
            emergency_text=env.get("DISASTER_REVIEWED_EMERGENCY_TEXT", ""),
            development=development,
            conversation_days=days,
            tokenizer_path=env.get("DISASTER_TOKENIZER_PATH", ""),
            qdrant_url=env.get("DISASTER_QDRANT_URL", ""),
            qdrant_collection=env.get("DISASTER_QDRANT_COLLECTION", "disaster_passages"),
            qdrant_key=env.get("DISASTER_QDRANT_KEY", ""),
        )
