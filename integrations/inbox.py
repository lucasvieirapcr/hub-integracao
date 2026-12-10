"""Processamento da inbox de webhooks: valida, grava na raw e atualiza o último estado."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import oracledb
from pydantic import BaseModel, ValidationError

from integrations.db import RawRecord, insert_raw, send_to_dead_letter
from integrations.models import CrmCustomer, PaymentEventData, WebhookEnvelope
from integrations.runs import Run


@dataclass(frozen=True, slots=True)
class SourceRule:
    table: str
    id_field: str
    model: type[BaseModel]
    event_types: frozenset[str]


RULES = {
    "crm": SourceRule(
        "crm_customers",
        "customer_code",
        CrmCustomer,
        frozenset({"customer.created", "customer.updated"}),
    ),
    "payments": SourceRule(
        "payments",
        "payment_id",
        PaymentEventData,
        frozenset({"payment.approved", "payment.declined", "payment.refunded"}),
    ),
}


class InvalidEventError(ValueError):
    pass


def is_newer(
    occurred_at: datetime,
    event_id: str,
    current_occurred_at: datetime | None,
    current_event_id: str | None,
) -> bool:
    """Evento fora de ordem não sobrescreve estado mais novo. Empate decide pelo event_id."""
    if current_occurred_at is None or current_event_id is None:
        return True
    if occurred_at != current_occurred_at:
        return occurred_at > current_occurred_at
    return event_id > current_event_id


def parse_event(source: str, payload: str) -> tuple[WebhookEnvelope, str, dict[str, Any]]:
    rule = RULES[source]
    try:
        envelope = WebhookEnvelope.model_validate_json(payload)
        if envelope.event_type not in rule.event_types:
            raise InvalidEventError(f"tipo de evento desconhecido: {envelope.event_type}")
        rule.model.model_validate(envelope.data)
    except ValidationError as error:
        raise InvalidEventError(str(error.errors(include_url=False))) from error
    data = dict(envelope.data)
    return envelope, str(data[rule.id_field]), data


def process_pending(conn: Any, run: Run, *, limit: int = 500, max_attempts: int = 5) -> int:
    """Processa um lote de eventos pendentes. Devolve quantos foram lidos.

    FOR UPDATE SKIP LOCKED deixa rodar mais de um processador ao mesmo tempo sem pegar o
    mesmo evento duas vezes.
    """
    with conn.cursor() as cursor:
        cursor.execute(
            """
            select inbox_id, source, event_id, json_serialize(payload returning clob), attempts
              from hub_int.webhook_inbox
             where status = 'PENDING'
             order by received_at, inbox_id
             fetch first :limit rows only
               for update skip locked
            """,
            limit=limit,
        )
        rows = [(r[0], r[1], r[2], _text(r[3]), r[4]) for r in cursor.fetchall()]

    for inbox_id, source, event_id, payload, attempts in rows:
        run.rows_read += 1
        try:
            envelope, entity_id, data = parse_event(source, payload)
        except InvalidEventError as error:
            # erro de conteúdo não melhora com nova tentativa: vai direto para a dead letter
            run.rows_rejected += 1
            _fail(conn, inbox_id, source, event_id, payload, max_attempts, max_attempts, str(error))
            continue

        _execute(conn, "savepoint before_event")
        try:
            run.rows_written += insert_raw(
                conn,
                RULES[source].table,
                [
                    RawRecord(
                        source_system=f"{source}_webhook",
                        source_id=entity_id,
                        payload=data,
                        source_updated_at=envelope.occurred_at,
                    )
                ],
                run.run_id,
            )
            applied = _apply_state(conn, source, entity_id, envelope, data)
            _mark(conn, inbox_id, "PROCESSED" if applied else "STALE", attempts + 1, None)
        except oracledb.DatabaseError as error:
            _execute(conn, "rollback to savepoint before_event")
            run.rows_rejected += 1
            _fail(conn, inbox_id, source, event_id, payload, attempts + 1, max_attempts, str(error))
    conn.commit()
    return len(rows)


def reprocess_dead_letters(conn: Any, source: str | None = None) -> int:
    """Devolve à fila os webhooks da dead letter (depois de corrigir a causa)."""
    with conn.cursor() as cursor:
        cursor.execute(
            """
            update hub_int.webhook_inbox i
               set status = 'PENDING', attempts = 0, last_error = null, processed_at = null
             where status = 'DEAD'
               and (:source is null or source = :source)
            """,
            source=source,
        )
        count = int(cursor.rowcount)
        cursor.execute(
            """
            update hub_int.dead_letter
               set reprocessed_at = sys_extract_utc(systimestamp)
             where kind = 'webhook' and reprocessed_at is null
               and (:source is null or source = :source)
            """,
            source=source,
        )
    conn.commit()
    return count


def _text(value: Any) -> str:
    return str(value.read()) if hasattr(value, "read") else str(value)


def _execute(conn: Any, sql: str) -> None:
    with conn.cursor() as cursor:
        cursor.execute(sql)


def _apply_state(
    conn: Any, source: str, entity_id: str, envelope: WebhookEnvelope, data: dict[str, Any]
) -> bool:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            select last_occurred_at, last_event_id from hub_int.entity_state
             where source = :source and entity_id = :entity_id
               for update
            """,
            source=source,
            entity_id=entity_id,
        )
        current = cursor.fetchone()
        current_at = current[0].replace(tzinfo=UTC) if current else None
        current_id = current[1] if current else None
        if not is_newer(envelope.occurred_at, envelope.event_id, current_at, current_id):
            return False
        cursor.execute(
            """
            merge into hub_int.entity_state s
            using (select :source source, :entity_id entity_id from dual) n
               on (s.source = n.source and s.entity_id = n.entity_id)
             when matched then update
                  set s.last_event_id = :event_id, s.last_occurred_at = :occurred_at,
                      s.snapshot = :snapshot, s.updated_at = sys_extract_utc(systimestamp)
             when not matched then insert
                  (source, entity_id, last_event_id, last_occurred_at, snapshot)
                  values (:source, :entity_id, :event_id, :occurred_at, :snapshot)
            """,
            source=source,
            entity_id=entity_id,
            event_id=envelope.event_id,
            occurred_at=envelope.occurred_at.astimezone(UTC).replace(tzinfo=None),
            snapshot=json.dumps(data, ensure_ascii=False, sort_keys=True),
        )
    return True


def _mark(conn: Any, inbox_id: int, status: str, attempts: int, error: str | None) -> None:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            update hub_int.webhook_inbox
               set status = :status, attempts = :attempts, last_error = :error,
                   processed_at = case when :status = 'PENDING' then null
                                       else sys_extract_utc(systimestamp) end
             where inbox_id = :inbox_id
            """,
            status=status,
            attempts=attempts,
            error=error[:4000] if error else None,
            inbox_id=inbox_id,
        )


def _fail(
    conn: Any,
    inbox_id: int,
    source: str,
    event_id: str,
    payload: str,
    attempts: int,
    max_attempts: int,
    error: str,
) -> None:
    if attempts < max_attempts:
        _mark(conn, inbox_id, "PENDING", attempts, error)
        return
    _mark(conn, inbox_id, "DEAD", attempts, error)
    send_to_dead_letter(
        conn,
        source=source,
        kind="webhook",
        reference=event_id,
        error=error,
        payload=payload,
        attempts=attempts,
    )
