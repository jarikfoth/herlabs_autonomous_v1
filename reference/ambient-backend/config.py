from functools import lru_cache
from typing import Optional

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",  # Allow extra env vars
    )

    # Supabase - support both naming conventions
    supabase_url: str
    supabase_anon_key: Optional[str] = Field(default=None)
    supabase_key: Optional[str] = Field(default=None)  # Railway uses this name
    supabase_service_role_key: Optional[str] = Field(default=None)
    supabase_service_key: Optional[str] = Field(default=None)  # Railway uses this name

    @model_validator(mode="after")
    def resolve_supabase_keys(self) -> "Settings":
        """Resolve Supabase keys from either naming convention."""
        # Prefer explicit _anon_key, fall back to _key
        if not self.supabase_anon_key and self.supabase_key:
            object.__setattr__(self, "supabase_anon_key", self.supabase_key)
        elif not self.supabase_key and self.supabase_anon_key:
            object.__setattr__(self, "supabase_key", self.supabase_anon_key)

        # Prefer explicit _service_role_key, fall back to _service_key
        if not self.supabase_service_role_key and self.supabase_service_key:
            object.__setattr__(self, "supabase_service_role_key", self.supabase_service_key)
        elif not self.supabase_service_key and self.supabase_service_role_key:
            object.__setattr__(self, "supabase_service_key", self.supabase_service_role_key)

        # Validate at least one is set
        if not self.supabase_anon_key:
            raise ValueError("Either SUPABASE_ANON_KEY or SUPABASE_KEY must be set")
        if not self.supabase_service_role_key:
            raise ValueError("Either SUPABASE_SERVICE_ROLE_KEY or SUPABASE_SERVICE_KEY must be set")

        return self

    # Neo4j Aura (optional - defaults for dev)
    neo4j_uri: str = ""
    neo4j_user: str = ""
    neo4j_password: str = ""

    # Deepgram
    deepgram_api_key: str

    # OpenAI
    openai_api_key: str

    # Anthropic
    anthropic_api_key: str

    # Nango (for OAuth integrations like Notion)
    nango_secret_key: Optional[str] = Field(default=None)
    nango_public_key: Optional[str] = Field(default=None)

    # App
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    frontend_url: str = "http://localhost:3000"
    debug: bool = False


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
