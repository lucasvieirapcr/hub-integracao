"""Ingestão do CSV diário do fornecedor via SFTP, com validação linha a linha e quarentena."""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

import paramiko

from integrations.db import RawRecord, fetch_one, insert_raw
from integrations.runs import Run
from integrations.settings import IntegrationSettings

REMOTE_DIR = "inbox"
FILE_PATTERN = re.compile(r"^fornecedor_\d{8}\.csv$")
COLUMNS = (
    "codigo_fornecedor",
    "codigo_produto",
    "descricao",
    "preco_unitario",
    "quantidade_disponivel",
    "lote",
    "validade",
    "data_referencia",
)
# nomes que o fornecedor já usou para as mesmas colunas
SYNONYMS = {"vl_unitario": "preco_unitario", "qtd_disp": "quantidade_disponivel"}
MONEY = re.compile(r"^\d{1,9}(,\d{1,2})?$")


@dataclass(frozen=True, slots=True)
class QuarantinedLine:
    line_number: int
    raw_line: str
    reason: str


@dataclass(slots=True)
class ParsedFile:
    file_name: str
    sha256: str
    encoding: str = "utf-8"
    rows: list[tuple[int, dict[str, str]]] = field(default_factory=list)
    quarantine: list[QuarantinedLine] = field(default_factory=list)
    renamed_columns: dict[str, str] = field(default_factory=dict)
    error: str | None = None

    @property
    def rows_read(self) -> int:
        return len(self.rows) + len(self.quarantine)


def decode(content: bytes) -> tuple[str, str]:
    try:
        return content.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return content.decode("cp1252"), "cp1252"


def _parse_date(text: str) -> date:
    return datetime.strptime(text, "%d/%m/%Y").date()


def validate_row(row: dict[str, str]) -> str | None:
    """Devolve o motivo da recusa ou None se a linha é válida."""
    if not row["codigo_produto"].strip():
        return "codigo_produto vazio"
    price = row["preco_unitario"].strip()
    if price.startswith("-"):
        return "preco_unitario negativo"
    if not MONEY.match(price):
        return "preco_unitario inválido"
    if not row["quantidade_disponivel"].strip().isdigit():
        return "quantidade_disponivel inválida"
    for column in ("validade", "data_referencia"):
        try:
            _parse_date(row[column].strip())
        except ValueError:
            return f"{column} inválida"
    return None


def parse_supplier_file(file_name: str, content: bytes) -> ParsedFile:
    parsed = ParsedFile(file_name, hashlib.sha256(content).hexdigest())
    text, parsed.encoding = decode(content)
    lines = text.splitlines()
    if not lines:
        parsed.error = "arquivo vazio"
        return parsed

    header = [name.strip().lower() for name in next(csv.reader([lines[0]], delimiter=";"))]
    for index, name in enumerate(header):
        if name in SYNONYMS:
            parsed.renamed_columns[name] = SYNONYMS[name]
            header[index] = SYNONYMS[name]
    missing = [c for c in COLUMNS if c not in header]
    if missing:
        parsed.error = f"colunas ausentes: {', '.join(missing)}"
        return parsed

    for line_number, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        values = next(csv.reader([line], delimiter=";"))
        if len(values) != len(header):
            parsed.quarantine.append(QuarantinedLine(line_number, line, "número de colunas"))
            continue
        row = dict(zip(header, values, strict=True))
        reason = validate_row(row)
        if reason:
            parsed.quarantine.append(QuarantinedLine(line_number, line, reason))
        else:
            parsed.rows.append((line_number, {c: row[c].strip() for c in COLUMNS}))
    return parsed


class RemoteFiles(Protocol):
    def list_files(self) -> list[str]: ...
    def read(self, name: str) -> bytes: ...


