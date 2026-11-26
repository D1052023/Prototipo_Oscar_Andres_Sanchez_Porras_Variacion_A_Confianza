"""Cola en memoria de revisión humana.

Es un registro local del prototipo. Agregar un caso no lo aprueba y no
mueve dinero. El contenido se pierde al reiniciar el proceso.
"""

from __future__ import annotations

import threading

from app.models import HumanReviewCase


class HumanReviewQueue:
    def __init__(self) -> None:
        self._items: list[HumanReviewCase] = []
        self._lock = threading.Lock()

    def add(self, case: HumanReviewCase) -> None:
        with self._lock:
            self._items.append(case)

    def list_cases(self) -> list[HumanReviewCase]:
        with self._lock:
            return list(self._items)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


review_queue = HumanReviewQueue()
