"""Orquestração do ELT sem banco: ordem das etapas, filtros e parâmetros de backfill."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest

from integrations import elt
from integrations.runs import Run


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, date | None, date | None]]:
    recorded: list[tuple[str, date | None, date | None]] = []

    @contextmanager
    def fake_track_run(_: Any, pipeline: str, step: str) -> Iterator[Run]:
        yield Run(pipeline, step)

    def fake_run_step(_: Any, step: elt.Step, run: Run, date_from: Any, date_to: Any) -> None:
        recorded.append((step.procedure, date_from, date_to))
        run.rows_read = 1

    monkeypatch.setattr(elt, "track_run", fake_track_run)
    monkeypatch.setattr(elt, "run_step", fake_run_step)
    return recorded


def test_runs_stg_before_dw_and_dimensions_before_facts(calls: list[Any]) -> None:
    elt.run_elt(object(), report=lambda _: None)
    procedures = [name for name, _, _ in calls]
    assert procedures[0] == "hub_stg.pkg_load_stg.load_municipalities"
    assert procedures.index("hub_stg.pkg_load_stg.load_supplier_prices") < procedures.index(
        "hub_dw.pkg_load_dw.load_dim_date"
    )
    assert procedures.index("hub_dw.pkg_load_dw.load_dim_customer") < procedures.index(
        "hub_dw.pkg_load_dw.load_fct_orders"
    )
    assert len(procedures) == len(elt.STG_STEPS) + len(elt.DW_STEPS)


def test_only_filters_by_layer_or_step(calls: list[Any]) -> None:
    elt.run_elt(object(), only=("dw", "stg.orders"), report=lambda _: None)
    procedures = [name for name, _, _ in calls]
    assert procedures[0] == "hub_stg.pkg_load_stg.load_orders"
    assert all(name.startswith("hub_dw") for name in procedures[1:])


def test_backfill_dates_reach_every_step(calls: list[Any]) -> None:
    elt.run_elt(object(), date(2026, 11, 1), date(2026, 11, 3), report=lambda _: None)
    assert {(start, end) for _, start, end in calls} == {(date(2026, 11, 1), date(2026, 11, 3))}


@pytest.mark.parametrize(
    ("date_from", "date_to"),
    [(date(2026, 11, 1), None), (None, date(2026, 11, 1)), (date(2026, 11, 2), date(2026, 11, 1))],
)
def test_invalid_backfill_is_refused(
    calls: list[Any], date_from: date | None, date_to: date | None
) -> None:
    with pytest.raises(ValueError):
        elt.run_elt(object(), date_from, date_to, report=lambda _: None)
    assert calls == []


def test_failed_step_stops_the_following(monkeypatch: pytest.MonkeyPatch, calls: list[Any]) -> None:
    def failing(_: Any, step: elt.Step, run: Run, *__: Any) -> None:
        calls.append((step.procedure, None, None))
        if step.name == "orders":
            raise RuntimeError("ORA-00001")

    monkeypatch.setattr(elt, "run_step", failing)
    with pytest.raises(RuntimeError):
        elt.run_elt(object(), report=lambda _: None)
    assert calls[-1][0] == "hub_stg.pkg_load_stg.load_orders"
