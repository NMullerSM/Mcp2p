"""Balizas de la página (v2.0.2): lo último que hizo la ventana, recibido en el momento.

El rastro que la página guarda en `localStorage` se pierde si el guardián mata el proceso web (la escritura sale tarde y
una página colgada ya no ejecuta nada). La baliza es el camino contrario: la página manda sus eventos al backend por el
puente cada pocos décimos de segundo, y aquí quedan en un anillo acotado que el guardián vuelca en su informe. El último
evento recibido dice qué ocurría justo antes del cuelgue. Los datos llegan de la página: son no confiables, se limitan
en número, campos y tamaño, y nunca deciden nada.
"""

from __future__ import annotations

import collections
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional

MAX_EVENTS = 400
_MAX_BATCH = 100
_MAX_FIELDS = 10
_MAX_TEXT = 160


class PageBeaconRing:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._events: Deque[Dict[str, Any]] = collections.deque(maxlen=MAX_EVENTS)
        self._clock = clock
        self._lock = threading.Lock()

    def add(self, events: Any, heap_mb: Optional[float] = None) -> int:
        """Guarda un lote de la página con la hora de recepción; devuelve cuántos eventos aceptó."""
        if not isinstance(events, list):
            return 0
        now = round(self._clock(), 3)
        rows: List[Dict[str, Any]] = []
        for event in events[-_MAX_BATCH:]:
            if not isinstance(event, dict) or not str(event.get("kind") or ""):
                continue
            row: Dict[str, Any] = {"t": now}
            for key, value in list(event.items())[:_MAX_FIELDS]:
                name = "page_t" if key == "t" else str(key)[:40]
                if value is None or isinstance(value, (bool, int, float)):
                    row[name] = value
                else:
                    row[name] = str(value)[:_MAX_TEXT]
            if isinstance(heap_mb, (int, float)) and not isinstance(heap_mb, bool):
                row["heap_mb"] = heap_mb
            rows.append(row)
        with self._lock:
            self._events.extend(rows)
        return len(rows)

    def recent(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._events)
        return items if limit is None else items[-int(limit):]

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


PAGE_BEACONS = PageBeaconRing()
