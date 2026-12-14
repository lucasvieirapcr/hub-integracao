"""Registro das execuções em hub_ops.pipeline_runs e das chamadas HTTP de cada uma."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from integrations.http import CallStats


@dataclass(slots=True)
class Run:
    pipeline: str
    step: str
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    rows_read: int = 0
    rows_written: int = 0
    rows_rejected: int = 0

    def summary(self) -> str:
        return (
            f"{self.pipeline}/{self.step}: lidas={self.rows_read} gravadas={self.rows_written}"
            f" rejeitadas={self.rows_rejected}"
        )


@contextmanager
def track_run(conn: Any, pipeline: str, step: str) -> Iterator[Run]:
    """Abre a execução como RUNNING e fecha como SUCCESS ou FAILED (e repassa o erro)."""
    run = Run(pipeline, step)
    with conn.cursor() as cursor:
        cursor.execute(
            "insert into hub_ops.pipeline_runs (run_id, pipeline, step, status)"
            " values (:run_id, :pipeline, :step, 'RUNNING')",
            run_id=run.run_id,
            pipeline=pipeline,
            step=step,
        )
    conn.commit()
    try:
        yield run
    except BaseException as error:
        conn.rollback()
        _finish(conn, run, "FAILED", f"{type(error).__name__}: {error}")
        raise
    _finish(conn, run, "SUCCESS", None)


def _finish(conn: Any, run: Run, status: str, error: str | None) -> None:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            update hub_ops.pipeline_runs
               set status = :status, finished_at = sys_extract_utc(systimestamp),
                   rows_read = :rows_read, rows_written = :rows_written,
                   rows_rejected = :rows_rejected, error = :error
             where run_id = :run_id
            """,
            status=status,
            rows_read=run.rows_read,
            rows_written=run.rows_written,
            rows_rejected=run.rows_rejected,
            error=error[:4000] if error else None,
            run_id=run.run_id,
        )
    conn.commit()


def record_calls(conn: Any, run_id: str, source: str, stats: Mapping[int, CallStats]) -> None:
    """Uma linha por código HTTP em hub_ops.integration_calls (alimenta os painéis)."""
    if not stats:
        return
    with conn.cursor() as cursor:
        cursor.executemany(
            """
            insert into hub_ops.integration_calls
                   (run_id, source, status_code, calls, total_ms, max_ms)
            values (:run_id, :source, :status_code, :calls, :total_ms, :max_ms)
            """,
            [
                {
                    "run_id": run_id,
                    "source": source,
                    "status_code": status,
                    "calls": item.calls,
                    "total_ms": round(item.total_ms, 1),
                    "max_ms": round(item.max_ms, 1),
                }
                for status, item in sorted(stats.items())
            ],
        )
    conn.commit()


@contextmanager
def recording_calls(conn: Any, run: Run, source: str, client: Any) -> Iterator[None]:
    """Grava as chamadas do cliente no fim da etapa, inclusive quando ela falha.

    Erro ao gravar a métrica não pode esconder o erro da etapa: só avisa.
    """
    try:
        yield
    finally:
        try:
            record_calls(conn, run.run_id, source, client.call_stats)
        except Exception as error:
            print(f"aviso: chamadas de {source} não registradas ({error})", file=sys.stderr)
