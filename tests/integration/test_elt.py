"""ELT completo contra o Oracle: a segunda execução não grava nada e as regras críticas passam."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from integrations import elt
from integrations.db import connect
from integrations.settings import IntegrationSettings

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    connection = connect(IntegrationSettings())
    yield connection
    connection.close()


def test_second_run_writes_nothing(conn: Any) -> None:
    elt.run_elt(conn, report=lambda _: None)
    second = elt.run_elt(conn, report=lambda _: None)
    written = {run.step: run.rows_written for run in second}
    assert written == dict.fromkeys(written, 0)


def test_critical_quality_rules_pass(conn: Any) -> None:
    result = elt.run_quality_checks(conn, report=lambda _: None)
    assert result.failed_critical == 0
