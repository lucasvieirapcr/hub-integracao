from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from integrations.http import ApiClient, CallStats
from integrations.runs import Run, record_calls, recording_calls
from observability.chaos_eval import Injection, Observations, render_markdown, score
from observability.exporter import HubCollector, MonitorSettings, report_metrics

# ---------------------------------------------------------------------- exporter


class FakeCursor:
    def __init__(self, conn: FakeConn) -> None:
        self.conn = conn
        self.rows: list[tuple[Any, ...]] = []

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, sql: str, binds: dict[str, Any] | None = None) -> None:
        if self.conn.fail:
            raise RuntimeError("ORA-03113: fim do arquivo no canal de comunicação")
        self.rows = []
        for fragment, rows in self.conn.answers.items():
            if fragment in sql:
                self.rows = rows
                break

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows

    def executemany(self, sql: str, rows: list[dict[str, Any]]) -> None:
        if self.conn.fail:
            raise RuntimeError("ORA-01031: privilégios insuficientes")
        self.conn.inserted.extend(rows)


class FakeConn:
    def __init__(self, answers: dict[str, list[tuple[Any, ...]]] | None = None) -> None:
        self.answers = answers or {}
        self.fail = False
        self.closed = False
        self.commits = 0
        self.inserted: list[dict[str, Any]] = []

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self.commits += 1

    def close(self) -> None:
        self.closed = True


def samples(collector: HubCollector) -> dict[tuple[str, tuple[tuple[str, str], ...]], float]:
    return {
        (s.name, tuple(sorted(s.labels.items()))): s.value
        for metric in collector.collect()
        for s in metric.samples
    }


SETTINGS = MonitorSettings(report_deadline_hour=7, report_timezone="America/Sao_Paulo")
# 14/12/2026 10:00 UTC = 07:00 em São Paulo
AT_DEADLINE = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def test_collector_turns_rows_into_metrics_with_labels() -> None:
    finished = datetime(2026, 12, 14, 9, 0)
    conn = FakeConn(
        {
            "from hub_ops.pipeline_runs r": [
                ("elt", "dw.fct_orders", "FAILED", finished, 2.5, 10, 0, 3),
                ("elt", "stg.orders", "SUCCESS", finished, 1.0, 10, 10, 0),
            ],
            "from hub_analytics.reconciliation_issues": [("B2B_NOT_IN_ERP", "CRITICAL", 4)],
        }
    )
    values = samples(HubCollector(SETTINGS, connect=lambda: conn, now=lambda: AT_DEADLINE))

    assert values[("hub_exporter_db_up", ())] == 1.0
    failed = "hub_pipeline_last_run_failed"
    assert values[(failed, (("pipeline", "elt"), ("step", "dw.fct_orders")))] == 1.0
    assert values[(failed, (("pipeline", "elt"), ("step", "stg.orders")))] == 0.0
    rejected = (("kind", "rejected"), ("pipeline", "elt"), ("step", "dw.fct_orders"))
    assert values[("hub_pipeline_last_rows", rejected)] == 3
    issue = (("issue_type", "B2B_NOT_IN_ERP"), ("severity", "CRITICAL"))
    assert values[("hub_reconciliation_open", issue)] == 4


def test_collector_reports_db_down_and_reconnects_next_time() -> None:
    connections: list[FakeConn] = []

    def connect() -> FakeConn:
        conn = FakeConn()
        conn.fail = len(connections) == 0
        connections.append(conn)
        return conn

    collector = HubCollector(SETTINGS, connect=connect, now=lambda: AT_DEADLINE)
    down = samples(collector)
    assert down == {("hub_exporter_db_up", ()): 0.0}
    assert connections[0].closed

    up = samples(collector)
    assert up[("hub_exporter_db_up", ())] == 1.0
    assert len(connections) == 2


