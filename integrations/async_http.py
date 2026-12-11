"""Chamadas em paralelo com limite de concorrência e de requisições por minuto.

Serve para buscar muitos recursos independentes (detalhe de pedido por id, por exemplo).
A paginação por cursor continua sequencial: cada página depende do cursor da anterior.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

import httpx

from integrations.http import RETRYABLE_STATUS, HttpError, RetryableHttpError, parse_retry_after


class AsyncThrottle:
    """Espaça o início das chamadas para não passar de N por minuto, entre todas as tarefas."""

    def __init__(
        self,
        per_minute: int,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.interval = 60.0 / per_minute if per_minute > 0 else 0.0
        self._monotonic = monotonic
        self._sleep = sleep
        self._next_at = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = self._monotonic()
            delay = self._next_at - now
            if delay > 0:
                await self._sleep(delay)
                now += delay
            self._next_at = now + self.interval


class AsyncApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        per_minute: int = 60,
        concurrency: int = 4,
        max_attempts: int = 6,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency precisa ser pelo menos 1")
        headers = {"User-Agent": "hub-de-integracao/0.2"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.AsyncClient(
            base_url=base_url, headers=headers, timeout=timeout, transport=transport
        )
        self._throttle = AsyncThrottle(per_minute, sleep=sleep)
        self._sleep = sleep
        self._slots = asyncio.Semaphore(concurrency)
        self.max_attempts = max_attempts
        self.retries = 0
        self.status_counts: dict[int, int] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> AsyncApiClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def _send(self, path: str, params: dict[str, Any] | None) -> httpx.Response:
        await self._throttle.wait()
        response = await self._http.get(path, params=params)
        self.status_counts[response.status_code] = (
            self.status_counts.get(response.status_code, 0) + 1
        )
        if response.status_code in RETRYABLE_STATUS:
            raise RetryableHttpError(
                response.status_code,
                parse_retry_after(response.headers.get("Retry-After")),
                str(response.url),
            )
        if response.status_code >= 400:
            raise HttpError(response.status_code, str(response.url), response.text)
        return response

    async def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        async with self._slots:
            for attempt in range(1, self.max_attempts + 1):
                try:
                    response = await self._send(path, params)
                    return response.json()
                except (RetryableHttpError, httpx.TransportError) as error:
                    if attempt == self.max_attempts:
                        raise
                    retry_after = getattr(error, "retry_after", None)
                    delay = retry_after if retry_after is not None else _backoff(attempt)
                    self.retries += 1
                    await self._sleep(delay)
        raise AssertionError("inalcançável")

    async def get_many(self, paths: Iterable[str]) -> list[Any]:
        """Busca todos os caminhos; o resultado sai na mesma ordem da entrada."""
        return list(await asyncio.gather(*(self.get_json(p) for p in paths)))


def _backoff(attempt: int) -> float:
    return float(min(60.0, 2 ** (attempt - 1)) + random.uniform(0, 1))
