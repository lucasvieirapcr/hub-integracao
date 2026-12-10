"""Seed zera as APIs antes de carregar: trocar de perfil não deixa dado velho para trás."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient

from simulator.activity import ActivityGenerator, B2bOrder, CrmChange, Payment
from simulator.host_settings import HostSettings
from simulator.master_data import MasterData
from simulator.sources_client import SourceSystemsClient, seed_source_systems
from source_systems.common.settings import CrmSettings
from source_systems.crm.app import create_app as create_crm
from tests.conftest import ADMIN_TOKEN, WEBHOOK_SECRET, auth


def _created(event_id: str, code: str) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "event_type": "customer.created",
        "customer_code": code,
        "occurred_at": datetime(2026, 11, 2, 10, 0, tzinfo=UTC).isoformat(),
        "changes": {
            "legal_name": "Farmácia Teste Ltda",
            "trade_name": "Farmácia Teste",
            "cnpj": "11222333000181",
            "customer_type": "PHARMACY",
            "city_ibge_code": 5208707,
            "state": "GO",
        },
    }


def test_reset_removes_old_data_that_caused_409(api_settings_kwargs: dict[str, Any]) -> None:
    settings = CrmSettings(**api_settings_kwargs, webhook_secret=WEBHOOK_SECRET)
    crm = TestClient(create_crm(settings))
    admin = auth(ADMIN_TOKEN)

    first = crm.post("/admin/events", json={"events": [_created("ev-a", "C0081")]}, headers=admin)
    assert first.json()["applied"] == 1
    # outra carga (outro perfil) cria o mesmo cliente com outro event_id: era o 409 do seed
    again = {"events": [_created("ev-b", "C0081")]}
    assert crm.post("/admin/events", json=again, headers=admin).status_code == 409

    reset = crm.post("/admin/reset", headers=admin)
    assert reset.status_code == 200
    assert reset.json()["deleted_rows"] >= 2
    assert crm.get("/v1/customers", headers=auth()).json()["data"] == []
    assert crm.post("/admin/events", json=again, headers=admin).status_code == 200


def test_reset_requires_admin_token(api_settings_kwargs: dict[str, Any]) -> None:
    settings = CrmSettings(**api_settings_kwargs, webhook_secret=WEBHOOK_SECRET)
    crm = TestClient(create_crm(settings))
    assert crm.post("/admin/reset").status_code == 401
    assert crm.post("/admin/reset", headers=auth()).status_code == 401


class RecordingClient(SourceSystemsClient):
    def __init__(self) -> None:
        super().__init__(HostSettings(_env_file=None))  # type: ignore[call-arg]
        self.calls: list[str] = []

    def reset_all(self) -> int:
        self.calls.append("reset")
        return 0

    def push_products(self, products: list[dict[str, Any]]) -> None:
        self.calls.append("products")

    def push_crm_customers(self, customers: list[dict[str, Any]]) -> None:
        self.calls.append("customers")

    def push_b2b_orders(self, orders: Sequence[B2bOrder]) -> None:
        self.calls.append("orders")

    def push_payments(self, payments: Sequence[Payment], *, enqueue_webhooks: bool) -> int:
        self.calls.append("payments")
        return 0

    def push_crm_changes(self, changes: Sequence[CrmChange], *, enqueue_webhooks: bool) -> int:
        self.calls.append("changes")
        return 0


def test_seed_resets_before_loading(master: MasterData, generator: ActivityGenerator) -> None:
    client = RecordingClient()
    seed_source_systems(client, master, generator, progress=lambda _: None)
    assert client.calls[:3] == ["reset", "products", "customers"]
    assert client.calls.count("reset") == 1
