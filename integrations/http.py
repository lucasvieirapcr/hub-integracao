"""Cliente HTTP com limite de requisições do nosso lado, retry com backoff e paginação por cursor."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER_SECONDS = 120.0


class RetryableHttpError(Exception):
    def __init__(self, status_code: int, retry_after: float | None, url: str) -> None:
        super().__init__(f"HTTP {status_code} em {url}")
        self.status_code = status_code
        self.retry_after = retry_after


class HttpError(Exception):
    """Resposta que não adianta repetir (4xx que não seja 429)."""

    def __init__(self, status_code: int, url: str, body: str) -> None:
        super().__init__(f"HTTP {status_code} em {url}: {body[:300]}")
        self.status_code = status_code


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return min(max(float(value), 0.0), MAX_RETRY_AFTER_SECONDS)
    except ValueError:
        return None  # formato de data HTTP: cai no backoff normal


@dataclass(slots=True)
class CallStats:
    """Chamadas de um código HTTP (0 = erro de conexão), com a latência somada e a maior."""

    calls: int = 0
    total_ms: float = 0.0
    max_ms: float = 0.0

    def add(self, elapsed_ms: float) -> None:
        self.calls += 1
        self.total_ms += elapsed_ms
        self.max_ms = max(self.max_ms, elapsed_ms)


class Throttle:
    """Espaça as chamadas para não passar de N por minuto."""

    def __init__(
        self,
        per_minute: int,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.interval = 60.0 / per_minute if per_minute > 0 else 0.0
        self._monotonic = monotonic
        self._sleep = sleep
        self._next_at = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._monotonic()
            delay = self._next_at - now
            if delay > 0:
                self._sleep(delay)
                now += delay
            self._next_at = now + self.interval


class ApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        per_minute: int = 60,
        max_attempts: int = 6,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        headers = {"User-Agent": "hub-de-integracao/0.2"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(
            base_url=base_url, headers=headers, timeout=timeout, transport=transport
        )
        self._throttle = Throttle(per_minute, monotonic, sleep)
        self._sleep = sleep
        self.max_attempts = max_attempts
        self.retries = 0
        self.status_counts: dict[int, int] = {}
        self.call_stats: dict[int, CallStats] = {}

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> ApiClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _wait(self, state: RetryCallState) -> float:
        error = state.outcome.exception() if state.outcome else None
        if isinstance(error, RetryableHttpError) and error.retry_after is not None:
            return error.retry_after
        return float(wait_exponential_jitter(initial=1, max=60, jitter=1)(state))

    def _before_sleep(self, _: RetryCallState) -> None:
        self.retries += 1

    def _send(self, path: str, params: dict[str, Any] | None) -> httpx.Response:
        self._throttle.wait()
        started = time.perf_counter()
        try:
            response = self._http.get(path, params=params)
        except httpx.TransportError:
            self._count(0, started)
            raise
        self._count(response.status_code, started)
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

    def _count(self, status_code: int, started: float) -> None:
        elapsed_ms = (time.perf_counter() - started) * 1000
        self.call_stats.setdefault(status_code, CallStats()).add(elapsed_ms)

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        retrying = Retrying(
            retry=retry_if_exception_type((RetryableHttpError, httpx.TransportError)),
            stop=stop_after_attempt(self.max_attempts),
            wait=self._wait,
            sleep=self._sleep,
            before_sleep=self._before_sleep,
            reraise=True,
        )
        response: httpx.Response = retrying(self._send, path, params)
        return response.json()

    def iter_pages(
        self, path: str, params: dict[str, Any] | None = None, page_size: int = 500
    ) -> Iterator[tuple[list[dict[str, Any]], str | None]]:
        """Segue o next_cursor até o fim. Devolve (registros, cursor usado na página)."""
        query = {**(params or {}), "limit": page_size}
        cursor: str | None = None
        while True:
            if cursor:
                query["cursor"] = cursor
            body = self.get_json(path, query)
            yield list(body["data"]), cursor
            cursor = body.get("next_cursor")
            if not cursor:
                return
