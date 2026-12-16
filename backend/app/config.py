from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="JARVIS_", env_file=".env", extra="ignore", populate_by_name=True)

    database_url: str = f"sqlite:///{(ROOT / 'backend' / 'jarvis.db').as_posix()}"
    # Used to sign session tokens. MUST be overridden outside local development.
    secret_key: str = "dev-only-change-me"
    token_ttl_seconds: int = 60 * 60 * 12
    cors_origins: list[str] = ["http://localhost:3000"]
    # The only directory tools may touch. Everything outside is refused.
    workspace_root: Path = ROOT / "workspace"
    max_file_bytes: int = 256 * 1024
    command_timeout_seconds: int = 60
    max_output_chars: int = 20_000
    # Where approved test runners execute: auto | docker | sidecar | host (see app/tools/isolation.py)
    sandbox: str = "auto"
    sandbox_url: str = ""
    sandbox_image: str = "jarvis-sandbox"
    max_plan_steps: int = 8
    # LLM provider: "mock" (deterministic, offline), "groq" (free API), "ollama" (local) or "openai_compat" (any other URL)
    llm_provider: str = "mock"
    llm_base_url: str = ""  # empty = the provider's default, see LLM_PRESETS
    llm_api_key: str = ""  # read from env only; never stored in DB or returned by the API
    llm_model: str = ""  # empty = the provider's default
    # "auto": native tool calls, then a JSON plan, then rules. "tools" / "json" skip the other LLM method.
    llm_planner: str = "auto"
    llm_timeout_seconds: float = 30.0
    # Optional capabilities; empty = not configured (the UI reports them as unavailable).
    llm_vision_model: str = ""
    llm_stt_model: str = ""  # e.g. whisper-1
    llm_tts_model: str = ""  # e.g. tts-1
    llm_tts_voice: str = "alloy"
    # Cost *estimates* only (USD per 1M tokens); 0 means "pricing not configured".
    price_prompt_per_mtok: float = 0.0
    price_completion_per_mtok: float = 0.0
    # Retrieval: "neural" (local ONNX models, falls back to hashed if they cannot load) or "hashed" (no downloads).
    embedder: str = "neural"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"  # empty = no re-ranking
    model_cache_dir: str = ""  # empty = fastembed's default (a temp directory)
    model_threads: int = 2
    router: str = "rules"  # "rules" | "model" (use trained classifier when confident)
    router_model: str = "sklearn"  # "sklearn" | "torch"
    rate_limit_per_minute: int = 600  # per signed-in user, else per client IP
    auth_rate_limit_per_minute: int = 20  # per client IP, login/register only
    login_rate_limit_per_minute: int = 10  # per account, from any address
    # Shared rate limits across replicas, e.g. Upstash's free tier. Empty = in-process.
    redis_url: str = Field(default="", validation_alias=AliasChoices("REDIS_URL", "JARVIS_REDIS_URL"))
    # Header in which a trusted proxy passes the client's address. Only set it behind that proxy: clients could forge it.
    client_ip_header: str = ""
    # Public demo: a published login that gives each visitor a private copy of sample data (app/services/demo.py)
    demo: bool = False
    allow_registration: bool = True
    cookie_secure: bool = False  # set to true whenever the UI is served over HTTPS
    metrics_token: str = ""  # bearer token for /metrics; without one it is only served in local development

    @field_validator("database_url")
    @classmethod
    def _use_psycopg3(cls, url: str) -> str:
        """Hosting providers hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the driver name."""
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url


# (base URL, default model, minimum timeout in seconds: local CPU inference is slow)
LLM_PRESETS = {
    "openai_compat": ("https://api.openai.com/v1", "gpt-4o-mini", 0.0),
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-20b", 0.0),
    "ollama": ("http://localhost:11434/v1", "llama3.2:3b", 300.0),
}


def resolve_llm(s: Settings) -> tuple[str, str, float]:
    """Base URL, model and timeout after applying the provider's defaults."""
    url, model, min_timeout = LLM_PRESETS.get(s.llm_provider, ("", "", 0.0))
    return s.llm_base_url or url, s.llm_model or model, max(s.llm_timeout_seconds, min_timeout)


@lru_cache
def get_settings() -> Settings:
    return Settings()
