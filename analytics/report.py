"""Relatório gerencial diário: lê as tabelas de analytics e monta o e-mail (HTML e texto).

O gráfico é feito com barras de tabela HTML, não SVG nem imagem: vários clientes de
e-mail (Gmail, Outlook) bloqueiam SVG e imagens embutidas por padrão.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from html import escape
from typing import Any

BUCKETS = ("VENCIDO", "0-30", "31-60", "61-90")

ISSUE_LABELS = {
    "B2B_NOT_IN_ERP": "Pago na loja B2B e ausente no ERP",
    "ORDER_WITHOUT_PAYMENT": "Pedido B2B sem pagamento",
    "AMOUNT_MISMATCH": "Valor pago diferente do pedido",
    "INVOICED_WITHOUT_PAYMENT": "Faturado com pagamento recusado",
    "REFUND_WITH_ACTIVE_INVOICE": "Estorno com nota fiscal ativa",
    "ORDER_NOT_INVOICED": "Pedido sem nota fiscal no prazo",
}


def issue_label(issue_type: str) -> str:
    return ISSUE_LABELS.get(issue_type, issue_type)


class NoDataError(RuntimeError):
    """Não há pedidos no dw até a data do relatório."""


@dataclass(frozen=True, slots=True)
class Line:
    label: str
    amount: Decimal
    count: int = 0


@dataclass(frozen=True, slots=True)
class Issue:
    issue_type: str
    severity: str
    reference: str
    expected: Decimal | None
    observed: Decimal | None
    description: str


@dataclass(frozen=True, slots=True)
class ExpiringLot:
    warehouse: str
    product: str
    lot_number: str
    expires_on: date
    quantity: int
    value: Decimal


@dataclass(slots=True)
class ReportData:
    delivery_date: date
    reference_date: date
    orders: int
    net_amount: Decimal
    cancelled_orders: int
    net_amount_week_before: Decimal
    last_days: list[Line] = field(default_factory=list)
    by_channel: list[Line] = field(default_factory=list)
    by_region: list[Line] = field(default_factory=list)
    top_categories: list[Line] = field(default_factory=list)
    open_issues: list[Line] = field(default_factory=list)
    new_issues: list[Issue] = field(default_factory=list)
    expiry: list[Line] = field(default_factory=list)
    expiring_lots: list[ExpiringLot] = field(default_factory=list)

    @property
    def change_vs_week_before(self) -> float | None:
        if not self.net_amount_week_before:
            return None
        return float(self.net_amount / self.net_amount_week_before - 1)

    @property
    def critical_open(self) -> int:
        return sum(line.count for line in self.open_issues if line.label.endswith("(crítica)"))


# ---------------------------------------------------------------------- leitura


def _rows(conn: Any, sql: str, **binds: Any) -> list[tuple[Any, ...]]:
    with conn.cursor() as cursor:
        cursor.execute(sql, binds)
        return list(cursor.fetchall())


def _dec(value: Any) -> Decimal:
    return Decimal(str(value or 0))


def _day(value: Any) -> date:
    return value.date() if hasattr(value, "date") else value  # type: ignore[no-any-return]


def reference_day(conn: Any, delivery_date: date) -> date:
    """Último dia com pedidos antes da data de envio (o relatório das 7h é do dia anterior)."""
    rows = _rows(
        conn,
        "select max(order_date_key) from hub_dw.fct_orders where order_date_key <= :limit_key",
        limit_key=int(f"{delivery_date - timedelta(days=1):%Y%m%d}"),
    )
    key = rows[0][0] if rows else None
    if key is None:
        raise NoDataError(f"nenhum pedido no dw até {delivery_date - timedelta(days=1)}")
    text = str(int(key))
    return date(int(text[:4]), int(text[4:6]), int(text[6:]))


def load_report_data(conn: Any, delivery_date: date) -> ReportData:
    ref = reference_day(conn, delivery_date)
    ref_key = int(f"{ref:%Y%m%d}")

    orders, net, cancelled = _rows(
        conn,
        """
        select count(case when status <> 'CANCELLED' then 1 end),
               nvl(sum(case when status <> 'CANCELLED' then total_amount end), 0),
               count(case when status = 'CANCELLED' then 1 end)
          from hub_dw.fct_orders where order_date_key = :ref_key
        """,
        ref_key=ref_key,
    )[0]
    week_before = _rows(
        conn,
        "select nvl(sum(net_amount), 0) from hub_analytics.daily_sales_close where sales_date = :day",
        day=ref - timedelta(days=7),
    )[0][0]

    data = ReportData(
        delivery_date=delivery_date,
        reference_date=ref,
        orders=int(orders),
        net_amount=_dec(net),
        cancelled_orders=int(cancelled),
        net_amount_week_before=_dec(week_before),
    )

    by_day = dict(
        _rows(
            conn,
            """
            select sales_date, sum(net_amount) from hub_analytics.daily_sales_close
             where sales_date between :first_day and :last_day group by sales_date
            """,
            first_day=ref - timedelta(days=6),
            last_day=ref,
        )
    )
    by_day = {_day(day): amount for day, amount in by_day.items()}
    data.last_days = [
        Line(f"{day:%d/%m}", _dec(by_day.get(day)))
        for day in (ref - timedelta(days=offset) for offset in range(6, -1, -1))
    ]

    def grouped(column: str, limit: int) -> list[Line]:
        # column vem de uma lista fixa abaixo, nunca do usuário
        rows = _rows(
            conn,
            f"""
            select {column}, sum(net_amount), sum(quantity)
              from hub_analytics.daily_sales_close where sales_date = :ref
             group by {column} order by 2 desc fetch first {limit} rows only
            """,  # noqa: S608
            ref=ref,
        )
        return [Line(str(label), _dec(amount), int(qty or 0)) for label, amount, qty in rows]

    data.by_channel = grouped("channel", 10)
    data.by_region = grouped("region", 10)
    data.top_categories = grouped("category", 5)

    data.open_issues = [
        Line(
            f"{issue_label(issue_type)} ({'crítica' if severity == 'CRITICAL' else 'aviso'})",
            _dec(amount),
            int(n),
        )
        for issue_type, severity, n, amount in _rows(
            conn,
            """
            select issue_type, severity, count(*), sum(nvl(expected_amount, 0))
              from hub_analytics.reconciliation_issues where resolved_at is null
             group by issue_type, severity order by severity, 3 desc
            """,
        )
    ]
    data.new_issues = [
        Issue(
            t, s, str(ref_value or "-"), e if e is None else _dec(e), o if o is None else _dec(o), d
        )
        for t, s, ref_value, e, o, d in _rows(
            conn,
            """
            select issue_type, severity, nvl(order_ref, to_char(order_id)), expected_amount,
                   observed_amount, description
              from hub_analytics.reconciliation_issues
             where resolved_at is null
               and first_detected_at >= sys_extract_utc(systimestamp) - interval '1' day
             order by severity, first_detected_at desc fetch first 10 rows only
            """,
        )
    ]

    snapshot = _rows(conn, "select max(snapshot_date) from hub_analytics.inventory_expiry")[0][0]
    if snapshot is not None:
        found = {
            bucket: Line(bucket, _dec(value), int(lots))
            for bucket, lots, value in _rows(
                conn,
                """
                select expiry_bucket, count(*), sum(stock_value) from hub_analytics.inventory_expiry
                 where snapshot_date = :snapshot group by expiry_bucket
                """,
                snapshot=snapshot,
            )
        }
        data.expiry = [found.get(bucket, Line(bucket, Decimal(0), 0)) for bucket in BUCKETS]
        data.expiring_lots = [
            ExpiringLot(w, p, lot, _day(exp), int(qty), _dec(value))
            for w, p, lot, exp, qty, value in _rows(
                conn,
                """
                select warehouse_code, description, lot_number, expires_on, qty_on_hand, stock_value
                  from hub_analytics.inventory_expiry
                 where snapshot_date = :snapshot and expiry_bucket = '0-30'
                 order by stock_value desc fetch first 10 rows only
                """,
                snapshot=snapshot,
            )
        ]
    return data


# ---------------------------------------------------------------------- formatação


def brl(value: Decimal | float) -> str:
    text = f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"R$ {text}"


def percent(value: float | None) -> str:
    if value is None:
        return "sem base"
    return f"{value:+.1%}".replace(".", ",")


def subject(data: ReportData) -> str:
    alert = f" | {data.critical_open} divergência(s) crítica(s)" if data.critical_open else ""
    return f"Relatório gerencial {data.reference_date:%d/%m/%Y} | Distribuidora Exemplo{alert}"


CSS = {
    "table": "border-collapse:collapse;width:100%;margin:6px 0 18px;font-size:13px",
    "th": "text-align:left;border-bottom:2px solid #1f3a5f;padding:4px 6px;color:#1f3a5f",
    "th_num": "text-align:right;border-bottom:2px solid #1f3a5f;padding:4px 6px;color:#1f3a5f",
    "td": "border-bottom:1px solid #e3e7ee;padding:4px 6px",
    "num": "border-bottom:1px solid #e3e7ee;padding:4px 6px;text-align:right;white-space:nowrap",
    "h2": "font-size:16px;color:#1f3a5f;margin:18px 0 4px",
}


def _table(headers: list[str], rows: list[list[str]], numeric: set[int]) -> str:
    head = "".join(
        f'<th style="{CSS["th_num"] if i in numeric else CSS["th"]}">{escape(h)}</th>'
        for i, h in enumerate(headers)
    )
    body = "".join(
        "<tr>"
        + "".join(
            f'<td style="{CSS["num"] if i in numeric else CSS["td"]}">{escape(cell)}</td>'
            for i, cell in enumerate(row)
        )
        + "</tr>"
        for row in rows
    )
    return f'<table style="{CSS["table"]}"><tr>{head}</tr>{body}</table>'


def bar_chart(lines: list[Line], width_px: int = 320) -> str:
    """Barras horizontais feitas com células de tabela (funciona em qualquer cliente de e-mail)."""
    top = max((line.amount for line in lines), default=Decimal(0))
    rows = []
    for line in lines:
        width = int(width_px * line.amount / top) if top else 0
        bar = (
            f'<div style="background:#2e6fb7;height:14px;width:{max(width, 1)}px"></div>'
            if width
            else ""
        )
        rows.append(
            f'<tr><td style="{CSS["td"]};width:48px">{escape(line.label)}</td>'
            f'<td style="{CSS["td"]};width:{width_px + 10}px">{bar}</td>'
            f'<td style="{CSS["num"]}">{escape(brl(line.amount))}</td></tr>'
        )
    return f'<table style="{CSS["table"]}">{"".join(rows)}</table>'


def _share(lines: list[Line]) -> list[list[str]]:
    total = sum((line.amount for line in lines), Decimal(0))
    return [
        [
            line.label,
            brl(line.amount),
            f"{line.count:,}".replace(",", "."),
            percent(float(line.amount / total)).lstrip("+") if total else "-",
        ]
        for line in lines
    ]


def render_html(data: ReportData) -> str:
    parts = [
        '<div style="font-family:Segoe UI,Arial,sans-serif;color:#1d2433;max-width:680px">',
        f'<h1 style="font-size:20px;color:#1f3a5f;margin:0">Relatório gerencial | '
        f"{data.reference_date:%d/%m/%Y}</h1>",
        '<p style="margin:4px 0 14px;color:#5b6475">Distribuidora Exemplo (dados fictícios). '
        f"Gerado em {data.delivery_date:%d/%m/%Y} a partir do dw do hub.</p>",
        f'<h2 style="{CSS["h2"]}">Resumo do dia</h2>',
        _table(
            ["Indicador", "Valor"],
            [
                ["Pedidos válidos", f"{data.orders:,}".replace(",", ".")],
                ["Faturamento líquido", brl(data.net_amount)],
                [
                    "Variação contra o mesmo dia da semana anterior",
                    percent(data.change_vs_week_before),
                ],
                ["Pedidos cancelados", str(data.cancelled_orders)],
                ["Divergências críticas em aberto", str(data.critical_open)],
            ],
            {1},
        ),
        f'<h2 style="{CSS["h2"]}">Vendas dos últimos 7 dias</h2>',
        bar_chart(data.last_days),
        f'<h2 style="{CSS["h2"]}">Por canal</h2>',
        _table(["Canal", "Valor", "Unidades", "Participação"], _share(data.by_channel), {1, 2, 3}),
        f'<h2 style="{CSS["h2"]}">Por região</h2>',
        _table(["Região", "Valor", "Unidades", "Participação"], _share(data.by_region), {1, 2, 3}),
        f'<h2 style="{CSS["h2"]}">Categorias que mais venderam</h2>',
        _table(
            ["Categoria", "Valor", "Unidades", "Participação"],
            _share(data.top_categories),
            {1, 2, 3},
        ),
        f'<h2 style="{CSS["h2"]}">Conciliação pedido x pagamento x nota</h2>',
    ]
    if data.open_issues:
        parts.append(
            _table(
                ["Divergência em aberto", "Quantidade", "Valor envolvido"],
                [[line.label, str(line.count), brl(line.amount)] for line in data.open_issues],
                {1, 2},
            )
        )
    else:
        parts.append("<p>Nenhuma divergência em aberto.</p>")
    if data.new_issues:
        parts.append('<p style="margin:0"><b>Novas nas últimas 24 horas</b></p>')
        parts.append(
            _table(
                ["Tipo", "Pedido", "Esperado", "Encontrado"],
                [
                    [
                        issue_label(issue.issue_type),
                        issue.reference,
                        brl(issue.expected) if issue.expected is not None else "-",
                        brl(issue.observed) if issue.observed is not None else "-",
                    ]
                    for issue in data.new_issues
                ],
                {2, 3},
            )
        )
    parts.append(f'<h2 style="{CSS["h2"]}">Estoque e validade</h2>')
    if data.expiry:
        labels = {
            "VENCIDO": "Vencidos com saldo",
            "0-30": "Vencem em até 30 dias",
            "31-60": "Vencem em 31 a 60 dias",
            "61-90": "Vencem em 61 a 90 dias",
        }
        parts.append(
            _table(
                ["Faixa", "Lotes", "Valor em estoque"],
                [[labels[line.label], str(line.count), brl(line.amount)] for line in data.expiry],
                {1, 2},
            )
        )
    if data.expiring_lots:
        parts.append('<p style="margin:0"><b>Lotes de maior valor vencendo em até 30 dias</b></p>')
        parts.append(
            _table(
                ["Depósito", "Produto", "Lote", "Vence em", "Unidades", "Valor"],
                [
                    [
                        lot.warehouse,
                        lot.product,
                        lot.lot_number,
                        f"{lot.expires_on:%d/%m/%Y}",
                        str(lot.quantity),
                        brl(lot.value),
                    ]
                    for lot in data.expiring_lots
                ],
                {4, 5},
            )
        )
    parts.append(
        '<p style="color:#8a93a3;font-size:11px">Enviado automaticamente pelo Hub de Integração. '
        "Divergências e lotes vêm de hub_analytics; detalhes no runbook.</p></div>"
    )
    return "\n".join(parts)


def render_text(data: ReportData) -> str:
    """Versão em texto puro (parte alternativa do e-mail e mensagem do Slack/Teams)."""
    lines = [
        f"Relatório gerencial {data.reference_date:%d/%m/%Y} | Distribuidora Exemplo",
        f"Pedidos válidos: {data.orders} | Faturamento líquido: {brl(data.net_amount)}"
        f" ({percent(data.change_vs_week_before)} contra a semana anterior)",
        f"Cancelados: {data.cancelled_orders} | Divergências críticas em aberto: {data.critical_open}",
    ]
    if data.expiry:
        soon = next((line for line in data.expiry if line.label == "0-30"), None)
        if soon:
            lines.append(f"Lotes vencendo em até 30 dias: {soon.count} ({brl(soon.amount)})")
    return "\n".join(lines)
