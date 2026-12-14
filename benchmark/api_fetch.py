"""V6: busca de detalhes de pedido na API da loja B2B, sequencial contra assíncrona.

A API roda no mesmo processo (ASGI), com o limite de requisições dela ligado e uma latência
fixa por chamada simulando a rede. Sem a latência a comparação não diria nada: o ganho do
paralelismo vem de esperar várias respostas ao mesmo tempo.
"""

from __future__ import annotations

import asyncio
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from integrations.async_http import AsyncApiClient
from source_systems.b2b_store.app import create_app
from source_systems.common.settings import B2bSettings

API_TOKEN = "bench-api"  # noqa: S105 - token local, só existe durante a medição
ADMIN_TOKEN = "bench-admin"  # noqa: S105


class LatencyTransport(httpx.AsyncBaseTransport):
    """Atrasa cada resposta, como se a API estivesse do outro lado da rede."""

    def __init__(self, inner: httpx.AsyncBaseTransport, seconds: float) -> None:
        self._inner = inner
        self._seconds = seconds

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(self._seconds)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


@dataclass(frozen=True, slots=True)
class FetchResult:
    limit_per_minute: int
    concurrency: int
    requests: int
    seconds: float
    retries: int
    throttled: int  # respostas 429 recebidas

    @property
    def per_second(self) -> float:
        return self.requests / self.seconds if self.seconds else 0.0


def _orders(count: int) -> list[dict[str, object]]:
    start = datetime(2026, 10, 1, tzinfo=UTC)
    return [
        {
            "order_id": f"B2B-BENCH-{n:05d}",
            "customer_code": f"C{n % 97:04d}",
            "status": "PAID",
            "payment_method": "PIX",
            "created_at": (start + timedelta(minutes=n)).isoformat(),
            "updated_at": (start + timedelta(minutes=n)).isoformat(),
            "items": [
                {"line_number": 1, "product_code": "P0001", "quantity": 2, "unit_price_cents": 1990}
            ],
        }
        for n in range(count)
    ]


async def _measure(
    db_path: Path,
    order_ids: list[str],
    limit_per_minute: int,
    concurrency: int,
    latency: float,
) -> FetchResult:
    settings = B2bSettings(
        api_token=API_TOKEN,
        admin_token=ADMIN_TOKEN,
        db_path=db_path,
        rate_limit_per_minute=limit_per_minute,
        rate_limit_burst=10,
    )
    app = create_app(settings)
    transport = LatencyTransport(httpx.ASGITransport(app=app), latency)
    async with AsyncApiClient(
        "http://b2b.bench",
        token=API_TOKEN,
        # mesma folga do sync de produção: 90% do limite da origem
        per_minute=max(1, int(limit_per_minute * 0.9)),
        concurrency=concurrency,
        transport=transport,
    ) as client:
        started = time.perf_counter()
        bodies = await client.get_many(f"/v1/orders/{order_id}" for order_id in order_ids)
        seconds = time.perf_counter() - started
    if [b["order_id"] for b in bodies] != order_ids:
        raise AssertionError("a busca em paralelo devolveu pedidos diferentes da sequencial")
    return FetchResult(
        limit_per_minute,
        concurrency,
        len(order_ids),
        seconds,
        client.retries,
        client.status_counts.get(429, 0),
    )


async def _seed(db_path: Path, count: int) -> list[str]:
    settings = B2bSettings(api_token=API_TOKEN, admin_token=ADMIN_TOKEN, db_path=db_path)
    orders = _orders(count)
    transport = httpx.ASGITransport(app=create_app(settings))
    async with httpx.AsyncClient(transport=transport, base_url="http://b2b.bench") as http:
        response = await http.post(
            "/admin/orders",
            json={"orders": orders},
            headers={"Authorization": f"Bearer {ADMIN_TOKEN}"},
        )
        response.raise_for_status()
    return [str(o["order_id"]) for o in orders]


def run(
    *,
    requests: int = 200,
    latency: float = 0.1,
    limits: tuple[int, ...] = (600, 6000),
    concurrencies: tuple[int, ...] = (1, 4, 16),
    repetitions: int = 3,
    progress: Callable[[str], None] = print,
) -> list[FetchResult]:
    results: list[FetchResult] = []
    with tempfile.TemporaryDirectory() as folder:
        db_path = Path(folder) / "b2b.db"
        order_ids = asyncio.run(_seed(db_path, requests))
        for limit in limits:
            for concurrency in concurrencies:
                runs = [
                    asyncio.run(_measure(db_path, order_ids, limit, concurrency, latency))
                    for _ in range(repetitions)
                ]
                # mediana pela duração; as outras contagens vêm da mesma execução
                result = sorted(runs, key=lambda r: r.seconds)[len(runs) // 2]
                progress(
                    f"  V6 limite {limit}/min, concorrência {concurrency}: "
                    f"{result.seconds:.1f} s ({result.per_second:.1f} req/s, "
                    f"{result.throttled} respostas 429)"
                )
                results.append(result)
    return results
