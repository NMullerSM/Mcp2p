"""Abrir, escribir y leer paneles de una instancia de pruebas.

La ventana monta sus paneles al sincronizarse con el backend (solo al volver a activar la pestaña de terminales), no al
abrirse una sesion por el puente: por eso `open_fixture` abre el panel por el backend y fuerza el refresco de la pagina
cambiando de pestaña y volviendo (comprobado con una instancia real).
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, List, Optional

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
PANE_IDS = tuple(f"pane_{i}" for i in range(1, 7))  # HARD_MAX_PANES = 6 en terminalModel.js

JS_HAS_TERMINALS_TAB = "!!document.querySelector('[data-testid=\"tab-terminals\"]')"
JS_OPEN_WORKSPACE = (
    "(function(){var b=[].slice.call(document.querySelectorAll('button')).find(function(x){"
    "return (x.innerText||'').trim()==='Abrir Espacio'});if(b){b.click();return true}return false})()"
)


def js_click(testid: str) -> str:
    return f"(function(){{var e=document.querySelector('[data-testid=\"{testid}\"]');if(e){{e.click();return true}}return false}})()"


def js_pane_ready(pane_id: str) -> str:
    return f"!!document.querySelector('[data-testid=\"terminal-pane-{pane_id}\"] .xterm')"


_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-9A-Za-z]|\x1b[=>78]")


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


class PaneError(Exception):
    pass


class PaneDriver:
    def __init__(self, bridge: Any, ui: Any, *, poll_interval: float = 0.4) -> None:
        self._bridge = bridge
        self._ui = ui
        self._poll = poll_interval

    def _wait_for(self, expression: str, timeout: float) -> bool:
        deadline = time.time() + timeout
        while True:
            if self._ui.evaluate(expression):
                return True
            if time.time() >= deadline:
                return False
            time.sleep(self._poll)

    def ensure_terminals_view(self, timeout: float = 15.0) -> None:
        """Abre el proyecto en la pagina (si esta en el menu de proyectos) y deja activa la pestaña de terminales."""
        deadline = time.time() + timeout
        while not self._ui.evaluate(JS_HAS_TERMINALS_TAB):
            # El menu de proyectos tarda en cargar tras arrancar: el boton puede no existir aun, se reintenta.
            self._ui.evaluate(JS_OPEN_WORKSPACE)
            if self._ui.evaluate(JS_HAS_TERMINALS_TAB):
                break
            if time.time() >= deadline:
                raise PaneError("No se pudo abrir el proyecto en la ventana (no aparece la pestaña de terminales)")
            time.sleep(self._poll)
        self._ui.evaluate(js_click("tab-terminals"))

    def _free_pane(self) -> str:
        status = self._bridge.call("pty_get_matrix_status") or {}
        used = {s.get("pane_id") for s in status.get("sessions", []) if s.get("alive")}
        for pane_id in PANE_IDS:
            if pane_id not in used:
                return pane_id
        raise PaneError("No hay ningun panel libre (todos los paneles de la matriz estan en uso)")

    @staticmethod
    def _fixture_path(name: str) -> Path:
        stem = name[:-3] if name.endswith(".py") else name
        path = FIXTURES_DIR / f"{stem}.py"
        if not re.fullmatch(r"[a-z0-9_]+", stem) or not path.is_file():
            raise ValueError(f"Fixture desconocido: {name!r}")
        return path

    def open_fixture(self, fixture: str, *, cols: int = 100, rows: int = 28, timeout: float = 20.0) -> str:
        path = self._fixture_path(fixture)
        self.ensure_terminals_view()
        projects: List[Any] = (self._bridge.call("list_projects") or {}).get("projects", [])
        if not projects:
            raise PaneError("La instancia no tiene ningun proyecto")
        pane_id = self._free_pane()
        res = self._bridge.call(
            "pty_spawn_pane", pane_id, "custom_shell", "peer", f"python3 {path}", cols, rows, True, None, False,
            projects[0]["project_uuid"],
        )
        if not (res or {}).get("success"):
            raise PaneError(f"No se pudo abrir el panel: {(res or {}).get('code')} {(res or {}).get('message', '')}".strip())
        # La pagina solo se sincroniza al reactivar la pestaña: cambiar y volver.
        self._ui.evaluate(js_click("tab-kanban"))
        time.sleep(self._poll)
        self._ui.evaluate(js_click("tab-terminals"))
        if not self._wait_for(js_pane_ready(pane_id), timeout):
            raise PaneError(f"El panel {pane_id} no aparecio en la ventana en {timeout:g} s")
        return pane_id

    def send(self, pane_id: str, text: str) -> None:
        res = self._bridge.call("pty_write_input", pane_id, text)
        if isinstance(res, dict) and res.get("success") is False:
            raise PaneError(f"No se pudo escribir en {pane_id}: {res.get('code')}")

    def read(self, pane_id: str, max_chars: int = 4000, *, strip: bool = True) -> str:
        res = self._bridge.call("pty_poll_output", pane_id, 0) or {}
        text = str(res.get("text") or "")
        if strip:
            text = strip_ansi(text)
        return text[-max_chars:] if max_chars > 0 else text
