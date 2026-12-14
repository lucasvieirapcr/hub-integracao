"""Conexão do benchmark (esquema hub_bench). Lê o .env."""

from __future__ import annotations

from typing import Any

import oracledb
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class BenchSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    oracle_host: str = "localhost"
    oracle_port: int = 1521
    oracle_service: str = "FREEPDB1"
    hub_db_password: SecretStr = SecretStr("")

    @property
    def oracle_dsn(self) -> str:
        return f"{self.oracle_host}:{self.oracle_port}/{self.oracle_service}"


def connect(settings: BenchSettings) -> Any:
    return oracledb.connect(
        user="hub_bench",
        password=settings.hub_db_password.get_secret_value(),
        dsn=settings.oracle_dsn,
    )
