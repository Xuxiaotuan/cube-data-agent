from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_QUESTION_LENGTH = 2000
DEFAULT_CONVERSATION_HISTORY_CHARACTER_BUDGET = 8000


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "cube-data-agent"
    app_env: str = "development"
    app_timezone: str = "Asia/Shanghai"

    deepseek_api_key: str = Field(default="", alias="DEEPSEEK_API_KEY")
    deepseek_base_url: str = Field(default="https://api.deepseek.com", alias="DEEPSEEK_BASE_URL")
    deepseek_model: str = Field(default="deepseek-v4-flash", alias="DEEPSEEK_MODEL")
    deepseek_thinking_mode: str = Field(default="disabled", alias="DEEPSEEK_THINKING_MODE")
    conversation_history_character_budget: int = Field(
        default=DEFAULT_CONVERSATION_HISTORY_CHARACTER_BUDGET,
        alias="CONVERSATION_HISTORY_CHARACTER_BUDGET",
        ge=0,
        description="Maximum persisted-history text characters hydrated into each AgentScope turn.",
    )

    identity_jwt_secret: str = ""
    identity_jwt_issuer: str = ""
    identity_jwt_audience: str = ""

    cube_api_url: str = Field(default="http://localhost:4000/cubejs-api/v1", alias="CUBE_API_URL")
    cube_api_secret: str = Field(
        default="development-only-cube-secret-32-bytes",
        alias="CUBE_API_SECRET",
    )
    cube_timeout_seconds: float = Field(default=30.0, alias="CUBE_TIMEOUT_SECONDS")
    cube_token_ttl_seconds: int = Field(default=300, alias="CUBE_TOKEN_TTL_SECONDS")

    ontology_database_url: str = Field(
        default="postgresql://ontology_app:ontology_app@localhost:5432/analytics",
        alias="ONTOLOGY_DATABASE_URL",
    )
    ontology_pool_min_size: int = Field(default=1, alias="ONTOLOGY_POOL_MIN_SIZE", ge=1)
    ontology_pool_max_size: int = Field(default=10, alias="ONTOLOGY_POOL_MAX_SIZE", ge=1)
    action_store_path: str = Field(default="data/actions.sqlite", alias="ACTION_STORE_PATH")

    @field_validator("ontology_database_url")
    @classmethod
    def validate_ontology_database_url(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized.startswith(("postgresql://", "postgres://")):
            raise ValueError("ONTOLOGY_DATABASE_URL must use PostgreSQL")
        return normalized

    @model_validator(mode="after")
    def validate_ontology_pool_sizes(self):
        if self.ontology_pool_max_size < self.ontology_pool_min_size:
            raise ValueError("ONTOLOGY_POOL_MAX_SIZE must be at least ONTOLOGY_POOL_MIN_SIZE")
        return self

    @property
    def allow_dev_admin(self) -> bool:
        return self.app_env == "development"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
