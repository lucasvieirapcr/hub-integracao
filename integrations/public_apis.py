"""APIs públicas: séries do Banco Central (SGS) e municípios do IBGE, com cache em disco."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from integrations.db import RawRecord, insert_raw
from integrations.http import ApiClient
from integrations.runs import Run

BCB_BASE_URL = "https://api.bcb.gov.br"
IBGE_BASE_URL = "https://servicodados.ibge.gov.br"
BCB_TTL = timedelta(hours=6)
IBGE_TTL = timedelta(days=30)
# chamadas espaçadas: são serviços públicos, sem limite documentado
PUBLIC_PER_MINUTE = 30


class FileCache:
    def __init__(self, directory: Path, now: Callable[[], float] = time.time) -> None:
        self.directory = directory
        self._now = now
        self.hits = 0
        self.misses = 0

    def _path(self, key: str) -> Path:
        return self.directory / f"{hashlib.sha256(key.encode()).hexdigest()[:24]}.json"

    def get(self, key: str, ttl: timedelta) -> Any | None:
        path = self._path(key)
        if not path.exists() or self._now() - path.stat().st_mtime > ttl.total_seconds():
            self.misses += 1
            return None
        self.hits += 1
        return json.loads(path.read_text(encoding="utf-8"))

    def put(self, key: str, value: Any) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        self._path(key).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def cached_get(
    client: ApiClient, cache: FileCache, path: str, params: dict[str, Any], ttl: timedelta
) -> Any:
    key = f"{path}?{json.dumps(params, sort_keys=True)}"
    value = cache.get(key, ttl)
    if value is None:
        value = client.get_json(path, params)
        cache.put(key, value)
    return value


def bcb_records(series: int, values: list[dict[str, str]]) -> list[RawRecord]:
    records = []
    for item in values:
        day = datetime.strptime(item["data"], "%d/%m/%Y").replace(tzinfo=UTC)
        records.append(
            RawRecord(
                source_system="bcb_sgs",
                source_id=f"{series}:{day:%Y-%m-%d}",
                payload={"serie": series, "data": item["data"], "valor": item["valor"]},
                source_updated_at=day,
            )
        )
    return records


def load_bcb_series(
    conn: Any,
    client: ApiClient,
    cache: FileCache,
    run: Run,
    series_codes: list[int],
    days: int,
    today: date,
) -> None:
    start = today - timedelta(days=days)
    for code in series_codes:
        values = cached_get(
            client,
            cache,
            f"/dados/serie/bcdata.sgs.{code}/dados",
            {
                "formato": "json",
                "dataInicial": f"{start:%d/%m/%Y}",
                "dataFinal": f"{today:%d/%m/%Y}",
            },
            BCB_TTL,
        )
        records = bcb_records(code, values)
        run.rows_read += len(records)
        run.rows_written += insert_raw(conn, "bcb_series", records, run.run_id)
        conn.commit()


def load_ibge_municipalities(conn: Any, client: ApiClient, cache: FileCache, run: Run) -> None:
    values = cached_get(client, cache, "/api/v1/localidades/municipios", {}, IBGE_TTL)
    records = [
        RawRecord(
            source_system="ibge_localidades",
            source_id=str(item["id"]),
            payload={
                "id": item["id"],
                "nome": item["nome"],
                "uf": _uf(item),
            },
        )
        for item in values
    ]
    run.rows_read += len(records)
    run.rows_written += insert_raw(conn, "ibge_municipalities", records, run.run_id)
    conn.commit()


def _uf(item: dict[str, Any]) -> str | None:
    # alguns municípios vêm sem microrregião; a UF fica no caminho regiao-imediata
    for path in (
        ("microrregiao", "mesorregiao", "UF", "sigla"),
        ("regiao-imediata", "regiao-intermediaria", "UF", "sigla"),
    ):
        node: Any = item
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, str):
            return node
    return None
