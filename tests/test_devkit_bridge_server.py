"""Servidor del puente de desarrollo: loopback, token, lista blanca y auditoria."""

from __future__ import annotations

import http.client
import json
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import pytest

from src.app.devkit.audit import AuditLog
from src.app.devkit.bridge_server import DevBridgeServer

TOKEN = "t" * 32


class FakeApi:
    def __init__(self) -> None:
        self.saved: List[str] = []

    def get_status(self) -> Dict[str, Any]:
        return {"ok": True}

    def pty_poll_output(self, pane_id: str, seq: int = 0) -> Dict[str, Any]:
        return {"pane": pane_id, "seq": seq}

    def get_boom(self) -> None:
        raise RuntimeError("fallo interno")

    def save_github_pat(self, value: str) -> None:  # NO permitido por la lista blanca
        self.saved.append(value)


@pytest.fixture
def server(tmp_path: Path) -> Iterator[DevBridgeServer]:
    srv = DevBridgeServer(FakeApi(), TOKEN, AuditLog(tmp_path / "audit.jsonl"))
    srv.start()
    yield srv
    srv.stop()


def rpc(
    server: DevBridgeServer,
    method: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    token: Optional[str] = TOKEN,
    host: Optional[str] = None,
    path: str = "/rpc",
) -> tuple[int, Dict[str, Any]]:
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if host is not None:
        headers["Host"] = host
    conn.request("POST", path, body=json.dumps({"id": 1, "method": method, "params": params or {}}), headers=headers)
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8") or "{}"
    conn.close()
    return resp.status, json.loads(raw)


def test_a_non_loopback_host_is_refused_at_construction(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        DevBridgeServer(FakeApi(), TOKEN, AuditLog(tmp_path / "a.jsonl"), host="0.0.0.0")
    with pytest.raises(ValueError):
        DevBridgeServer(FakeApi(), TOKEN, AuditLog(tmp_path / "a.jsonl"), host="192.168.1.10")


def test_the_server_binds_only_to_loopback_and_reports_its_port(server: DevBridgeServer) -> None:
    assert server.port > 0
    assert server._httpd.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize("token", [None, "", "malo", TOKEN + "x"])
def test_missing_or_wrong_token_is_401(server: DevBridgeServer, token: Optional[str]) -> None:
    status, _ = rpc(server, "bridge.list", token=token)
    assert status == 401


def test_a_foreign_host_header_is_403_even_with_the_right_token(server: DevBridgeServer) -> None:
    status, _ = rpc(server, "bridge.list", host="evil.example")
    assert status == 403
    status, _ = rpc(server, "bridge.list", host="127.0.0.1.evil.example:80")
    assert status == 403


def test_loopback_host_headers_are_accepted(server: DevBridgeServer) -> None:
    for host in (f"127.0.0.1:{server.port}", f"localhost:{server.port}", "localhost"):
        status, body = rpc(server, "bridge.list", host=host)
        assert status == 200 and "result" in body


def test_other_paths_are_404(server: DevBridgeServer) -> None:
    status, _ = rpc(server, "bridge.list", path="/otra")
    assert status == 404


def test_bridge_list_returns_only_allowed_names_that_exist(server: DevBridgeServer) -> None:
    status, body = rpc(server, "bridge.list")
    assert status == 200
    names = body["result"]
    assert "get_status" in names and "pty_poll_output" in names
    assert "save_github_pat" not in names and "get_boom" in names


def test_bridge_call_returns_the_method_result(server: DevBridgeServer) -> None:
    _, body = rpc(server, "bridge.call", {"name": "pty_poll_output", "args": ["pane_1"], "kwargs": {"seq": 7}})
    assert body["result"] == {"pane": "pane_1", "seq": 7}


def test_a_denied_method_is_forbidden_and_never_runs(server: DevBridgeServer) -> None:
    _, body = rpc(server, "bridge.call", {"name": "save_github_pat", "args": ["ghp_secreto"]})
    assert body["error"]["code"] == "FORBIDDEN"
    assert server._api.saved == []


def test_an_unknown_allowed_name_is_not_found(server: DevBridgeServer) -> None:
    _, body = rpc(server, "bridge.call", {"name": "get_no_existe"})
    assert body["error"]["code"] == "NOT_FOUND"


def test_a_method_that_raises_is_internal_and_the_server_keeps_working(server: DevBridgeServer) -> None:
    _, body = rpc(server, "bridge.call", {"name": "get_boom"})
    assert body["error"]["code"] == "INTERNAL" and "fallo interno" in body["error"]["message"]
    _, ok = rpc(server, "bridge.call", {"name": "get_status"})
    assert ok["result"] == {"ok": True}


def test_unknown_rpc_methods_and_bad_bodies_are_reported(server: DevBridgeServer) -> None:
    _, body = rpc(server, "no.existe")
    assert body["error"]["code"] == "NOT_FOUND"
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    conn.request("POST", "/rpc", body="no es json", headers={"Authorization": f"Bearer {TOKEN}"})
    resp = conn.getresponse()
    assert resp.status == 400
    conn.close()


def test_extra_methods_are_callable_with_named_params(server: DevBridgeServer) -> None:
    server.extra_methods["logs.tail"] = lambda lines=5: [f"l{i}" for i in range(int(lines))]
    _, body = rpc(server, "logs.tail", {"lines": 2})
    assert body["result"] == ["l0", "l1"]


def test_every_call_is_audited_without_leaking_the_token(server: DevBridgeServer, tmp_path: Path) -> None:
    rpc(server, "bridge.call", {"name": "get_status"})
    rpc(server, "bridge.call", {"name": "save_github_pat", "args": ["ghp_secreto"]})
    text = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(line) for line in text.splitlines()]
    assert [r["event"] for r in rows] == ["rpc", "rpc"]
    assert rows[0]["name"] == "get_status" and rows[0]["ok"] is True
    assert rows[1]["name"] == "save_github_pat" and rows[1]["ok"] is False and rows[1]["error_code"] == "FORBIDDEN"
    assert TOKEN not in text


