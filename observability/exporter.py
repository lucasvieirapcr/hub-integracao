"""Exporter do Prometheus que lê as tabelas de operação do hub no Oracle.

A cada coleta (padrão: 30 s) roda consultas curtas sobre hub_ops, hub_int, hub_analytics e
hub_audit e devolve tudo como gauges. O Oracle continua sendo a fonte da verdade; o
Prometheus guarda a série no tempo e dispara os alertas (ver docs/adr/0022).

python -m observability.exporter   # http://localhost:9500/metrics
"""

from __future__ import annotations

import contextlib
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, date, datetime
from datetime import time as day_time
from typing import Any
from zoneinfo import ZoneInfo

import oracledb
from prometheus_client import start_http_server
from prometheus_client.core import REGISTRY, GaugeMetricFamily, Metric
from prometheus_client.registry import Collector
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

Query = Callable[[str, dict[str, Any]], list[tuple[Any, ...]]]

PREFIX = "hub_"


class MonitorSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    oracle_host: str = "127.0.0.1"
    oracle_port: int = 1521
    oracle_service: str = "FREEPDB1"
    monitor_db_user: str = "hub_monitor"
    hub_db_password: SecretStr = SecretStr("")
    exporter_port: int = 9500
    report_deadline_hour: int = 7
    report_timezone: str = "America/Sao_Paulo"


def epoch(value: datetime | None) -> float:
    """Timestamps do banco são UTC sem fuso."""
    if value is None:
        return 0.0
    return value.replace(tzinfo=UTC).timestamp()


def gauge(name: str, doc: str, labels: Iterable[str] = ()) -> GaugeMetricFamily:
    return GaugeMetricFamily(PREFIX + name, doc, labels=list(labels))


# ---------------------------------------------------------------------- grupos de métricas


def pipeline_metrics(query: Query) -> Iterator[Metric]:
    last_failed = gauge(
        "pipeline_last_run_failed", "1 se a última execução da etapa falhou.", ["pipeline", "step"]
    )
    last_end = gauge(
        "pipeline_last_run_timestamp_seconds",
        "Fim da última execução da etapa.",
        ["pipeline", "step"],
    )
    duration = gauge(
        "pipeline_last_duration_seconds",
        "Duração da última execução da etapa.",
        ["pipeline", "step"],
    )
    rows = gauge("pipeline_last_rows", "Linhas da última execução.", ["pipeline", "step", "kind"])
    for pipeline, step, status, finished, seconds, read, written, rejected in query(
        """
        select pipeline, step, status, finished_at,
               extract(day from (finished_at - started_at)) * 86400
               + extract(hour from (finished_at - started_at)) * 3600
               + extract(minute from (finished_at - started_at)) * 60
               + extract(second from (finished_at - started_at)),
               rows_read, rows_written, rows_rejected
          from (select r.*, row_number() over (partition by pipeline, step
                                               order by started_at desc) rn
                  from hub_ops.pipeline_runs r
                 where status <> 'RUNNING'
                   and started_at > sys_extract_utc(systimestamp) - interval '30' day)
         where rn = 1
        """,
        {},
    ):
        labels = [pipeline, step]
        last_failed.add_metric(labels, 1.0 if status == "FAILED" else 0.0)
        last_end.add_metric(labels, epoch(finished))
        duration.add_metric(labels, float(seconds or 0))
        for kind, value in (("read", read), ("written", written), ("rejected", rejected)):
            rows.add_metric([*labels, kind], float(value or 0))
    yield from (last_failed, last_end, duration, rows)

    runs = gauge(
        "pipeline_runs_24h", "Execuções nas últimas 24 horas por status.", ["pipeline", "status"]
    )
    for pipeline, status, total in query(
        """
        select pipeline, status, count(*) from hub_ops.pipeline_runs
         where started_at > sys_extract_utc(systimestamp) - interval '1' day
         group by pipeline, status
        """,
        {},
    ):
        runs.add_metric([pipeline, status], float(total))
    yield runs


def integration_metrics(query: Query) -> Iterator[Metric]:
    calls = gauge(
        "integration_calls_24h",
        "Chamadas HTTP nas últimas 24 horas por origem e código.",
        ["source", "status_code"],
    )
    avg = gauge(
        "integration_latency_avg_ms_24h",
        "Latência média das chamadas nas últimas 24 horas.",
        ["source"],
    )
    worst = gauge(
        "integration_latency_max_ms_24h", "Maior latência nas últimas 24 horas.", ["source"]
    )
    totals: dict[str, list[float]] = {}
    for source, status_code, total, total_ms, max_ms in query(
        """
        select source, status_code, sum(calls), sum(total_ms), max(max_ms)
          from hub_ops.integration_calls
         where recorded_at > sys_extract_utc(systimestamp) - interval '1' day
         group by source, status_code
        """,
        {},
    ):
        calls.add_metric([source, str(status_code)], float(total))
        entry = totals.setdefault(source, [0.0, 0.0, 0.0])
        entry[0] += float(total)
        entry[1] += float(total_ms)
        entry[2] = max(entry[2], float(max_ms))
    for source, (total, total_ms, max_ms) in totals.items():
        avg.add_metric([source], total_ms / total if total else 0.0)
        worst.add_metric([source], max_ms)
    yield from (calls, avg, worst)


