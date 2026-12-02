"""Servidor MCP `mcp2p-devkit` (stdio): da a un agente las herramientas del modo de pruebas.

Ninguna herramienta devuelve el token del puente: `start` publica solo puertos, rutas y el pid. El estado (instancia, cliente
del puente, cliente de la pagina y controlador de paneles) vive en memoria en un `DevkitSession`.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

from mcp.server.mcpserver import MCPServer

from tools.devkit.bridge_client import BridgeClient, BridgeError
from tools.devkit.panes import PaneDriver, PaneError
from tools.devkit.report import build_report
from tools.devkit.ui_client import BridgeUiClient, UiError, UiTimeout


class DevkitError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _error(code: str, message: str) -> Dict[str, Any]:
    return {"error": {"code": code, "message": message}}


class DevkitSession:
    def __init__(
        self,
        *,
        start_fn: Optional[Callable[[], Any]] = None,
        bridge_factory: Callable[[Dict[str, Any]], Any] = BridgeClient,
        ui_factory: Callable[[Any], Any] = BridgeUiClient,
        driver_factory: Callable[[Any, Any], Any] = PaneDriver,
    ) -> None:
        if start_fn is None:
            from tools.devkit.instance import start_instance

            start_fn = start_instance
        self._start_fn = start_fn
        self._bridge_factory = bridge_factory
        self._ui_factory = ui_factory
        self._driver_factory = driver_factory
        self.instance: Any = None
        self.bridge: Any = None
        self.ui: Any = None
        self.driver: Any = None

    def running(self) -> bool:
        return self.instance is not None and bool(self.instance.alive())

    def public_info(self) -> Dict[str, Any]:
        if self.instance is None:
            return {"running": False}
        manifest = self.instance.manifest
        return {
            "running": self.running(),
            "pid": manifest.get("pid"),
            "sandbox": manifest.get("sandbox"),
            "bridge_port": manifest.get("bridge_port"),
            "log_file": manifest.get("log_file"),
            "audit_file": manifest.get("audit_file"),
        }

    def start(self) -> Dict[str, Any]:
        if self.running():
            return {**self.public_info(), "already_running": True}
        self.instance = self._start_fn()
        try:
            self.bridge = self._bridge_factory(self.instance.manifest)
            self.ui = self._ui_factory(self.bridge)
            self.ui.connect()
            self.ui.wait_for("document.readyState === 'complete' && document.title.length > 0", timeout=30.0)
            self.driver = self._driver_factory(self.bridge, self.ui)
        except BaseException:
            self.stop()  # nunca queda una instancia viva sin sesion que la gobierne
            raise
        return self.public_info()

    def stop(self, cleanup: bool = False) -> Dict[str, Any]:
        if self.ui is not None:
            self.ui.close()
        if self.instance is not None:
            self.instance.stop(cleanup=cleanup)
        info = {"running": False}
        self.instance = self.bridge = self.ui = self.driver = None
        return info

    def require(self) -> None:
        if not self.running() or self.bridge is None or self.ui is None or self.driver is None:
            raise DevkitError("NO_INSTANCE", "No hay una instancia de pruebas en marcha: usa la herramienta `start`.")


def create_devkit_server(session: Optional[DevkitSession] = None) -> MCPServer:
    state = session or DevkitSession()
    server = MCPServer("mcp2p-devkit")

    def guarded(fn: Callable[[], Dict[str, Any]]) -> str:
        try:
            return json.dumps(fn(), ensure_ascii=False, default=str)
        except DevkitError as exc:
            return json.dumps(_error(exc.code, exc.message), ensure_ascii=False)
        except BridgeError as exc:
            return json.dumps(_error(exc.code, exc.message), ensure_ascii=False)
        except UiTimeout as exc:
            return json.dumps(_error("TIMEOUT", str(exc)), ensure_ascii=False)
        except (UiError, PaneError) as exc:
            return json.dumps(_error("FAILED", str(exc)), ensure_ascii=False)
        except ValueError as exc:
            return json.dumps(_error("BAD_REQUEST", str(exc)), ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001 - una herramienta nunca debe tumbar el servidor
            return json.dumps(_error("INTERNAL", f"{type(exc).__name__}: {exc}"), ensure_ascii=False)

    @server.tool()
    def start() -> str:
        """Arranca una instancia aislada de MCP2P en modo pruebas (base de datos, identidad y puertos propios) y conecta con ella."""
        return guarded(state.start)

    @server.tool()
    def stop(cleanup: bool = False) -> str:
        """Para la instancia de pruebas y todos sus procesos. Con cleanup=true borra tambien su carpeta."""
        return guarded(lambda: state.stop(cleanup))

    @server.tool()
    def status() -> str:
        """Estado de la instancia de pruebas: si corre, puertos, rutas del registro y de la auditoria."""
        return guarded(state.public_info)

    @server.tool()
    def call(name: str, args: Optional[List[Any]] = None, kwargs: Optional[Dict[str, Any]] = None) -> str:
        """Llama a una funcion del puente de la app (solo las de la lista blanca). Devuelve su resultado o el codigo de error."""

        def run() -> Dict[str, Any]:
            state.require()
            return {"result": state.bridge.call(name, *(args or []), **(kwargs or {}))}

        return guarded(run)

    @server.tool()
    def ui_eval(expression: str, timeout: float = 5.0) -> str:
        """Ejecuta JavaScript en la pagina de la ventana y devuelve el valor. TIMEOUT si la pagina esta colgada."""

        def run() -> Dict[str, Any]:
            state.require()
            return {"result": state.ui.evaluate(expression, timeout=timeout)}

        return guarded(run)

    @server.tool()
    def ui_dom(selector: str) -> str:
        """HTML (outerHTML) del primer elemento que cumple el selector CSS de la pagina; vacio si no existe."""

        def run() -> Dict[str, Any]:
            state.require()
            return {"html": state.ui.dom(selector)}

        return guarded(run)

    @server.tool()
    def panes_open(fixture: str, cols: int = 100, rows: int = 28) -> str:
        """Abre un terminal de fixture (tui_wrapped_altscreen, tui_mouse_modes o tui_spinner) en la ventana y devuelve su pane_id."""

        def run() -> Dict[str, Any]:
            state.require()
            return {"pane_id": state.driver.open_fixture(fixture, cols=cols, rows=rows)}

        return guarded(run)

    @server.tool()
    def panes_send(pane_id: str, text: str) -> str:
        """Escribe texto en un panel abierto."""

        def run() -> Dict[str, Any]:
            state.require()
            state.driver.send(pane_id, text)
            return {"ok": True}

        return guarded(run)

    @server.tool()
    def panes_read(pane_id: str, max_chars: int = 4000) -> str:
        """Ultimo texto de salida de un panel (sin secuencias de escape)."""

        def run() -> Dict[str, Any]:
            state.require()
            return {"text": state.driver.read(pane_id, max_chars=max_chars)}

        return guarded(run)

    @server.tool()
    def logs(lines: int = 200) -> str:
        """Ultimas lineas del registro de la app de pruebas (con secretos ocultos)."""

        def run() -> Dict[str, Any]:
            state.require()
            return {"lines": state.bridge.rpc("logs.tail", lines=lines)}

        return guarded(run)

    @server.tool()
    def report() -> str:
        """Informe de fallos: errores de consola de la pagina, errores del backend e informes del guardian, y de que lado esta cada uno."""

        def run() -> Dict[str, Any]:
            state.require()
            return build_report(
                state.ui.console_errors(),
                state.bridge.rpc("logs.tail", lines=300) or [],
                state.bridge.rpc("guardian.reports") or [],
            )

        return guarded(run)

    return server


def serve(session: Optional[DevkitSession] = None, server: Optional[Any] = None) -> None:
    """Sirve MCP por stdio y, pase lo que pase (fin del stdio, Ctrl-C, SIGTERM, error), PARA la instancia de pruebas."""
    import signal

    state = session or DevkitSession()
    app = server or create_devkit_server(state)

    def on_term(_signum: int, _frame: Any) -> None:
        raise SystemExit(0)

    previous = signal.signal(signal.SIGTERM, on_term)
    try:
        app.run(transport="stdio")
    finally:
        signal.signal(signal.SIGTERM, previous)
        state.stop()
