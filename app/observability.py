"""Registro estructurado en stdout para correlacionar cada evaluación."""

from __future__ import annotations

import json
import logging

logger = logging.getLogger("cafeclaro")


def log_event(event: str, **fields: object) -> None:
    """Emite una línea JSON. El prototipo no envía estos eventos a un tercero."""
    logger.info(json.dumps({"event": event, **fields}, ensure_ascii=False, default=str))
