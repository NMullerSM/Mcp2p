"""Cliente del inspector de WebKit, contra un servidor WebSocket falso que imita las respuestas REALES (verificadas el
2026-12-02 contra WebKitGTK 2.52.6)."""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import threading
import time
from typing import Any, Dict, Iterator, List, Optional

import pytest

from tools.devkit.inspector import InspectorClient, InspectorError, InspectorTimeout

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _frame(payload: bytes, opcode: int = 0x1) -> bytes:
    n = len(payload)
    head = bytes([0x80 | opcode])
    head += bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n)
    return head + payload


class FakeInspector:
    """Una pagina falsa: contesta Runtime.evaluate como WebKit; `hang` no contesta; `console` emite un error."""

    def __init__(self) -> None:
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(4)
        self.port = self.server.getsockname()[1]
        self.sent_methods: List[str] = []
        self._stop = False
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._stop = True
        self.server.close()

    def _accept(self) -> None:
        while not self._stop:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(4096)
            if not chunk:
                return
            data += chunk
        head = data.decode("latin1")
        if "Upgrade: websocket" not in head:
            body = b"<html><body>Inspectable targets /socket/1/1/WebPage</body></html>"
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body)
            conn.close()
            return
        key = [l.split(": ", 1)[1] for l in head.split("\r\n") if l.lower().startswith("sec-websocket-key")][0]
        accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        conn.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        for tid, kind in (("frame-1", "frame"), ("page-9", "page")):
            conn.sendall(_frame(json.dumps({"method": "Target.targetCreated",
                                            "params": {"targetInfo": {"targetId": tid, "type": kind}}}).encode()))
        try:
            while True:
                text = self._read_text(conn)
                if text is None:
                    return
                outer = json.loads(text)
                if outer.get("method") != "Target.sendMessageToTarget":
                    continue
                inner = json.loads(outer["params"]["message"])
                self.sent_methods.append(inner["method"])
                conn.sendall(_frame(json.dumps({"result": {}, "id": outer["id"]}).encode()))
                self._answer(conn, inner)
        except OSError:
            return

    @staticmethod
    def _read_text(conn: socket.socket) -> Optional[str]:
        def read(n: int) -> bytes:
            buf = b""
            while len(buf) < n:
                chunk = conn.recv(n - len(buf))
                if not chunk:
                    raise OSError("cerrado")
                buf += chunk
            return buf

        try:
            b1, b2 = read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", read(8))[0]
            mask = read(4)
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(read(n)))
        except OSError:
            return None
        if b1 & 0x0F == 0x8:
            return None
        return payload.decode("utf-8")

    def _reply(self, conn: socket.socket, inner_id: int, body: Dict[str, Any]) -> None:
        message = json.dumps({**body, "id": inner_id})
        conn.sendall(_frame(json.dumps({"method": "Target.dispatchMessageFromTarget",
                                        "params": {"message": message}}).encode()))

    def _answer(self, conn: socket.socket, inner: Dict[str, Any]) -> None:
        method, params, iid = inner["method"], inner.get("params", {}), inner["id"]
        if method in ("Runtime.enable", "Console.enable"):
            self._reply(conn, iid, {"result": {}})
            return
        expr = params.get("expression", "")
        if expr == "hang":
            return
        if expr == "1+1":
            result = {"result": {"result": {"type": "number", "value": 2, "description": "2"}, "wasThrown": False}}
        elif expr == "after3":
            self.after3_calls = getattr(self, "after3_calls", 0) + 1
            result = {"result": {"result": {"type": "boolean", "value": self.after3_calls >= 3}, "wasThrown": False}}
        elif expr == "void 0":
            result = {"result": {"result": {"type": "undefined"}, "wasThrown": False}}
        elif expr == "throw":
            result = {"result": {"result": {"type": "object", "subtype": "error", "className": "ReferenceError",
                                            "description": "ReferenceError: Can't find variable: nopeVar"},
                                 "wasThrown": True}}
        elif expr == "console":
            note = {"method": "Console.messageAdded", "params": {"message": {
                "source": "console-api", "level": "error", "text": "prueba-consola", "type": "log"}}}
            conn.sendall(_frame(json.dumps({"method": "Target.dispatchMessageFromTarget",
                                            "params": {"message": json.dumps(note)}}).encode()))
            warn = {"method": "Console.messageAdded", "params": {"message": {
                "source": "console-api", "level": "log", "text": "solo informacion", "type": "log"}}}
            conn.sendall(_frame(json.dumps({"method": "Target.dispatchMessageFromTarget",
                                            "params": {"message": json.dumps(warn)}}).encode()))
            result = {"result": {"result": {"type": "number", "value": 7}, "wasThrown": False}}
        elif "querySelector" in expr:
            html = '<div id="x">hola</div>' if '"#x"' in expr else ""
            result = {"result": {"result": {"type": "string", "value": html}, "wasThrown": False}}
        else:
            result = {"result": {"result": {"type": "string", "value": expr}, "wasThrown": False}}
        self._reply(conn, iid, result)


