"""DAGs do hub: integração diária (até o relatório gerencial) e reprocessamento do ELT.

As tarefas só chamam integrations.orchestration; a lógica fica no pacote e no banco.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from airflow.sdk import Param, dag, task, task_group

from analytics import routines
from integrations import elt, orchestration

DEFAULT_ARGS: dict[str, Any] = {
    "owner": "hub",
    "retries": 2,
    "retry_delay": timedelta(minutes=1),
    "retry_exponential_backoff": True,
    "max_retry_delay": timedelta(minutes=10),
    "execution_timeout": timedelta(minutes=30),
}

# Pools criados no airflow-init: limitam quantas tarefas usam o Oracle e as APIs de uma vez.
ORACLE_POOL = "oracle"
APIS_POOL = "apis"


def _task_id(label: str) -> str:
    return label.replace(".", "_")


@task(pool=APIS_POOL)
def sync(name: str) -> dict[str, Any]:
    return orchestration.sync_target(name)


@task(pool=APIS_POOL)
def ingest_files() -> dict[str, Any]:
    return orchestration.ingest_files()


@task(pool=ORACLE_POOL)
def process_inbox() -> dict[str, Any]:
    return orchestration.process_inbox()


@task(pool=APIS_POOL)
def public_api(source: str) -> dict[str, Any]:
    return orchestration.public_api(source)


@task(pool=ORACLE_POOL)
def elt_step(
    label: str, date_from: str | None = None, date_to: str | None = None
) -> dict[str, Any]:
    return orchestration.elt_step(label, date_from or None, date_to or None)


@task(pool=ORACLE_POOL, retries=0)
def data_quality() -> dict[str, int]:
    return orchestration.quality_checks()


@task(pool=ORACLE_POOL)
def analytics_routine(name: str) -> dict[str, Any]:
    return orchestration.analytics_routine(name)


# Sem novas tentativas automáticas: um e-mail que saiu e falhou depois não pode ser
# reenviado em dobro. O envio é idempotente por dia; reenviar é decisão manual (runbook).
@task(pool=APIS_POOL, retries=0)
def management_report() -> dict[str, Any]:
    return orchestration.management_report()


def _elt(date_from: str | None = None, date_to: str | None = None) -> Any:
    """stg em paralelo; no dw, cada etapa espera só as dimensões de que depende."""

    @task_group(group_id="stg")
    def stg() -> None:
        for name in elt.STG_STEPS:
            label = f"stg.{name}"
            elt_step.override(task_id=_task_id(label))(label, date_from, date_to)

    @task_group(group_id="dw")
    def dw() -> None:
        tasks = {
            name: elt_step.override(task_id=_task_id(f"dw.{name}"))(
                f"dw.{name}", date_from, date_to
            )
            for name in elt.DW_STEPS
        }
        for name, upstream in elt.DW_UPSTREAM.items():
            for dependency in upstream:
                tasks[dependency] >> tasks[name]

    stg_group = stg()
    dw_group = dw()
    stg_group >> dw_group
    return stg_group, dw_group


@dag(
    dag_id="hub_integracao_diaria",
    description="Origens -> raw -> stg -> dw -> qualidade -> analytics -> relatório (SLA 7h)",
    schedule="0 6 * * *",
    start_date=datetime(2026, 12, 1, tzinfo=UTC),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["hub", "diaria"],
    doc_md=__doc__,
)
def hub_integracao_diaria() -> None:
    @task_group(group_id="ingestao")
    def ingestao() -> None:
        for name in orchestration.SYNC_TARGETS:
            sync.override(task_id=f"sync_{_task_id(name)}")(name)
        ingest_files()
        process_inbox()
        for source in ("bcb", "ibge"):
            public_api.override(task_id=f"public_api_{source}")(source)

    @task_group(group_id="analytics")
    def analytics() -> None:
        for name in routines.ROUTINES:
            analytics_routine.override(task_id=name)(name)

    stg_group, dw_group = _elt()
    ingestao() >> stg_group
    dw_group >> data_quality() >> analytics() >> management_report()


@dag(
    dag_id="hub_reprocessamento_elt",
    description="Refaz stg e dw de um intervalo de datas, sem mexer nas marcas d'água",
    schedule=None,
    start_date=datetime(2026, 12, 1, tzinfo=UTC),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["hub", "manual"],
    params={
        "date_from": Param(type="string", format="date", title="Primeiro dia"),
        "date_to": Param(type="string", format="date", title="Último dia"),
    },
)
def hub_reprocessamento_elt() -> None:
    _, dw_group = _elt("{{ params.date_from }}", "{{ params.date_to }}")
    dw_group >> data_quality()


hub_integracao_diaria()
hub_reprocessamento_elt()
