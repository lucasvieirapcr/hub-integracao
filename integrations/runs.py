"""Registro das execuções em hub_ops.pipeline_runs."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any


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
