"""Configuração centralizada do RFB RTC MCP Copilot."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configurações carregadas de variáveis de ambiente e arquivo `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    rfb_mode: Literal["auto", "live", "sandbox"] = Field(
        default="auto",
        alias="RFB_MODE",
        description="Modo de execução: auto (tenta live e faz fallback para sandbox), live ou sandbox.",
    )
    rfb_regime_regular_url: str = Field(
        default="http://localhost:8080/api/calculadora",
        alias="RFB_REGIME_REGULAR_URL",
        description="URL base da calculadora oficial RFB Regime Regular (CBS/IBS/IS).",
    )
    rfb_simples_nacional_url: str = Field(
        default="http://localhost:8082/api",
        alias="RFB_SIMPLES_NACIONAL_URL",
        description="URL base da calculadora oficial RFB Simples Nacional.",
    )
    rfb_danfse_url: str = Field(
        default="http://localhost:8081",
        alias="RFB_DANFSE_URL",
        description="URL base do gerador oficial RFB DANFSe PDF.",
    )
    rfb_gateway_url: str | None = Field(
        default=None,
        alias="RFB_GATEWAY_URL",
        description="URL opcional do Gateway Unificado RFB RTC (ex.: http://localhost:8000).",
    )
    rfb_timeout_seconds: float = Field(
        default=3.0,
        alias="RFB_TIMEOUT_SECONDS",
        ge=0.2,
        le=60.0,
        description="Timeout HTTP em segundos para chamadas em modo live/auto.",
    )

    gemini_api_key: str | None = Field(
        default=None,
        alias="GEMINI_API_KEY",
        description="Chave opcional Google Gemini para modo conversacional com function-calling.",
    )
    gemini_model: str = Field(
        default="gemini-2.5-flash",
        alias="GEMINI_MODEL",
        description="Modelo Gemini padrão para function-calling.",
    )
    openai_api_key: str | None = Field(
        default=None,
        alias="OPENAI_API_KEY",
        description="Chave opcional OpenAI para modo conversacional com function-calling.",
    )
    openai_model: str = Field(
        default="gpt-4o-mini",
        alias="OPENAI_MODEL",
        description="Modelo OpenAI padrão para function-calling.",
    )

    copilot_host: str = Field(default="0.0.0.0", alias="COPILOT_HOST")
    copilot_port: int = Field(default=8010, alias="COPILOT_PORT")
    mcp_transport: Literal["stdio", "streamable-http", "sse"] = Field(
        default="stdio",
        alias="MCP_TRANSPORT",
    )
    mcp_host: str = Field(default="0.0.0.0", alias="MCP_HOST")
    mcp_port: int = Field(default=8011, alias="MCP_PORT")

    @field_validator("rfb_mode", mode="before")
    @classmethod
    def _normalize_rfb_mode(cls, value: str) -> str:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator(
        "rfb_gateway_url",
        "gemini_api_key",
        "openai_api_key",
        mode="before",
    )
    @classmethod
    def _empty_str_to_none(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value

    @field_validator(
        "rfb_regime_regular_url",
        "rfb_simples_nacional_url",
        "rfb_danfse_url",
        "rfb_gateway_url",
        mode="after",
    )
    @classmethod
    def _strip_trailing_slash(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            return value.rstrip("/")
        return value

    @property
    def active_llm_provider(self) -> Literal["gemini", "openai", "deterministic"]:
        """Retorna o provedor de IA ativo conforme as chaves configuradas."""
        if self.gemini_api_key:
            return "gemini"
        if self.openai_api_key:
            return "openai"
        return "deterministic"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Retorna a instância cacheada de Settings."""
    return Settings()


def reload_settings() -> Settings:
    """Limpa o cache e recarrega as configurações a partir do ambiente atual."""
    get_settings.cache_clear()
    return get_settings()
