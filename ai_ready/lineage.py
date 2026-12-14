"""Linhagem consultável: de um número do relatório até as cargas e os lotes de origem."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any


@dataclass(frozen=True, slots=True)
class Step:
    layer: str
    step: str
    run_id: str
    finished_at: datetime | None
    orders: int


@dataclass(slots=True)
class LineageReport:
    day: date
    channel: str
    reported_amount: Decimal
    recomputed_amount: Decimal
    orders: int
    steps: list[Step] = field(default_factory=list)

    @property
    def matches(self) -> bool:
        return self.reported_amount == self.recomputed_amount


def trace_daily_sales(conn: Any, day: date, channel: str) -> LineageReport:
    """Valor vendido no dia e canal (fechamento) e as cargas que trouxeram cada pedido."""
    binds = {"day": day, "channel": channel}
    with conn.cursor() as cursor:
        cursor.execute(
            "select nvl(sum(net_amount), 0) from hub_ai_ready.v_daily_sales"
            " where sales_date = :day and channel = :channel",
            binds,
        )
        (reported,) = cursor.fetchone()
        # Mesma regra do fechamento: soma dos itens dos pedidos não cancelados.
        cursor.execute(
            "select nvl(sum(i.line_amount), 0), count(distinct o.order_id)"
            "  from hub_ai_ready.v_orders o"
            "  join hub_ai_ready.v_order_items i on i.order_id = o.order_id"
            " where o.order_date = :day and o.channel = :channel and o.status <> 'CANCELLED'",
            binds,
        )
        recomputed, orders = cursor.fetchone()
        cursor.execute(
            """
            select layer, step, run_id, finished_at, count(*) from (
                select 'dw' layer, 'dw.fct_orders' step, dw_run_id run_id, dw_loaded_at finished_at
                  from hub_ai_ready.v_order_lineage
                 where order_date = :day and channel = :channel and status <> 'CANCELLED'
                union all
                select 'stg', 'stg.orders', stg_run_id, stg_loaded_at
                  from hub_ai_ready.v_order_lineage
                 where order_date = :day and channel = :channel and status <> 'CANCELLED'
                union all
                select 'origem', case when source_system = 'erp' then 'erp.orders (lido pela stg)'
                       else nvl(source_step, source_system) end,
                       source_batch_id, source_loaded_at
                  from hub_ai_ready.v_order_lineage
                 where order_date = :day and channel = :channel and status <> 'CANCELLED'
                union all
                select 'origem', nvl(b2b_step, 'b2b_store'), b2b_batch_id, b2b_loaded_at
                  from hub_ai_ready.v_order_lineage
                 where order_date = :day and channel = :channel and status <> 'CANCELLED'
                   and b2b_batch_id is not null)
             group by layer, step, run_id, finished_at
             order by decode(layer, 'dw', 1, 'stg', 2, 3), step, finished_at
            """,
            binds,
        )
        steps = [
            Step(layer, step, run_id or "-", finished, int(n))
            for layer, step, run_id, finished, n in cursor
        ]
    return LineageReport(day, channel, Decimal(reported), Decimal(recomputed), int(orders), steps)


def brl(value: Decimal) -> str:
    text = f"{value:,.2f}"
    return "R$ " + text.replace(",", "_").replace(".", ",").replace("_", ".")


def render_text(report: LineageReport) -> str:
    check = "confere" if report.matches else "NÃO CONFERE"
    lines = [
        f"Vendas de {report.day:%d/%m/%Y} no canal {report.channel}",
        f"  relatório (hub_analytics.daily_sales_close): {brl(report.reported_amount)}",
        f"  recalculado no dw ({report.orders} pedidos): {brl(report.recomputed_amount)} [{check}]",
        "",
        "De onde vieram os pedidos:",
    ]
    titles = {"dw": "dw", "stg": "stg", "origem": "origem"}
    for layer in ("dw", "stg", "origem"):
        steps = [s for s in report.steps if s.layer == layer]
        if not steps:
            continue
        lines.append(f"  {titles[layer]}")
        for s in steps:
            when = f"{s.finished_at:%d/%m %H:%M}" if s.finished_at else "sem registro"
            lines.append(f"    {s.step:<28} execução {s.run_id[:8]}  {when}  {s.orders} pedido(s)")
    return "\n".join(lines) + "\n"
