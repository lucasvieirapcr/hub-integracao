"""Dicionário de dados gerado dos comentários do banco (COMMENT ON)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SCHEMAS = ("HUB_AI_READY", "HUB_DW", "HUB_ANALYTICS")
SCHEMA_INTRO = {
    "HUB_AI_READY": "Camada curada para análise e IA: visões estáveis, sem dados de contato.",
    "HUB_DW": "Modelo dimensional (dimensões e fatos) carregado a partir da stg.",
    "HUB_ANALYTICS": "Resultados das rotinas analíticas diárias.",
}
# Tabelas de controle das cargas: entram no dicionário, mas não são cobradas pelo teste.
INTERNAL = {("HUB_DW", "LOAD_WATERMARKS")}


@dataclass(slots=True)
class Column:
    name: str
    data_type: str
    nullable: bool
    comment: str


@dataclass(slots=True)
class Table:
    schema: str
    name: str
    kind: str
    comment: str
    columns: list[Column] = field(default_factory=list)


def _type(data_type: str, length: Any, precision: Any, scale: Any) -> str:
    if data_type == "NUMBER" and precision is not None:
        return f"NUMBER({precision}, {scale})" if scale else f"NUMBER({precision})"
    if data_type in ("VARCHAR2", "CHAR", "RAW"):
        return f"{data_type}({length})"
    return str(data_type)


def load_catalog(conn: Any, schemas: tuple[str, ...] = SCHEMAS) -> list[Table]:
    binds = {f"s{i}": schema for i, schema in enumerate(schemas)}
    owners = ", ".join(f":s{i}" for i in range(len(schemas)))
    tables: dict[tuple[str, str], Table] = {}
    with conn.cursor() as cursor:
        cursor.execute(
            "select owner, table_name, table_type, comments from all_tab_comments"  # noqa: S608
            f" where owner in ({owners}) and table_type in ('TABLE', 'VIEW')"
            "   and table_name not like 'BIN$%' and table_name not like 'DR$%'"
            "   and table_name not like 'VECTOR$%' and table_name not like 'DM$%'",
            binds,
        )
        for owner, name, kind, comment in cursor:
            tables[(owner, name)] = Table(owner, name, kind, comment or "")
        cursor.execute(
            "select c.owner, c.table_name, c.column_name, c.data_type, c.data_length,"  # noqa: S608
            "       c.data_precision, c.data_scale, c.nullable, m.comments"
            "  from all_tab_columns c"
            "  left join all_col_comments m on m.owner = c.owner and m.table_name = c.table_name"
            "   and m.column_name = c.column_name"
            f" where c.owner in ({owners})"
            " order by c.owner, c.table_name, c.column_id",
            binds,
        )
        for owner, table, column, dtype, length, precision, scale, nullable, comment in cursor:
            if (owner, table) in tables:
                tables[(owner, table)].columns.append(
                    Column(
                        column,
                        _type(dtype, length, precision, scale),
                        nullable == "Y",
                        comment or "",
                    )
                )
    return sorted(tables.values(), key=lambda t: (schemas.index(t.schema), t.kind, t.name))


def missing_comments(tables: list[Table]) -> list[str]:
    """Tabelas e colunas sem comentário (as de controle das cargas ficam de fora)."""
    missing = []
    for table in tables:
        if (table.schema, table.name) in INTERNAL:
            continue
        if not table.comment.strip():
            missing.append(f"{table.schema}.{table.name}")
        missing += [
            f"{table.schema}.{table.name}.{c.name}" for c in table.columns if not c.comment.strip()
        ]
    return missing


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(tables: list[Table]) -> str:
    lines = [
        "# Dicionário de dados",
        "",
        "Gerado por `make dictionary` a partir dos comentários das tabelas e colunas no Oracle",
        "(`COMMENT ON`). Não editar à mão: mude o comentário no SQL e gere de novo.",
        "",
    ]
    for schema in dict.fromkeys(t.schema for t in tables):
        items = [t for t in tables if t.schema == schema]
        lines += [f"## {schema.lower()}", "", SCHEMA_INTRO.get(schema, ""), ""]
        lines += [
            f"- [{t.name.lower()}](#{t.name.lower()})" + (" (visão)" if t.kind == "VIEW" else "")
            for t in items
        ]
        lines.append("")
        for table in items:
            kind = "visão" if table.kind == "VIEW" else "tabela"
            lines += [
                f"### {table.name.lower()}",
                "",
                f"*{kind}* · {_cell(table.comment) or '-'}",
                "",
            ]
            lines += ["| Coluna | Tipo | Nulo | Descrição |", "|---|---|---|---|"]
            lines += [
                f"| {c.name.lower()} | {c.data_type} | {'sim' if c.nullable else 'não'} | {_cell(c.comment) or '-'} |"
                for c in table.columns
            ]
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
