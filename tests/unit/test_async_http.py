import asyncio
from typing import Any

import httpx
import pytest

from integrations.async_http import AsyncApiClient, AsyncThrottle
from integrations.http import HttpError


async def _no_sleep(_: float) -> None:
    return None


def test_throttle_spaces_calls() -> None:
    clock = [0.0]
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)

    async def scenario() -> None:
        throttle = AsyncThrottle(60, monotonic=lambda: clock[0], sleep=fake_sleep)
        await throttle.wait()
        await throttle.wait()
        await throttle.wait()

    asyncio.run(scenario())
    assert waits == [1.0, 2.0]


def test_get_many_respects_concurrency_and_keeps_order() -> None:
    active = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return httpx.Response(200, json={"id": request.url.path.rsplit("/", 1)[-1]})

    async def scenario() -> list[Any]:
        async with AsyncApiClient(
            "http://api",
            per_minute=0,
            concurrency=3,
            transport=httpx.MockTransport(handler),
        ) as client:
            return await client.get_many(f"/v1/x/{n}" for n in range(12))

    bodies = asyncio.run(scenario())
    assert [b["id"] for b in bodies] == [str(n) for n in range(12)]
    assert peak == 3


def test_retries_429_using_retry_after() -> None:
    calls = 0
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json={"ok": True})

    async def scenario() -> tuple[Any, int]:
        async with AsyncApiClient(
            "http://api", per_minute=0, transport=httpx.MockTransport(handler), sleep=fake_sleep
        ) as client:
            return await client.get_json("/v1/x"), client.retries

    body, retries = asyncio.run(scenario())
    assert body == {"ok": True}
    assert retries == 1
    assert waits == [7.0]


def test_client_error_is_not_retried() -> None:
    async def scenario() -> None:
        async with AsyncApiClient(
            "http://api",
            per_minute=0,
            transport=httpx.MockTransport(lambda _: httpx.Response(404, text="não achei")),
            sleep=_no_sleep,
        ) as client:
            await client.get_json("/v1/x")

    with pytest.raises(HttpError):
        asyncio.run(scenario())
