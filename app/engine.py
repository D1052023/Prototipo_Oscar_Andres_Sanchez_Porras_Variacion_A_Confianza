"""Motor de decisión de CaféClaro.

Invariante de confianza: este módulo no ejecuta compensaciones monetarias.
No hay cliente de pagos ni efecto contable. `automatic_compensation_allowed`
se fija siempre en False. Si hay conflicto normativo, compensación en COP
o apelación, el beneficio promocional tampoco se aplica: el caso queda
en la cola de revisión humana.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from app.models import (
    BenefitDetail,
    DecisionResponse,
    DecisionStatus,
    ErrorDetail,
    EvaluateRequest,
    HumanReviewCase,
)
from app.observability import log_event
from app.queue import review_queue
from app.rules_data import Policy, Store, as_rule, get_store, load_policies

POLICY_CONFLICT = "POLICY_CONFLICT"
MONETARY_COMPENSATION_REQUESTED = "MONETARY_COMPENSATION_REQUESTED"
APPEAL_REQUESTED = "APPEAL_REQUESTED"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DecisionEngine:
    def evaluate(self, payload: EvaluateRequest) -> tuple[DecisionResponse, int]:
        request_id = payload.request_id or str(uuid4())
        decision_id = str(uuid4())
        evaluated_at = utc_now()
        store = get_store(payload.store_id)
        if store is None:
            response = self._invalid_store(payload, request_id, decision_id, evaluated_at)
            self._log(response)
            return response, 400

        matched = self._matching_policies(payload)
        reason_codes = self._reason_codes(payload)
        if reason_codes:
            response = self._blocked(
                payload,
                store,
                matched,
                reason_codes,
                request_id,
                decision_id,
                evaluated_at,
            )
            review_queue.add(self._queue_case(payload, response))
            self._log(response)
            return response, 200

        response = self._decide(payload, store, matched, request_id, decision_id, evaluated_at)
        self._log(response)
        return response, 200

    def _matching_policies(self, payload: EvaluateRequest) -> list[Policy]:
        matched: list[Policy] = []
        for policy in load_policies():
            if payload.channel not in policy.channels:
                continue
            if payload.customer_tier_or_status not in policy.eligible_tiers:
                continue
            if policy.promo_required and payload.promo_code not in policy.promo_codes:
                continue
            matched.append(policy)
        return sorted(matched, key=lambda policy: policy.policy_id)

    def _reason_codes(self, payload: EvaluateRequest) -> list[str]:
        codes: list[str] = []
        if payload.simulate_policy_conflict:
            codes.append(POLICY_CONFLICT)
        if payload.compensation_request_cop > 0:
            codes.append(MONETARY_COMPENSATION_REQUESTED)
        if payload.appeal_requested:
            codes.append(APPEAL_REQUESTED)
        return codes

    def _invalid_store(
        self,
        payload: EvaluateRequest,
        request_id: str,
        decision_id: str,
        evaluated_at: str,
    ) -> DecisionResponse:
        return DecisionResponse(
            request_id=request_id,
            decision_id=decision_id,
            status=DecisionStatus.VALIDATION_ERROR,
            automatic_benefit_applied=False,
            explanation=(
                f"No se evaluó la decisión porque la tienda '{payload.store_id}' no existe "
                "en el catálogo simulado de Café Origen. No se aplicó ningún beneficio "
                "ni ninguna compensación monetaria."
            ),
            automatic_compensation_allowed=False,
            requires_human_approval=False,
            error_details=[
                ErrorDetail(
                    code="STORE_NOT_FOUND",
                    field="store_id",
                    message=(
                        f"La tienda '{payload.store_id}' no existe en el catálogo simulado de Café Origen."
                    ),
                )
            ],
            evaluated_at=evaluated_at,
        )

    def _blocked(
        self,
        payload: EvaluateRequest,
        store: Store,
        matched: list[Policy],
        reason_codes: list[str],
        request_id: str,
        decision_id: str,
        evaluated_at: str,
    ) -> DecisionResponse:
        conflict = POLICY_CONFLICT in reason_codes
        status = DecisionStatus.CONFLICT if conflict else DecisionStatus.PENDING_HUMAN_REVIEW
        chosen = self._choose(matched) if matched and not conflict else None
        contested = [as_rule(policy) for policy in matched] if conflict else None
        if conflict and not contested:
            # El escenario de conflicto está activo aunque ninguna política encaje.
            # Se listan las políticas vigentes para que la revisión vea qué se comparó.
            contested = [as_rule(policy) for policy in load_policies()]
        return DecisionResponse(
            request_id=request_id,
            decision_id=decision_id,
            status=status,
            rule_applied=as_rule(chosen) if chosen is not None else None,
            contested_rules=contested,
            automatic_benefit_applied=False,
            explanation=self._blocked_explanation(payload, store, matched, chosen, conflict),
            automatic_compensation_allowed=False,
            requires_human_approval=True,
            reason_codes=reason_codes,
            evaluated_at=evaluated_at,
        )

    def _decide(
        self,
        payload: EvaluateRequest,
        store: Store,
        matched: list[Policy],
        request_id: str,
        decision_id: str,
        evaluated_at: str,
    ) -> DecisionResponse:
        if not matched:
            return DecisionResponse(
                request_id=request_id,
                decision_id=decision_id,
                status=DecisionStatus.DECIDED,
                automatic_benefit_applied=False,
                explanation=self._no_benefit_explanation(payload, store),
                automatic_compensation_allowed=False,
                requires_human_approval=False,
                evaluated_at=evaluated_at,
            )

        chosen = self._choose(matched)
        subtotal = sum(item.quantity * item.unit_price_cop for item in payload.items)
        discount = subtotal * chosen.discount_percent // 100
        return DecisionResponse(
            request_id=request_id,
            decision_id=decision_id,
            status=DecisionStatus.DECIDED,
            rule_applied=as_rule(chosen),
            automatic_benefit_applied=True,
            benefit=BenefitDetail(
                benefit_type=chosen.benefit_type,
                description=chosen.benefit_label,
                discount_percent=chosen.discount_percent,
                subtotal_cop=subtotal,
                estimated_discount_cop=discount,
            ),
            explanation=self._decided_explanation(payload, store, chosen, matched, subtotal, discount),
            automatic_compensation_allowed=False,
            requires_human_approval=False,
            evaluated_at=evaluated_at,
        )

    def _choose(self, matched: list[Policy]) -> Policy:
        """Precedencia explícita: el rango menor gana. Solo se usa fuera del conflicto."""
        return sorted(matched, key=lambda policy: (policy.precedence_rank, policy.policy_id))[0]

    def _blocked_explanation(
        self,
        payload: EvaluateRequest,
        store: Store,
        matched: list[Policy],
        chosen: Policy | None,
        conflict: bool,
    ) -> str:
        parts: list[str] = []
        place = f"{store.name} ({store.city}, {store.store_id})"
        if conflict:
            described = matched or list(load_policies())
            listed = "; ".join(self._describe_policy(policy) for policy in described)
            both_lines = {policy.policy_id for policy in matched} >= {"POL-01", "POL-02"}
            precedence = (
                " En operación normal POL-02 (precedencia 1) ganaría a POL-01 (precedencia 2), "
                "pero ese desempate queda suspendido porque el escenario de conflicto está activo."
                if both_lines
                else " La precedencia automática queda suspendida mientras el escenario de conflicto está activo."
            )
            parts.append(
                "Conflicto normativo sin precedencia aplicable. "
                f"El escenario de conflicto está activo para la tienda {place}, "
                f"canal {payload.channel} y estado «{payload.customer_tier_or_status}». "
                f"Políticas en tensión: {listed}.{precedence}"
            )
        if payload.compensation_request_cop > 0:
            parts.append(
                f"Se solicitó una compensación monetaria de {payload.compensation_request_cop} COP. "
                "Ese pago no se ejecuta de forma automática."
            )
        if payload.appeal_requested:
            parts.append("El cliente solicitó una apelación, que solo puede resolver una persona revisora.")
        if chosen is not None:
            parts.append(
                "La regla candidata no se aplicó: "
                f"{self._describe_policy(chosen)}."
            )
        parts.append(
            "El caso quedó en la cola de revisión humana. "
            "automatic_compensation_allowed es false y no se aplicó ningún beneficio automático."
        )
        return " ".join(parts)

    def _decided_explanation(
        self,
        payload: EvaluateRequest,
        store: Store,
        chosen: Policy,
        matched: list[Policy],
        subtotal: int,
        discount: int,
    ) -> str:
        overlap = ""
        if len(matched) > 1:
            others = ", ".join(
                policy.policy_id for policy in matched if policy.policy_id != chosen.policy_id
            )
            overlap = (
                f" También coincidía {others}; se usó la precedencia explícita "
                f"(rango {chosen.precedence_rank}) porque el escenario de conflicto está apagado."
            )
        promo = f" Código promocional: {payload.promo_code}." if payload.promo_code else ""
        return (
            "Decisión automática de beneficio promocional, sin compensación monetaria. "
            f"Se aplicó {self._describe_policy(chosen)}. "
            f"Tienda {store.name} en {store.city} ({store.store_id}), canal {payload.channel}, "
            f"estado de cliente «{payload.customer_tier_or_status}».{promo}{overlap} "
            f"Beneficio: {chosen.benefit_label}. Subtotal simulado {subtotal} COP; "
            f"descuento estimado {discount} COP. "
            "automatic_compensation_allowed es false: este servicio no ejecuta compensaciones en dinero."
        )

    def _no_benefit_explanation(self, payload: EvaluateRequest, store: Store) -> str:
        promo = payload.promo_code or "ninguno"
        return (
            "No hay una política vigente que otorgue un beneficio automático para esta combinación. "
            f"Tienda {store.name} ({store.store_id}), canal {payload.channel}, "
            f"estado «{payload.customer_tier_or_status}», código {promo}. "
            "No se aplicó ningún beneficio ni ninguna compensación monetaria. "
            "La solicitud queda decidida sin beneficio y automatic_compensation_allowed es false."
        )

    def _describe_policy(self, policy: Policy) -> str:
        line = "línea v1" if policy.policy_id == "POL-01" else "línea v2" if policy.policy_id == "POL-02" else "catálogo"
        return (
            f"{policy.policy_id} versión {policy.version} ({line}, vigente desde {policy.effective_date}, "
            f"fuente «{policy.source_name}»)"
        )

    def _queue_case(self, payload: EvaluateRequest, response: DecisionResponse) -> HumanReviewCase:
        contested_ids = [rule.policy_id for rule in response.contested_rules or []]
        return HumanReviewCase(
            request_id=response.request_id,
            decision_id=response.decision_id,
            status=response.status,
            reason_codes=list(response.reason_codes),
            explanation=response.explanation,
            store_id=payload.store_id,
            channel=payload.channel,
            customer_tier_or_status=payload.customer_tier_or_status,
            promo_code=payload.promo_code,
            compensation_request_cop=payload.compensation_request_cop,
            contested_policy_ids=contested_ids,
            queued_at=response.evaluated_at,
            automatic_compensation_allowed=False,
        )

    def _log(self, response: DecisionResponse) -> None:
        log_event(
            "decision_evaluated",
            request_id=response.request_id,
            decision_id=response.decision_id,
            status=response.status.value,
            automatic_benefit_applied=response.automatic_benefit_applied,
            automatic_compensation_allowed=response.automatic_compensation_allowed,
            requires_human_approval=response.requires_human_approval,
            reason_codes=response.reason_codes,
            policy_id=response.rule_applied.policy_id if response.rule_applied else None,
        )


engine = DecisionEngine()
