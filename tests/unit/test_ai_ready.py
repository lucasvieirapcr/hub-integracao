from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from ai_ready.dictionary import Column, Table, _type, missing_comments, render_markdown
from ai_ready.lineage import LineageReport, Step, brl, render_text


def _tables() -> list[Table]:
    return [
        Table(
            "HUB_AI_READY",
            "V_PRODUCTS",
            "VIEW",
            "Catálogo de produtos.",
            [
                Column("PRODUCT_CODE", "VARCHAR2(20)", False, "Código do produto."),
                Column("LIST_PRICE", "NUMBER(12, 2)", True, "Preço | de lista."),
            ],
        ),
        Table(
            "HUB_DW",
            "FCT_ORDERS",
            "TABLE",
            "",
            [Column("ORDER_ID", "NUMBER(12)", False, "")],
        ),
        Table("HUB_DW", "LOAD_WATERMARKS", "TABLE", "", [Column("LAST_SCN", "NUMBER", True, "")]),
    ]


def test_missing_comments_lists_tables_and_columns_but_skips_internal_tables() -> None:
    assert missing_comments(_tables()) == ["HUB_DW.FCT_ORDERS", "HUB_DW.FCT_ORDERS.ORDER_ID"]


def test_render_markdown_has_one_section_per_schema_and_escapes_pipes() -> None:
    text = render_markdown(_tables())
    assert text.index("## hub_ai_ready") < text.index("## hub_dw")
    assert "- [v_products](#v_products) (visão)" in text
    assert "| list_price | NUMBER(12, 2) | sim | Preço \\| de lista. |" in text
    assert "| order_id | NUMBER(12) | não | - |" in text
    assert text.endswith("\n") and not text.endswith("\n\n")


def test_oracle_types_are_written_like_the_ddl() -> None:
    assert _type("NUMBER", 22, 14, 2) == "NUMBER(14, 2)"
    assert _type("NUMBER", 22, 12, 0) == "NUMBER(12)"
    assert _type("NUMBER", 22, None, None) == "NUMBER"
    assert _type("VARCHAR2", 40, None, None) == "VARCHAR2(40)"
    assert _type("VECTOR", 0, None, None) == "VECTOR"


def test_lineage_report_compares_report_and_dw_and_groups_by_layer() -> None:
    finished = datetime(2026, 11, 13, 6, 5)
    report = LineageReport(
        date(2026, 11, 12),
        "B2B",
        Decimal("1234.50"),
        Decimal("1234.50"),
        3,
        [
            Step("dw", "dw.fct_orders", "aaaaaaaa-1111", finished, 3),
            Step("stg", "stg.orders", "bbbbbbbb-2222", finished, 3),
            Step("origem", "sync.b2b_store.orders", "cccccccc-3333", None, 3),
        ],
    )
    assert report.matches
    text = render_text(report)
    assert "Vendas de 12/11/2026 no canal B2B" in text
    assert "R$ 1.234,50 [confere]" in text
    assert "execução aaaaaaaa  13/11 06:05  3 pedido(s)" in text
    assert "sync.b2b_store.orders" in text and "sem registro" in text
    assert text.index("  dw") < text.index("  stg") < text.index("  origem")


def test_lineage_flags_a_difference_between_report_and_dw() -> None:
    report = LineageReport(date(2026, 11, 12), "PHONE", Decimal("10"), Decimal("9.99"), 1)
    assert not report.matches
    assert "NÃO CONFERE" in render_text(report)
    assert brl(Decimal("1234567.8")) == "R$ 1.234.567,80"


def test_search_eval_counts_a_hit_when_the_category_is_in_the_top_three() -> None:
    from ai_ready.search import Match
    from ai_ready.search_eval import evaluate
    from ai_ready.search_eval import render_markdown as render_eval

    def fake(question: str) -> list[Match]:
        category = "ANALGESICO" if "dor" in question else "HIGIENE"
        return [Match("P1", "x", "HIGIENE", 0.9), Match("P2", "y", category, 0.8)]

    outcomes = evaluate(fake, (("dor de cabeça", "ANALGESICO"), ("trombose", "ANTICOAGULANTE")))
    assert [o.hit for o in outcomes] == [True, False]
    text = render_eval(outcomes, "MODELO")
    assert "**1 de 2 perguntas (50%).**" in text
    assert "| trombose | ANTICOAGULANTE | HIGIENE, HIGIENE | não |" in text
