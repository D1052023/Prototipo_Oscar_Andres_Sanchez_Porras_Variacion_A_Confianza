"""API HTTP de CaféClaro — Confianza en Cada Taza.

Expone la evaluación explicable, la salud del proceso y la cola local
de revisión humana. No ejecuta compensaciones monetarias.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from uuid import uuid4

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app import __version__
from app.engine import engine, utc_now
from app.errors import error_details_from_validation, request_id_from_body
from app.models import DecisionResponse, DecisionStatus, ErrorDetail, EvaluateRequest, HealthResponse, QueueResponse
from app.observability import log_event
from app.queue import review_queue
from app.rules_data import load_policies, load_stores

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def _example(name: str) -> dict[str, object]:
    with (EXAMPLES_DIR / name).open(encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise RuntimeError(f"El ejemplo {name} no es un objeto JSON.")
    return payload


EVALUATE_EXAMPLES = {
    "caso_valido": {
        "summary": "Caso válido",
        "description": "Cliente oro en tienda, código ORIGEN10 y sin compensación. Aplica POL-01.",
        "value": _example("caso1_valido.json"),
    },
    "entrada_invalida": {
        "summary": "Entrada inválida",
        "description": "Lista de productos vacía y compensación negativa. Responde 422 y no decide un beneficio.",
        "value": _example("caso2_invalido.json"),
    },
    "conflicto_normativo": {
        "summary": "Conflicto POL-01 v1 y POL-02 v2",
        "description": "El escenario de conflicto suspende la precedencia y envía el caso a revisión humana.",
        "value": _example("caso3_conflicto.json"),
    },
    "compensacion_monetaria": {
        "summary": "Compensación monetaria",
        "description": "Un monto en COP mayor que cero bloquea el pago automático y queda en revisión humana.",
        "value": _example("caso3_compensacion.json"),
    },
}


def configure_logging() -> None:
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(level=level, format="%(message)s")
    logging.getLogger("cafeclaro").setLevel(level)


def create_app() -> FastAPI:
    configure_logging()
    load_policies()
    load_stores()
    application = FastAPI(
        title="CaféClaro — Confianza en Cada Taza",
        version=__version__,
        summary="Decisiones de beneficio explicables, sin compensación monetaria automática.",
        description=(
            "Prototipo ficticio de Café Origen para la iniciativa CaféClaro. "
            "Cada evaluación devuelve request_id, decision_id, la regla o las reglas en tensión "
            "y una explicación en lenguaje natural. automatic_compensation_allowed es siempre false. "
            "Un conflicto entre POL-01 (línea v1) y POL-02 (línea v2), una compensación en COP "
            "o una apelación detienen la aplicación automática y registran el caso para revisión humana."
        ),
        openapi_tags=[
            {"name": "sistema", "description": "Salud del prototipo local."},
            {"name": "decisiones", "description": "Evaluación explicable y cola de revisión humana."},
        ],
    )
    application.add_exception_handler(RequestValidationError, handle_validation_error)
    application.add_exception_handler(Exception, handle_unexpected_error)

    @application.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        return {
            "service": "cafeclaro-confianza",
            "docs": "/docs",
            "health": "/health",
            "evaluate": "/v1/decisions/evaluate",
            "human_review_queue": "/v1/decisions/human-review-queue",
        }

    @application.get("/health", response_model=HealthResponse, tags=["sistema"])
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service="cafeclaro-confianza",
            environment=os.getenv("APP_ENV", "local"),
            compensation_execution="disabled",
        )

    @application.post(
        "/v1/decisions/evaluate",
        response_model=DecisionResponse,
        tags=["decisiones"],
        summary="Evalúa un beneficio y explica la decisión",
        description=(
            "Genera request_id y decision_id. Si la entrada es válida y hay una sola resolución "
            "normativa, responde DECIDED. Si simulate_policy_conflict es true, responde CONFLICT. "
            "Si hay compensación monetaria o apelación, responde PENDING_HUMAN_REVIEW. "
            "En ningún caso ejecuta un pago."
        ),
        responses={
            400: {"model": DecisionResponse, "description": "La tienda no existe en el catálogo simulado."},
            422: {"model": DecisionResponse, "description": "JSON malformado, campos faltantes o valores inválidos."},
            500: {"model": DecisionResponse, "description": "Fallo interno. No se aplicó ningún beneficio ni pago."},
        },
    )
    def evaluate(
        payload: EvaluateRequest = Body(openapi_examples=EVALUATE_EXAMPLES),
    ) -> JSONResponse:
        response, status_code = engine.evaluate(payload)
        return _json(response, status_code)

    @application.get(
        "/v1/decisions/human-review-queue",
        response_model=QueueResponse,
        tags=["decisiones"],
        summary="Lista los casos en revisión humana",
        description="Registro en memoria del proceso actual. No aprueba ni paga compensaciones.",
    )
    def human_review_queue() -> QueueResponse:
        cases = review_queue.list_cases()
        return QueueResponse(count=len(cases), cases=cases)

    return application


def _json(response: DecisionResponse, status_code: int) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=response.model_dump(mode="json"),
        headers={
            "X-Request-Id": response.request_id,
            "X-Decision-Id": response.decision_id,
        },
    )


async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """No llega al motor: una entrada inválida no aplica beneficios ni pagos."""
    del request
    details = error_details_from_validation(exc)
    response = DecisionResponse(
        request_id=request_id_from_body(exc.body, details),
        decision_id=str(uuid4()),
        status=DecisionStatus.VALIDATION_ERROR,
        automatic_benefit_applied=False,
        explanation=(
            "La solicitud no superó la validación de entrada. No se consultó una resolución "
            "automática de beneficio, no se aplicó ningún beneficio y no se ejecutó ninguna "
            "compensación monetaria."
        ),
        automatic_compensation_allowed=False,
        requires_human_approval=False,
        error_details=details,
        evaluated_at=utc_now(),
    )
    log_event(
        "decision_rejected",
        request_id=response.request_id,
        decision_id=response.decision_id,
        status=response.status.value,
        automatic_compensation_allowed=False,
        error_codes=[detail.code for detail in details],
    )
    return _json(response, 422)


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Cualquier fallo no controlado se responde sin aplicar un beneficio ni un pago."""
    del request
    log_event(
        "decision_failed",
        error_type=exc.__class__.__name__,
        automatic_compensation_allowed=False,
        automatic_benefit_applied=False,
    )
    logging.getLogger("cafeclaro").error("decision_failed", exc_info=exc)
    response = DecisionResponse(
        request_id=str(uuid4()),
        decision_id=str(uuid4()),
        status=DecisionStatus.INTERNAL_ERROR,
        automatic_benefit_applied=False,
        explanation=(
            "Ocurrió un error interno al evaluar la decisión. No se aplicó ningún beneficio "
            "ni ninguna compensación monetaria."
        ),
        automatic_compensation_allowed=False,
        requires_human_approval=False,
        error_details=[
            ErrorDetail(
                code="INTERNAL_ERROR",
                field=None,
                message="No se pudo completar la evaluación. El detalle técnico quedó solo en el registro local.",
            )
        ],
        evaluated_at=utc_now(),
    )
    return _json(response, 500)


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
