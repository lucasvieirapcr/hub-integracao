"""Envio do relatório gerencial por e-mail (e Slack/Teams, se configurado) com SLA.

Cada envio fica em hub_ops.report_deliveries: um registro por dia, com o prazo (7h de
Brasília por padrão) e se foi cumprido. Reenviar o mesmo dia só acontece com force=True
e não muda o horário do primeiro envio, que é o que conta para o SLA.
"""

from __future__ import annotations

import smtplib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from email.message import EmailMessage
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from analytics import report
from integrations.runs import track_run
from integrations.settings import IntegrationSettings

PIPELINE = "analytics"
REPORT_NAME = "relatorio_gerencial"


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    report_date: date
    reference_date: date | None
    status: str
    channels: tuple[str, ...]
    sent_at: datetime | None
    deadline_at: datetime
    sla_met: bool | None
    skipped: bool = False


def sla_deadline(report_date: date, timezone: str, hour: int) -> datetime:
    """Prazo do envio em UTC (com fuso): report_date às `hour` horas no fuso local."""
    local = datetime.combine(report_date, time(hour), tzinfo=ZoneInfo(timezone))
    return local.astimezone(UTC)


def local_today(settings: IntegrationSettings, now: datetime) -> date:
    return now.astimezone(ZoneInfo(settings.report_timezone)).date()


def build_message(settings: IntegrationSettings, data: report.ReportData) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = report.subject(data)
    message["From"] = settings.report_from
    message["To"] = ", ".join(settings.report_recipients)
    message.set_content(report.render_text(data))
    message.add_alternative(report.render_html(data), subtype="html")
    return message


def send_email(
    settings: IntegrationSettings,
    message: EmailMessage,
    smtp_factory: Callable[..., Any] = smtplib.SMTP,
) -> None:
    with smtp_factory(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
        if settings.smtp_starttls:
            smtp.starttls()
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password.get_secret_value())
        smtp.send_message(message)


def post_webhook(url: str, text: str, post: Callable[..., Any] = httpx.post) -> None:
    """Slack e Teams (webhook de entrada) aceitam um JSON com o campo "text"."""
    response = post(url, json={"text": text}, timeout=15)
    response.raise_for_status()


def _already_sent(conn: Any, report_date: date) -> bool:
    with conn.cursor() as cursor:
        cursor.execute(
            "select count(*) from hub_ops.report_deliveries"
            " where report_name = :name and report_date = :day and status = 'SENT'",
            name=REPORT_NAME,
            day=report_date,
        )
        return bool(cursor.fetchone()[0])


def _record(
    conn: Any,
    report_date: date,
    run_id: str,
    status: str,
    channels: tuple[str, ...],
    recipients: int,
    deadline_at: datetime,
    sent_at: datetime | None,
    error: str | None,
) -> tuple[datetime | None, bool | None]:
    """Grava ou atualiza o dia. Devolve o horário do primeiro envio e se cumpriu o SLA."""
    naive = {
        "deadline_at": deadline_at.astimezone(UTC).replace(tzinfo=None),
        "sent_at": sent_at.astimezone(UTC).replace(tzinfo=None) if sent_at else None,
    }
    with conn.cursor() as cursor:
        cursor.execute(
            """
            merge into hub_ops.report_deliveries t
            using (select :name report_name, :day report_date from dual) s
               on (t.report_name = s.report_name and t.report_date = s.report_date)
             when matched then update
                  set t.run_id = :run_id,
                      t.status = case when t.status = 'SENT' then 'SENT' else :status end,
                      t.channels = nvl(:channels, t.channels),
                      t.recipients = :recipients,
                      t.sent_at = nvl(t.sent_at, :sent_at),
                      t.sla_met = case when nvl(t.sent_at, :sent_at) is null then null
                                       when nvl(t.sent_at, :sent_at) <= t.deadline_at then 'Y'
                                       else 'N' end,
                      t.attempts = t.attempts + 1,
                      t.error = :error,
                      t.updated_at = sys_extract_utc(systimestamp)
             when not matched then insert
                  (report_name, report_date, run_id, status, channels, recipients, deadline_at,
                   sent_at, sla_met, error)
                  values (:name, :day, :run_id, :status, :channels, :recipients, :deadline_at,
                          :sent_at,
                          case when :sent_at is null then null
                               when :sent_at <= :deadline_at then 'Y' else 'N' end,
                          :error)
            """,
            name=REPORT_NAME,
            day=report_date,
            run_id=run_id,
            status=status,
            channels=",".join(channels) or None,
            recipients=recipients,
            error=error[:4000] if error else None,
            **naive,
        )
        cursor.execute(
            "select sent_at, sla_met from hub_ops.report_deliveries"
            " where report_name = :name and report_date = :day",
            name=REPORT_NAME,
            day=report_date,
        )
        first_sent, sla = cursor.fetchone()
    conn.commit()
    first = first_sent.replace(tzinfo=UTC) if first_sent else None
    return first, (None if sla is None else sla == "Y")


def deliver_report(
    conn: Any,
    settings: IntegrationSettings,
    report_date: date | None = None,
    force: bool = False,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    smtp_factory: Callable[..., Any] = smtplib.SMTP,
    post: Callable[..., Any] = httpx.post,
) -> DeliveryResult:
    """Monta e envia o relatório do dia; idempotente por dia (salvo force=True)."""
    report_date = report_date or local_today(settings, now())
    deadline = sla_deadline(report_date, settings.report_timezone, settings.report_deadline_hour)
    if not force and _already_sent(conn, report_date):
        return DeliveryResult(report_date, None, "SENT", (), None, deadline, None, skipped=True)

    channels: list[str] = []
    data: report.ReportData | None = None
    with track_run(conn, PIPELINE, "analytics.report") as run:
        try:
            data = report.load_report_data(conn, report_date)
            run.rows_read = data.orders
            send_email(settings, build_message(settings, data), smtp_factory)
            channels.append("email")
            webhook = settings.report_webhook_url.get_secret_value()
            if webhook:
                post_webhook(webhook, report.render_text(data), post)
                channels.append("webhook")
        except Exception as error:
            _record(
                conn,
                report_date,
                run.run_id,
                "FAILED",
                tuple(channels),
                len(settings.report_recipients),
                deadline,
                None,
                f"{type(error).__name__}: {error}",
            )
            raise
        sent_at, sla_met = _record(
            conn,
            report_date,
            run.run_id,
            "SENT",
            tuple(channels),
            len(settings.report_recipients),
            deadline,
            now(),
            None,
        )
        run.rows_written = 1
    return DeliveryResult(
        report_date, data.reference_date, "SENT", tuple(channels), sent_at, deadline, sla_met
    )
