"""Estrutura das DAGs. Roda dentro da imagem do Airflow (make test-dags); fora dela é pulado."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("airflow")

from airflow.dag_processing.dagbag import DagBag

DAGS_DIR = Path(__file__).resolve().parents[2] / "dags"


@pytest.fixture(scope="module")
def dagbag() -> DagBag:
    return DagBag(dag_folder=str(DAGS_DIR))


def test_no_import_errors(dagbag: DagBag) -> None:
    assert dagbag.import_errors == {}
    assert set(dagbag.dag_ids) == {"hub_integracao_diaria", "hub_reprocessamento_elt"}


def test_daily_dag_order(dagbag: DagBag) -> None:
    dag = dagbag.dags["hub_integracao_diaria"]
    stg_orders = dag.get_task("stg.stg_orders")
    assert "ingestao.sync_b2b_store_orders" in stg_orders.upstream_task_ids
    fct_orders = dag.get_task("dw.dw_fct_orders")
    assert {
        "dw.dw_dim_customer",
        "dw.dw_dim_date",
        "dw.dw_dim_product",
    } <= fct_orders.upstream_task_ids
    assert dag.get_task("data_quality").upstream_task_ids >= {"dw.dw_fct_orders"}
    assert dag.catchup is False
    assert dag.max_active_runs == 1


def test_report_runs_after_quality_and_analytics(dagbag: DagBag) -> None:
    dag = dagbag.dags["hub_integracao_diaria"]
    for name in ("daily_sales", "reconciliation", "inventory_expiry"):
        assert "data_quality" in dag.get_task(f"analytics.{name}").upstream_task_ids
    assert dag.get_task("management_report").upstream_task_ids == {
        "analytics.daily_sales",
        "analytics.reconciliation",
        "analytics.inventory_expiry",
    }
    assert dag.get_task("management_report").retries == 0


def test_tasks_use_pools_and_retries(dagbag: DagBag) -> None:
    dag = dagbag.dags["hub_integracao_diaria"]
    for task in dag.tasks:
        assert task.pool in {"oracle", "apis"}
    assert dag.get_task("stg.stg_orders").retries == 2
    assert dag.get_task("data_quality").retries == 0


def test_reprocess_dag_requires_dates(dagbag: DagBag) -> None:
    dag = dagbag.dags["hub_reprocessamento_elt"]
    assert dag.schedule is None or dag.timetable.summary == "None"
    assert set(dag.params.keys()) == {"date_from", "date_to"}
    assert not any(task.task_id.startswith("ingestao") for task in dag.tasks)
