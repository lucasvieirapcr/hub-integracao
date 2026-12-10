"""Leitura do CSV do fornecedor, conferida contra o gabarito do caos do simulador."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from integrations.public_apis import FileCache, _uf, bcb_records
from integrations.supplier_files import FILE_PATTERN, parse_supplier_file, validate_row
from simulator.chaos import ChaosRule, InvalidRowsRule, SupplierFileChaos
from simulator.master_data import MasterData
from simulator.supplier_file import build_supplier_file

DAY = date(2026, 10, 14)
NO_CHAOS = SupplierFileChaos()


def test_clean_file_loads_every_row(master: MasterData) -> None:
    file = build_supplier_file(master, DAY, NO_CHAOS)
    parsed = parse_supplier_file(file.file_name, file.content)
    assert parsed.error is None
    assert parsed.encoding == "utf-8"
    assert len(parsed.rows) == file.row_count
    assert parsed.quarantine == []
    first_line, first = parsed.rows[0]
    assert first_line == 2
    assert first["codigo_produto"]


def test_invalid_rows_match_the_chaos_ledger(master: MasterData) -> None:
    chaos = SupplierFileChaos(invalid_rows=InvalidRowsRule(enabled=True, probability=1, max_rows=5))
    detected: set[int] = set()
    injected: set[int] = set()
    for offset in range(10):
        file = build_supplier_file(master, DAY + timedelta(days=offset), chaos, chaos_seed=3)
        parsed = parse_supplier_file(file.file_name, file.content)
        injected |= {offset * 1000 + i["line"] for i in file.injected if i["kind"] == "invalid_row"}
        detected |= {offset * 1000 + q.line_number for q in parsed.quarantine}
        assert len(parsed.rows) + len(parsed.quarantine) == file.row_count
    assert injected
    assert detected == injected


def test_renamed_column_and_wrong_encoding_are_handled(master: MasterData) -> None:
    chaos = SupplierFileChaos(
        renamed_column=ChaosRule(enabled=True, probability=1),
        wrong_encoding=ChaosRule(enabled=True, probability=1),
    )
    file = build_supplier_file(master, DAY, chaos)
    parsed = parse_supplier_file(file.file_name, file.content)
    assert parsed.error is None
    assert parsed.renamed_columns
    assert len(parsed.rows) == file.row_count
    descriptions = " ".join(row["descricao"] for _, row in parsed.rows)
    assert "�" not in descriptions


def test_file_without_required_column_is_rejected() -> None:
    content = b"codigo_produto;descricao\r\nP1;Algo\r\n"
    parsed = parse_supplier_file("fornecedor_20261014.csv", content)
    assert parsed.error is not None
    assert "preco_unitario" in parsed.error
    assert parsed.rows == []


def base_row(**changes: str) -> dict[str, str]:
    row = {
        "codigo_fornecedor": "FOR-00001",
        "codigo_produto": "P0001",
        "descricao": "Dipirona",
        "preco_unitario": "12,50",
        "quantidade_disponivel": "100",
        "lote": "F2610",
        "validade": "31/12/2027",
        "data_referencia": "14/10/2026",
    }
    return {**row, **changes}


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({}, None),
        ({"codigo_produto": " "}, "codigo_produto vazio"),
        ({"preco_unitario": "-12,50"}, "preco_unitario negativo"),
        ({"preco_unitario": "12.50"}, "preco_unitario inválido"),
        ({"quantidade_disponivel": "N/D"}, "quantidade_disponivel inválida"),
        ({"validade": "31/02/2027"}, "validade inválida"),
    ],
)
def test_validate_row(changes: dict[str, str], reason: str | None) -> None:
    assert validate_row(base_row(**changes)) == reason


def test_only_final_file_names_are_read() -> None:
    assert FILE_PATTERN.match("fornecedor_20261014.csv")
    assert not FILE_PATTERN.match(".fornecedor_20261014.csv.part")
    assert not FILE_PATTERN.match("leia-me.txt")


def test_file_cache_respects_ttl(tmp_path: Path) -> None:
    now = [1000.0]
    cache = FileCache(tmp_path, now=lambda: now[0])
    assert cache.get("k", timedelta(hours=1)) is None
    cache.put("k", {"v": 1})
    # o mtime do arquivo é o relógio real; o relógio do teste fica perto dele
    now[0] = (tmp_path / next(p.name for p in tmp_path.iterdir())).stat().st_mtime
    assert cache.get("k", timedelta(hours=1)) == {"v": 1}
    now[0] += 3601
    assert cache.get("k", timedelta(hours=1)) is None
    assert (cache.hits, cache.misses) == (1, 2)


def test_bcb_records_and_ibge_uf() -> None:
    records = bcb_records(433, [{"data": "01/10/2026", "valor": "0.45"}])
    assert records[0].source_id == "433:2026-10-01"
    assert records[0].payload == {"serie": 433, "data": "01/10/2026", "valor": "0.45"}
    item = {"microrregiao": {"mesorregiao": {"UF": {"sigla": "GO"}}}}
    assert _uf(item) == "GO"
    item = {
        "microrregiao": None,
        "regiao-imediata": {"regiao-intermediaria": {"UF": {"sigla": "MT"}}},
    }
    assert _uf(item) == "MT"
