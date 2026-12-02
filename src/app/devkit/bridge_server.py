"""Servidor JSON-RPC del puente de desarrollo (devkit): solo loopback, con token y con la lista blanca de `ApiBridge`.

Protocolo: `POST /rpc` con `{"id": 1, "method": "bridge.call", "params": {"name": str, "args": [], "kwargs": {}}}`.
Respuesta `{"id": 1, "result": ...}` o `{"id": 1, "error": {"code": "FORBIDDEN|NOT_FOUND|INTERNAL|BAD_REQUEST", "message": ...}}`.
401 sin token valido, 403 si la cabecera `Host` no es de loopback (rebinding de DNS), 404 en otra ruta.
"""

from __future__ import annotations

import hmac
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional

from src.app.devkit.audit import AuditLog
from src.app.devkit.whitelist import is_bridge_method_allowed
from src.runtime.devmode import bridge_call_scope

logger = logging.getLogger("mcp2p.devkit.bridge")

_LOOPBACK_HOSTS = ("127.0.0.1", "localhost")
_MAX_BODY = 1024 * 1024


def _host_name(header: str) -> str:
    return (header or "").strip().lower().rsplit(":", 1)[0] if ":" in (header or "") else (header or "").strip().lower()


class DevBridgeServer:
    def __init__(
        self, api: Any, token: str, audit: AuditLog, *, host: str = "127.0.0.1", port: int = 0
    ) -> None:
        if host not in _LOOPBACK_HOSTS:
            raise ValueError(f"El puente de desarrollo solo escucha en loopback, no en {host!r}")
        if not token:
            raise ValueError("token requerido")
        self._api = api
        self._token = token.encode("utf-8")
        self._audit = audit
        self._host = "127.0.0.1" if host == "localhost" else host
        self._port = int(port)
        self.extra_methods: Dict[str, Callable[..., Any]] = {}
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def port(self) -> int:
        return self._httpd.server_address[1] if self._httpd is not None else self._port

    # -- ciclo de vida ---------------------------------------------------------------------------------------------

    def start(self) -> int:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: Any) -> None:  # silencio: la auditoria es el registro
                return

            def _send(self, status: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                if self.path != "/rpc":
                    self._send(404, {"error": {"code": "NOT_FOUND", "message": "ruta desconocida"}})
                    return
                if _host_name(self.headers.get("Host", "")) not in _LOOPBACK_HOSTS:
                    self._send(403, {"error": {"code": "FORBIDDEN", "message": "Host no permitido"}})
                    return
                auth = self.headers.get("Authorization", "")
                supplied = auth[7:].encode("utf-8") if auth.startswith("Bearer ") else b""
                if not hmac.compare_digest(supplied, owner._token):
                    self._send(401, {"error": {"code": "UNAUTHORIZED", "message": "token ausente o incorrecto"}})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = -1
                if length < 0 or length > _MAX_BODY:
                    self._send(400, {"error": {"code": "BAD_REQUEST", "message": "cuerpo no valido"}})
                    return
                try:
                    request = json.loads(self.rfile.read(length).decode("utf-8"))
                    if not isinstance(request, dict) or not isinstance(request.get("method"), str):
                        raise ValueError("falta method")
                except ValueError:
                    self._send(400, {"error": {"code": "BAD_REQUEST", "message": "JSON no valido"}})
                    return
                self._send(200, owner._dispatch(request))

        self._httpd = ThreadingHTTPServer((self._host, self._port), Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=lambda h=self._httpd: h.serve_forever(poll_interval=0.05), name="devkit-bridge", daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        httpd, self._httpd = self._httpd, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    # -- despacho --------------------------------------------------------------------------------------------------

    @staticmethod
    def _error(code: str, message: str) -> Dict[str, Any]:
        return {"error": {"code": code, "message": message}}

    def _dispatch(self, request: Dict[str, Any]) -> Dict[str, Any]:
        method = request["method"]
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        reply = self._run(method, params)
        reply["id"] = request.get("id")
        return reply

    def _run(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if method == "bridge.list":
            names = sorted(
                n for n in dir(self._api) if is_bridge_method_allowed(n) and callable(getattr(self._api, n, None))
            )
            self._audit.record("rpc", method=method, ok=True)
            return {"result": names}
        if method == "bridge.call":
            return self._bridge_call(params)
        extra = self.extra_methods.get(method)
        if extra is None:
            self._audit.record("rpc", method=method, ok=False, error_code="NOT_FOUND")
            return self._error("NOT_FOUND", f"metodo desconocido: {method}")
        try:
            result = extra(**params)
        except Exception as exc:  # noqa: BLE001
            code = str(getattr(exc, "code", "") or "INTERNAL")  # p. ej. TIMEOUT / UI_ERROR de la UI
            self._audit.record("rpc", method=method, params=params, ok=False, error_code=code, error=str(exc))
            return self._error(code, f"{type(exc).__name__}: {exc}" if code == "INTERNAL" else str(exc))
        self._audit.record("rpc", method=method, params=params, ok=True)
        return {"result": result}

    def _bridge_call(self, params: Dict[str, Any]) -> Dict[str, Any]:
        name = params.get("name")
        args = params.get("args") if isinstance(params.get("args"), list) else []
        kwargs = params.get("kwargs") if isinstance(params.get("kwargs"), dict) else {}
        if not is_bridge_method_allowed(name):
            self._audit.record("rpc", method="bridge.call", name=name, args=args, kwargs=kwargs, ok=False, error_code="FORBIDDEN")
            return self._error("FORBIDDEN", f"{name!r} no esta en la lista blanca del puente de desarrollo")
        target = getattr(self._api, name, None)
        if not callable(target):
            self._audit.record("rpc", method="bridge.call", name=name, args=args, kwargs=kwargs, ok=False, error_code="NOT_FOUND")
            return self._error("NOT_FOUND", f"{name!r} no existe en el puente")
        try:
            with bridge_call_scope():  # la auto-confirmacion de dialogos (decision B) solo vale dentro de esta llamada
                result = target(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            logger.error("devkit: %s fallo: %s: %s", name, type(exc).__name__, exc)  # lo ve `report` en el registro
            self._audit.record("rpc", method="bridge.call", name=name, args=args, kwargs=kwargs, ok=False,
                               error_code="INTERNAL", error=str(exc))
            return self._error("INTERNAL", f"{type(exc).__name__}: {exc}")
        self._audit.record("rpc", method="bridge.call", name=name, args=args, kwargs=kwargs, ok=True)
        return {"result": result}