def _report(rows: list[tuple[Any, ...]], now: datetime) -> dict[str, float]:
    def query(sql: str, binds: dict[str, Any]) -> list[tuple[Any, ...]]:
        if "count(" in sql:
            return [(9, 10)]
        assert binds["day"] == date(2026, 12, 14)
        return rows

    return {
        s.name: s.value for metric in report_metrics(query, SETTINGS, now) for s in metric.samples
    }


def test_report_not_sent_before_deadline_is_not_missed() -> None:
    before = datetime(2026, 12, 14, 9, 59, tzinfo=UTC)
    values = _report([], before)
    assert values["hub_report_sent_today"] == 0.0
    assert values["hub_report_sla_missed_today"] == 0.0
    assert values["hub_report_sla_met_ratio_30d"] == 0.9


def test_report_not_sent_after_deadline_is_missed() -> None:
    values = _report([], AT_DEADLINE)
    assert values["hub_report_sla_missed_today"] == 1.0
    assert values["hub_report_sent_timestamp_seconds"] == 0.0


def test_report_sent_late_stays_missed_and_on_time_is_ok() -> None:
    sent_at = datetime(2026, 12, 14, 11, 30)
    late = _report([("SENT", sent_at, "N")], datetime(2026, 12, 14, 12, 0, tzinfo=UTC))
    assert late["hub_report_sent_today"] == 1.0
    assert late["hub_report_sla_missed_today"] == 1.0

    on_time = _report([("SENT", datetime(2026, 12, 14, 9, 0), "Y")], AT_DEADLINE)
    assert on_time["hub_report_sla_missed_today"] == 0.0
    assert (
        on_time["hub_report_sent_timestamp_seconds"]
        == datetime(2026, 12, 14, 9, 0, tzinfo=UTC).timestamp()
    )


# ---------------------------------------------------------------------- chamadas às APIs


