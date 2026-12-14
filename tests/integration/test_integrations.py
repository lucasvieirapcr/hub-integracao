"""Integrações contra os containers: idempotência, duplicados, fora de ordem e dead letter."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from integrations import api_sync, inbox
from integrations.cli import _client_for
from integrations.db import connect, fetch_one
from integrations.runs import track_run
from integrations.settings import IntegrationSettings
from integrations.supplier_files import SftpFiles, ingest_files
from source_systems.common.webhooks import build_body, signature_header

pytestmark = pytest.mark.integration

RECEIVER = "http://127.0.0.1:8004"
RAW_COUNTS = """
select (select count(*) from hub_raw.b2b_products),
       (select count(*) from hub_raw.b2b_orders),
       (select count(*) from hub_raw.crm_customers),
       (select count(*) from hub_raw.payments),
       (select count(*) from hub_raw.supplier_prices),
       (select count(*) from hub_int.file_quarantine)
  from dual
"""


@pytest.fixture(scope="module")
def settings() -> IntegrationSettings:
    return IntegrationSettings()


def _remove_test_customers(connection: Any) -> None:
    # Os webhooks de teste mandam clientes TEST-* só com parte do cadastro; se ficarem na
    # raw, a próxima carga da stg falha (legal_name obrigatório).
    with connection.cursor() as cursor:
        cursor.execute("delete from hub_raw.crm_customers where source_id like 'TEST-%'")
        cursor.execute("delete from hub_int.entity_state where entity_id like 'TEST-%'")
    connection.commit()


@pytest.fixture(scope="module")
def conn(settings: IntegrationSettings) -> Iterator[Any]:
    connection = connect(settings)
    _remove_test_customers(connection)
    yield connection
    _remove_test_customers(connection)
    connection.close()


def _run_everything(conn: Any, settings: IntegrationSettings) -> None:
    for target in api_sync.TARGETS:
        with (
            _client_for(settings, target.source) as client,
            track_run(conn, "test", target.name) as run,
        ):
            api_sync.sync_target(conn, client, target, run)
    files = SftpFiles(settings)
    try:
        with track_run(conn, "test", "files") as run:
            ingest_files(conn, files, run, lambda _: None)
    finally:
        files.close()


def test_running_twice_does_not_duplicate(conn: Any, settings: IntegrationSettings) -> None:
    _run_everything(conn, settings)
    first = fetch_one(conn, RAW_COUNTS)
    _run_everything(conn, settings)
    assert fetch_one(conn, RAW_COUNTS) == first


def _send(
    settings: IntegrationSettings, event_id: str, occurred: datetime, data: dict[str, Any]
) -> str:
    body = build_body(event_id, "customer.updated", occurred, data).encode()
    header = signature_header(
        settings.crm_webhook_secret.get_secret_value(), int(time.time()), body
    )
    response = httpx.post(
        f"{RECEIVER}/webhooks/crm", content=body, headers={"X-Signature": header}, timeout=10
    )
    response.raise_for_status()
    status: str = response.json()["status"]
    return status


def _customer(code: str, segment: str, occurred: datetime) -> dict[str, Any]:
    return {
        "customer_code": code,
        "cnpj": "11222333000181",
        "segment": segment,
        "updated_at": occurred.isoformat(),
    }


def _process(conn: Any) -> None:
    with track_run(conn, "test", "inbox") as run:
        while inbox.process_pending(conn, run):
            pass


def test_duplicate_and_out_of_order_webhooks(conn: Any, settings: IntegrationSettings) -> None:
    code = f"TEST-{uuid.uuid4().hex[:8]}"
    older = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)
    newer = older + timedelta(hours=1)
    newer_id, older_id = str(uuid.uuid4()), str(uuid.uuid4())

    # o mais novo chega primeiro, duas vezes; o mais antigo chega depois
    assert _send(settings, newer_id, newer, _customer(code, "novo", newer)) == "accepted"
    assert _send(settings, newer_id, newer, _customer(code, "novo", newer)) == "duplicate"
    assert _send(settings, older_id, older, _customer(code, "antigo", older)) == "accepted"
    _process(conn)

    statuses = dict(
        conn.cursor()
        .execute(
            "select event_id, status from hub_int.webhook_inbox where event_id in (:a, :b)",
            a=newer_id,
            b=older_id,
        )
        .fetchall()
    )
    assert statuses == {newer_id: "PROCESSED", older_id: "STALE"}
    row = fetch_one(
        conn,
        "select json_value(snapshot, '$.segment'), last_event_id from hub_int.entity_state"
        " where source = 'crm' and entity_id = :code",
        code=code,
    )
    assert row == ("novo", newer_id)
    duplicates = fetch_one(
        conn, "select duplicate_count from hub_int.webhook_inbox where event_id = :e", e=newer_id
    )
    assert duplicates == (1,)
    # os dois retratos ficam na raw, como chegaram
    versions = fetch_one(
        conn, "select count(*) from hub_raw.crm_customers where source_id = :code", code=code
    )
    assert versions == (2,)


def test_invalid_event_goes_to_dead_letter(conn: Any, settings: IntegrationSettings) -> None:
    event_id = str(uuid.uuid4())
    occurred = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)
    data = {**_customer("TEST-INVALIDO", "x", occurred), "cnpj": "sem-numero"}
    assert _send(settings, event_id, occurred, data) == "accepted"
    _process(conn)
    row = fetch_one(
        conn, "select status from hub_int.webhook_inbox where event_id = :e", e=event_id
    )
    assert row == ("DEAD",)
    letter = fetch_one(
        conn,
        "select kind, payload from hub_int.dead_letter where reference = :e",
        e=event_id,
    )
    assert letter is not None
    assert letter[0] == "webhook"
    assert json.loads(letter[1].read())["event_id"] == event_id
