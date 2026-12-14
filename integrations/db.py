"""Conexão com o Oracle e gravação na camada raw."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import oracledb

from integrations.settings import IntegrationSettings

RAW_TABLES = frozenset(
    {
        "b2b_products",
        "b2b_orders",
        "crm_customers",
        "payments",
        "supplier_prices",
        "bcb_series",
        "ibge_municipalities",
    }
)


def connect(settings: IntegrationSettings) -> Any:
    return oracledb.connect(
        user=settings.hub_db_user,
        password=settings.hub_db_password.get_secret_value(),
        dsn=settings.oracle_dsn,
    )


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def payload_hash(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class RawRecord:
    source_system: str
    source_id: str
    payload: dict[str, Any]
    source_updated_at: datetime | None = None


def insert_raw(conn: Any, table: str, records: Sequence[RawRecord], batch_id: str) -> int:
    """Grava as versões novas e ignora as que já existem. Devolve quantas entraram."""
    if table not in RAW_TABLES:
        raise ValueError(f"tabela raw desconhecida: {table}")
    if not records:
        return 0
    sql = f"""
        merge into hub_raw.{table} r
        using (select :source_id source_id, :payload_hash payload_hash from dual) s
           on (r.source_id = s.source_id and r.payload_hash = s.payload_hash)
         when not matched then insert
              (source_system, source_id, source_updated_at, payload, payload_hash, batch_id)
              values (:source_system, :source_id, :source_updated_at, :payload, :payload_hash, :batch_id)
    """  # noqa: S608 (nome da tabela validado acima)
    rows = [
        {
            "source_system": r.source_system,
            "source_id": r.source_id,
            "source_updated_at": _naive_utc(r.source_updated_at),
            "payload": canonical_json(r.payload),
            "payload_hash": payload_hash(r.payload),
            "batch_id": batch_id,
        }
        for r in records
    ]
    with conn.cursor() as cursor:
        cursor.executemany(sql, rows)
        return int(cursor.rowcount)


HUB_TABLES = (
    *(f"hub_raw.{table}" for table in sorted(RAW_TABLES)),
    "hub_int.webhook_inbox",
    "hub_int.entity_state",
    "hub_int.sync_state",
    "hub_int.file_log",
    "hub_int.file_quarantine",
    "hub_int.dead_letter",
    "hub_ops.pipeline_runs",
    "hub_ops.integration_calls",
    # ELT: fatos antes das dimensões (chaves estrangeiras)
    "hub_dw.fct_inventory_daily",
    "hub_dw.fct_payments",
    "hub_dw.fct_order_items",
    "hub_dw.fct_orders",
    "hub_dw.dim_lot",
    "hub_dw.dim_product",
    "hub_dw.dim_customer",
    "hub_dw.dim_date",
    "hub_dw.load_watermarks",
    "hub_stg.stg_municipalities",
    "hub_stg.stg_customers",
    "hub_stg.stg_products",
    "hub_stg.stg_lots",
    "hub_stg.stg_stock",
    "hub_stg.stg_orders",
    "hub_stg.stg_order_items",
    "hub_stg.stg_b2b_orders",
    "hub_stg.stg_payments",
    "hub_stg.stg_supplier_prices",
    "hub_stg.stg_rejects",
    "hub_stg.load_watermarks",
    "hub_audit.lineage",
    "hub_ops.data_quality_results",
    "hub_analytics.daily_sales_close",
    "hub_analytics.reconciliation_issues",
    "hub_analytics.inventory_expiry",
)


def reset_hub(conn: Any) -> dict[str, int]:
    """Apaga os dados do hub (raw, controle, stg, dw e execuções). Só para o ambiente local."""
    deleted: dict[str, int] = {}
    with conn.cursor() as cursor:
        for table in HUB_TABLES:
            cursor.execute(f"delete from {table}")  # noqa: S608 (lista fixa acima)
            deleted[table] = int(cursor.rowcount)
    conn.commit()
    return deleted


def send_to_dead_letter(
    conn: Any,
    *,
    source: str,
    kind: str,
    reference: str,
    error: str,
    payload: str | None = None,
    attempts: int = 1,
) -> None:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            insert into hub_int.dead_letter (source, kind, reference, payload, error, attempts)
            values (:source, :kind, :reference, :payload, :error, :attempts)
            """,
            source=source,
            kind=kind,
            reference=reference[:200],
            payload=payload,
            error=error[:4000],
            attempts=attempts,
        )


def fetch_one(conn: Any, sql: str, **params: Any) -> tuple[Any, ...] | None:
    with conn.cursor() as cursor:
        cursor.execute(sql, params)
        row: tuple[Any, ...] | None = cursor.fetchone()
        return row


def fetch_all(conn: Any, sql: str, **params: Any) -> list[tuple[Any, ...]]:
    with conn.cursor() as cursor:
        cursor.execute(sql, params)
        return list(cursor.fetchall())


def _naive_utc(value: datetime | None) -> datetime | None:
    # o Oracle guarda timestamp sem fuso; tudo no hub fica em UTC
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def chunked[T](items: Iterable[T], size: int) -> Iterable[list[T]]:
    batch: list[T] = []
    for item in items:
        batch.append(item)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch
