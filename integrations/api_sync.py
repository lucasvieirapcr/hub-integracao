"""Carga incremental das APIs (loja B2B, CRM e pagamentos) para a camada raw."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ValidationError

from integrations.db import RawRecord, fetch_one, insert_raw, send_to_dead_letter
from integrations.http import ApiClient, HttpError, RetryableHttpError
from integrations.models import B2bOrder, B2bProduct, CrmCustomer, Payment
from integrations.runs import Run
from integrations.settings import IntegrationSettings

# Releitura de segurança: registros gravados na origem no mesmo segundo da última leitura.
WATERMARK_OVERLAP = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class SyncTarget:
    source: str
    entity: str
    path: str
    id_field: str
    table: str
    model: type[BaseModel]

    @property
    def name(self) -> str:
        return f"{self.source}.{self.entity}"


TARGETS = (
    SyncTarget("b2b_store", "products", "/v1/products", "product_code", "b2b_products", B2bProduct),
    SyncTarget("b2b_store", "orders", "/v1/orders", "order_id", "b2b_orders", B2bOrder),
    SyncTarget("crm", "customers", "/v1/customers", "customer_code", "crm_customers", CrmCustomer),
    SyncTarget("payments", "payments", "/v1/payments", "payment_id", "payments", Payment),
)


def client_for(settings: IntegrationSettings, source: str) -> ApiClient:
    base_url, token, per_minute = {
        "b2b_store": (
            settings.b2b_base_url,
            settings.b2b_api_token,
            settings.b2b_rate_limit_per_minute,
        ),
        "crm": (settings.crm_base_url, settings.crm_api_token, settings.crm_rate_limit_per_minute),
        "payments": (
            settings.payments_base_url,
            settings.payments_api_token,
            settings.payments_rate_limit_per_minute,
        ),
    }[source]
    # fica um pouco abaixo do limite da origem para sobrar folga
    return ApiClient(
        base_url,
        token=token.get_secret_value(),
        per_minute=max(1, int(per_minute * 0.9)),
        max_attempts=settings.http_max_attempts,
    )


def read_watermark(conn: Any, target: SyncTarget) -> datetime | None:
    row = fetch_one(
        conn,
        "select watermark from hub_int.sync_state where source = :source and entity = :entity",
        source=target.source,
        entity=target.entity,
    )
    if row is None or row[0] is None:
        return None
    value: datetime = row[0]
    return value.replace(tzinfo=UTC)


def save_watermark(conn: Any, target: SyncTarget, watermark: datetime, run_id: str) -> None:
    # nunca anda para trás: um backfill de período antigo não estraga a marca
    with conn.cursor() as cursor:
        cursor.execute(
            """
            merge into hub_int.sync_state s
            using (select :source source, :entity entity from dual) n
               on (s.source = n.source and s.entity = n.entity)
             when matched then update
                  set s.watermark = greatest(nvl(s.watermark, :watermark), :watermark),
                      s.last_run_id = :run_id, s.updated_at = sys_extract_utc(systimestamp)
             when not matched then insert (source, entity, watermark, last_run_id)
                  values (:source, :entity, :watermark, :run_id)
            """,
            source=target.source,
            entity=target.entity,
            watermark=watermark.astimezone(UTC).replace(tzinfo=None),
            run_id=run_id,
        )


def sync_target(
    conn: Any,
    client: ApiClient,
    target: SyncTarget,
    run: Run,
    *,
    since: datetime | None = None,
    page_size: int = 500,
) -> None:
    """Lê as páginas desde a marca d'água (ou `since`, para backfill) e grava cada página."""
    if since is None:
        watermark = read_watermark(conn, target)
        since = watermark - WATERMARK_OVERLAP if watermark else None
    params = {"updated_since": since.isoformat()} if since else {}

    newest: datetime | None = None
    page_cursor: str | None = None
    try:
        for records, cursor_used in client.iter_pages(target.path, params, page_size):
            page_cursor = cursor_used
            valid: list[RawRecord] = []
            for record in records:
                run.rows_read += 1
                try:
                    parsed = target.model.model_validate(record)
                except ValidationError as error:
                    run.rows_rejected += 1
                    send_to_dead_letter(
                        conn,
                        source=target.source,
                        kind="api",
                        reference=f"{target.path}#{record.get(target.id_field, '?')}",
                        error=f"registro inválido: {error.errors(include_url=False)}",
                        payload=str(record),
                    )
                    continue
                updated_at: datetime = getattr(parsed, "updated_at")  # noqa: B009
                newest = max(newest, updated_at) if newest else updated_at
                valid.append(
                    RawRecord(
                        source_system=f"{target.source}_api",
                        source_id=str(record[target.id_field]),
                        payload=record,
                        source_updated_at=updated_at,
                    )
                )
            run.rows_written += insert_raw(conn, target.table, valid, run.run_id)
            conn.commit()
    except (RetryableHttpError, HttpError) as error:
        # a marca d'água não anda: a próxima execução relê a partir do mesmo ponto
        conn.rollback()
        send_to_dead_letter(
            conn,
            source=target.source,
            kind="api",
            reference=f"{target.path}?cursor={page_cursor or ''}",
            error=str(error),
            attempts=client.max_attempts,
        )
        conn.commit()
        raise

    if newest is not None:
        save_watermark(conn, target, newest, run.run_id)
    conn.commit()
