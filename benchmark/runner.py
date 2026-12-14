"""Mede cada versão da carga e confere que todas chegam ao mesmo resultado."""

from __future__ import annotations

import statistics
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

PLANS_DIR = Path("docs/benchmark/plans")

# Assinatura do conteúdo: contagem, soma dos valores e soma de um hash de cada linha.
_FINGERPRINT_SQL = """
select count(*), nvl(sum(amount), 0),
       nvl(sum(ora_hash(order_id || '|' || line_number || '|' || date_key || '|' || customer_sk
                        || '|' || product_sk || '|' || status || '|' || quantity || '|'
                        || unit_price)), 0)
  from {table}
"""
_FINGERPRINT_TABLES = frozenset(
    {"v_fct_source", "fct_order_lines", "fct_baseline", "fct_order_lines_part"}
)
# Resultado esperado ao reprocessar um mês: o dw da véspera fora do mês + a origem no mês.
_MONTH_EXPECTED = """(
    select * from fct_baseline
     where order_date < :m or order_date >= add_months(:m, 1)
    union all
    select * from v_fct_source
     where order_date >= :m and order_date < add_months(:m, 1))"""

_WAITS_SQL = """
select event, time_waited_micro
  from v$session_event
 where sid = sys_context('userenv', 'sid')
   and wait_class <> 'Idle'
"""


@dataclass
class Measurement:
    scenario: str
    version: str
    description: str
    seconds: list[float] = field(default_factory=list)
    rows_read: int | None = None
    rows_written: int | None = None
    estimated: bool = False
    waits: list[tuple[str, float]] = field(default_factory=list)
    note: str = ""

    @property
    def median(self) -> float:
        return statistics.median(self.seconds)


def fingerprint(cursor: Any, table: str, month: date | None = None) -> tuple[Any, ...]:
    if month is not None:
        cursor.execute(_FINGERPRINT_SQL.format(table=_MONTH_EXPECTED), m=month)
        row_month: tuple[Any, ...] = cursor.fetchone()
        return row_month
    if table not in _FINGERPRINT_TABLES:
        raise ValueError(f"tabela fora da lista: {table}")
    cursor.execute(_FINGERPRINT_SQL.format(table=table))
    row: tuple[Any, ...] = cursor.fetchone()
    return row


def _waits(cursor: Any) -> dict[str, int]:
    cursor.execute(_WAITS_SQL)
    return {event: int(micro) for event, micro in cursor.fetchall()}


def _top_waits(before: dict[str, int], after: dict[str, int]) -> list[tuple[str, float]]:
    diff = {e: (after[e] - before.get(e, 0)) / 1e6 for e in after}
    top = sorted(((e, s) for e, s in diff.items() if s > 0.01), key=lambda x: -x[1])
    return [(e, round(s, 2)) for e, s in top[:3]]


def save_plan(cursor: Any, tag: str, name: str) -> Path | None:
    """Plano real da última execução da instrução marcada com /*+ tag */."""
    cursor.execute(
        """select sql_id, child_number from v$sql
            where instr(upper(sql_fulltext), :tag) > 0
              and instr(upper(sql_fulltext), 'V$SQL') = 0
            order by last_active_time desc fetch first 1 row only""",
        tag=f"{tag.upper()} */",
    )
    found = cursor.fetchone()
    if not found:
        return None
    cursor.execute(
        "select plan_table_output from table(dbms_xplan.display_cursor(:1, :2, 'TYPICAL'))",
        list(found),
    )
    PLANS_DIR.mkdir(parents=True, exist_ok=True)
    path = PLANS_DIR / f"{name}.txt"
    path.write_text("\n".join(r[0] or "" for r in cursor.fetchall()) + "\n", encoding="utf-8")
    return path


STAGES = ("full", "incremental", "rowscn", "month")

# pedidos alterados no dia (diferentes do dw da véspera) cujo updated_at não passa da marca
_LATE_ORDERS = """
select count(*) from src_orders o
 where o.updated_at >= trunc((select ts_value from bench_state where name = 'WM_TS'))
   and o.updated_at <= (select ts_value from bench_state where name = 'WM_TS')
   and not exists (select 1 from fct_order_lines f
                    where f.order_id = o.order_id and f.status = o.status)
"""


