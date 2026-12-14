from __future__ import annotations

import oracledb
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AiSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    oracle_host: str = "127.0.0.1"
    oracle_port: int = 1521
    oracle_service: str = "FREEPDB1"
    ai_db_user: str = "hub_ai_ready"
    hub_db_password: SecretStr = SecretStr("")
    # Modelo ONNX carregado no banco; trocar o modelo = trocar estes dois valores.
    embedding_model: str = "ALL_MINILM_L12_V2"
    embedding_model_file: str = "all_MiniLM_L12_v2.onnx"


def connect(settings: AiSettings) -> oracledb.Connection:
    return oracledb.connect(
        user=settings.ai_db_user,
        password=settings.hub_db_password.get_secret_value(),
        dsn=f"{settings.oracle_host}:{settings.oracle_port}/{settings.oracle_service}",
    )
