"""Traduce fallos de entrada a un error estructurado, sin evaluar políticas."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi.exceptions import RequestValidationError

from app.models import ErrorDetail

_RANGE_TYPES = {
    "greater_than_equal",
    "less_than_equal",
    "greater_than",
    "less_than",
}
_TYPE_ERRORS = {
    "int_parsing",
    "int_type",
    "float_parsing",
    "float_type",
    "list_type",
    "dict_type",
    "bool_parsing",
    "bool_type",
    "string_type",
    "model_attributes_type",
}


def error_field(loc: object) -> str | None:
    if not isinstance(loc, (list, tuple)):
        return None
    parts = [str(part) for part in loc if part != "body"]
    return ".".join(parts) if parts else None


def error_code(err_type: str) -> str:
    if err_type == "missing":
        return "MISSING_FIELD"
    if err_type == "json_invalid":
        return "MALFORMED_JSON"
    if err_type in _RANGE_TYPES:
        return "VALUE_OUT_OF_RANGE"
    if err_type == "too_short":
        return "VALUE_TOO_SHORT"
    if err_type == "too_long":
        return "VALUE_TOO_LONG"
    if err_type in {"literal_error", "enum"}:
        return "VALUE_NOT_ALLOWED"
    if err_type in _TYPE_ERRORS:
        return "INVALID_TYPE"
    if err_type == "extra_forbidden":
        return "UNEXPECTED_FIELD"
    return "VALIDATION_ERROR"


def error_message(err: dict[str, Any], field: str | None) -> str:
    err_type = str(err.get("type", ""))
    label = field or "cuerpo"
    ctx = err.get("ctx") if isinstance(err.get("ctx"), dict) else {}
    if err_type == "missing":
        return f"El campo '{label}' es obligatorio."
    if err_type == "json_invalid":
        return "El cuerpo de la petición no es JSON válido."
    if err_type == "greater_than_equal":
        return f"El campo '{label}' debe ser mayor o igual que {ctx.get('ge')}."
    if err_type == "less_than_equal":
        return f"El campo '{label}' debe ser menor o igual que {ctx.get('le')}."
    if err_type == "greater_than":
        return f"El campo '{label}' debe ser mayor que {ctx.get('gt')}."
    if err_type == "less_than":
        return f"El campo '{label}' debe ser menor que {ctx.get('lt')}."
    if err_type == "too_short" and field == "items":
        return "Debe incluir al menos un producto en 'items'."
    if err_type in _TYPE_ERRORS:
        return f"El campo '{label}' tiene un tipo de dato inválido."
    if err_type in {"literal_error", "enum"}:
        return f"El campo '{label}' contiene un valor no permitido."
    if err_type == "extra_forbidden":
        return f"El campo '{label}' no forma parte del contrato."
    raw = err.get("msg")
    if isinstance(raw, str) and raw:
        return raw
    return "El valor enviado no es válido."


def error_details_from_validation(exc: RequestValidationError) -> list[ErrorDetail]:
    details: list[ErrorDetail] = []
    for err in exc.errors():
        if not isinstance(err, dict):
            continue
        err_type = str(err.get("type", ""))
        field = "body" if err_type == "json_invalid" else error_field(err.get("loc"))
        details.append(
            ErrorDetail(
                code=error_code(err_type),
                field=field,
                message=error_message(err, field),
            )
        )
    if details:
        return details
    return [
        ErrorDetail(
            code="VALIDATION_ERROR",
            field=None,
            message="La solicitud no superó la validación de entrada.",
        )
    ]


def request_id_from_body(body: object, details: list[ErrorDetail]) -> str:
    """Reutiliza un request_id válido del cuerpo. Si el campo vino mal, genera otro."""
    invalid_fields = {detail.field for detail in details}
    if "request_id" in invalid_fields:
        return str(uuid4())
    if isinstance(body, dict):
        value = body.get("request_id")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return str(uuid4())
