"""Tarefas chamadas pelo Airflow, sem banco: parâmetros, etapa desconhecida e regra crítica."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest

from integrations import elt, orchestration
from integrations.runs import Run


@pytest.fixture
def fake_db(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    @contextmanager
    def fake_connection(_: Any) -> Iterator[tuple[object, object]]:
        yield object(), object()

    def fake_run_elt(_: Any, date_from: Any, date_to: Any, only: Any, report: Any) -> list[Run]:
        calls.append({"from": date_from, "to": date_to, "only": only})
        run = Run("elt", only[0])
        run.rows_written = 3
        return [run]

    monkeypatch.setattr(orchestration, "_connection", fake_connection)
    monkeypatch.setattr(elt, "run_elt", fake_run_elt)
    return calls


def test_elt_step_runs_only_that_step(fake_db: list[dict[str, Any]]) -> None:
    summary = orchestration.elt_step("dw.fct_orders")
    assert fake_db == [{"from": None, "to": None, "only": ("dw.fct_orders",)}]
    assert summary["step"] == "dw.fct_orders"
    assert summary["written"] == 3


def test_elt_step_parses_dates_from_airflow_params(fake_db: list[dict[str, Any]]) -> None:
    orchestration.elt_step("stg.orders", "2026-11-01", "2026-11-03")
    assert fake_db[0]["from"] == date(2026, 11, 1)
    assert fake_db[0]["to"] == date(2026, 11, 3)


def test_empty_param_means_incremental(fake_db: list[dict[str, Any]]) -> None:
    orchestration.elt_step("stg.orders", "", "")
    assert fake_db[0]["from"] is None


def test_unknown_step_is_refused(fake_db: list[dict[str, Any]]) -> None:
    with pytest.raises(ValueError, match="desconhecida"):
        orchestration.elt_step("dw.fct_nada")
    assert fake_db == []


@pytest.mark.parametrize(("critical", "raises"), [(0, False), (2, True)])
def test_quality_fails_the_task_only_on_critical(
    monkeypatch: pytest.MonkeyPatch, fake_db: Any, critical: int, raises: bool
) -> None:
    monkeypatch.setattr(elt, "run_quality_checks", lambda *_, **__: elt.QualityResult(critical, 1))
    if raises:
        with pytest.raises(orchestration.DataQualityError):
            orchestration.quality_checks()
    else:
        assert orchestration.quality_checks() == {"failed_critical": 0, "failed_warning": 1}


def test_dw_dependencies_point_to_known_steps() -> None:
    for step, upstream in elt.DW_UPSTREAM.items():
        assert step in elt.DW_STEPS
        assert set(upstream) <= set(elt.DW_STEPS)
        # quem vem antes também aparece antes na execução em sequência (make elt)
        assert all(elt.DW_STEPS.index(u) < elt.DW_STEPS.index(step) for u in upstream)
