"""Tres casos reproducibles del prototipo CaféClaro.

Los cuerpos son los mismos JSON documentados en examples/ y en el README.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.queue import review_queue

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture(autouse=True)
def _empty_queue() -> Iterator[None]:
    review_queue.clear()
    yield
    review_queue.clear()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _load(name: str) -> dict[str, object]:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def test_caso_1_valido(client: TestClient) -> None:
    """Solicitud completa en tienda: POL-01 v1, beneficio explicable y sin pago automático."""
    response = client.post("/v1/decisions/evaluate", json=_load("caso1_valido.json"))
    assert response.status_code == 200
    body = response.json()

    UUID(body["request_id"])
    UUID(body["decision_id"])
    assert body["status"] == "DECIDED"
    assert body["automatic_benefit_applied"] is True
    assert body["automatic_compensation_allowed"] is False
    assert body["requires_human_approval"] is False
    assert body["error_details"] is None

    rule = body["rule_applied"]
    assert rule["policy_id"] == "POL-01"
    assert rule["version"] == "1.0"
    assert rule["effective_date"] == "2025-03-01"
    assert "POL-01" in rule["source_name"]
    assert "POL-01" in body["explanation"]
    assert "false" in body["explanation"]
    assert body["benefit"]["discount_percent"] == 10
    assert body["benefit"]["subtotal_cop"] == 56000
    assert body["benefit"]["estimated_discount_cop"] == 5600

    echoed = _load("caso1_valido.json")
    echoed["request_id"] = "req-demo-chapinero-001"
    second = client.post("/v1/decisions/evaluate", json=echoed)
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["request_id"] == "req-demo-chapinero-001"
    assert second_body["decision_id"] != body["decision_id"]
    assert second_body["automatic_compensation_allowed"] is False

    queue = client.get("/v1/decisions/human-review-queue")
    assert queue.status_code == 200
    assert queue.json()["count"] == 0


def test_caso_2_entrada_invalida(client: TestClient) -> None:
    """Productos vacíos y compensación negativa: 422, sin beneficio y sin encolar."""
    before = client.get("/v1/decisions/human-review-queue").json()["count"]
    response = client.post("/v1/decisions/evaluate", json=_load("caso2_invalido.json"))
    assert response.status_code == 422
    body = response.json()

    assert body["status"] == "VALIDATION_ERROR"
    assert body["request_id"]
    assert body["decision_id"]
    assert body["automatic_benefit_applied"] is False
    assert body["automatic_compensation_allowed"] is False
    assert body["requires_human_approval"] is False
    assert body["rule_applied"] is None
    assert body["benefit"] is None

    fields = {detail["field"] for detail in body["error_details"]}
    codes = {detail["code"] for detail in body["error_details"]}
    assert "items" in fields
    assert "compensation_request_cop" in fields
    assert "VALUE_TOO_SHORT" in codes
    assert "VALUE_OUT_OF_RANGE" in codes
    assert all(detail["message"] for detail in body["error_details"])

    after = client.get("/v1/decisions/human-review-queue").json()["count"]
    assert after == before


def test_caso_3_conflicto_o_excepcion(client: TestClient) -> None:
    """POL-01 v1 contra POL-02 v2, y una compensación en COP, escalan a revisión humana."""
    conflict = client.post("/v1/decisions/evaluate", json=_load("caso3_conflicto.json"))
    assert conflict.status_code == 200
    conflict_body = conflict.json()

    assert conflict_body["status"] == "CONFLICT"
    assert conflict_body["automatic_compensation_allowed"] is False
    assert conflict_body["requires_human_approval"] is True
    assert conflict_body["automatic_benefit_applied"] is False
    assert conflict_body["benefit"] is None
    assert "POLICY_CONFLICT" in conflict_body["reason_codes"]
    assert "precedencia" in conflict_body["explanation"]
    assert "revisión humana" in conflict_body["explanation"]

    contested = {rule["policy_id"]: rule for rule in conflict_body["contested_rules"]}
    assert set(contested) == {"POL-01", "POL-02"}
    assert contested["POL-01"]["version"] == "1.0"
    assert contested["POL-01"]["effective_date"] == "2025-03-01"
    assert "v1" in contested["POL-01"]["source_name"]
    assert contested["POL-02"]["version"] == "2.0"
    assert contested["POL-02"]["effective_date"] == "2026-01-15"
    assert "v2" in contested["POL-02"]["source_name"]

    queue = client.get("/v1/decisions/human-review-queue").json()
    assert any(case["request_id"] == conflict_body["request_id"] for case in queue["cases"])
    queued_conflict = next(case for case in queue["cases"] if case["request_id"] == conflict_body["request_id"])
    assert queued_conflict["automatic_compensation_allowed"] is False
    assert queued_conflict["contested_policy_ids"] == ["POL-01", "POL-02"]

    compensation = client.post("/v1/decisions/evaluate", json=_load("caso3_compensacion.json"))
    assert compensation.status_code == 200
    compensation_body = compensation.json()
    assert compensation_body["status"] == "PENDING_HUMAN_REVIEW"
    assert compensation_body["automatic_compensation_allowed"] is False
    assert compensation_body["requires_human_approval"] is True
    assert compensation_body["automatic_benefit_applied"] is False
    assert "MONETARY_COMPENSATION_REQUESTED" in compensation_body["reason_codes"]
    assert "25000" in compensation_body["explanation"]
    assert "revisión humana" in compensation_body["explanation"]
    assert compensation_body["rule_applied"]["policy_id"] == "POL-01"

    queue_after = client.get("/v1/decisions/human-review-queue").json()
    assert queue_after["count"] == 2
    queued_payment = next(
        case for case in queue_after["cases"] if case["request_id"] == compensation_body["request_id"]
    )
    assert "MONETARY_COMPENSATION_REQUESTED" in queued_payment["reason_codes"]
    assert queued_payment["compensation_request_cop"] == 25000
    assert queued_payment["automatic_compensation_allowed"] is False
