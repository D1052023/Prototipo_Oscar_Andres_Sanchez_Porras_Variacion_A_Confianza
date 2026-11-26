"""Contrato HTTP del prototipo CaféClaro.

`automatic_compensation_allowed` es `Literal[False]`: el modelo rechaza
cualquier respuesta que intente declarar una compensación automática.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

KNOWN_CHANNELS = {"digital", "tienda", "app", "kiosco"}
KNOWN_TIERS = {"bronce", "plata", "oro", "platino", "nuevo"}


class DecisionStatus(str, Enum):
    DECIDED = "DECIDED"
    PENDING_HUMAN_REVIEW = "PENDING_HUMAN_REVIEW"
    CONFLICT = "CONFLICT"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class Item(BaseModel):
    """Producto simulado del pedido. Los precios están en pesos colombianos."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sku: str = Field(min_length=1, max_length=40, examples=["CAFE-HUILA-250"])
    name: str = Field(min_length=1, max_length=120, examples=["Café de origen Huila 250 g"])
    quantity: int = Field(ge=1, le=100, examples=[2])
    unit_price_cop: int = Field(ge=0, le=5_000_000, examples=[28000])


class EvaluateRequest(BaseModel):
    """Entrada de evaluación. Todos los datos son ficticios."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: str | None = Field(
        default=None,
        max_length=64,
        description="Identificador de la solicitud. Si se omite, el servicio genera uno.",
        examples=["req-tienda-chapinero-001"],
    )
    channel: Literal["digital", "tienda", "app", "kiosco"] = Field(
        description="Canal simulado donde se origina la evaluación.",
        examples=["tienda"],
    )
    store_id: str = Field(min_length=1, max_length=32, examples=["CO-BOG-001"])
    customer_tier_or_status: Literal["bronce", "plata", "oro", "platino", "nuevo"] = Field(
        description="Estado de lealtad simulado del cliente.",
        examples=["oro"],
    )
    promo_code: str | None = Field(default=None, max_length=32, examples=["ORIGEN10"])
    items: list[Item] = Field(min_length=1)
    compensation_request_cop: int = Field(
        default=0,
        ge=0,
        le=50_000_000,
        description="Monto de compensación monetaria solicitado, en COP. Un valor mayor que cero bloquea la ejecución automática.",
    )
    simulate_policy_conflict: bool = Field(
        default=False,
        description="Activa el escenario en el que POL-01 (v1) y POL-02 (v2) se solapan sin precedencia aplicable.",
    )
    appeal_requested: bool = Field(
        default=False,
        description="Si es verdadero, la decisión queda en revisión humana.",
    )

    @field_validator("request_id", mode="before")
    @classmethod
    def normalize_request_id(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @field_validator("channel", mode="before")
    @classmethod
    def normalize_channel(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("customer_tier_or_status", mode="before")
    @classmethod
    def normalize_tier(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("store_id", mode="before")
    @classmethod
    def normalize_store_id(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("promo_code", mode="before")
    @classmethod
    def normalize_promo_code(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip().upper()
            return cleaned or None
        return value


class RuleApplied(BaseModel):
    """Fuente normativa usada, o una de las fuentes en tensión."""

    model_config = ConfigDict(extra="forbid")

    policy_id: str
    version: str
    effective_date: str
    source_name: str


class BenefitDetail(BaseModel):
    """Beneficio promocional decidido. No es una compensación en dinero."""

    model_config = ConfigDict(extra="forbid")

    benefit_type: str
    description: str
    discount_percent: int
    subtotal_cop: int
    estimated_discount_cop: int


class ErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    field: str | None = None
    message: str


class DecisionResponse(BaseModel):
    """Respuesta explicable. La compensación monetaria automática queda prohibida por el tipo."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    decision_id: str
    status: DecisionStatus
    rule_applied: RuleApplied | None = None
    contested_rules: list[RuleApplied] | None = None
    automatic_benefit_applied: bool
    benefit: BenefitDetail | None = None
    explanation: str = Field(min_length=1)
    automatic_compensation_allowed: Literal[False] = False
    requires_human_approval: bool
    reason_codes: list[str] = Field(default_factory=list)
    error_details: list[ErrorDetail] | None = None
    evaluated_at: str

    @field_validator("evaluated_at")
    @classmethod
    def validate_timestamp(cls, value: str) -> str:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
        return value

    @model_validator(mode="after")
    def enforce_trust_invariants(self) -> Self:
        human_review = self.status in {
            DecisionStatus.PENDING_HUMAN_REVIEW,
            DecisionStatus.CONFLICT,
        }
        if self.requires_human_approval != human_review:
            raise ValueError("requires_human_approval no coincide con el estado de la decisión.")
        if self.automatic_benefit_applied and self.status != DecisionStatus.DECIDED:
            raise ValueError("Un beneficio automático solo puede existir cuando el estado es DECIDED.")
        if self.automatic_benefit_applied and self.rule_applied is None:
            raise ValueError("Un beneficio automático exige la regla aplicada.")
        if self.automatic_benefit_applied and self.benefit is None:
            raise ValueError("Un beneficio automático exige el detalle del beneficio.")
        if self.status == DecisionStatus.VALIDATION_ERROR and not self.error_details:
            raise ValueError("VALIDATION_ERROR exige error_details.")
        if self.status == DecisionStatus.CONFLICT and not self.contested_rules:
            raise ValueError("CONFLICT exige la lista de reglas en tensión.")
        return self


class HumanReviewCase(BaseModel):
    """Registro de revisión. Guardarlo no aprueba ni paga nada."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    decision_id: str
    status: DecisionStatus
    reason_codes: list[str]
    explanation: str
    store_id: str
    channel: str
    customer_tier_or_status: str
    promo_code: str | None = None
    compensation_request_cop: int
    contested_policy_ids: list[str]
    queued_at: str
    automatic_compensation_allowed: Literal[False] = False


class QueueResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int
    cases: list[HumanReviewCase]


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]
    service: str
    environment: str
    compensation_execution: Literal["disabled"] = "disabled"