@pytest.fixture
def fake() -> Iterator[FakeInspector]:
    server = FakeInspector()
    yield server
    server.close()


@pytest.fixture
def client(fake: FakeInspector) -> Iterator[InspectorClient]:
    cli = InspectorClient("127.0.0.1", fake.port, timeout=2.0)
    cli.connect()
    yield cli
    cli.close()


def test_connect_enables_runtime_and_console(client: InspectorClient, fake: FakeInspector) -> None:
    client.evaluate("1+1")
    assert "Runtime.enable" in fake.sent_methods and "Console.enable" in fake.sent_methods


def test_evaluate_returns_values_and_none_for_undefined(client: InspectorClient) -> None:
    assert client.evaluate("1+1") == 2
    assert client.evaluate("void 0") is None


def test_evaluate_raises_with_the_page_error_description(client: InspectorClient) -> None:
    with pytest.raises(InspectorError, match="Can't find variable: nopeVar"):
        client.evaluate("throw")


def test_evaluate_times_out_when_the_page_does_not_answer_and_the_client_stays_usable(client: InspectorClient) -> None:
    started = time.time()
    with pytest.raises(InspectorTimeout):
        client.evaluate("hang", timeout=0.4)
    assert time.time() - started < 2.0
    assert client.evaluate("1+1") == 2
    client.close()  # cerrar tras un timeout no se cuelga


def test_dom_returns_outer_html_or_empty(client: InspectorClient) -> None:
    assert client.dom("#x") == '<div id="x">hola</div>'
    assert client.dom("#no-existe") == ""


def test_console_errors_accumulate_only_errors_and_can_be_drained(client: InspectorClient) -> None:
    client.evaluate("console")
    time.sleep(0.2)
    errors = client.console_errors()
    assert [e["text"] for e in errors] == ["prueba-consola"]
    assert client.console_errors() == errors  # no se vacian solas
    assert client.console_errors(clear=True) == errors
    assert client.console_errors() == []


def test_connect_to_a_closed_port_fails_clearly() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with pytest.raises(InspectorError):
        InspectorClient("127.0.0.1", port, timeout=1.0).connect()


def test_calls_after_close_raise_instead_of_hanging(fake: FakeInspector) -> None:
    cli = InspectorClient("127.0.0.1", fake.port, timeout=1.0)
    cli.connect()
    cli.close()
    with pytest.raises(InspectorError):
        cli.evaluate("1+1")


def test_wait_for_polls_until_the_expression_is_truthy(client: InspectorClient) -> None:
    assert client.wait_for("after3", timeout=3.0, interval=0.02) is True


def test_wait_for_returns_false_when_it_never_becomes_truthy(client: InspectorClient) -> None:
    started = time.time()
    assert client.wait_for("void 0", timeout=0.3, interval=0.05) is False
    assert time.time() - started < 1.5
