"""Carga el catálogo simulado de políticas y tiendas."""

from __future__ import annotations

import json
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import KNOWN_CHANNELS, KNOWN_TIERS, RuleApplied

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: str
    version: str
    effective_date: str
    source_name: str
    name: str
    channels: list[str] = Field(min_length=1)
    eligible_tiers: list[str] = Field(min_length=1)
    promo_codes: list[str] = Field(default_factory=list)
    promo_required: bool
    benefit_type: str
    discount_percent: int = Field(ge=0, le=100)
    benefit_label: str
    precedence_rank: int = Field(ge=1)
    notes: str = ""

    @field_validator("effective_date")
    @classmethod
    def validate_effective_date(cls, value: str) -> str:
        datetime.strptime(value, "%Y-%m-%d")
        return value


class Store(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store_id: str
    name: str
    city: str
    format: str


def as_rule(policy: Policy) -> RuleApplied:
    return RuleApplied(
        policy_id=policy.policy_id,
        version=policy.version,
        effective_date=policy.effective_date,
        source_name=policy.source_name,
    )


def _read_json(path: Path) -> dict[str, object]:
    if not path.is_file():
        raise RuntimeError(f"No se encontró el catálogo simulado: {path}")
    with path.open(encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise RuntimeError(f"El catálogo simulado no tiene la forma esperada: {path}")
    return payload


@lru_cache(maxsize=1)
def load_policies() -> tuple[Policy, ...]:
    payload = _read_json(DATA_DIR / "policies.json")
    raw_policies = payload.get("policies")
    if not isinstance(raw_policies, list) or not raw_policies:
        raise RuntimeError("El catálogo simulado no contiene políticas.")
    policies = tuple(Policy.model_validate(item) for item in raw_policies)
    identifiers = [policy.policy_id for policy in policies]
    if len(identifiers) != len(set(identifiers)):
        raise RuntimeError("Hay policy_id duplicados en el catálogo simulado.")
    for policy in policies:
        unknown_channels = set(policy.channels) - KNOWN_CHANNELS
        unknown_tiers = set(policy.eligible_tiers) - KNOWN_TIERS
        if unknown_channels or unknown_tiers:
            raise RuntimeError(f"La política {policy.policy_id} referencia canales o estados desconocidos.")
    return policies


@lru_cache(maxsize=1)
def load_stores() -> dict[str, Store]:
    payload = _read_json(DATA_DIR / "stores.json")
    raw_stores = payload.get("stores")
    if not isinstance(raw_stores, list) or not raw_stores:
        raise RuntimeError("El catálogo simulado no contiene tiendas.")
    stores = [Store.model_validate(item) for item in raw_stores]
    by_id = {store.store_id: store for store in stores}
    if len(by_id) != len(stores):
        raise RuntimeError("Hay store_id duplicados en el catálogo simulado.")
    return by_id


def get_store(store_id: str) -> Store | None:
    return load_stores().get(store_id)
