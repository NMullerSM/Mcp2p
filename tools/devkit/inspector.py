"""Cliente minimo del inspector remoto de WebKitGTK (solo libreria estandar).

Se activa arrancando la app con `WEBKIT_INSPECTOR_HTTP_SERVER=127.0.0.1:<puerto>`. Los comandos de la pagina van envueltos en
`Target.sendMessageToTarget` y las respuestas llegan como `Target.dispatchMessageFromTarget`. LIMITE MEDIDO: con el hilo
principal de la pagina bloqueado el inspector no contesta nada; por eso toda espera tiene tiempo maximo y `InspectorTimeout`.
"""

from __future__ import annotations

import base64
import json
import os
import re
import socket
import struct
import threading
import time
import urllib.request
from typing import Any, Dict, List, Optional


class InspectorError(Exception):
    pass


class InspectorTimeout(InspectorError):
    pass


class _WebSocket:
    def __init__(self, host: str, port: int, path: str, timeout: float) -> None:
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._send_lock = threading.Lock()
        key = base64.b64encode(os.urandom(16)).decode()
        self._sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise InspectorError("El inspector cerro la conexion durante el saludo")
            buf += chunk
        head, self._rest = buf.split(b"\r\n\r\n", 1)
        status_line = head.split(b"\r\n")[0]
        if b" 101 " not in status_line + b" ":
            raise InspectorError("El inspector rechazo el WebSocket: " + status_line.decode(errors="replace"))

    def _read(self, n: int) -> bytes:
        while len(self._rest) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionError("conexion cerrada")
            self._rest += chunk
        out, self._rest = self._rest[:n], self._rest[n:]
        return out

    def settimeout(self, value: Optional[float]) -> None:
        self._sock.settimeout(value)

    def send_text(self, text: str, opcode: int = 0x1) -> None:
        data = text.encode("utf-8") if isinstance(text, str) else text
        mask = os.urandom(4)
        n = len(data)
        head = bytes([0x80 | opcode])
        head += bytes([0x80 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536 else b"\xff" + struct.pack(">Q", n)
        frame = head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        with self._send_lock:
            self._sock.sendall(frame)

    def recv_text(self) -> str:
        message = b""
        while True:
            b1, b2 = self._read(2)
            opcode, fin, n = b1 & 0x0F, bool(b1 & 0x80), b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(n)
            if opcode == 0x8:
                raise ConnectionError("el inspector cerro el WebSocket")
            if opcode == 0x9:
                self.send_text(payload.decode("latin1"), opcode=0xA)
                continue
            if opcode == 0xA:
                continue
            message += payload
            if fin:
                return message.decode("utf-8", errors="replace")

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


class InspectorClient:
    def __init__(self, host: str, port: int, timeout: float = 5.0) -> None:
        self.host, self.port, self.timeout = host, int(port), float(timeout)
        self._ws: Optional[_WebSocket] = None
        self._target: Optional[str] = None
        self._next_id = 0
        self._id_lock = threading.Lock()
        self._waiting: Dict[int, "threading.Event"] = {}
        self._replies: Dict[int, Dict[str, Any]] = {}
        self._errors: List[Dict[str, Any]] = []
        self._state_lock = threading.Lock()
        self._target_ready = threading.Event()
        self._reader: Optional[threading.Thread] = None
        self._closed = False

    # -- conexion --------------------------------------------------------------------------------------------------

    def _discover_path(self) -> str:
        try:
            with urllib.request.urlopen(f"http://{self.host}:{self.port}/", timeout=self.timeout) as response:
                html = response.read().decode("utf-8", errors="replace")
        except OSError as exc:
            raise InspectorError(f"No se pudo hablar con el inspector en {self.host}:{self.port}: {exc}") from exc
        match = re.search(r"/socket/\d+/\d+/WebPage", html)
        return match.group(0) if match else "/socket/1/1/WebPage"

    def connect(self) -> None:
        path = self._discover_path()
        try:
            self._ws = _WebSocket(self.host, self.port, path, self.timeout)
        except OSError as exc:
            raise InspectorError(f"No se pudo abrir el WebSocket del inspector: {exc}") from exc
        self._ws.settimeout(None)
        self._reader = threading.Thread(target=self._read_loop, name="devkit-inspector", daemon=True)
        self._reader.start()
        if not self._target_ready.wait(self.timeout):
            self.close()
            raise InspectorTimeout("El inspector no anuncio ninguna pagina")
        self._command("Runtime.enable")
        self._command("Console.enable")

    def close(self) -> None:
        self._closed = True
        if self._ws is not None:
            self._ws.close()
        with self._state_lock:
            for event in self._waiting.values():
                event.set()

    # -- lectura ---------------------------------------------------------------------------------------------------

    def _read_loop(self) -> None:
        assert self._ws is not None
        while not self._closed:
            try:
                outer = json.loads(self._ws.recv_text())
            except (OSError, ConnectionError, ValueError):
                break
            method = outer.get("method")
            if method == "Target.targetCreated":
                info = outer.get("params", {}).get("targetInfo", {})
                if info.get("type") == "page" and self._target is None:
                    self._target = info.get("targetId")
                    self._target_ready.set()
            elif method == "Target.dispatchMessageFromTarget":
                try:
                    inner = json.loads(outer["params"]["message"])
                except (KeyError, ValueError):
                    continue
                self._handle_inner(inner)
        self._closed = True
        with self._state_lock:
            for event in self._waiting.values():
                event.set()

    def _handle_inner(self, inner: Dict[str, Any]) -> None:
        if "id" in inner:
            with self._state_lock:
                self._replies[inner["id"]] = inner
                event = self._waiting.get(inner["id"])
            if event is not None:
                event.set()
        elif inner.get("method") == "Console.messageAdded":
            message = inner.get("params", {}).get("message", {})
            if message.get("level") == "error":
                with self._state_lock:
                    self._errors.append({k: message.get(k) for k in ("text", "source", "url", "line", "column")})

    # -- ordenes ---------------------------------------------------------------------------------------------------

    def _command(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: Optional[float] = None) -> Dict[str, Any]:
        if self._ws is None or self._closed or self._target is None:
            raise InspectorError("El cliente del inspector no esta conectado")
        with self._id_lock:
            self._next_id += 1
            cid = self._next_id
        event = threading.Event()
        with self._state_lock:
            self._waiting[cid] = event
        try:
            self._ws.send_text(json.dumps({
                "id": 1_000_000 + cid, "method": "Target.sendMessageToTarget",
                "params": {"targetId": self._target,
                           "message": json.dumps({"id": cid, "method": method, "params": params or {}})},
            }))
        except OSError as exc:
            raise InspectorError(f"No se pudo enviar al inspector: {exc}") from exc
        wait = self.timeout if timeout is None else timeout
        if not event.wait(wait):
            with self._state_lock:
                self._waiting.pop(cid, None)
            raise InspectorTimeout(f"La pagina no respondio a {method} en {wait:g} s (¿esta colgada?)")
        with self._state_lock:
            self._waiting.pop(cid, None)
            reply = self._replies.pop(cid, None)
        if reply is None:
            raise InspectorError("El inspector se cerro antes de responder")
        if "error" in reply:
            raise InspectorError(f"{method}: {reply['error'].get('message', reply['error'])}")
        return reply.get("result", {})

    def evaluate(self, expression: str, timeout: Optional[float] = None) -> Any:
        result = self._command("Runtime.evaluate", {"expression": expression, "returnByValue": True}, timeout)
        remote = result.get("result", {})
        if result.get("wasThrown"):
            raise InspectorError(str(remote.get("description") or remote.get("value") or "error de la pagina"))
        return remote.get("value")

    def wait_for(self, expression: str, timeout: float = 10.0, interval: float = 0.2) -> bool:
        """Evalua `expression` hasta que sea verdadera (la pagina puede estar aun cargando). Falso si no llega a serlo."""
        deadline = time.time() + timeout
        while True:
            try:
                if self.evaluate(expression):
                    return True
            except InspectorTimeout:
                pass
            except InspectorError:
                pass  # p. ej. la pagina aun no define lo que se consulta
            if time.time() >= deadline:
                return False
            time.sleep(interval)

    def dom(self, selector: str) -> str:
        expression = f"(function(){{var e=document.querySelector({json.dumps(selector)});return e?e.outerHTML:''}})()"
        value = self.evaluate(expression)
        return value if isinstance(value, str) else ""

    def console_errors(self, clear: bool = False) -> List[Dict[str, Any]]:
        with self._state_lock:
            out = list(self._errors)
            if clear:
                self._errors.clear()
        return out
