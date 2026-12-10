"""Receptor de webhooks do CRM e do gateway de pagamento.

Valida a assinatura, grava na inbox e responde 200. O processamento é feito depois
(integrations.inbox), para responder rápido e não perder evento se o processamento falhar.

uvicorn --factory integrations.webhook_receiver:create_app
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable
from typing import Any, Protocol

import oracledb
from fastapi import FastAPI, HTTPException, Request, status
from pydantic import ValidationError

from integrations.models import WebhookEnvelope
from integrations.settings import IntegrationSettings

SOURCES = ("crm", "payments")
MAX_BODY_BYTES = 256 * 1024


class InboxStore(Protocol):
    def save(
        self, source: str, envelope: WebhookEnvelope, body: str, signature_ts: int
    ) -> bool: ...


class OracleInboxStore:
    """Grava na hub_int.webhook_inbox. Devolve False se o event_id já existia."""

    def __init__(self, settings: IntegrationSettings) -> None:
        self._pool = oracledb.create_pool(
            user=settings.hub_db_user,
            password=settings.hub_db_password.get_secret_value(),
            dsn=settings.oracle_dsn,
            min=1,
            max=4,
            increment=1,
        )

    def save(self, source: str, envelope: WebhookEnvelope, body: str, signature_ts: int) -> bool:
        with self._pool.acquire() as conn, conn.cursor() as cursor:
            try:
                cursor.execute(
                    """
                    insert into hub_int.webhook_inbox
                           (source, event_id, event_type, payload, signature_ts)
                    values (:source, :event_id, :event_type, :payload, :signature_ts)
                    """,
                    source=source,
                    event_id=envelope.event_id,
                    event_type=envelope.event_type,
                    payload=body,
                    signature_ts=signature_ts,
                )
                inserted = True
            except oracledb.IntegrityError:
                cursor.execute(
                    "update hub_int.webhook_inbox set duplicate_count = duplicate_count + 1"
                    " where source = :source and event_id = :event_id",
                    source=source,
                    event_id=envelope.event_id,
                )
                inserted = False
            conn.commit()
            return inserted


def check_signature(
    secret: str, header: str | None, body: bytes, now: int, tolerance_seconds: int
) -> int | None:
    """Confere X-Signature (t=<unix>,v1=<hmac-sha256 de "t.corpo">). Devolve o t se válida."""
    if not header or not secret:
        return None
    try:
        parts = dict(item.split("=", 1) for item in header.split(","))
        timestamp = int(parts["t"])
    except (ValueError, KeyError):
        return None
    if abs(now - timestamp) > tolerance_seconds:
        return None  # evita reenvio de uma requisição antiga capturada
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    if not hmac.compare_digest(expected.hexdigest(), parts.get("v1", "")):
        return None
    return timestamp


def create_app(
    settings: IntegrationSettings | None = None,
    store: InboxStore | None = None,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    settings = settings or IntegrationSettings()
    inbox = store or OracleInboxStore(settings)
    secrets = {
        "crm": settings.crm_webhook_secret.get_secret_value(),
        "payments": settings.payments_webhook_secret.get_secret_value(),
    }
    app = FastAPI(title="Receptor de webhooks - Hub de Integração")

    @app.get("/health", tags=["operação"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/webhooks/{source}", tags=["webhooks"])
    async def receive(source: str, request: Request) -> dict[str, Any]:
        if source not in SOURCES:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "origem desconhecida")
        body = await request.body()
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "corpo grande demais")
        signature_ts = check_signature(
            secrets[source],
            request.headers.get("X-Signature"),
            body,
            int(clock()),
            settings.webhook_tolerance_seconds,
        )
        if signature_ts is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "assinatura inválida")
        try:
            envelope = WebhookEnvelope.model_validate(json.loads(body))
        except (ValueError, ValidationError) as error:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "evento malformado") from error

        is_new = inbox.save(source, envelope, body.decode(), signature_ts)
        return {"status": "accepted" if is_new else "duplicate", "event_id": envelope.event_id}

    return app
