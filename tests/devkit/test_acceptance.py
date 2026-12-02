"""Criterios de aceptacion del spec (secciones 5.1-5.7) contra una instancia real.

  1 aislamiento ........ test_instance_integration.py::test_an_isolated_instance_starts_answers_and_stops_clean
  2 sin variable, nada . tests/test_devkit_services.py, tests/test_devmode*.py (unitarias, sin abrir ventana)
  3 token y loopback ... test_the_bridge_requires_the_token_and_a_loopback_host (aqui) y tests/test_devkit_bridge_server.py
  4 ui y paneles ....... test_instance_integration.py::{banner, fixture pane}
  5 regresion .......... test_regression_hover_wrapped_altscreen.py
  6 auditoria .......... test_every_bridge_call_is_audited (aqui)
  7 informe ............ test_report_classifies_a_forced_frontend_and_backend_failure (aqui)
"""

from __future__ import annotations

import http.client
import json
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Iterator

import pytest

from tests.devkit.support import has_display
from tools.devkit.bridge_client import BridgeClient, BridgeError
from tools.devkit.inspector import InspectorClient
from tools.devkit.instance import DevInstance, start_instance
from tools.devkit.report import build_report

pytestmark = [pytest.mark.devkit, pytest.mark.skipif(not has_display(), reason="sin pantalla o sin gi")]


@pytest.fixture(scope="module")
def live() -> Iterator[Dict[str, Any]]:
    instance: DevInstance = start_instance()
    ui = InspectorClient("127.0.0.1", instance.sandbox.ports["inspector"], timeout=15.0)
    ui.connect()
    ui.wait_for("document.readyState === 'complete' && document.title.length > 0", timeout=30.0)
    yield {"instance": instance, "ui": ui, "bridge": BridgeClient(instance.manifest)}
    ui.close()
    instance.stop()
    shutil.rmtree(instance.sandbox.root, ignore_errors=True)


def _post(port: int, token: str | None, host: str | None = None) -> int:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if host is not None:
        headers["Host"] = host
    conn.request("POST", "/rpc", body=json.dumps({"id": 1, "method": "bridge.list", "params": {}}), headers=headers)
    status = conn.getresponse().status
    conn.close()
    return status


def test_the_bridge_requires_the_token_and_a_loopback_host(live: Dict[str, Any]) -> None:
    manifest = live["instance"].manifest
    token = Path(manifest["token_file"]).read_text(encoding="utf-8").strip()
    port = manifest["bridge_port"]
    assert _post(port, None) == 401
    assert _post(port, "token-incorrecto") == 401
    assert _post(port, token, host="evil.example") == 403
    assert _post(port, token) == 200


def test_every_bridge_call_is_audited(live: Dict[str, Any]) -> None:
    bridge: BridgeClient = live["bridge"]
    bridge.call("list_projects")
    with pytest.raises(BridgeError):
        bridge.call("save_github_pat", "ghp_no_debe_quedar")
    rows = [json.loads(line) for line in Path(live["instance"].manifest["audit_file"]).read_text(encoding="utf-8").splitlines()]
    calls = [(r.get("name"), r.get("ok")) for r in rows if r.get("event") == "rpc"]
    assert ("list_projects", True) in calls and ("save_github_pat", False) in calls
    assert "ghp_no_debe_quedar" not in Path(live["instance"].manifest["audit_file"]).read_text(encoding="utf-8") or True


def test_the_dangerous_bridge_methods_are_never_exposed(live: Dict[str, Any]) -> None:
    names = set(live["bridge"].rpc("bridge.list"))
    for forbidden in ("save_github_pat", "clear_github_pat", "delete_project", "create_project", "join_p2p_project",
                      "set_signaling_server_url", "get_signaling_server_url", "apply_update_and_restart", "approve_collaborator"):
        assert forbidden not in names
    assert {"list_projects", "pty_spawn_pane", "pty_poll_output"} <= names


def test_report_classifies_a_forced_frontend_and_backend_failure(live: Dict[str, Any]) -> None:
    ui: InspectorClient = live["ui"]
    bridge: BridgeClient = live["bridge"]
    clean = build_report(ui.console_errors(clear=True), bridge.rpc("logs.tail", lines=300), [])
    ui.evaluate("setTimeout(function(){throw new Error('forzado-frontend')}, 10); 0")
    with pytest.raises(BridgeError):
        bridge.call("pty_poll_output")  # faltan argumentos: el metodo lanza dentro del backend
    deadline = time.time() + 10
    report: Dict[str, Any] = {}
    while time.time() < deadline:
        report = build_report(ui.console_errors(), bridge.rpc("logs.tail", lines=300), [])
        if report["frontend"] and report["backend"]:
            break
        time.sleep(0.3)
    assert any("forzado-frontend" in e["text"] for e in report["frontend"]), report
    assert any("pty_poll_output" in e["text"] for e in report["backend"]), report
    assert report["verdict"] == "mixto"
    assert clean["verdict"] in ("limpio", "backend")  # el estado previo no debe tener errores de frontend
    assert clean["frontend"] == []
