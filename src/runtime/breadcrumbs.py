"""Marcas de diagnóstico (v2.0.2): un anillo pequeño en memoria con lo último que hizo la aplicación.

No escribe en disco, no abre sockets y no usa el puente de la ventana: solo anota (hora, hilo, tipo y unos pocos campos)
en un `deque` acotado. El guardián de la ventana lo vuelca entero en su informe cuando la memoria se dispara, así se ve
qué hacían la restauración, las terminales y la medición justo antes del desbordamiento.

`arm_watch` avisa al guardián de que empieza una actividad pesada (restaurar, abrir un panel) para que vigile de cerca
mientras dure; si no hay guardián registrado no hace nada.
"""

from __future__ import annotations

import collections
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional

MAX_EVENTS = 300
_MAX_TEXT = 160


def _clean(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    try:
        text = value if isinstance(value, str) else repr(value)
    except Exception:
        text = f"<{type(value).__name__}>"
    return text if len(text) <= _MAX_TEXT else text[: _MAX_TEXT - 1] + "…"


class BreadcrumbRing:
    def __init__(self, max_events: int = MAX_EVENTS, clock: Callable[[], float] = time.time) -> None:
        self._events: Deque[Dict[str, Any]] = collections.deque(maxlen=int(max_events))
        self._clock = clock
        self._lock = threading.Lock()

    def note(self, kind: str, **fields: Any) -> None:
        try:
            entry: Dict[str, Any] = {
                "t": round(self._clock(), 3),
                "thread": threading.current_thread().name,
                "kind": str(kind)[:60],
            }
            for key, value in fields.items():
                entry[str(key)[:40]] = _clean(value)
            with self._lock:
                self._events.append(entry)
        except Exception:  # una marca nunca puede romper el flujo que la emite
            return

    def recent(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._events)
        return items if limit is None else items[-int(limit):]

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


BREADCRUMBS = BreadcrumbRing()


def crumb(kind: str, **fields: Any) -> None:
    BREADCRUMBS.note(kind, **fields)


_watch_hook: Optional[Callable[..., Any]] = None


def set_watch_hook(hook: Optional[Callable[..., Any]]) -> None:
    global _watch_hook
    _watch_hook = hook


def arm_watch(reason: str, hold_s: Optional[float] = None) -> None:
    """Pide al guardián que vigile de cerca durante un rato; deja además una marca."""
    BREADCRUMBS.note("guard.arm", reason=reason)
    hook = _watch_hook
    if hook is None:
        return
    try:
        hook(reason, hold_s)
    except Exception:
        return