def test_stop_closes_the_port(tmp_path: Path) -> None:
    srv = DevBridgeServer(FakeApi(), TOKEN, AuditLog(tmp_path / "a.jsonl"))
    port = srv.start()
    srv.stop()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    with pytest.raises(OSError):
        conn.request("POST", "/rpc", body="{}")
        conn.getresponse()


def test_a_method_that_raises_is_logged_as_an_error_for_the_report(server: DevBridgeServer, caplog: pytest.LogCaptureFixture) -> None:
    import logging

    with caplog.at_level(logging.ERROR, logger="mcp2p.devkit.bridge"):
        rpc(server, "bridge.call", {"name": "get_boom"})
    assert any(r.levelno == logging.ERROR and "get_boom" in r.getMessage() and "fallo interno" in r.getMessage()
               for r in caplog.records)


def test_a_forbidden_call_is_not_logged_as_an_error(server: DevBridgeServer, caplog: pytest.LogCaptureFixture) -> None:
    import logging

    with caplog.at_level(logging.DEBUG, logger="mcp2p.devkit.bridge"):
        rpc(server, "bridge.call", {"name": "save_github_pat", "args": ["x"]})
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_an_extra_method_error_with_a_code_keeps_that_code(server: DevBridgeServer) -> None:
    class Hung(Exception):
        code = "TIMEOUT"

    def boom() -> None:
        raise Hung("la pagina no responde")

    server.extra_methods["ui.eval"] = boom
    _, body = rpc(server, "ui.eval")
    assert body["error"]["code"] == "TIMEOUT" and "no responde" in body["error"]["message"]


def test_an_extra_method_error_without_a_code_is_internal(server: DevBridgeServer) -> None:
    server.extra_methods["x.y"] = lambda: (_ for _ in ()).throw(RuntimeError("sin codigo"))
    _, body = rpc(server, "x.y")
    assert body["error"]["code"] == "INTERNAL"


def test_extra_method_params_are_audited_without_leaking_secrets(server: DevBridgeServer, tmp_path: Path) -> None:
    server.extra_methods["ui.eval"] = lambda expression="", timeout=5.0: 1
    rpc(server, "ui.eval", {"expression": "document.title", "timeout": 2})
    rpc(server, "bridge.call", {"name": "pty_poll_output", "args": ["pane_1"], "kwargs": {"since_seq": 3, "token": "s3cr3t"}})
    text = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(line) for line in text.splitlines()]
    assert any(r.get("method") == "ui.eval" and r.get("params", {}).get("expression") == "document.title" for r in rows)
    call = [r for r in rows if r.get("name") == "pty_poll_output"][0]
    assert call["kwargs"]["since_seq"] == 3 and call["kwargs"]["token"] == "***"
    assert "s3cr3t" not in text


def test_bridge_call_runs_inside_the_confirmation_scope_but_extra_methods_do_not(server: DevBridgeServer) -> None:
    from src.runtime import devmode

    seen: dict = {}
    server._api.probe = lambda: seen.__setitem__("api", devmode.in_bridge_call()) or True  # type: ignore[attr-defined]
    server.extra_methods["x.probe"] = lambda: seen.__setitem__("extra", devmode.in_bridge_call()) or True
    rpc(server, "bridge.call", {"name": "get_probe"})  # no existe: la lista blanca exige un nombre de lectura
    server._api.get_probe = server._api.probe  # type: ignore[attr-defined]
    rpc(server, "bridge.call", {"name": "get_probe"})
    rpc(server, "x.probe")
    assert seen == {"api": True, "extra": False}
    assert devmode.in_bridge_call() is False
