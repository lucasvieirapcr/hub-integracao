"""Tarefas que o Airflow chama, uma por etapa.

Não importa nada do Airflow: dá para testar e rodar fora dele. Cada tarefa abre a própria
conexão, registra a execução em hub_ops.pipeline_runs e devolve um resumo (vai para o XCom).
Falhas sobem como exceção, para o Airflow aplicar as novas tentativas.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

from analytics import delivery, routines
from integrations import api_sync, elt, inbox, public_apis, supplier_files
from integrations.db import connect
from integrations.http import ApiClient
from integrations.runs import Run, recording_calls, track_run
from integrations.settings import IntegrationSettings

PIPELINE = "integrations"
SYNC_TARGETS = tuple(target.name for target in api_sync.TARGETS)


class DataQualityError(RuntimeError):
    """Uma regra crítica de qualidade reprovou."""


@contextmanager
def _connection(settings: IntegrationSettings | None) -> Iterator[tuple[Any, IntegrationSettings]]:
    settings = settings or IntegrationSettings()
    conn = connect(settings)
    try:
        yield conn, settings
    finally:
        conn.close()


def _summary(run: Run) -> dict[str, Any]:
    return {
        "run_id": run.run_id,
        "step": run.step,
        "read": run.rows_read,
        "written": run.rows_written,
        "rejected": run.rows_rejected,
    }


def _parse_date(value: str | date | None) -> date | None:
    if value is None or value == "":
        return None
    return value if isinstance(value, date) else date.fromisoformat(value)


def sync_target(name: str, settings: IntegrationSettings | None = None) -> dict[str, Any]:
    target = next(t for t in api_sync.TARGETS if t.name == name)
    with (
        _connection(settings) as (conn, cfg),
        api_sync.client_for(cfg, target.source) as client,
        track_run(conn, PIPELINE, f"sync.{target.name}") as run,
        recording_calls(conn, run, target.source, client),
    ):
        api_sync.sync_target(conn, client, target, run, page_size=cfg.page_size)
    return _summary(run)


def ingest_files(settings: IntegrationSettings | None = None) -> dict[str, Any]:
    with _connection(settings) as (conn, cfg):
        files = supplier_files.SftpFiles(cfg)
        try:
            with track_run(conn, PIPELINE, "ingest_files") as run:
                supplier_files.ingest_files(conn, files, run, print)
        finally:
            files.close()
    return _summary(run)


def process_inbox(settings: IntegrationSettings | None = None) -> dict[str, Any]:
    with _connection(settings) as (conn, cfg), track_run(conn, PIPELINE, "process_inbox") as run:
        while inbox.process_pending(conn, run, max_attempts=cfg.inbox_max_attempts):
            pass
    return _summary(run)


def public_api(source: str, settings: IntegrationSettings | None = None) -> dict[str, Any]:
    base_url = {"bcb": public_apis.BCB_BASE_URL, "ibge": public_apis.IBGE_BASE_URL}[source]
    with (
        _connection(settings) as (conn, cfg),
        ApiClient(base_url, per_minute=public_apis.PUBLIC_PER_MINUTE) as client,
        track_run(conn, PIPELINE, f"public_apis.{source}") as run,
        recording_calls(conn, run, source, client),
    ):
        cache = public_apis.FileCache(cfg.public_api_cache_dir)
        if source == "bcb":
            public_apis.load_bcb_series(
                conn, client, cache, run, cfg.bcb_series_codes, cfg.bcb_days, date.today()
            )
        else:
            public_apis.load_ibge_municipalities(conn, client, cache, run)
    return _summary(run)


def elt_step(
    label: str,
    date_from: str | date | None = None,
    date_to: str | date | None = None,
    settings: IntegrationSettings | None = None,
) -> dict[str, Any]:
    if label not in {step.label for step in elt.STEPS}:
        raise ValueError(f"etapa desconhecida: {label}")
    with _connection(settings) as (conn, _):
        runs = elt.run_elt(
            conn, _parse_date(date_from), _parse_date(date_to), only=(label,), report=print
        )
    return _summary(runs[0])


def quality_checks(settings: IntegrationSettings | None = None) -> dict[str, int]:
    with _connection(settings) as (conn, _):
        result = elt.run_quality_checks(conn, report=print)
    if result.failed_critical:
        raise DataQualityError(f"{result.failed_critical} regra(s) crítica(s) reprovada(s)")
    return {"failed_critical": 0, "failed_warning": result.failed_warning}


def analytics_routine(
    name: str, date_to: str | date | None = None, settings: IntegrationSettings | None = None
) -> dict[str, Any]:
    with _connection(settings) as (conn, _):
        runs = routines.run_analytics(conn, None, _parse_date(date_to), only=(name,), report=print)
    return _summary(runs[0])


def management_report(
    report_date: str | date | None = None, settings: IntegrationSettings | None = None
) -> dict[str, Any]:
    with _connection(settings) as (conn, cfg):
        result = delivery.deliver_report(conn, cfg, _parse_date(report_date))
    return {
        "report_date": result.report_date.isoformat(),
        "skipped": result.skipped,
        "channels": list(result.channels),
        "sla_met": result.sla_met,
    }
