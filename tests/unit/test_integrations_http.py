"""Cliente HTTP das integrações: retry, Retry-After, erros definitivos e paginação."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from integrations.http import ApiClient, HttpError, RetryableHttpError, Throttle, parse_retry_after


class Script:
    """Responde em sequência as respostas configuradas e guarda as requisições."""

    def __init__(self, *responses: httpx.Response) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.responses.pop(0)


def make_client(script: Script, sleeps: list[float], **kwargs: Any) -> ApiClient:
    return ApiClient(
        "http://api.teste",
        token="abc",
        per_minute=0,
        transport=httpx.MockTransport(script),
        sleep=sleeps.append,
        **kwargs,
    )


def test_429_waits_retry_after_then_succeeds() -> None:
    script = Script(
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(200, json={"ok": True}),
    )
    sleeps: list[float] = []
    with make_client(script, sleeps) as client:
        assert client.get_json("/v1/x") == {"ok": True}
        assert client.retries == 1
        assert client.status_counts == {429: 1, 200: 1}
    assert sleeps == [7.0]
    assert script.requests[0].headers["Authorization"] == "Bearer abc"


def test_503_uses_exponential_backoff_and_gives_up() -> None:
    script = Script(*[httpx.Response(503) for _ in range(3)])
    sleeps: list[float] = []
    with make_client(script, sleeps, max_attempts=3) as client, pytest.raises(RetryableHttpError):
        client.get_json("/v1/x")
    assert len(script.requests) == 3
    assert len(sleeps) == 2
    assert 1 <= sleeps[0] <= 2
    assert 2 <= sleeps[1] <= 3


def test_transport_error_is_retried() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("recusada", request=request)
        return httpx.Response(200, json=[1])

    sleeps: list[float] = []
    client = ApiClient(
        "http://api.teste",
        per_minute=0,
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
    )
    assert client.get_json("/x") == [1]
    assert calls["n"] == 2


def test_401_is_not_retried() -> None:
    script = Script(httpx.Response(401, text="token inválido"))
    sleeps: list[float] = []
    with make_client(script, sleeps) as client, pytest.raises(HttpError) as error:
        client.get_json("/v1/x")
    assert error.value.status_code == 401
    assert sleeps == []


def test_iter_pages_follows_cursor_and_keeps_filters() -> None:
    script = Script(
        httpx.Response(200, json={"data": [{"id": 1}, {"id": 2}], "next_cursor": "c1"}),
        httpx.Response(200, json={"data": [{"id": 3}], "next_cursor": None}),
    )
    with make_client(script, []) as client:
        pages = list(client.iter_pages("/v1/orders", {"updated_since": "2026-11-01"}, 2))
    assert [ids for ids, _ in pages] == [[{"id": 1}, {"id": 2}], [{"id": 3}]]
    assert [cursor for _, cursor in pages] == [None, "c1"]
    second = script.requests[1].url.params
    assert second["cursor"] == "c1"
    assert second["updated_since"] == "2026-11-01"
    assert second["limit"] == "2"


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("5", 5.0),
        ("0", 0.0),
        ("9999", 120.0),
        ("Wed, 21 Oct 2026 07:28:00 GMT", None),
        (None, None),
    ],
)
def test_parse_retry_after(header: str | None, expected: float | None) -> None:
    assert parse_retry_after(header) == expected


def test_throttle_spaces_calls() -> None:
    now = [0.0]
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    throttle = Throttle(per_minute=60, monotonic=lambda: now[0], sleep=sleep)
    for _ in range(3):
        throttle.wait()
    assert sleeps == [1.0, 1.0]