class Benchmark:
    def __init__(
        self,
        connection: Any,
        repetitions: int = 3,
        v0_limit: int = 180,
        progress: Callable[[str], None] = print,
    ) -> None:
        self.conn = connection
        self.cur = connection.cursor()
        self.repetitions = repetitions
        self.v0_limit = v0_limit
        self.progress = progress
        self.results: list[Measurement] = []
        self.run_id = str(uuid.uuid4())

    # --------------------------------------------------------------- utilidades

    def _call(self, proc: str, *args: Any, outs: int = 1) -> list[Any]:
        out_vars = [self.cur.var(float) for _ in range(outs)]
        self.cur.callproc(f"pkg_bench.{proc}", [*args, *out_vars])
        return [v.getvalue() for v in out_vars]

    def _check(self, table: str, expected: tuple[Any, ...], label: str) -> None:
        got = fingerprint(self.cur, table)
        if got != expected:
            raise AssertionError(f"{label}: resultado diferente do esperado ({got} != {expected})")

    def _measure(
        self,
        m: Measurement,
        run: Callable[[], list[Any]],
        prepare: Callable[[], None] | None = None,
        check: Callable[[], None] | None = None,
    ) -> list[Any]:
        outs: list[Any] = []
        for rep in range(self.repetitions):
            if prepare:
                prepare()
            before = _waits(self.cur)
            start = time.perf_counter()
            outs = run()
            m.seconds.append(time.perf_counter() - start)
            if rep == 0:
                m.waits = _top_waits(before, _waits(self.cur))
            if check:
                check()
            self.progress(f"  {m.version} repetição {rep + 1}: {m.seconds[-1]:.2f} s")
        self.results.append(m)
        return outs

    def _reset(self) -> None:
        self.cur.callproc("pkg_bench.reset_fct")

    # --------------------------------------------------------------- cenários

    def run(self, month: date, stages: tuple[str, ...] = STAGES) -> list[Measurement]:
        cur = self.cur
        cur.execute("select count(*) from src_order_items")
        total_lines = int(cur.fetchone()[0])
        expected = fingerprint(cur, "v_fct_source")
        self.progress(f"benchmark: {total_lines} itens na origem; resultado esperado {expected}")

        def check_full() -> None:
            self._check("fct_order_lines", expected, "carga diária")

        # cada etapa grava o que mediu, para uma falha adiante não perder horas de medição
        if "full" in stages:
            self._full(total_lines, expected, check_full)
            self._save()
        if "incremental" in stages:
            self._incremental(check_full)
            self._save()
        if "rowscn" in stages and "incremental" not in stages:
            self._set_indexes(True)
            self._rowscn(check_full)
            self._save()
        if "month" in stages:
            self._set_indexes(True)
            self._month(month)
            self._save()
        return self.results

    def _set_indexes(self, enabled: bool) -> float:
        start = time.perf_counter()
        self.cur.callproc("pkg_bench.set_indexes", [enabled])
        return time.perf_counter() - start

    def _full(
        self, total_lines: int, expected: tuple[Any, ...], check_full: Callable[[], None]
    ) -> None:
        cur = self.cur
        self._set_indexes(False)
        self._v0(total_lines, expected)

        m = Measurement("diaria", "V1", "Lote: BULK COLLECT + FORALL, um commit")
        (written,) = self._measure(m, lambda: self._call("v1_bulk"), self._reset, check_full)
        m.rows_read, m.rows_written = total_lines, int(written)
        save_plan(cur, "bench_v1", "v1_bulk")

        m = Measurement("diaria", "V2", "MERGE único, grava só o que mudou")
        (written,) = self._measure(m, lambda: self._call("v2_merge"), self._reset, check_full)
        m.rows_read, m.rows_written = total_lines, int(written)
        save_plan(cur, "bench_v2", "v2_merge")

    def _incremental(self, check_full: Callable[[], None]) -> None:
        cur = self.cur
        self._set_indexes(False)
        m = Measurement("diaria", "V3", "Incremental, mas trunc() na coluna e sem índices")
        read, written = self._measure(
            m, lambda: self._call("v3_incremental_trunc", outs=2), self._reset, check_full
        )
        m.rows_read, m.rows_written = int(read), int(written)
        save_plan(cur, "bench_v3", "v3_changed_orders")
        save_plan(cur, "bench_incremental", "v3_merge")

        index_seconds = self._set_indexes(True)
        self.progress(f"benchmark: índices criados em {index_seconds:.1f} s")

        # quantos pedidos alterados no dia têm horário anterior à marca: um filtro
        # "updated_at > marca" perderia todos eles
        self._reset()
        cur.execute(_LATE_ORDERS)
        late = int(cur.fetchone()[0])
        self.progress(f"benchmark: {late} pedidos do dia com horário anterior à marca d'água")

        m = Measurement(
            "diaria",
            "V4",
            "Incremental com filtro sem função na coluna e índices",
            note=(
                f"criar os índices levou {index_seconds:.0f} s (uma vez); "
                f"'updated_at > marca' perderia {late} pedidos"
            ),
        )
        read, written = self._measure(
            m, lambda: self._call("v4_incremental_indexed", outs=2), self._reset, check_full
        )
        m.rows_read, m.rows_written = int(read), int(written)
        save_plan(cur, "bench_v4", "v4_changed_orders")
        save_plan(cur, "bench_incremental", "v4_merge")

        self._rowscn(check_full)

    def _rowscn(self, check_full: Callable[[], None]) -> None:
        cur = self.cur
        m = Measurement("diaria", "V4b", "Incremental pelo ORA_ROWSCN (sem índice possível)")
        read, written = self._measure(
            m, lambda: self._call("v4b_incremental_rowscn", outs=2), self._reset, check_full
        )
        m.rows_read, m.rows_written = int(read), int(written)
        save_plan(cur, "bench_v4b", "v4b_changed_orders")

    def _v0(self, total_lines: int, expected: tuple[Any, ...]) -> None:
        m = Measurement(
            "diaria", "V0", "Ingênua: linha a linha, commit por linha, recarga completa"
        )
        self._reset()
        before = _waits(self.cur)
        start = time.perf_counter()
        delete_seconds, written = self._call("v0_naive", self.v0_limit, outs=2)
        elapsed = time.perf_counter() - start
        m.waits = _top_waits(before, _waits(self.cur))
        written = int(written)
        loop_seconds = elapsed - delete_seconds
        if written < total_lines:
            m.estimated = True
            m.seconds = [delete_seconds + total_lines * loop_seconds / written]
            m.note = (
                f"interrompida após {loop_seconds:.0f} s com {written} de {total_lines} linhas "
                f"({written / loop_seconds:.0f} linhas/s); duração projetada"
            )
        else:
            m.seconds = [elapsed]
            self._check("fct_order_lines", expected, "V0")
        m.rows_read, m.rows_written = total_lines, written
        self.progress(f"  V0: {m.seconds[0]:.0f} s {'(projetado)' if m.estimated else ''}")
        self.results.append(m)

    def _month(self, month: date) -> None:
        cur = self.cur
        self._reset()
        cur.callproc("pkg_bench.load_partitioned")
        baseline = fingerprint(cur, "", month)

        m = Measurement("mes", "M1", f"Reprocessar {month:%m/%Y}: tabela comum, delete + insert")
        (written,) = self._measure(
            m,
            lambda: self._call("month_heap", month),
            check=lambda: self._check("fct_order_lines", baseline, "mês, tabela comum"),
        )
        m.rows_written = int(written)
        save_plan(cur, "bench_month_heap", "month_heap_delete")

        m = Measurement(
            "mes", "M2", f"Reprocessar {month:%m/%Y}: partição truncada + insert direto"
        )
        (written,) = self._measure(
            m,
            lambda: self._call("month_partitioned", month),
            check=lambda: self._check("fct_order_lines_part", baseline, "mês, particionada"),
        )
        m.rows_written = int(written)
        save_plan(cur, "bench_month_part", "month_partitioned_insert")

        for version, table in (("Q1", "fct_order_lines"), ("Q2", "fct_order_lines_part")):
            kind = "tabela comum" if table == "fct_order_lines" else "particionada (poda)"
            m = Measurement("consulta", version, f"Total do mês {month:%m/%Y}, {kind}")

            def query(table: str = table) -> list[Any]:
                cur.execute(
                    f"select /*+ bench_{table} */ sum(amount) from {table} "  # noqa: S608
                    "where order_date >= :m and order_date < add_months(:m, 1)",
                    m=month,
                )
                return [cur.fetchone()[0]]

            self._measure(m, query)
            save_plan(cur, f"bench_{table}", f"query_{table}")

    def _save(self) -> None:
        rows = [
            (
                self.run_id,
                m.scenario,
                m.version,
                m.description,
                rep + 1,
                round(seconds, 3),
                m.rows_read,
                m.rows_written,
                "S" if m.estimated else "N",
            )
            for m in self.results
            for rep, seconds in enumerate(m.seconds)
        ]
        self.cur.executemany(
            """insert into bench_results (run_id, scenario, version, description, repetition,
                                          seconds, rows_read, rows_written, estimated)
               values (:1, :2, :3, :4, :5, :6, :7, :8, :9)""",
            rows,
        )
        self.conn.commit()
