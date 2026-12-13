"""Application configuration via environment variables."""

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for OpenMind."""

    model_config = SettingsConfigDict(
        env_prefix="OPENMIND_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: Literal["heuristic", "gemini", "openai", "ollama", "claude_code"] = "heuristic"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"

    # "claude_code": the local `claude` CLI (Claude Code) in non-interactive mode, on your
    # Claude subscription. Empty model = whatever the CLI defaults to.
    claude_bin: str = "claude"
    claude_model: str = ""
    claude_timeout: float = 300.0

    # Mac runner: talks to the Worker API only (no Cloudflare token). Key lives in the Keychain.
    runner_url: str = ""
    runner_key: str = ""
    # Secret the Worker must send to the Mac's local server (through the Cloudflare Tunnel).
    trigger_key: str = ""

    db_path: Path = Path("data/openmind.db")
    # Cloudflare D1 (optional). When all three are set, D1 is the primary store and
    # db_path stays as the local SQLite fallback.
    d1_account_id: str = ""
    d1_database_id: str = ""
    d1_api_token: str = ""
    user_agent: str = "OpenMindBot/0.1 (business idea discovery research)"
    request_timeout: float = 20.0
    # Minimum pause (seconds) between two requests to the same site; up to 2 s random extra is added.
    request_delay: float = 1.0
    # Reddit official API (app of type "script", read-only). Both empty = Reddit not connected.
    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    # TrustMRR official API key (starts with tmrr_). Empty = TrustMRR not connected.
    # Max named his variable TRUST_MMR_API_KEY, so that name is accepted too.
    trustmrr_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("OPENMIND_TRUSTMRR_API_KEY", "TRUSTMRR_API_KEY", "TRUST_MMR_API_KEY"),
    )
    # Reddit asks for "<platform>:<app id>:<version> (by /u/<username>)".
    reddit_username: str = ""

    @property
    def reddit_user_agent(self) -> str:
        who = f" (by /u/{self.reddit_username})" if self.reddit_username else ""
        return f"script:openmind-discovery:0.1{who}"


def get_settings() -> Settings:
    """Return a fresh Settings instance."""
    return Settings()
