"""Payment request contracts."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class PaymentInitiate(BaseModel):
    order_id: str
    provider: Literal["demo", "paystack", "flutterwave"] | None = Field(
        default=None, description="Overrides PAYMENT_PROVIDER for this checkout"
    )
    callback_url: str | None = Field(default=None, max_length=512)


class PaymentVerify(BaseModel):
    reference: str = Field(min_length=3, max_length=80)
    provider: Literal["demo", "paystack", "flutterwave"] | None = None


class PaymentRefund(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    amount: float | None = Field(default=None, gt=0, description="Partial refund amount; defaults to the full payment")


class DemoPaymentRequest(BaseModel):
    channel: str = Field(default="demo_card", max_length=40)
    failed: bool = Field(default=False, description="Simulate a failed charge to test the failure path")
