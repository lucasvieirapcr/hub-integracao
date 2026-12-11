"""ELT dentro do Oracle: raw/ERP -> stg -> dw, regras de qualidade no fim.

O Python só orquestra: chama os packages PL/SQL na ordem certa e registra cada etapa em
hub_ops.pipeline_runs. As transformações ficam no banco (ver docs/adr/0010).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from integrations.runs import Run, track_run

PIPELINE = "elt"

STG_STEPS = (
    "municipalities",
    "customers",
    "products",
    "lots",
    "stock",
    "orders",
    "b2b_orders",
    "payments",
    "supplier_prices",
)

# A ordem importa: dimensões antes dos fatos, cliente antes de pedidos e pagamentos.
DW_STEPS = (
    "dim_date",
    "dim_product",
    "dim_lot",
    "dim_customer",
    "fct_orders",
    "fct_payments",
    "fct_inventory_daily",
)


@dataclass(frozen=True, slots=True)
class Step:
    layer: str
    name: str

    @property
    def procedure(self) -> str:
        package = "hub_stg.pkg_load_stg" if self.layer == "stg" else "hub_dw.pkg_load_dw"
        return f"{package}.load_{self.name}"

    @property
    def label(self) -> str:
        return f"{self.layer}.{self.name}"


# O que cada etapa do dw precisa ter carregado antes (chaves estrangeiras). O Airflow usa
# isto para rodar em paralelo o que não depende de nada.
DW_UPSTREAM: dict[str, tuple[str, ...]] = {
    "dim_lot": ("dim_product",),
    "fct_orders": ("dim_date", "dim_customer", "dim_product"),
    "fct_payments": ("dim_date",),
    "fct_inventory_daily": ("dim_date", "dim_lot"),
}

STEPS = tuple(Step("stg", name) for name in STG_STEPS) + tuple(
    Step("dw", name) for name in DW_STEPS
)


@dataclass(frozen=True, slots=True)
class QualityResult:
    failed_critical: int
    failed_warning: int


def run_step(conn: Any, step: Step, run: Run, date_from: date | None, date_to: date | None) -> None:
    with conn.cursor() as cursor:
        read = cursor.var(int)
        written = cursor.var(int)
        rejected = cursor.var(int)
        cursor.callproc(
            step.procedure,
            keyword_parameters={
                "p_run_id": run.run_id,
                "p_from": date_from,
                "p_to": date_to,
                "x_read": read,
                "x_written": written,
                "x_rejected": rejected,
            },
        )
    run.rows_read = int(read.getvalue() or 0)
    run.rows_written = int(written.getvalue() or 0)
    run.rows_rejected = int(rejected.getvalue() or 0)


def run_elt(
    conn: Any,
    date_from: date | None = None,
    date_to: date | None = None,
    only: tuple[str, ...] = (),
    report: Callable[[str], None] = print,
) -> list[Run]:
    """Roda as etapas em ordem. Uma etapa que falha interrompe as seguintes."""
    if (date_from is None) != (date_to is None):
        raise ValueError("backfill precisa de --from e --to")
    if date_from and date_to and date_from > date_to:
        raise ValueError("--from depois de --to")
    runs: list[Run] = []
    for step in STEPS:
        if only and step.layer not in only and step.label not in only:
            continue
        with track_run(conn, PIPELINE, step.label) as run:
            run_step(conn, step, run, date_from, date_to)
        report(run.summary())
        runs.append(run)
    return runs


def run_quality_checks(conn: Any, report: Callable[[str], None] = print) -> QualityResult:
    with track_run(conn, PIPELINE, "data_quality") as run, conn.cursor() as cursor:
        critical = cursor.var(int)
        warning = cursor.var(int)
        cursor.callproc(
            "hub_ops.pkg_data_quality.run_checks",
            keyword_parameters={
                "p_run_id": run.run_id,
                "x_failed_critical": critical,
                "x_failed_warning": warning,
            },
        )
        cursor.execute(
            """
            select rule_name, severity, status, observed_value
              from hub_ops.data_quality_results
             where run_id = :run_id
             order by case status when 'FAIL' then 0 else 1 end, severity, rule_name
            """,
            run_id=run.run_id,
        )
        rows = cursor.fetchall()
        run.rows_read = len(rows)
        run.rows_rejected = sum(1 for row in rows if row[2] == "FAIL")
    for rule, severity, status, observed in rows:
        report(f"  {status:<4} {severity:<8} {rule} (observado: {observed})")
    return QualityResult(int(critical.getvalue() or 0), int(warning.getvalue() or 0))
