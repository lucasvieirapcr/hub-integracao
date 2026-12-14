"""Relatório gerencial sem banco: SLA, formatação, HTML, envio e rotinas."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from email.message import EmailMessage
from typing import Any

import pytest

from analytics import delivery, report, routines
from integrations.runs import Run
from integrations.settings import IntegrationSettings


def make_data(**changes: Any) -> report.ReportData:
    data = report.ReportData(
        delivery_date=date(2026, 12, 14),
        reference_date=date(2026, 12, 13),
        orders=120,
        net_amount=Decimal("15000.50"),
        cancelled_orders=3,
        net_amount_week_before=Decimal("12000.40"),
        last_days=[report.Line("12/12", Decimal(100)), report.Line("13/12", Decimal(50))],
        by_channel=[report.Line("B2B", Decimal(75), 10), report.Line("PHONE", Decimal(25), 4)],
        open_issues=[report.Line("Valor pago diferente do pedido (crítica)", Decimal(10), 2)],
        expiry=[report.Line(bucket, Decimal(0), 0) for bucket in report.BUCKETS],
    )
    for name, value in changes.items():
        setattr(data, name, value)
    return data


def settings(**overrides: Any) -> IntegrationSettings:
    values: dict[str, Any] = {"report_to": "a@exemplo.test, b@exemplo.test"} | overrides
    return IntegrationSettings(_env_file=None, **values)


# ---------------------------------------------------------------------- SLA


def test_deadline_is_7h_in_brasilia_converted_to_utc() -> None:
    deadline = delivery.sla_deadline(date(2026, 12, 14), "America/Sao_Paulo", 7)
    assert deadline == datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def test_delivery_day_follows_local_time_not_utc() -> None:
    # 01h UTC do dia 15 ainda é dia 14 em Brasília
    assert delivery.local_today(settings(), datetime(2026, 12, 15, 1, 0, tzinfo=UTC)) == date(
        2026, 12, 14
    )


# ---------------------------------------------------------------------- formatação


def test_brl_uses_brazilian_separators() -> None:
    assert report.brl(Decimal("1234567.8")) == "R$ 1.234.567,80"


def test_change_against_week_before() -> None:
    data = make_data(net_amount=Decimal(110), net_amount_week_before=Decimal(100))
    assert data.change_vs_week_before == pytest.approx(0.10)
    assert make_data(net_amount_week_before=Decimal(0)).change_vs_week_before is None


def test_subject_warns_about_critical_issues() -> None:
    assert "2 divergência(s) crítica(s)" in report.subject(make_data())
    assert "divergência" not in report.subject(make_data(open_issues=[]))


def test_html_escapes_values_from_the_database() -> None:
    html = report.render_html(make_data(top_categories=[report.Line("<script>", Decimal(1), 1)]))
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_bar_width_is_proportional_to_the_amount() -> None:
    html = report.bar_chart([report.Line("a", Decimal(100)), report.Line("b", Decimal(25))], 200)
    assert "width:200px" in html
    assert "width:50px" in html


def test_day_without_sales_has_no_bar() -> None:
    html = report.bar_chart([report.Line("a", Decimal(0))])
    assert "background" not in html


def test_issue_types_are_shown_in_portuguese() -> None:
    assert report.issue_label("AMOUNT_MISMATCH") == "Valor pago diferente do pedido"
    assert report.issue_label("NOVO_TIPO") == "NOVO_TIPO"


# ---------------------------------------------------------------------- envio


class FakeSmtp:
    sent: list[EmailMessage]

    def __init__(self, host: str, port: int, timeout: int) -> None:
        self.address = (host, port)
        self.logged_in: tuple[str, str] | None = None
        self.tls = False

    def __enter__(self) -> FakeSmtp:
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def starttls(self) -> None:
        self.tls = True

    def login(self, user: str, password: str) -> None:
        self.logged_in = (user, password)

    def send_message(self, message: EmailMessage) -> None:
        FakeSmtp.sent.append(message)


def test_message_has_text_and_html_and_all_recipients() -> None:
    message = delivery.build_message(settings(), make_data())
    assert message["To"] == "a@exemplo.test, b@exemplo.test"
    types = [part.get_content_type() for part in message.iter_parts()]
    assert types == ["text/plain", "text/html"]


def test_send_email_without_login_when_no_user() -> None:
    FakeSmtp.sent = []
    created: list[FakeSmtp] = []

    def factory(*args: Any, **kwargs: Any) -> FakeSmtp:
        smtp = FakeSmtp(*args, **kwargs)
        created.append(smtp)
        return smtp

    delivery.send_email(settings(), EmailMessage(), factory)
    assert len(FakeSmtp.sent) == 1
    assert created[0].logged_in is None
    assert created[0].address == ("127.0.0.1", 1025)


def test_webhook_posts_text_and_raises_on_http_error() -> None:
    calls: list[dict[str, Any]] = []

    class Response:
        def __init__(self, ok: bool) -> None:
            self.ok = ok

        def raise_for_status(self) -> None:
            if not self.ok:
                raise RuntimeError("500")

    def post(url: str, json: dict[str, Any], timeout: int) -> Response:
        calls.append(json)
        return Response(ok=url.endswith("/ok"))

    delivery.post_webhook("https://hooks.exemplo.test/ok", "texto", post)
    assert calls == [{"text": "texto"}]
    with pytest.raises(RuntimeError):
        delivery.post_webhook("https://hooks.exemplo.test/erro", "texto", post)


# ---------------------------------------------------------------------- rotinas


def test_routines_call_the_package_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[tuple[str, date | None]] = []

    @contextmanager
    def fake_track_run(_: Any, pipeline: str, step: str) -> Iterator[Run]:
        yield Run(pipeline, step)

    def fake_run_routine(_: Any, name: str, run: Run, __: Any, date_to: date | None) -> None:
        called.append((routines.procedure(name), date_to))

    monkeypatch.setattr(routines, "track_run", fake_track_run)
    monkeypatch.setattr(routines, "run_routine", fake_run_routine)
    routines.run_analytics(object(), date_to=date(2026, 11, 12), report=lambda _: None)
    assert [name for name, _ in called] == [
        "hub_analytics.pkg_analytics.refresh_daily_sales",
        "hub_analytics.pkg_analytics.refresh_reconciliation",
        "hub_analytics.pkg_analytics.refresh_inventory_expiry",
    ]
    assert {day for _, day in called} == {date(2026, 11, 12)}


def test_unknown_routine_is_refused() -> None:
    with pytest.raises(ValueError):
        routines.procedure("drop_table")
