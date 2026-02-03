from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Supabase - support both naming conventions
    supabase_url: str
    supabase_anon_key: Optional[str] = Field(default=None)
    supabase_key: Optional[str] = Field(default=None)
    supabase_service_role_key: Optional[str] = Field(default=None)
    supabase_service_key: Optional[str] = Field(default=None)

    @model_validator(mode="after")
    def resolve_supabase_keys(self) -> "Settings":
        """Resolve Supabase keys from either naming convention."""
        if not self.supabase_anon_key and self.supabase_key:
            object.__setattr__(self, "supabase_anon_key", self.supabase_key)
        elif not self.supabase_key and self.supabase_anon_key:
            object.__setattr__(self, "supabase_key", self.supabase_anon_key)

        if not self.supabase_service_role_key and self.supabase_service_key:
            object.__setattr__(self, "supabase_service_role_key", self.supabase_service_key)
        elif not self.supabase_service_key and self.supabase_service_role_key:
            object.__setattr__(self, "supabase_service_key", self.supabase_service_role_key)

        if not self.supabase_anon_key:
            raise ValueError("Either SUPABASE_ANON_KEY or SUPABASE_KEY must be set")
        if not self.supabase_service_role_key:
            raise ValueError("Either SUPABASE_SERVICE_ROLE_KEY or SUPABASE_SERVICE_KEY must be set")

        return self

    # Deepgram
    deepgram_api_key: str

    # OpenAI (for embeddings)
    openai_api_key: str

    # Anthropic (for extraction and suggestions)
    anthropic_api_key: str

    # Worktree configuration
    worktree_base_path: Path = Field(default=Path("/tmp/worktrees"))

    # App
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    frontend_url: str = "http://localhost:3000"
    debug: bool = False


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