def webhook_metrics(query: Query) -> Iterator[Metric]:
    inbox = gauge("webhook_inbox", "Eventos na inbox por status.", ["source", "status"])
    for source, status, total in query(
        "select source, status, count(*) from hub_int.webhook_inbox group by source, status", {}
    ):
        inbox.add_metric([source, status], float(total))
    yield inbox

    received = gauge("webhook_received_24h", "Webhooks recebidos nas últimas 24 horas.", ["source"])
    duplicates = gauge(
        "webhook_duplicates_ignored", "Reenvios do mesmo evento ignorados (total).", ["source"]
    )
    for source, recent, dup in query(
        """
        select source,
               count(case when received_at > sys_extract_utc(systimestamp) - interval '1' day then 1 end),
               sum(duplicate_count)
          from hub_int.webhook_inbox group by source
        """,
        {},
    ):
        received.add_metric([source], float(recent))
        duplicates.add_metric([source], float(dup or 0))
    yield from (received, duplicates)

    dead = gauge(
        "dead_letter_open", "Itens na dead letter ainda não reprocessados.", ["source", "kind"]
    )
    for source, kind, total in query(
        """
        select source, kind, count(*) from hub_int.dead_letter
         where reprocessed_at is null group by source, kind
        """,
        {},
    ):
        dead.add_metric([source, kind], float(total))
    yield dead


def file_metrics(query: Query) -> Iterator[Metric]:
    last = gauge(
        "supplier_file_last_loaded_timestamp_seconds",
        "Quando o último arquivo do fornecedor foi carregado.",
    )
    rejected = gauge(
        "supplier_files_rejected_24h", "Arquivos rejeitados inteiros nas últimas 24 horas."
    )
    rows = query(
        """
        select max(case when status = 'LOADED' then loaded_at end),
               count(case when status = 'REJECTED'
                           and loaded_at > sys_extract_utc(systimestamp) - interval '1' day then 1 end)
          from hub_int.file_log
        """,
        {},
    )
    loaded_at, rejected_count = rows[0] if rows else (None, 0)
    last.add_metric([], epoch(loaded_at))
    rejected.add_metric([], float(rejected_count or 0))
    yield from (last, rejected)

    quarantine = gauge(
        "file_quarantine_lines_24h",
        "Linhas em quarentena nas últimas 24 horas por motivo.",
        ["reason"],
    )
    for reason, total in query(
        """
        select reason, count(*) from hub_int.file_quarantine
         where created_at > sys_extract_utc(systimestamp) - interval '1' day group by reason
        """,
        {},
    ):
        quarantine.add_metric([reason], float(total))
    yield quarantine


def quality_metrics(query: Query) -> Iterator[Metric]:
    failed = gauge(
        "dq_rule_failed", "1 se a regra reprovou na última verificação.", ["rule", "severity"]
    )
    observed = gauge("dq_rule_observed_value", "Valor observado na última verificação.", ["rule"])
    for rule, severity, status, value in query(
        """
        select rule_name, severity, status, observed_value from hub_ops.data_quality_results
         where run_id = (select max(run_id) keep (dense_rank last order by checked_at)
                           from hub_ops.data_quality_results)
        """,
        {},
    ):
        failed.add_metric([rule, severity], 1.0 if status == "FAIL" else 0.0)
        observed.add_metric([rule], float(value))
    yield from (failed, observed)

    errors = gauge(
        "plsql_errors_24h",
        "Erros gravados pelos packages em audit.error_log (24 horas).",
        ["package"],
    )
    for package, total in query(
        """
        select package_name, count(*) from hub_audit.error_log
         where logged_at > sys_extract_utc(systimestamp) - interval '1' day group by package_name
        """,
        {},
    ):
        errors.add_metric([package], float(total))
    yield errors


def analytics_metrics(query: Query) -> Iterator[Metric]:
    issues = gauge(
        "reconciliation_open", "Divergências da conciliação em aberto.", ["issue_type", "severity"]
    )
    for issue_type, severity, total in query(
        """
        select issue_type, severity, count(*) from hub_analytics.reconciliation_issues
         where resolved_at is null group by issue_type, severity
        """,
        {},
    ):
        issues.add_metric([issue_type, severity], float(total))
    yield issues

    expiry = gauge(
        "inventory_expiry_value",
        "Valor em estoque por faixa de validade (última foto).",
        ["bucket"],
    )
    for bucket, value in query(
        """
        select expiry_bucket, sum(stock_value) from hub_analytics.inventory_expiry
         where snapshot_date = (select max(snapshot_date) from hub_analytics.inventory_expiry)
         group by expiry_bucket
        """,
        {},
    ):
        expiry.add_metric([bucket], float(value or 0))
    yield expiry


