"""Manejo de la pagina desde el modo de pruebas, por el puente autenticado y SIN puerto de inspector.

El inspector remoto de WebKit acepta WebSockets de cualquier `Origin`: una web del navegador podria ejecutar JS en la ventana y
llamar a toda la API saltandose lista blanca, auditoria y token. Aqui se usa `window.evaluate_js` de pywebview (el mismo mecanismo
que ya usa el guardian): solo llega quien tiene el token del puente. Si la pagina esta colgada la llamada no vuelve; por eso se
ejecuta en un hilo con tiempo maximo y devuelve `UiTimeout`.
"""

from __future__ import annotations

import json
import threading
from typing import Any, Callable, Dict, List, Optional

_MIN_TIMEOUT_S = 0.1
_MAX_TIMEOUT_S = 60.0


class UiError(Exception):
    code = "UI_ERROR"


class UiTimeout(UiError):
    code = "TIMEOUT"


def _wrap(expression: str) -> str:
    """Evalua `expression` como `Runtime.evaluate` (valor de la ultima sentencia) y devuelve siempre un JSON con `ok`."""
    return (
        "(function(){try{return JSON.stringify({ok:true,v:(0,eval)(" + json.dumps(expression) + ")})}"
        "catch(e){return JSON.stringify({ok:false,error:String((e&&e.stack)?e.stack.split('\\n')[0]:e)})}})()"
    )


class UiBridge:
    def __init__(self, window_getter: Callable[[], Any], default_timeout: float = 5.0) -> None:
        self._window_getter = window_getter
        self._default_timeout = default_timeout

    def evaluate(self, expression: str, timeout: Optional[float] = None) -> Any:
        window = self._window_getter()
        if window is None:
            raise UiError("No hay ventana abierta")
        wait = min(max(float(self._default_timeout if timeout is None else timeout), _MIN_TIMEOUT_S), _MAX_TIMEOUT_S)
        box: Dict[str, Any] = {}
        done = threading.Event()

        def run() -> None:
            try:
                box["raw"] = window.evaluate_js(_wrap(expression))
            except Exception as exc:  # noqa: BLE001
                box["exc"] = exc
            finally:
                done.set()

        threading.Thread(target=run, name="devkit-ui-eval", daemon=True).start()
        if not done.wait(wait):
            raise UiTimeout(f"La pagina no respondio en {wait:g} s (¿esta colgada?)")
        if "exc" in box:
            raise UiError(f"{type(box['exc']).__name__}: {box['exc']}")
        raw = box.get("raw")
        if not isinstance(raw, str) or not raw:
            raise UiError("La pagina devolvio una respuesta vacia")
        try:
            reply = json.loads(raw)
        except ValueError as exc:
            raise UiError("La pagina devolvio una respuesta que no es JSON") from exc
        if not reply.get("ok"):
            raise UiError(str(reply.get("error") or "error de la pagina"))
        return reply.get("v")

    def dom(self, selector: str) -> str:
        value = self.evaluate(
            "(function(){var e=document.querySelector(" + json.dumps(selector) + ");return e?e.outerHTML:''})()"
        )
        return value if isinstance(value, str) else ""

    def console_errors(self, clear: bool = False) -> List[Dict[str, Any]]:
        value = self.evaluate(
            "(function(){var a=window.__mcp2pDevErrors||[];var out=a.slice();"
            + ("a.length=0;" if clear else "")
            + "return out})()"
        )
        return value if isinstance(value, list) else []