class SftpFiles:
    def __init__(self, settings: IntegrationSettings) -> None:
        self._client = paramiko.SSHClient()
        # servidor local: a chave do host muda quando o container é recriado
        self._client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self._client.connect(
            settings.sftp_host,
            port=settings.sftp_port,
            username=settings.sftp_user,
            password=settings.sftp_password.get_secret_value(),
            look_for_keys=False,
            allow_agent=False,
            timeout=15,
        )
        self._sftp = self._client.open_sftp()

    def list_files(self) -> list[str]:
        return sorted(self._sftp.listdir(REMOTE_DIR))

    def read(self, name: str) -> bytes:
        buffer = io.BytesIO()
        self._sftp.getfo(f"{REMOTE_DIR}/{name}", buffer)
        return buffer.getvalue()

    def close(self) -> None:
        self._sftp.close()
        self._client.close()


def already_loaded(conn: Any, file_name: str, sha256: str) -> bool:
    row = fetch_one(
        conn,
        "select 1 from hub_int.file_log where file_name = :name and file_sha256 = :sha",
        name=file_name,
        sha=sha256,
    )
    return row is not None


def load_file(conn: Any, parsed: ParsedFile, run: Run) -> None:
    status = "REJECTED" if parsed.error else "LOADED"
    loaded = 0
    if not parsed.error:
        records = [
            RawRecord(
                source_system="supplier_sftp",
                source_id=f"{parsed.file_name}:{line_number}",
                payload={**row, "_arquivo": parsed.file_name, "_linha": line_number},
            )
            for line_number, row in parsed.rows
        ]
        loaded = insert_raw(conn, "supplier_prices", records, run.run_id)
    if parsed.quarantine:
        with conn.cursor() as cursor:
            cursor.executemany(
                """
                merge into hub_int.file_quarantine q
                using (select :sha file_sha256, :line_number line_number from dual) n
                   on (q.file_sha256 = n.file_sha256 and q.line_number = n.line_number)
                 when not matched then insert
                      (file_name, file_sha256, line_number, raw_line, reason, batch_id)
                      values (:name, :sha, :line_number, :raw_line, :reason, :batch_id)
                """,
                [
                    {
                        "name": parsed.file_name,
                        "sha": parsed.sha256,
                        "line_number": q.line_number,
                        "raw_line": q.raw_line[:4000],
                        "reason": q.reason,
                        "batch_id": run.run_id,
                    }
                    for q in parsed.quarantine
                ],
            )
    detail = parsed.error
    if parsed.renamed_columns:
        renamed = ", ".join(f"{a}->{b}" for a, b in parsed.renamed_columns.items())
        detail = f"colunas renomeadas: {renamed}" + (f"; {detail}" if detail else "")
    with conn.cursor() as cursor:
        cursor.execute(
            """
            insert into hub_int.file_log
                   (file_name, file_sha256, encoding, status, rows_read, rows_loaded,
                    rows_quarantined, batch_id, detail)
            values (:name, :sha, :encoding, :status, :rows_read, :rows_loaded,
                    :rows_quarantined, :batch_id, :detail)
            """,
            name=parsed.file_name,
            sha=parsed.sha256,
            encoding=parsed.encoding,
            status=status,
            rows_read=parsed.rows_read,
            rows_loaded=loaded,
            rows_quarantined=len(parsed.quarantine),
            batch_id=run.run_id,
            detail=detail,
        )
    conn.commit()
    run.rows_read += parsed.rows_read
    run.rows_written += loaded
    run.rows_rejected += len(parsed.quarantine)


def ingest_files(conn: Any, files: RemoteFiles, run: Run, log: Callable[[str], None]) -> None:
    for name in files.list_files():
        if not FILE_PATTERN.match(name):
            continue  # ignora .part (envio em andamento) e outros arquivos
        content = files.read(name)
        sha256 = hashlib.sha256(content).hexdigest()
        if already_loaded(conn, name, sha256):
            continue
        parsed = parse_supplier_file(name, content)
        load_file(conn, parsed, run)
        situation = (
            parsed.error or f"{len(parsed.rows)} linhas, {len(parsed.quarantine)} em quarentena"
        )
        log(f"  {name} ({parsed.encoding}): {situation}")
