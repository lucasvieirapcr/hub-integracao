"""Validação do que chega das origens. Campos novos são aceitos; campos obrigatórios não."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class SourceModel(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)


class B2bProduct(SourceModel):
    product_code: str = Field(min_length=1)
    description: str
    unit_price_cents: int = Field(ge=0)
    updated_at: AwareDatetime


class B2bOrderItem(SourceModel):
    line_number: int = Field(ge=1)
    product_code: str = Field(min_length=1)
    quantity: int = Field(gt=0)
    unit_price_cents: int = Field(ge=0)


class B2bOrder(SourceModel):
    order_id: str = Field(min_length=1)
    customer_code: str = Field(min_length=1)
    status: str
    total_amount_cents: int = Field(ge=0)
    updated_at: AwareDatetime
    items: list[B2bOrderItem] = Field(min_length=1)


class CrmCustomer(SourceModel):
    customer_code: str = Field(min_length=1)
    cnpj: str = Field(pattern=r"^\d{14}$")
    updated_at: AwareDatetime


class Payment(SourceModel):
    payment_id: str = Field(min_length=1)
    order_ref: str = Field(min_length=1)
    amount_cents: int = Field(ge=0)
    status: Literal["approved", "declined", "refunded"]
    updated_at: AwareDatetime


class PaymentEventData(SourceModel):
    # o webhook manda o retrato do pagamento sem updated_at; a data vem em occurred_at
    payment_id: str = Field(min_length=1)
    order_ref: str = Field(min_length=1)
    amount_cents: int = Field(ge=0)
    status: Literal["approved", "declined", "refunded"]


class WebhookEnvelope(SourceModel):
    event_id: str = Field(min_length=1, max_length=100)
    event_type: str = Field(min_length=1, max_length=60)
    occurred_at: AwareDatetime
    data: dict[str, object]
