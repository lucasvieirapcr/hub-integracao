"""Chama as rotinas do package hub_analytics.pkg_analytics, uma etapa por rotina.

Mesmo contrato das cargas do ELT: o cálculo fica no banco e o Python só registra cada
execução em hub_ops.pipeline_runs (ver docs/adr/0019).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from integrations.runs import Run, track_run

PIPELINE = "analytics"

ROUTINES = ("daily_sales", "reconciliation", "inventory_expiry")


def procedure(name: str) -> str:
    if name not in ROUTINES:
        raise ValueError(f"rotina desconhecida: {name}")
    return f"hub_analytics.pkg_analytics.refresh_{name}"


def run_routine(
    conn: Any, name: str, run: Run, date_from: date | None, date_to: date | None
) -> None:
    with conn.cursor() as cursor:
        read = cursor.var(int)
        written = cursor.var(int)
        rejected = cursor.var(int)
        cursor.callproc(
            procedure(name),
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


def run_analytics(
    conn: Any,
    date_from: date | None = None,
    date_to: date | None = None,
    only: tuple[str, ...] = (),
    report: Callable[[str], None] = print,
) -> list[Run]:
    """Roda as rotinas em sequência. Na conciliação, rejeitadas = divergências em aberto."""
    if date_from and date_to and date_from > date_to:
        raise ValueError("--from depois de --to")
    runs: list[Run] = []
    for name in ROUTINES:
        if only and name not in only:
            continue
        with track_run(conn, PIPELINE, f"analytics.{name}") as run:
            run_routine(conn, name, run, date_from, date_to)
        report(run.summary())
        runs.append(run)
    return runs
