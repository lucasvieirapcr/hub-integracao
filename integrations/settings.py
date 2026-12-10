"""Configuração das integrações. Fora do container lê o .env; dentro, as variáveis do compose."""

from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class IntegrationSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    oracle_host: str = "127.0.0.1"
    oracle_port: int = 1521
    oracle_service: str = "FREEPDB1"
    hub_db_user: str = "hub_int"
    hub_db_password: SecretStr = SecretStr("")

    b2b_base_url: str = "http://127.0.0.1:8001"
    b2b_api_token: SecretStr = SecretStr("")
    b2b_rate_limit_per_minute: int = 120
    crm_base_url: str = "http://127.0.0.1:8002"
    crm_api_token: SecretStr = SecretStr("")
    crm_rate_limit_per_minute: int = 60
    payments_base_url: str = "http://127.0.0.1:8003"
    payments_api_token: SecretStr = SecretStr("")
    payments_rate_limit_per_minute: int = 60

    crm_webhook_secret: SecretStr = SecretStr("")
    payments_webhook_secret: SecretStr = SecretStr("")
    webhook_tolerance_seconds: int = 300
    inbox_max_attempts: int = 5

    sftp_host: str = "127.0.0.1"
    sftp_port: int = 2222
    sftp_user: str = "fornecedor"
    sftp_password: SecretStr = SecretStr("")

    page_size: int = 500
    http_max_attempts: int = 6
    public_api_cache_dir: Path = Path("data/cache")
    bcb_series: str = "1,432,433"
    bcb_days: int = 400

    @property
    def oracle_dsn(self) -> str:
        return f"{self.oracle_host}:{self.oracle_port}/{self.oracle_service}"

    @property
    def bcb_series_codes(self) -> list[int]:
        return [int(code) for code in self.bcb_series.split(",") if code.strip()]
