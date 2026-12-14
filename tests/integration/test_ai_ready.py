"""Camada ai_ready contra o Oracle: comentários, linhagem, acesso e busca por vetores."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import oracledb
import pytest

from ai_ready import dictionary, lineage, search
from ai_ready.settings import AiSettings
from ai_ready.settings import connect as ai_connect
from analytics import routines
from integrations import elt
from integrations.db import connect
from integrations.settings import IntegrationSettings

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings() -> AiSettings:
    return AiSettings()


@pytest.fixture(scope="module")
def conn(settings: AiSettings) -> Iterator[Any]:
    # os testes de integração rodam em ordem alfabética: carrega dw e fechamento antes
    hub = connect(IntegrationSettings())
    try:
        elt.run_elt(hub, report=lambda _: None)
        routines.run_analytics(hub, only=("daily_sales",))
    finally:
        hub.close()
    connection = ai_connect(settings)
    yield connection
    connection.close()


def test_every_table_and_column_has_a_comment(conn: Any) -> None:
    tables = dictionary.load_catalog(conn)
    names = {(t.schema, t.name) for t in tables}
    assert ("HUB_AI_READY", "V_ORDER_LINEAGE") in names
    assert ("HUB_DW", "FCT_ORDERS") in names
    assert dictionary.missing_comments(tables) == []


def test_ai_layer_does_not_expose_contact_data(conn: Any) -> None:
    tables = dictionary.load_catalog(conn, ("HUB_AI_READY",))
    columns = {c.name for t in tables for c in t.columns}
    assert columns.isdisjoint({"EMAIL", "PHONE", "CONTACT_NAME", "LEGAL_NAME"})


def test_lineage_of_a_reported_number_reaches_the_source(conn: Any) -> None:
    with conn.cursor() as cursor:
        cursor.execute(
            "select sales_date, channel from hub_ai_ready.v_daily_sales"
            " group by sales_date, channel order by sum(orders_count) desc fetch first 1 row only"
        )
        day, channel = cursor.fetchone()
    report = lineage.trace_daily_sales(conn, day.date(), channel)
    assert report.orders > 0
    assert report.matches, (report.reported_amount, report.recomputed_amount)
    layers = {s.layer for s in report.steps}
    assert layers == {"dw", "stg", "origem"}
    assert sum(s.orders for s in report.steps if s.layer == "dw") == report.orders


def test_reader_sees_the_views_but_not_the_dw(settings: AiSettings) -> None:
    reader = ai_connect(settings.model_copy(update={"ai_db_user": "hub_ai_reader"}))
    try:
        with reader.cursor() as cursor:
            cursor.execute("select count(*) from hub_ai_ready.v_products")
            assert cursor.fetchone()[0] > 0
            with pytest.raises(oracledb.DatabaseError, match="ORA-00942"):
                cursor.execute("select count(*) from hub_dw.dim_customer")
    finally:
        reader.close()


def test_embeddings_are_idempotent_and_the_product_finds_itself_first(
    conn: Any, settings: AiSettings
) -> None:
    if not search.model_loaded(conn, settings.embedding_model):
        pytest.skip("modelo de embeddings não carregado (make ai-model-download ai-model)")
    search.refresh_embeddings(conn, settings.embedding_model)
    assert search.refresh_embeddings(conn, settings.embedding_model) == (0, 0)

    with conn.cursor() as cursor:
        cursor.execute(
            "select description from hub_ai_ready.v_products"
            " order by product_code fetch first 1 row only"
        )
        (description,) = cursor.fetchone()
    matches = search.similar_products(conn, description, settings.embedding_model, top=3)
    assert matches[0].description == description
    # o vetor do produto também tem o glossário da categoria, então não chega a 1
    assert matches[0].similarity > 0.85
    assert [m.similarity for m in matches] == sorted((m.similarity for m in matches), reverse=True)
