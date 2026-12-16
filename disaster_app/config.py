import os
import hashlib
import math
from dataclasses import dataclass, field, replace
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
    widget_origins: tuple[str, ...] = ()
    widget_voice_enabled: bool = False
    rate_limit_per_minute: int = 30
    incoming_dir: Path | None = None
    worker_concurrency: int = 2
    reconcile_interval: int = 30
    default_authority: str = "Chhattisgarh SDMA"
    auto_publish_trusted: bool = False
    ollama_url: str = ""
    ollama_chat_model: str = "qwen2.5:7b"
    ollama_embedding_model: str = "bge-m3:latest"
    ollama_timeout: float = 120
    chat_backend: str = "rackroom"
    embedding_backend: str = "rackroom"
    chat_gateway: GatewayConfig | None = field(default=None, repr=False)
    fallback_enabled: bool = False
    streaming_enabled: bool = False
    refine_answers: bool = False
    rerank_enabled: bool = False
    request_timeout: float = 30
    total_timeout: float = 45
    max_tokens: int = 512
    temperature: float = 0.1

    @property
    def embedding_url(self):
        return self.ollama_url if self.embedding_backend == "ollama" else self.gateway.base_url

    @property
    def incoming_path(self) -> Path:
        return (self.incoming_dir or (self.storage / "incoming")).resolve()

    @property
    def originals_path(self) -> Path:
        return (self.storage / "originals").resolve()

    @property
    def processed_path(self) -> Path:
        return (self.storage / "processed").resolve()

    @property
    def quarantine_path(self) -> Path:
        return (self.storage / "quarantine").resolve()

    @property
    def archive_path(self) -> Path:
        return (self.storage / "archive").resolve()

    @property
    def embedding_identity(self):
        endpoint = hashlib.sha256(self.embedding_url.rstrip("/").encode()).hexdigest()[:16]
        model = self.ollama_embedding_model if self.embedding_backend == "ollama" else self.gateway.embedding_model
        return f"{model}@{endpoint}"

    @classmethod
    def from_env(cls):
        env = os.environ
        development = env.get("DISASTER_DEVELOPMENT") == "true"
        from .inference import validate_ollama_url

        ollama = env.get("DISASTER_OLLAMA_URL", "")
        chat_backend = env.get("LLM_PROVIDER") or env.get("DISASTER_CHAT_BACKEND", "rackroom")
        embedding_backend = env.get("DISASTER_EMBEDDING_BACKEND", "rackroom")
        if {chat_backend, embedding_backend} - {"rackroom", "ollama"}:
            raise ValueError("Unknown inference backend")
        if ollama:
            ollama = validate_ollama_url(ollama)
        elif "ollama" in {chat_backend, embedding_backend}:
            raise ValueError("Configure DISASTER_OLLAMA_URL for local inference")
        native_embedding = embedding_backend == "ollama"
        request_timeout = float(env.get("LLM_REQUEST_TIMEOUT", "30"))
        total_timeout = float(env.get("CHAT_TOTAL_TIMEOUT", "45"))
        max_tokens = int(env.get("LLM_MAX_TOKENS", "512"))
        temperature = float(env.get("LLM_TEMPERATURE", "0.1"))
        fallback_enabled = env.get("LLM_FALLBACK_ENABLED", "").lower() == "true"
        if not all(math.isfinite(t) and t > 0 for t in (request_timeout, total_timeout)):
            raise ValueError("Inference timeouts must be finite and positive")
        if not 128 <= max_tokens <= 2048 or not 0 <= temperature <= 2:
            raise ValueError("Invalid LLM token limit or temperature")
        if fallback_enabled and not ollama:
            raise ValueError("Configure DISASTER_OLLAMA_URL for Ollama fallback")
        gateway = GatewayConfig(
            base_url=(ollama + "/v1") if native_embedding else env["DISASTER_GATEWAY_URL"],
            api_key="ollama-local" if native_embedding else env["DISASTER_GATEWAY_KEY"],
            chat_model=env.get("DISASTER_CHAT_MODEL", "qwen3-vl-32b-instruct"),
            embedding_model=env.get("DISASTER_EMBEDDING_MODEL", "bge-m3"),
            timeout=float(env.get("DISASTER_GATEWAY_TIMEOUT", "45")),
            allow_http=development or native_embedding,
        )
        if not native_embedding and not development and urlsplit(gateway.base_url).scheme != "https":
            raise ValueError("Production inference requires a verified HTTPS endpoint")
        chat_gateway = None
        if chat_backend == "rackroom":
            if env.get("RACKROOM_BASE_URL"):
                chat_gateway = GatewayConfig(
                    base_url=env["RACKROOM_BASE_URL"], api_key=env.get("RACKROOM_API_KEY", ""),
                    chat_model=env.get("RACKROOM_MODEL", "qwen3-vl-32b-instruct"),
                    timeout=request_timeout,
                    allow_http=development and env.get("RACKROOM_ALLOW_HTTP", "").lower() == "true",
                    disable_thinking=env.get("RACKROOM_DISABLE_THINKING", "").lower() == "true",
                )
            elif native_embedding or urlsplit(gateway.base_url).scheme != "https":
                raise ValueError("Configure RACKROOM_BASE_URL and RACKROOM_API_KEY with the verified chat endpoint")
            else:
                chat_gateway = replace(gateway, timeout=request_timeout)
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
            widget_origins=tuple(filter(None, (value.strip() for value in env.get("DISASTER_WIDGET_ORIGINS", "").split(",")))),
            widget_voice_enabled=env.get("DISASTER_WIDGET_VOICE_ENABLED", "").lower() == "true",
            rate_limit_per_minute=max(0, int(env.get("DISASTER_RATE_LIMIT_PER_MINUTE", "30"))),
            incoming_dir=Path(env["DISASTER_INCOMING_DIR"]).resolve() if env.get("DISASTER_INCOMING_DIR") else None,
            worker_concurrency=max(1, min(8, int(env.get("DISASTER_WORKER_CONCURRENCY", "2")))),
            reconcile_interval=max(5, int(env.get("DISASTER_RECONCILE_INTERVAL", "30"))),
            default_authority=env.get("DISASTER_DEFAULT_AUTHORITY", "Chhattisgarh SDMA").strip() or "Chhattisgarh SDMA",
            auto_publish_trusted=env.get("DISASTER_AUTO_PUBLISH_TRUSTED", "").lower() == "true",
            ollama_url=ollama,
            ollama_chat_model=env.get("DISASTER_OLLAMA_CHAT_MODEL", "qwen2.5:7b"),
            ollama_embedding_model=env.get("DISASTER_OLLAMA_EMBEDDING_MODEL", "bge-m3:latest"),
            ollama_timeout=float(env.get("DISASTER_OLLAMA_TIMEOUT", "120")),
            chat_backend=chat_backend, embedding_backend=embedding_backend,
            chat_gateway=chat_gateway, fallback_enabled=fallback_enabled, request_timeout=request_timeout,
            streaming_enabled=env.get("LLM_STREAMING_ENABLED", "").lower() == "true",
            refine_answers=env.get("LLM_REFINE_ANSWERS", "true").lower() == "true",
            rerank_enabled=env.get("LLM_RERANK_ENABLED", "true").lower() == "true",
            total_timeout=total_timeout, max_tokens=max_tokens, temperature=temperature,
        )
