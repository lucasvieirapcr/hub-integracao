"""Gera a origem do benchmark com o simulador (mesma seed) e prepara o "dia anterior".

O último dia do histórico é o dia medido: o dw de referência (fct_baseline) é montado com
tudo até a véspera; depois entram os pedidos do dia e os faturamentos feitos nele.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from simulator.activity import ActivityGenerator, ErpOrder
from simulator.erp_loader import days, insert_rows, money, utc_naive
from simulator.master_data import build_master_data
from simulator.settings import SimulatorConfig

BATCH_ORDERS = 20_000
TABLES = (
    "fct_order_lines",
    "fct_order_lines_part",
    "fct_baseline",
    "src_order_items",
    "src_orders",
    "dim_customer",
    "dim_product",
    "dim_date",
    "bench_state",
)
ORDER_COLUMNS = ("order_id", "customer_id", "order_date", "status", "total_amount", "updated_at")
ITEM_COLUMNS = ("order_id", "line_number", "product_id", "quantity", "unit_price")


@dataclass
class _Buffer:
    orders: list[tuple[Any, ...]] = field(default_factory=list)
    items: list[tuple[Any, ...]] = field(default_factory=list)

    def add(self, order_id: int, order: ErpOrder, status: str, updated_at: datetime) -> None:
        self.orders.append(
            (
                order_id,
                order.customer_id,
                datetime.combine(order.order_date, datetime.min.time()),
                status,
                money(order.total_cents),
                utc_naive(updated_at),
            )
        )
        self.items.extend(
            (
                order_id,
                line.line_number,
                line.product_id,
                line.quantity,
                money(line.unit_price_cents),
            )
            for line in order.lines
        )

    def flush(self, cursor: Any) -> tuple[int, int]:
        counts = (
            insert_rows(cursor, "src_orders", ORDER_COLUMNS, self.orders),
            insert_rows(cursor, "src_order_items", ITEM_COLUMNS, self.items),
        )
        self.orders.clear()
        self.items.clear()
        return counts


def _status_on(order: ErpOrder, day: date) -> tuple[str, datetime]:
    """Situação do pedido no fim de `day`."""
    if order.cancelled:
        return "CANCELLED", order.created_at
    if order.invoiced_at is not None and order.invoiced_at.date() <= day:
        return "INVOICED", order.invoiced_at
    return "OPEN", order.created_at


@dataclass(frozen=True)
class GeneratedData:
    measured_day: date
    orders: int
    order_lines: int
    day_new_orders: int
    day_invoiced_orders: int


def generate(
    connection: Any, config: SimulatorConfig, progress: Callable[[str], None] = print
) -> GeneratedData:
    master = build_master_data(config)
    generator = ActivityGenerator(master)
    measured_day = config.history_end
    eve = measured_day - timedelta(days=1)

    with connection.cursor() as cursor:
        for table in TABLES:
            cursor.execute(f"truncate table {table}")  # nomes fixos do código

        insert_rows(
            cursor,
            "dim_date",
            ("date_key", "full_date"),
            [
                (int(d.strftime("%Y%m%d")), datetime.combine(d, datetime.min.time()))
                for d in days(config.history_start, measured_day)
            ],
        )
        insert_rows(
            cursor,
            "dim_customer",
            ("customer_id", "customer_code", "segment"),
            [(c.customer_id, c.customer_code, c.segment) for c in master.customers],
        )
        insert_rows(
            cursor,
            "dim_product",
            ("product_id", "product_code"),
            [(p.product_id, p.product_code) for p in master.products],
        )
        connection.commit()

        buffer = _Buffer()
        order_id = total_orders = total_lines = 0
        invoiced_on_day: list[tuple[str, datetime, int]] = []
        for day in days(config.history_start, eve):
            for order in generator.day(day).erp_orders:
                order_id += 1
                status, updated_at = _status_on(order, eve)
                buffer.add(order_id, order, status, updated_at)
                invoiced_at = order.invoiced_at
                if status == "OPEN" and invoiced_at and invoiced_at.date() == measured_day:
                    invoiced_on_day.append(("INVOICED", utc_naive(invoiced_at), order_id))
            if len(buffer.orders) >= BATCH_ORDERS:
                orders, lines = buffer.flush(cursor)
                total_orders += orders
                total_lines += lines
                connection.commit()
                progress(
                    f"benchmark: histórico até {day} ({total_orders} pedidos, {total_lines} itens)"
                )
        orders, lines = buffer.flush(cursor)
        total_orders += orders
        total_lines += lines
        connection.commit()

        progress("benchmark: estatísticas e dw de referência (fim da véspera)")
        cursor.callproc("dbms_stats.gather_schema_stats", ["HUB_BENCH"])
        cursor.callproc("pkg_bench.snapshot_baseline")

        # o dia medido: pedidos novos e faturamento de pedidos de dias anteriores
        new_orders = 0
        for order in generator.day(measured_day).erp_orders:
            order_id += 1
            new_orders += 1
            status, updated_at = _status_on(order, measured_day)
            buffer.add(order_id, order, status, updated_at)
        orders, lines = buffer.flush(cursor)
        total_orders += orders
        total_lines += lines
        cursor.executemany(
            "update src_orders set status = :1, updated_at = :2 where order_id = :3",
            invoiced_on_day,
        )
        connection.commit()
        cursor.callproc("dbms_stats.gather_schema_stats", ["HUB_BENCH"])

    progress(
        f"benchmark: {total_orders} pedidos e {total_lines} itens; dia medido {measured_day} "
        f"com {new_orders} pedidos novos e {len(invoiced_on_day)} faturados"
    )
    return GeneratedData(measured_day, total_orders, total_lines, new_orders, len(invoiced_on_day))
