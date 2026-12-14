"""Benchmark no perfil test: todas as versões terminam com o mesmo conteúdo no dw."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from benchmark.data import generate
from benchmark.runner import Benchmark
from benchmark.settings import BenchSettings, connect
from simulator.settings import SimulatorConfig

pytestmark = pytest.mark.integration

# acima disso a origem é a do benchmark de verdade, que leva tempo para gerar
MAX_LINES_TO_REPLACE = 50_000


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    connection = connect(BenchSettings())
    with connection.cursor() as cur:
        cur.execute("select count(*) from src_order_items")
        lines = cur.fetchone()[0]
    if lines > MAX_LINES_TO_REPLACE:
        connection.close()
        pytest.skip("hub_bench tem a origem do benchmark completo; não apago")
    yield connection
    connection.close()


def test_all_versions_reach_the_same_result(conn: Any, test_config: SimulatorConfig) -> None:
    data = generate(conn, test_config, progress=lambda _: None)
    assert data.day_new_orders > 0
    assert data.day_invoiced_orders > 0

    # Benchmark.run levanta AssertionError se alguma versão divergir do esperado
    results = Benchmark(conn, repetitions=1, v0_limit=600, progress=lambda _: None).run(
        data.measured_day.replace(day=1)
    )
    versions = {m.version: m for m in results}
    assert set(versions) == {"V0", "V1", "V2", "V3", "V4", "V4b", "M1", "M2", "Q1", "Q2"}
    assert not versions["V0"].estimated
    # V3 e V4 leem o mesmo conjunto (o dia da marca d'água inteiro); muda só o caminho
    assert versions["V3"].rows_read == versions["V4"].rows_read
    # o ORA_ROWSCN pega ao menos os pedidos do dia (pode reler vizinhos do mesmo bloco)
    assert versions["V4b"].rows_read is not None
    assert versions["V4b"].rows_read >= data.day_new_orders + data.day_invoiced_orders