def test_api_client_counts_calls_by_status_including_connection_errors() -> None:
    answers = iter(
        [httpx.Response(503, headers={"Retry-After": "0"}), httpx.Response(200, json=[1])]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return next(answers)

    client = ApiClient(
        "http://api.teste",
        per_minute=0,
        transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
    )
    assert client.get_json("/x") == [1]
    assert {code: s.calls for code, s in client.call_stats.items()} == {503: 1, 200: 1}

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("recusada", request=request)

    offline = ApiClient(
        "http://api.teste",
        per_minute=0,
        transport=httpx.MockTransport(broken),
        sleep=lambda _: None,
        max_attempts=2,
    )
    with pytest.raises(httpx.ConnectError):
        offline.get_json("/x")
    assert offline.call_stats[0].calls == 2


def test_call_stats_keeps_total_and_max() -> None:
    stats = CallStats()
    for ms in (10.0, 250.0, 40.0):
        stats.add(ms)
    assert (stats.calls, stats.total_ms, stats.max_ms) == (3, 300.0, 250.0)


def test_record_calls_writes_one_row_per_status() -> None:
    conn = FakeConn()
    first = CallStats()
    first.add(120.04)
    record_calls(conn, "run-1", "crm", {503: first, 200: first})
    assert [row["status_code"] for row in conn.inserted] == [200, 503]
    assert conn.inserted[0]["total_ms"] == 120.0
    assert conn.commits == 1

    record_calls(conn, "run-2", "crm", {})
    assert conn.commits == 1


class StubClient:
    def __init__(self) -> None:
        self.call_stats = {200: CallStats(calls=2, total_ms=20.0, max_ms=15.0)}


def test_recording_calls_keeps_the_step_error_when_recording_also_fails(
    capsys: pytest.CaptureFixture[str],
) -> None:
    conn = FakeConn()
    conn.fail = True
    run = Run("integrations", "sync.crm.customers")
    with (
        pytest.raises(ValueError, match="erro da etapa"),
        recording_calls(conn, run, "crm", StubClient()),
    ):
        raise ValueError("erro da etapa")
    assert "não registradas" in capsys.readouterr().err


def test_recording_calls_records_after_a_failed_step() -> None:
    conn = FakeConn()
    run = Run("integrations", "sync.crm.customers")
    with pytest.raises(RuntimeError), recording_calls(conn, run, "crm", StubClient()):
        raise RuntimeError("API fora")
    assert conn.inserted[0]["calls"] == 2


# ---------------------------------------------------------------------- avaliação do caos


START = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def inj(kind: str, system: str = "supplier_file", minutes: int = 0, **detail: Any) -> Injection:
    return Injection(system, kind, START.replace(minute=minutes), detail)


def test_score_matches_injections_with_signals_and_flags_false_alarms() -> None:
    injections = [
        inj("invalid_row", file="f1.csv", line=3),
        inj("invalid_row", file="f1.csv", line=7),
        inj("renamed_column", file="f2.csv"),
        inj("wrong_encoding", file="f3.csv", encoding="cp1252"),
        inj("late_file", file="f4.csv"),
        inj("duplicate_event", "crm", event_id="e1"),
        inj("out_of_order_batch", "crm", event_ids=["e2", "e3"]),
        inj("out_of_order_batch", "crm", event_ids=["e4"]),
        inj("outage", "crm"),
        inj("outage", "crm"),
        inj("latency", "crm", delay_ms=900),
        inj("b2b_replication_gap", "erp", order_ref="B2B-1", day="2026-11-10"),
        inj("b2b_replication_gap", "erp", order_ref="B2B-2", day="2026-11-12"),
    ]
    obs = Observations(
        quarantined={("f1.csv", 3): START.replace(minute=5), ("f9.csv", 2): START},
        files={
            "f1.csv": ("LOADED", "utf-8", " "),
            "f2.csv": ("LOADED", "utf-8", "colunas renomeadas: vl_unitario -> preco_unitario"),
            "f3.csv": ("LOADED", "cp1252", " "),
        },
        duplicates={("crm", "e1")},
        stale={("crm", "e3")},
        gaps_detected={"B2B-1": START.replace(minute=30)},
        critical_issues={
            "B2B_NOT_IN_ERP:P1": "B2B-1",
            "B2B_NOT_IN_ERP:P0": "B2B-0",
            "NO_PAYMENT:9": "X-9",
        },
        replication_deadline=date(2026, 11, 11).toordinal(),
    )
    obs.http_errors[("crm", 503)] = 3
    obs.http_errors[("bcb", 0)] = 1

    result = score(injections, obs, frozenset({"B2B-0"}))
    rows = {row.label: row for row in result.rows}

    invalid = rows["Linha inválida no CSV"]
    assert (invalid.injected, invalid.detected, invalid.delays_s) == (2, 1, [300.0])
    assert rows["Coluna renomeada no CSV"].detected == 1
    assert rows["Encoding diferente no CSV"].detected == 1
    assert rows["Arquivo do fornecedor atrasado"].detected == 1
    assert rows["Webhook duplicado"].detected == 1
    order = rows["Webhooks fora de ordem"]
    assert (order.detected, order.no_effect, order.rate) == (1, 1, 1.0)
    assert rows["API fora do ar (503)"].detected == 2
    gap = rows["Pedido B2B pago que não chegou ao ERP"]
    assert (gap.detected, gap.pending, gap.rate) == (1, 1, 1.0)
    assert result.latency_injected == 1

    assert "linha 2 de f9.csv em quarentena sem falha injetada" in result.false_alarms
    assert "divergência crítica NO_PAYMENT:9" in result.false_alarms
    assert len(result.false_alarms) == 2
    assert result.earlier_gaps == 1
    assert result.outside_chaos == [
        "1 chamada(s) com erro de conexão em bcb",
        "1 chamada(s) com HTTP 503 em crm",
    ]

    text = render_markdown(result, 3, START, START)
    assert "| Linha inválida no CSV | 2 | 1 | 50% | 5 min |" in text
    assert "2 falso(s) alarme(s)" in text
