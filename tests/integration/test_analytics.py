"""Rotinas analíticas e envio do relatório contra o Oracle (SMTP falso)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from email.message import EmailMessage
from typing import Any

import pytest

from analytics import delivery, routines
from integrations import elt
from integrations.db import connect
from integrations.settings import IntegrationSettings

pytestmark = pytest.mark.integration

# Dia de envio só dos testes, apagado no fim.
TEST_DAY = date(2099, 1, 2)


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    connection = connect(IntegrationSettings())
    # os testes de integração rodam em ordem alfabética: garante o dw carregado antes
    elt.run_elt(connection, report=lambda _: None)
    yield connection
    with connection.cursor() as cursor:
        cursor.execute(
            "delete from hub_ops.report_deliveries where report_date = :day", day=TEST_DAY
        )
    connection.commit()
    connection.close()


class Smtp:
    sent: list[EmailMessage] = []  # noqa: RUF012

    def __init__(self, *_: Any, **__: Any) -> None:
        pass

    def __enter__(self) -> Smtp:
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def send_message(self, message: EmailMessage) -> None:
        Smtp.sent.append(message)


class BrokenSmtp(Smtp):
    def send_message(self, message: EmailMessage) -> None:
        raise ConnectionRefusedError("SMTP fora do ar")


def test_second_run_of_the_routines_writes_nothing(conn: Any) -> None:
    routines.run_analytics(conn, report=lambda _: None)
    second = routines.run_analytics(conn, report=lambda _: None)
    assert {run.step: run.rows_written for run in second} == {
        f"analytics.{name}": 0 for name in routines.ROUTINES
    }


def test_failed_send_is_recorded_and_then_sent_once(conn: Any) -> None:
    settings = IntegrationSettings()
    with pytest.raises(ConnectionRefusedError):
        delivery.deliver_report(conn, settings, TEST_DAY, smtp_factory=BrokenSmtp)
    with conn.cursor() as cursor:
        cursor.execute(
            "select status, sent_at from hub_ops.report_deliveries"
            " where report_name = :name and report_date = :day",
            name=delivery.REPORT_NAME,
            day=TEST_DAY,
        )
        assert cursor.fetchone() == ("FAILED", None)

    Smtp.sent = []
    sent_time = datetime(2099, 1, 2, 9, 30, tzinfo=UTC)  # 6h30 em Brasília
    result = delivery.deliver_report(
        conn, settings, TEST_DAY, smtp_factory=Smtp, now=lambda: sent_time
    )
    assert result.status == "SENT"
    assert result.sla_met is True
    assert len(Smtp.sent) == 1

    again = delivery.deliver_report(conn, settings, TEST_DAY, smtp_factory=Smtp)
    assert again.skipped
    assert len(Smtp.sent) == 1


def test_resend_keeps_the_first_send_time_for_the_sla(conn: Any) -> None:
    late = datetime(2099, 1, 2, 15, 0, tzinfo=UTC)
    result = delivery.deliver_report(
        conn, IntegrationSettings(), TEST_DAY, force=True, smtp_factory=Smtp, now=lambda: late
    )
    assert result.sent_at == datetime(2099, 1, 2, 9, 30, tzinfo=UTC)
    assert result.sla_met is True