def report_metrics(query: Query, settings: MonitorSettings, now: datetime) -> Iterator[Metric]:
    """SLA do relatório do dia: perdido se o prazo passou e ele não saiu (ou saiu atrasado)."""
    zone = ZoneInfo(settings.report_timezone)
    today: date = now.astimezone(zone).date()
    deadline = datetime.combine(today, day_time(settings.report_deadline_hour), tzinfo=zone)
    rows = query(
        """
        select status, sent_at, sla_met from hub_ops.report_deliveries
         where report_name = 'relatorio_gerencial' and report_date = :day
        """,
        {"day": today},
    )
    status, sent_at, sla_met = rows[0] if rows else (None, None, None)
    sent = status == "SENT"
    missed = (sent and sla_met == "N") or (not sent and now >= deadline)

    sent_gauge = gauge("report_sent_today", "1 se o relatório gerencial de hoje já saiu.")
    sent_gauge.add_metric([], 1.0 if sent else 0.0)
    missed_gauge = gauge("report_sla_missed_today", "1 se o prazo de hoje foi perdido.")
    missed_gauge.add_metric([], 1.0 if missed else 0.0)
    deadline_gauge = gauge("report_deadline_timestamp_seconds", "Prazo do relatório de hoje.")
    deadline_gauge.add_metric([], deadline.timestamp())
    sent_at_gauge = gauge(
        "report_sent_timestamp_seconds", "Quando o relatório de hoje saiu (0 = não saiu)."
    )
    sent_at_gauge.add_metric([], epoch(sent_at) if sent else 0.0)
    yield from (sent_gauge, missed_gauge, deadline_gauge, sent_at_gauge)

    ratio = gauge(
        "report_sla_met_ratio_30d", "Fração dos últimos 30 dias com o relatório no prazo."
    )
    rows = query(
        """
        select count(case when sla_met = 'Y' then 1 end), count(*)
          from hub_ops.report_deliveries
         where report_name = 'relatorio_gerencial' and report_date > :day - 30
           and report_date <= :day
        """,
        {"day": today},
    )
    met, total = rows[0] if rows else (0, 0)
    ratio.add_metric([], float(met) / float(total) if total else 1.0)
    yield ratio


# ---------------------------------------------------------------------- coletor


GROUPS: tuple[Callable[[Query], Iterator[Metric]], ...] = (
    pipeline_metrics,
    integration_metrics,
    webhook_metrics,
    file_metrics,
    quality_metrics,
    analytics_metrics,
)


class HubCollector(Collector):
    """Uma conexão reaproveitada entre coletas; refeita se cair."""

    def __init__(
        self,
        settings: MonitorSettings,
        connect: Callable[[], Any] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.settings = settings
        self._connect = connect or self._default_connect
        self._now = now
        self._conn: Any = None

    def _default_connect(self) -> Any:
        return oracledb.connect(
            user=self.settings.monitor_db_user,
            password=self.settings.hub_db_password.get_secret_value(),
            dsn=f"{self.settings.oracle_host}:{self.settings.oracle_port}/{self.settings.oracle_service}",
        )

    def _query(self, sql: str, binds: dict[str, Any]) -> list[tuple[Any, ...]]:
        if self._conn is None:
            self._conn = self._connect()
        with self._conn.cursor() as cursor:
            cursor.execute(sql, binds)
            return list(cursor.fetchall())

    def collect(self) -> Iterator[Metric]:
        started = time.perf_counter()
        up = gauge("exporter_db_up", "1 se o exporter conseguiu ler o Oracle nesta coleta.")
        try:
            metrics = [m for group in GROUPS for m in group(self._query)]
            metrics += list(report_metrics(self._query, self.settings, self._now()))
        except Exception as error:
            print(f"falha ao ler o Oracle: {error}", file=sys.stderr)
            self._close()
            up.add_metric([], 0.0)
            yield up
            return
        up.add_metric([], 1.0)
        yield up
        yield from metrics
        took = gauge("exporter_scrape_seconds", "Tempo das consultas desta coleta.")
        took.add_metric([], time.perf_counter() - started)
        yield took

    def _close(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(Exception):  # a conexão já estava quebrada
                self._conn.close()
        self._conn = None


def main() -> int:
    settings = MonitorSettings()
    REGISTRY.register(HubCollector(settings))
    start_http_server(settings.exporter_port)
    print(f"exporter do hub em http://0.0.0.0:{settings.exporter_port}/metrics")
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    raise SystemExit(main())
