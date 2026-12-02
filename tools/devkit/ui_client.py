"""Cliente de la pagina del devkit: todo va por el puente autenticado (`ui.*`), sin puerto de inspector.

Sustituye al cliente del inspector remoto de WebKit, que acepta WebSockets de cualquier `Origin` y dejaba a una web del
navegador ejecutar JS en la ventana saltandose token, lista blanca y auditoria.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from tools.devkit.bridge_client import BridgeError

_MAX_CALL_TIMEOUT_S = 25.0  # por debajo del tiempo maximo HTTP del BridgeClient (30 s)


class UiError(Exception):
    pass


class UiTimeout(UiError):
    pass


class BridgeUiClient:
    def __init__(self, bridge: Any, timeout: float = 5.0) -> None:
        self._bridge = bridge
        self.timeout = float(timeout)

    def connect(self) -> None:  # compatibilidad: no hay conexion aparte que abrir
        return None

    def close(self) -> None:
        return None

    def _rpc(self, method: str, **params: Any) -> Any:
        try:
            return self._bridge.rpc(method, **params)
        except BridgeError as exc:
            if exc.code == "TIMEOUT":
                raise UiTimeout(exc.message) from exc
            if exc.code == "UI_ERROR":
                raise UiError(exc.message) from exc
            raise UiError(f"{exc.code}: {exc.message}") from exc

    def evaluate(self, expression: str, timeout: Optional[float] = None) -> Any:
        wait = min(self.timeout if timeout is None else float(timeout), _MAX_CALL_TIMEOUT_S)
        return self._rpc("ui.eval", expression=expression, timeout=wait)

    def wait_for(self, expression: str, timeout: float = 10.0, interval: float = 0.2) -> bool:
        """Evalua hasta que sea verdadera (la pagina puede estar cargando). Falso si no llega a serlo."""
        deadline = time.time() + timeout
        while True:
            try:
                if self.evaluate(expression):
                    return True
            except UiError:
                pass  # sin ventana todavia, pagina cargando o colgada: se reintenta hasta el plazo
            if time.time() >= deadline:
                return False
            time.sleep(interval)

    def dom(self, selector: str) -> str:
        value = self._rpc("ui.dom", selector=selector)
        return value if isinstance(value, str) else ""

    def console_errors(self, clear: bool = False) -> List[Dict[str, Any]]:
        value = self._rpc("ui.console_errors", clear=bool(clear))
        return value if isinstance(value, list) else []
