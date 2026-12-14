"""Busca por similaridade nas descrições de produtos (VECTOR + modelo ONNX no banco)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import oracledb

from ai_ready.settings import AiSettings


@dataclass(frozen=True, slots=True)
class Match:
    product_code: str
    description: str
    category: str
    similarity: float


def model_loaded(conn: Any, model: str) -> bool:
    with conn.cursor() as cursor:
        cursor.execute(
            "select count(*) from user_mining_models where model_name = :m", m=model.upper()
        )
        (count,) = cursor.fetchone()
    return bool(count)


def load_model(conn: Any, settings: AiSettings, *, force: bool = False) -> bool:
    """Carrega o ONNX da pasta HUB_MODELS. Devolve False se o modelo já estava carregado."""
    if model_loaded(conn, settings.embedding_model) and not force:
        return False
    with conn.cursor() as cursor:
        if force:
            cursor.callproc(
                "dbms_vector.drop_onnx_model",
                keyword_parameters={"model_name": settings.embedding_model, "force": True},
            )
        cursor.callproc(
            "dbms_vector.load_onnx_model",
            keyword_parameters={
                "directory": "HUB_MODELS",
                "file_name": settings.embedding_model_file,
                "model_name": settings.embedding_model,
            },
        )
    return True


def refresh_embeddings(conn: Any, model: str) -> tuple[int, int]:
    with conn.cursor() as cursor:
        written = cursor.var(oracledb.NUMBER)
        deleted = cursor.var(oracledb.NUMBER)
        cursor.callproc("hub_ai_ready.pkg_ai_search.refresh_embeddings", [model, written, deleted])
    return int(written.getvalue()), int(deleted.getvalue())


def similar_products(conn: Any, text: str, model: str, top: int = 5) -> list[Match]:
    with conn.cursor() as cursor:
        result = cursor.callfunc(
            "hub_ai_ready.pkg_ai_search.similar_products",
            oracledb.DB_TYPE_CURSOR,
            [text, model, top],
        )
        return [Match(code, desc, cat, float(sim)) for code, desc, cat, sim in result]
