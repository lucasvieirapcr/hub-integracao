"""Gera os painéis do Grafana em observability/dashboards/*.json.

Escrever o JSON do Grafana à mão é longo e fácil de errar; aqui cada painel é uma linha.
python -m observability.build_dashboards
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

OUT = Path(__file__).parent / "dashboards"
DATASOURCE = {"type": "prometheus", "uid": "prometheus"}
GOOD, BAD, WARN = "green", "red", "orange"


class Layout:
    """Posiciona os painéis em linhas de 24 colunas."""

    def __init__(self) -> None:
        self.x = 0
        self.y = 0
        self.row_height = 0
        self.next_id = 1

    def place(self, width: int, height: int) -> dict[str, int]:
        if self.x + width > 24:
            self.x = 0
            self.y += self.row_height
            self.row_height = 0
        pos = {"x": self.x, "y": self.y, "w": width, "h": height}
        self.x += width
        self.row_height = max(self.row_height, height)
        return pos

    def new_id(self) -> int:
        self.next_id += 1
        return self.next_id


def _target(expr: str, legend: str = "", instant: bool = False) -> dict[str, Any]:
    return {
        "datasource": DATASOURCE,
        "expr": expr,
        "legendFormat": legend or "__auto",
        "instant": instant,
        "range": not instant,
        "refId": "A",
    }


def _thresholds(steps: list[tuple[float | None, str]]) -> dict[str, Any]:
    return {
        "mode": "absolute",
        "steps": [{"value": value, "color": color} for value, color in steps],
    }


def stat(
    layout: Layout,
    title: str,
    expr: str,
    *,
    unit: str = "short",
    steps: list[tuple[float | None, str]] | None = None,
    mappings: dict[str, str] | None = None,
    description: str = "",
    width: int = 6,
) -> dict[str, Any]:
    value_mappings = []
    if mappings:
        value_mappings = [
            {"type": "value", "options": {value: {"text": text}}}
            for value, text in mappings.items()
        ]
    return {
        "id": layout.new_id(),
        "type": "stat",
        "title": title,
        "description": description,
        "datasource": DATASOURCE,
        "gridPos": layout.place(width, 4),
        "targets": [_target(expr, instant=True)],
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "mappings": value_mappings,
                "thresholds": _thresholds(steps or [(None, "text")]),
                "color": {"mode": "thresholds"},
            },
            "overrides": [],
        },
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "colorMode": "value",
            "graphMode": "none",
            "textMode": "auto",
        },
    }


def timeseries(
    layout: Layout,
    title: str,
    expr: str,
    legend: str,
    *,
    unit: str = "short",
    description: str = "",
    width: int = 12,
    stacked: bool = False,
) -> dict[str, Any]:
    return {
        "id": layout.new_id(),
        "type": "timeseries",
        "title": title,
        "description": description,
        "datasource": DATASOURCE,
        "gridPos": layout.place(width, 8),
        "targets": [_target(expr, legend)],
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "color": {"mode": "palette-classic"},
                "custom": {
                    "lineWidth": 2,
                    "fillOpacity": 10,
                    "showPoints": "never",
                    "stacking": {"mode": "normal" if stacked else "none"},
                },
            },
            "overrides": [],
        },
        "options": {
            "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
    }


def bars(
    layout: Layout,
    title: str,
    expr: str,
    legend: str,
    *,
    unit: str = "short",
    steps: list[tuple[float | None, str]] | None = None,
    description: str = "",
    width: int = 12,
    height: int = 8,
) -> dict[str, Any]:
    return {
        "id": layout.new_id(),
        "type": "bargauge",
        "title": title,
        "description": description,
        "datasource": DATASOURCE,
        "gridPos": layout.place(width, height),
        "targets": [_target(expr, legend, instant=True)],
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "min": 0,
                # com uma série só o Grafana esconde o nome; assim a barra sempre tem rótulo
                "displayName": "${__series.name}",
                "thresholds": _thresholds(steps or [(None, "blue")]),
                "color": {"mode": "thresholds"},
            },
            "overrides": [],
        },
        "options": {
            "orientation": "horizontal",
            "displayMode": "basic",
            "showUnfilled": True,
            "valueMode": "text",
            "sizing": "manual",
            "minVizHeight": 16,
            "maxVizHeight": 26,
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
        },
    }


def state_timeline(layout: Layout, title: str, expr: str, legend: str) -> dict[str, Any]:
    return {
        "id": layout.new_id(),
        "type": "state-timeline",
        "title": title,
        "datasource": DATASOURCE,
        "gridPos": layout.place(24, 10),
        "targets": [_target(expr, legend)],
        "fieldConfig": {
            "defaults": {
                "mappings": [
                    {"type": "value", "options": {"0": {"text": "aprovada", "color": GOOD}}},
                    {"type": "value", "options": {"1": {"text": "reprovada", "color": BAD}}},
                ],
                "color": {"mode": "thresholds"},
                "thresholds": _thresholds([(None, GOOD), (1, BAD)]),
            },
            "overrides": [],
        },
        "options": {
            "showValue": "never",
            "mergeValues": True,
            "rowHeight": 0.8,
            "legend": {"showLegend": False, "displayMode": "list", "placement": "bottom"},
        },
    }


def dashboard(uid: str, title: str, panels: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "uid": uid,
        "title": title,
        "tags": ["hub"],
        "timezone": "browser",
        "schemaVersion": 41,
        "refresh": "1m",
        "time": {"from": "now-24h", "to": "now"},
        "editable": False,
        "panels": panels,
        "links": [
            {"type": "dashboards", "tags": ["hub"], "asDropdown": False, "title": "Painéis do hub"}
        ],
    }


# ---------------------------------------------------------------------- painéis


def pipelines() -> dict[str, Any]:
    lay = Layout()
    return dashboard(
        "hub-pipelines",
        "Hub · Pipelines e SLA",
        [
            stat(
                lay,
                "Etapas com falha",
                "sum(hub_pipeline_last_run_failed)",
                steps=[(None, GOOD), (1, BAD)],
                description="Etapas cuja última execução terminou com erro.",
            ),
            stat(
                lay,
                "Relatório de hoje",
                "hub_report_sent_today",
                mappings={"0": "pendente", "1": "enviado"},
                steps=[(None, WARN), (1, GOOD)],
            ),
            stat(
                lay,
                "SLA das 7h hoje",
                "hub_report_sla_missed_today",
                mappings={"0": "no prazo", "1": "perdido"},
                steps=[(None, GOOD), (1, BAD)],
            ),
            stat(
                lay,
                "Relatórios no prazo (30 dias)",
                "hub_report_sla_met_ratio_30d",
                unit="percentunit",
                steps=[(None, BAD), (0.9, WARN), (0.98, GOOD)],
            ),
            timeseries(
                lay,
                "Execuções nas últimas 24 horas",
                "sum by (status) (hub_pipeline_runs_24h)",
                "{{status}}",
                stacked=True,
            ),
            bars(
                lay,
                "Duração da última execução por etapa",
                "sort_desc(hub_pipeline_last_duration_seconds)",
                "{{step}}",
                unit="s",
                height=16,
            ),
            timeseries(
                lay,
                "Linhas rejeitadas na última execução",
                'sum by (step) (hub_pipeline_last_rows{kind="rejected"}) > 0',
                "{{step}}",
                description="Linhas em quarentena, stg_rejects e divergências em aberto.",
            ),
            timeseries(
                lay,
                "Tarefas do Airflow por estado (por hora)",
                "sum by (state) (increase(airflow_task_finished[1h]))",
                "{{state}}",
                width=24,
                stacked=True,
            ),
        ],
    )


def integrations() -> dict[str, Any]:
    lay = Layout()
    return dashboard(
        "hub-integracoes",
        "Hub · Integrações",
        [
            stat(lay, "Chamadas às APIs (24 h)", "sum(hub_integration_calls_24h) or vector(0)"),
            stat(
                lay,
                "Respostas 429 (24 h)",
                'sum(hub_integration_calls_24h{status_code="429"}) or vector(0)',
                steps=[(None, GOOD), (1, WARN), (50, BAD)],
            ),
            stat(
                lay,
                "Falhas 5xx e de conexão (24 h)",
                'sum(hub_integration_calls_24h{status_code=~"5..|0"}) or vector(0)',
                steps=[(None, GOOD), (1, WARN)],
            ),
            stat(
                lay,
                "Itens na dead letter",
                "sum(hub_dead_letter_open) or vector(0)",
                steps=[(None, GOOD), (1, WARN), (11, BAD)],
            ),
            timeseries(
                lay,
                "Chamadas por código HTTP (janela de 24 h)",
                "sum by (status_code) (hub_integration_calls_24h)",
                "HTTP {{status_code}}",
            ),
            bars(
                lay,
                "Latência média por origem (24 h)",
                "hub_integration_latency_avg_ms_24h",
                "{{source}}",
                unit="ms",
                steps=[(None, GOOD), (500, WARN), (2000, BAD)],
            ),
            bars(
                lay,
                "Webhooks na inbox por status",
                "sum by (source, status) (hub_webhook_inbox)",
                "{{source}} {{status}}",
            ),
            bars(
                lay,
                "Reenvios ignorados (duplicados)",
                "hub_webhook_duplicates_ignored",
                "{{source}}",
            ),
            timeseries(
                lay, "Webhooks recebidos (janela de 24 h)", "hub_webhook_received_24h", "{{source}}"
            ),
            bars(
                lay,
                "Maior latência por origem (24 h)",
                "hub_integration_latency_max_ms_24h",
                "{{source}}",
                unit="ms",
                steps=[(None, GOOD), (1000, WARN), (5000, BAD)],
            ),
        ],
    )


def files() -> dict[str, Any]:
    lay = Layout()
    return dashboard(
        "hub-arquivos",
        "Hub · Arquivos do fornecedor",
        [
            stat(
                lay,
                "Horas desde o último arquivo carregado",
                "(time() - hub_supplier_file_last_loaded_timestamp_seconds) / 3600",
                unit="h",
                steps=[(None, GOOD), (24, WARN), (26, BAD)],
                width=8,
            ),
            stat(
                lay,
                "Arquivos rejeitados (24 h)",
                "hub_supplier_files_rejected_24h",
                steps=[(None, GOOD), (1, BAD)],
                width=8,
            ),
            stat(
                lay,
                "Linhas em quarentena (24 h)",
                "sum(hub_file_quarantine_lines_24h) or vector(0)",
                steps=[(None, GOOD), (1, WARN)],
                width=8,
            ),
            bars(
                lay,
                "Linhas em quarentena por motivo (24 h)",
                "sort_desc(hub_file_quarantine_lines_24h)",
                "{{reason}}",
                width=24,
            ),
        ],
    )


def quality() -> dict[str, Any]:
    lay = Layout()
    return dashboard(
        "hub-qualidade",
        "Hub · Qualidade, conciliação e validade",
        [
            stat(
                lay,
                "Regras críticas reprovadas",
                'sum(hub_dq_rule_failed{severity="CRITICAL"}) or vector(0)',
                steps=[(None, GOOD), (1, BAD)],
            ),
            stat(
                lay,
                "Avisos de qualidade",
                'sum(hub_dq_rule_failed{severity="WARNING"}) or vector(0)',
                steps=[(None, GOOD), (1, WARN)],
            ),
            stat(
                lay,
                "Divergências críticas em aberto",
                'sum(hub_reconciliation_open{severity="CRITICAL"}) or vector(0)',
                steps=[(None, GOOD), (1, BAD)],
            ),
            stat(
                lay,
                "Erros nos packages PL/SQL (24 h)",
                "sum(hub_plsql_errors_24h) or vector(0)",
                steps=[(None, GOOD), (1, WARN)],
            ),
            state_timeline(
                lay, "Regras de qualidade ao longo do tempo", "hub_dq_rule_failed", "{{rule}}"
            ),
            bars(
                lay,
                "Divergências em aberto por tipo",
                "hub_reconciliation_open",
                "{{issue_type}} ({{severity}})",
            ),
            bars(
                lay,
                "Valor em estoque por faixa de validade",
                "hub_inventory_expiry_value",
                "{{bucket}}",
                unit="currencyBRL",
            ),
        ],
    )


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, build in (
        ("pipelines", pipelines),
        ("integracoes", integrations),
        ("arquivos", files),
        ("qualidade", quality),
    ):
        path = OUT / f"{name}.json"
        path.write_bytes((json.dumps(build(), ensure_ascii=False, indent=2) + "\n").encode())
        print(f"{path} gerado")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
