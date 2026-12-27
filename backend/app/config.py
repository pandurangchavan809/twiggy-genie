"""All runtime settings, read once from the environment (or backend/.env locally)."""
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    database_url: str = f"sqlite:///{(BACKEND_DIR / 'twiggy.db').as_posix()}"
    cors_origins: str = "http://localhost:5173"
    # Render sets RENDER_EXTERNAL_URL by itself.
    public_api_url: str = Field("http://localhost:8000", validation_alias=AliasChoices("PUBLIC_API_URL", "RENDER_EXTERNAL_URL"))

    # LLM: any OpenAI-compatible endpoint. The second model is tried if the first fails.
    nebius_api_key: str = ""
    nebius_base_url: str = "https://api.tokenfactory.nebius.com/v1/"
    llm_model: str = "openai/gpt-oss-120b"
    llm_fallback_model: str = "deepseek-ai/DeepSeek-V4.1-Flash-1017-fast"
    llm_timeout_seconds: float = 12
    llm_first_token_seconds: float = 4  # then switch to the fallback model
    # Public demo safety valve: past this many calls a day, Genie uses the rule-based planner.
    llm_daily_call_limit: int = 5000

    deepgram_api_key: str = ""

    # Business rules
    high_value_limit: int = 2000
    confirmation_ttl_seconds: int = 600
    session_ttl_days: int = 45

    # Simulator: seconds an order spends in each state before moving on.
    sim_placed_seconds: float = 20
    sim_accepted_seconds: float = 40
    sim_preparing_seconds: float = 50
    sim_delivery_seconds: float = 60

    @property
    def sqlalchemy_url(self) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if self.database_url.startswith(prefix):
                return "postgresql+psycopg://" + self.database_url[len(prefix):]
        return self.database_url


@lru_cache
def get_settings() -> Settings:
    return Settings()
