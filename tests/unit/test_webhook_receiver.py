"""Receptor de webhooks: assinatura, janela de tempo, duplicados e eventos malformados."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from integrations.inbox import InvalidEventError, is_newer, parse_event
from integrations.models import WebhookEnvelope
from integrations.settings import IntegrationSettings
from integrations.webhook_receiver import check_signature, create_app
from source_systems.common.webhooks import build_body, signature_header

NOW = 1_800_000_000
SECRET = "segredo-crm"


class MemoryInbox:
    def __init__(self) -> None:
        self.events: dict[tuple[str, str], str] = {}
        self.duplicates = 0

    def save(self, source: str, envelope: WebhookEnvelope, body: str, signature_ts: int) -> bool:
        key = (source, envelope.event_id)
        if key in self.events:
            self.duplicates += 1
            return False
        self.events[key] = body
        return True


@pytest.fixture
def inbox() -> MemoryInbox:
    return MemoryInbox()


@pytest.fixture
def client(inbox: MemoryInbox) -> TestClient:
    settings = IntegrationSettings(
        _env_file=None,  # type: ignore[call-arg]
        crm_webhook_secret=SECRET,
        payments_webhook_secret="segredo-pagamentos",
    )
    return TestClient(create_app(settings, inbox, clock=lambda: NOW))


def crm_event(event_id: str = "ev-1", minutes: int = 0) -> bytes:
    occurred = datetime(2026, 11, 2, 10, 0, tzinfo=UTC) + timedelta(minutes=minutes)
    data = {"customer_code": "C001", "cnpj": "11222333000181", "updated_at": occurred.isoformat()}
    return build_body(event_id, "customer.updated", occurred, data).encode()


def post(client: TestClient, body: bytes, *, secret: str = SECRET, ts: int = NOW) -> int:
    response = client.post(
        "/webhooks/crm",
        content=body,
        headers={"X-Signature": signature_header(secret, ts, body)},
    )
    return response.status_code


def test_valid_event_is_stored(client: TestClient, inbox: MemoryInbox) -> None:
    body = crm_event()
    response = client.post(
        "/webhooks/crm", content=body, headers={"X-Signature": signature_header(SECRET, NOW, body)}
    )
    assert response.status_code == 200
    assert response.json() == {"status": "accepted", "event_id": "ev-1"}
    assert inbox.events[("crm", "ev-1")] == body.decode()


def test_duplicate_event_is_acknowledged_but_not_stored_twice(
    client: TestClient, inbox: MemoryInbox
) -> None:
    body = crm_event()
    assert post(client, body) == 200
    response = client.post(
        "/webhooks/crm", content=body, headers={"X-Signature": signature_header(SECRET, NOW, body)}
    )
    # 200 para a origem parar de reenviar
    assert response.json()["status"] == "duplicate"
    assert len(inbox.events) == 1
    assert inbox.duplicates == 1


def test_wrong_secret_is_rejected(client: TestClient, inbox: MemoryInbox) -> None:
    assert post(client, crm_event(), secret="outro") == 401
    assert inbox.events == {}


def test_tampered_body_is_rejected(client: TestClient) -> None:
    body = crm_event()
    header = signature_header(SECRET, NOW, body)
    response = client.post(
        "/webhooks/crm", content=body.replace(b"C001", b"C999"), headers={"X-Signature": header}
    )
    assert response.status_code == 401


def test_old_signature_is_rejected(client: TestClient) -> None:
    assert post(client, crm_event(), ts=NOW - 301) == 401


def test_missing_signature_and_unknown_source(client: TestClient) -> None:
    assert client.post("/webhooks/crm", content=crm_event()).status_code == 401
    assert client.post("/webhooks/erp", content=b"{}").status_code == 404


def test_malformed_event_is_400(client: TestClient) -> None:
    body = json.dumps({"event_id": "x"}).encode()
    assert post(client, body) == 400


def test_check_signature_returns_timestamp() -> None:
    body = b'{"a":1}'
    assert check_signature(SECRET, signature_header(SECRET, NOW, body), body, NOW, 300) == NOW
    assert check_signature(SECRET, "lixo", body, NOW, 300) is None
    assert check_signature("", signature_header("", NOW, body), body, NOW, 300) is None


def test_parse_event_validates_data() -> None:
    _, entity_id, data = parse_event("crm", crm_event().decode())
    assert entity_id == "C001"
    assert data["cnpj"] == "11222333000181"

    bad = json.loads(crm_event())
    bad["data"]["cnpj"] = "123"
    with pytest.raises(InvalidEventError):
        parse_event("crm", json.dumps(bad))

    bad = json.loads(crm_event())
    bad["event_type"] = "customer.deleted"
    with pytest.raises(InvalidEventError, match="tipo de evento"):
        parse_event("crm", json.dumps(bad))


def test_payment_event_without_updated_at_is_valid() -> None:
    occurred = datetime(2026, 11, 2, 9, 33, tzinfo=UTC)
    data = {
        "payment_id": "pay_1",
        "order_ref": "B2B-1",
        "amount_cents": 1000,
        "method": "PIX",
        "status": "approved",
    }
    body = build_body("ev-p", "payment.approved", occurred, data)
    envelope, entity_id, _ = parse_event("payments", body)
    assert entity_id == "pay_1"
    assert envelope.occurred_at == occurred


def test_out_of_order_event_does_not_overwrite_newer_state() -> None:
    t1 = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)
    t2 = t1 + timedelta(minutes=5)
    assert is_newer(t1, "a", None, None)
    assert is_newer(t2, "b", t1, "a")
    assert not is_newer(t1, "a", t2, "b")  # chegou depois, mas aconteceu antes
    assert is_newer(t1, "b", t1, "a")  # empate: decide pelo event_id, sempre igual
    assert not is_newer(t1, "a", t1, "b")
