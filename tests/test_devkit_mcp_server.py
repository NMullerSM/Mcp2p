"""Servidor MCP `mcp2p-devkit`: herramientas del modo de pruebas para un agente."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import anyio
import pytest

from tools.devkit.bridge_client import BridgeError
from tools.devkit.inspector import InspectorTimeout
from tools.devkit.mcp_server import DevkitSession, create_devkit_server

EXPECTED_TOOLS = {"start", "stop", "status", "call", "ui_eval", "ui_dom", "panes_open", "panes_send", "panes_read", "logs", "report"}
SECRET = "valor-secreto-del-token"


class FakeInstance:
    def __init__(self, tmp_path: Path) -> None:
        token_file = tmp_path / "dev_token"
        token_file.write_text(SECRET + "\n", encoding="utf-8")
        self.manifest = {"pid": 4242, "bridge_port": 5555, "token_file": str(token_file), "sandbox": str(tmp_path),
                         "audit_file": str(tmp_path / "audit.jsonl"), "log_file": str(tmp_path / "app.log")}
        self.sandbox = SimpleNamespace(root=tmp_path, ports={"inspector": 6666, "mcp": 1, "lan": 2})
        self.stopped = False

    def alive(self) -> bool:
        return not self.stopped

    def stop(self, timeout: float = 10.0, *, cleanup: bool = False) -> None:
        self.stopped = True


class FakeBridge:
    def __init__(self, manifest: Dict[str, Any]) -> None:
        self.calls: List[Any] = []

    def call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        self.calls.append((name, args, kwargs))
        if name == "save_github_pat":
            raise BridgeError("FORBIDDEN", "no esta en la lista blanca")
        return {"echo": name, "args": list(args)}

    def rpc(self, method: str, **params: Any) -> Any:
        self.calls.append((method, params))
        if method == "logs.tail":
            return ["INFO ok", "ERROR  algo fallo"]
        if method == "guardian.reports":
            return [{"file": "webview_runaway_X.json", "kind": "runaway", "rss_mb": 4100}]
        return None


class FakeUi:
    def __init__(self, host: str, port: int, timeout: float = 5.0) -> None:
        self.closed = False
        self.hang = False

    def connect(self) -> None: ...

    def wait_for(self, expression: str, timeout: float = 10.0, interval: float = 0.2) -> bool:
        return True

    def evaluate(self, expression: str, timeout: Any = None) -> Any:
        if self.hang:
            raise InspectorTimeout("la pagina no responde")
        return {"valor": expression}

    def dom(self, selector: str) -> str:
        return f"<div>{selector}</div>"

    def console_errors(self, clear: bool = False) -> List[Dict[str, Any]]:
        return [{"text": "ReferenceError: x"}]

    def close(self) -> None:
        self.closed = True


class FakeDriver:
    def __init__(self, bridge: Any, ui: Any) -> None:
        self.sent: List[Any] = []

    def open_fixture(self, fixture: str, *, cols: int = 100, rows: int = 28, timeout: float = 20.0) -> str:
        return "pane_1"

    def send(self, pane_id: str, text: str) -> None:
        self.sent.append((pane_id, text))

    def read(self, pane_id: str, max_chars: int = 4000, *, strip: bool = True) -> str:
        return "salida del panel"


@pytest.fixture
def session(tmp_path: Path) -> DevkitSession:
    return DevkitSession(start_fn=lambda: FakeInstance(tmp_path), bridge_factory=FakeBridge, ui_factory=FakeUi,
                         driver_factory=FakeDriver)


def run_tool(server: Any, name: str, args: Dict[str, Any] | None = None) -> Dict[str, Any]:
    async def go() -> Any:
        return await server.call_tool(name, args or {})

    result = anyio.run(go)
    return json.loads(result.content[0].text)


def test_the_server_exposes_exactly_the_planned_tools(session: DevkitSession) -> None:
    server = create_devkit_server(session)

    async def names() -> Dict[str, Any]:
        return {t.name: t for t in await server.list_tools()}

    tools = anyio.run(names)
    assert set(tools) == EXPECTED_TOOLS
    for tool in tools.values():
        assert not any("token" in p.lower() for p in tool.input_schema.get("properties", {}))


def test_every_tool_before_start_says_there_is_no_instance(session: DevkitSession) -> None:
    server = create_devkit_server(session)
    for name, args in (("call", {"name": "get_status"}), ("ui_eval", {"expression": "1"}), ("ui_dom", {"selector": "body"}),
                       ("panes_open", {"fixture": "tui_spinner"}), ("panes_send", {"pane_id": "pane_1", "text": "x"}),
                       ("panes_read", {"pane_id": "pane_1"}), ("logs", {}), ("report", {})):
        assert run_tool(server, name, args)["error"]["code"] == "NO_INSTANCE", name
    assert run_tool(server, "status")["running"] is False


def test_start_returns_the_manifest_without_any_token_and_is_idempotent(session: DevkitSession, tmp_path: Path) -> None:
    server = create_devkit_server(session)
    first = run_tool(server, "start")
    assert first["running"] is True and first["sandbox"] == str(tmp_path) and first["inspector_port"] == 6666
    assert SECRET not in json.dumps(first)
    second = run_tool(server, "start")
    assert second["running"] is True and second.get("already_running") is True


def test_call_returns_results_and_the_bridge_error_code(session: DevkitSession) -> None:
    server = create_devkit_server(session)
    run_tool(server, "start")
    assert run_tool(server, "call", {"name": "get_status", "args": [1]})["result"] == {"echo": "get_status", "args": [1]}
    forbidden = run_tool(server, "call", {"name": "save_github_pat", "args": ["x"]})
    assert forbidden["error"]["code"] == "FORBIDDEN"
    assert SECRET not in json.dumps(forbidden)


def test_ui_tools_and_a_hung_page_report_a_timeout(session: DevkitSession) -> None:
    server = create_devkit_server(session)
    run_tool(server, "start")
    assert run_tool(server, "ui_eval", {"expression": "1+1"})["result"] == {"valor": "1+1"}
    assert run_tool(server, "ui_dom", {"selector": "#x"})["html"] == "<div>#x</div>"
    session.ui.hang = True  # type: ignore[union-attr]
    assert run_tool(server, "ui_eval", {"expression": "1+1"})["error"]["code"] == "TIMEOUT"


def test_pane_tools(session: DevkitSession) -> None:
    server = create_devkit_server(session)
    run_tool(server, "start")
    assert run_tool(server, "panes_open", {"fixture": "tui_spinner"})["pane_id"] == "pane_1"
    assert run_tool(server, "panes_send", {"pane_id": "pane_1", "text": "hola"})["ok"] is True
    assert session.driver.sent == [("pane_1", "hola")]  # type: ignore[union-attr]
    assert run_tool(server, "panes_read", {"pane_id": "pane_1"})["text"] == "salida del panel"


def test_unknown_fixture_is_a_clean_error(session: DevkitSession) -> None:
    class Strict(FakeDriver):
        def open_fixture(self, fixture: str, **kwargs: Any) -> str:
            raise ValueError(f"Fixture desconocido: {fixture!r}")

    session._driver_factory = Strict  # type: ignore[attr-defined]
    server = create_devkit_server(session)
    run_tool(server, "start")
    assert run_tool(server, "panes_open", {"fixture": "../x"})["error"]["code"] == "BAD_REQUEST"


def test_logs_and_report_combine_the_three_sources(session: DevkitSession) -> None:
    server = create_devkit_server(session)
    run_tool(server, "start")
    assert run_tool(server, "logs", {"lines": 5})["lines"] == ["INFO ok", "ERROR  algo fallo"]
    report = run_tool(server, "report")
    assert report["verdict"] == "mixto"
    assert report["frontend"] and report["backend"] and report["guardian"]


def test_stop_closes_the_page_client_and_the_instance(session: DevkitSession) -> None:
    server = create_devkit_server(session)
    run_tool(server, "start")
    ui, instance = session.ui, session.instance
    assert run_tool(server, "stop")["running"] is False
    assert ui.closed is True and instance.stopped is True  # type: ignore[union-attr]
    assert run_tool(server, "status")["running"] is False
    assert run_tool(server, "stop")["running"] is False  # parar de nuevo no falla


def test_the_server_really_speaks_mcp_over_stdio() -> None:
    """Arranca `python -m tools.devkit` como proceso y hace el saludo MCP real por stdio."""
    import sys

    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    repo = Path(__file__).resolve().parents[1]
    params = StdioServerParameters(command=sys.executable, args=["-m", "tools.devkit"], cwd=str(repo))

    async def go() -> Dict[str, Any]:
        with anyio.fail_after(60):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    tools = await client.list_tools()
                    status = await client.call_tool("status", {})
                    return {"tools": {t.name for t in tools.tools}, "status": json.loads(status.content[0].text)}

    result = anyio.run(go)
    assert result["tools"] == EXPECTED_TOOLS
    assert result["status"] == {"running": False}
