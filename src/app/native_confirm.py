"""
Confirmacion NATIVA del lado Python (EGM-74): un dialogo del sistema que el JS del webview no puede
pulsar ni falsificar, mostrado antes de acciones que ejecutan o persisten codigo.

Limite honesto: el token de confirmacion de instalacion es anti-accidente (lo emite y lo valida el mismo
puente al que llama el JS). La barrera real contra un JS comprometido es este dialogo. Lo que un JS
comprometido teclee en una shell YA abierta (`pty_write_input`) no se puede confirmar: no hay un limite
de confianza entre "el usuario teclea" y "el JS teclea" en ese canal.

Sin ventana (modo headless o tests) la accion se rechaza con `CONFIRMATION_UNAVAILABLE`, salvo que el
entorno del proceso fije `MCP2P_TEST_AUTO_CONFIRM=1` DENTRO de pytest (fuera de pytest se ignora, EGM-82).
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger("mcp2p.app.native_confirm")

TEST_AUTO_CONFIRM_ENV = "MCP2P_TEST_AUTO_CONFIRM"
CONFIRMATION_DECLINED = "CONFIRMATION_DECLINED"
CONFIRMATION_UNAVAILABLE = "CONFIRMATION_UNAVAILABLE"
# Tras este numero de rechazos seguidos se corta el goteo de dialogos durante `_COOLDOWN_S` (anti-molestia).
_MAX_DECLINES = 3
_COOLDOWN_S = 60.0
_MAX_MESSAGE_CHARS = 1500


def _test_auto_confirm_enabled() -> bool:
    """`MCP2P_TEST_AUTO_CONFIRM=1` solo cuenta dentro de pytest (EGM-82).

    Fuera de pytest se ignora: una variable olvidada en el perfil de la shell, heredada de un panel o
    escrita por un agente en `~/.bashrc` no puede desactivar en silencio la confirmacion nativa de la GUI.
    """
    if os.environ.get(TEST_AUTO_CONFIRM_ENV) != "1":
        return False
    if "pytest" not in sys.modules:
        logger.warning("%s=1 ignorada: solo vale dentro de pytest.", TEST_AUTO_CONFIRM_ENV)
        return False
    return True


def _dev_sandbox_auto_confirm(title: str, message: str) -> bool:
    """Devkit (decision B): respuesta automatica SOLO en modo pruebas, con la base de datos dentro del sandbox y con la
    auditoria escrita. Si la auditoria no se puede escribir NO se confirma (se pide el dialogo real). La regla EGM-82 de
    arriba no se toca: fuera del sandbox y fuera de pytest un dialogo nunca se omite."""
    from src.runtime.devmode import dev_auto_confirm_enabled

    if not dev_auto_confirm_enabled():
        return False
    try:
        from src.app.devkit.audit import default_audit

        audit = default_audit()
        if audit is None:
            return False
        audit.record("native_confirm.auto", title=title, message=message)
    except Exception as exc:  # sin rastro de auditoria no hay confirmacion automatica
        logger.warning("Confirmacion automatica del devkit descartada (auditoria no disponible): %s", exc)
        return False
    logger.warning("Confirmacion nativa respondida por el modo de pruebas (sandbox): %s", title)
    return True


class NativeConfirmationService:
    """Un dialogo nativo a la vez; el texto mostrado es SIEMPRE el que construye Python."""

    def __init__(
        self,
        window_getter: Callable[[], Any],
        *,
        dialog: Optional[Callable[[str, str], Any]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._window_getter = window_getter
        # `dialog(title, message) -> bool` inyectable para tests; por defecto, el de PyWebView.
        self.dialog = dialog
        self._clock = clock
        self._lock = threading.Lock()
        self._declined_streak = 0
        self._blocked_until = 0.0

    def _default_dialog(self) -> Optional[Callable[[str, str], Any]]:
        window = self._window_getter()
        fn = getattr(window, "create_confirmation_dialog", None) if window is not None else None
        return fn if callable(fn) else None

    def confirm(self, title: str, message: str) -> Optional[Dict[str, Any]]:
        """`None` si el usuario acepto; si no, la respuesta de error `{success: False, code, message}`."""
        if _test_auto_confirm_enabled():
            logger.warning("Confirmacion nativa omitida por %s (solo pruebas): %s", TEST_AUTO_CONFIRM_ENV, title)
            return None
        if _dev_sandbox_auto_confirm(title, message):
            return None
        dialog = self.dialog or self._default_dialog()
        if dialog is None:
            return {
                "success": False,
                "code": CONFIRMATION_UNAVAILABLE,
                "message": "No hay ventana para pedir confirmacion nativa; la accion se rechaza.",
            }
        text = message if len(message) <= _MAX_MESSAGE_CHARS else message[:_MAX_MESSAGE_CHARS] + "\n[...recortado]"
        with self._lock:  # un dialogo a la vez
            if self._clock() < self._blocked_until:
                return {
                    "success": False,
                    "code": CONFIRMATION_DECLINED,
                    "message": "Demasiadas confirmaciones rechazadas seguidas; espere un minuto.",
                }
            try:
                answer = dialog(title, f"{title}\n\n{text}")
            except Exception as exc:
                logger.warning("El dialogo nativo fallo (%s); se rechaza la accion.", exc)
                return {
                    "success": False,
                    "code": CONFIRMATION_UNAVAILABLE,
                    "message": "No se pudo mostrar el dialogo nativo de confirmacion; la accion se rechaza.",
                }
            if answer is True:
                self._declined_streak = 0
                return None
            self._declined_streak += 1
            if self._declined_streak >= _MAX_DECLINES:
                self._blocked_until = self._clock() + _COOLDOWN_S
                self._declined_streak = 0
        return {
            "success": False,
            "code": CONFIRMATION_DECLINED,
            "message": "La accion fue rechazada en el dialogo de confirmacion.",
        }
