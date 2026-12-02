"""Servicios de desarrollo que arrancan con la app en modo pruebas: puente, token 0600 y manifiesto."""

from __future__ import annotations

import http.client
import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import pytest

from src.app.devkit.services import DevServices, start_dev_services, stop_dev_services
from src.app.devkit.ui_bridge import UiTimeout
from src.runtime import devmode


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (devmode.DEV_MODE_ENV, devmode.SANDBOX_ENV, devmode.DATA_DIR_ENV, devmode.HOME_ENV, devmode.DB_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)


class _Api:
    def __init__(self, data_dir: Path) -> None:
        self.guardian_ui = SimpleNamespace(
            diagnostics_dir=lambda: data_dir / "diagnostics",
            panes_snapshot=lambda: [{"pane_id": "pane_1", "alive": True}],
        )

    def get_status(self) -> Dict[str, Any]:
        return {"ok": True}


def _enter_sandbox(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    devmode.mark_sandbox(root)
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    monkeypatch.setenv(devmode.SANDBOX_ENV, str(root))
    monkeypatch.setenv(devmode.DATA_DIR_ENV, str(root / "data"))
    monkeypatch.setenv(devmode.HOME_ENV, str(root / "mcp2p"))
    monkeypatch.setenv(devmode.DB_ENV, str(root / "data" / "mcp2p_local.db"))
    (root / "data").mkdir(parents=True, exist_ok=True)


def _rpc(manifest: Dict[str, Any], method: str, params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    token = Path(manifest["token_file"]).read_text(encoding="utf-8").strip()
    conn = http.client.HTTPConnection("127.0.0.1", manifest["bridge_port"], timeout=5)
    conn.request("POST", "/rpc", body=json.dumps({"id": 1, "method": method, "params": params or {}}),
                 headers={"Authorization": f"Bearer {token}"})
    data = json.loads(conn.getresponse().read().decode("utf-8"))
    conn.close()
    return data


def test_nothing_starts_without_dev_mode(tmp_path: Path) -> None:
    assert start_dev_services(_Api(tmp_path)) is None


def test_nothing_starts_in_dev_mode_without_a_sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    assert start_dev_services(_Api(tmp_path)) is None


def test_a_frozen_binary_never_starts_the_services(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _enter_sandbox(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert start_dev_services(_Api(tmp_path)) is None


def test_services_write_a_0600_token_and_a_manifest_and_open_the_port(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _enter_sandbox(monkeypatch, tmp_path)
    services = start_dev_services(_Api(tmp_path))
    assert isinstance(services, DevServices)
    try:
        manifest = json.loads(services.manifest_path.read_text(encoding="utf-8"))
        assert manifest["pid"] == os.getpid()
        assert manifest["sandbox"] == str(tmp_path.resolve())
        assert manifest["bridge_port"] == services.server.port > 0
        token_file = Path(manifest["token_file"])
        assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
        assert len(token_file.read_text(encoding="utf-8").strip()) == 64  # 32 bytes en hexadecimal
        assert Path(manifest["audit_file"]).name == "devkit_audit.jsonl"
        assert token_file.read_text(encoding="utf-8").strip() not in services.manifest_path.read_text(encoding="utf-8")
        assert _rpc(manifest, "bridge.call", {"name": "get_status"})["result"] == {"ok": True}
    finally:
        stop_dev_services(services)


def test_state_snapshot_logs_tail_and_guardian_reports(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _enter_sandbox(monkeypatch, tmp_path)
    diag = tmp_path / "data" / "diagnostics"
    diag.mkdir(parents=True)
    (diag / "webview_runaway_X.json").write_text(json.dumps({"kind": "runaway", "rss_mb": 4100}), encoding="utf-8")
    (tmp_path / "app.log").write_text("\n".join(f"linea {i}" for i in range(30)), encoding="utf-8")
    services = start_dev_services(_Api(tmp_path / "data"))
    assert services is not None
    try:
        manifest = json.loads(services.manifest_path.read_text(encoding="utf-8"))
        snap = _rpc(manifest, "state.snapshot")["result"]
        assert snap["panes"] == [{"pane_id": "pane_1", "alive": True}]
        assert "breadcrumbs" in snap and "page_beacons" in snap
        assert _rpc(manifest, "logs.tail", {"lines": 3})["result"] == ["linea 27", "linea 28", "linea 29"]
        reports = _rpc(manifest, "guardian.reports")["result"]
        assert [r["file"] for r in reports] == ["webview_runaway_X.json"]
        assert reports[0]["kind"] == "runaway" and reports[0]["rss_mb"] == 4100
    finally:
        stop_dev_services(services)


def test_logs_tail_without_a_log_file_is_empty(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _enter_sandbox(monkeypatch, tmp_path)
    services = start_dev_services(_Api(tmp_path))
    assert services is not None
    try:
        manifest = json.loads(services.manifest_path.read_text(encoding="utf-8"))
        assert _rpc(manifest, "logs.tail")["result"] == []
    finally:
        stop_dev_services(services)


def test_stop_closes_the_port_and_tolerates_none(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    stop_dev_services(None)
    _enter_sandbox(monkeypatch, tmp_path)
    services = start_dev_services(_Api(tmp_path))
    assert services is not None
    port = services.server.port
    stop_dev_services(services)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    with pytest.raises(OSError):
        conn.request("POST", "/rpc", body="{}")
        conn.getresponse()


class _Window:
    def __init__(self, reply: str = '{"ok": true, "v": "MCP²P"}', hang: bool = False) -> None:
        self.reply, self.hang, self.scripts = reply, hang, []

    def evaluate_js(self, script: str) -> Any:
        self.scripts.append(script)
        if self.hang:
            import time

            time.sleep(2.0)
        return self.reply


def test_ui_methods_are_served_through_the_authenticated_bridge(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _enter_sandbox(monkeypatch, tmp_path)
    window = _Window()
    services = start_dev_services(_Api(tmp_path), window_getter=lambda: window)
    assert services is not None
    try:
        manifest = json.loads(services.manifest_path.read_text(encoding="utf-8"))
        assert _rpc(manifest, "ui.eval", {"expression": "document.title"})["result"] == "MCP²P"
        assert "document.title" in window.scripts[0]
        window.reply = json.dumps({"ok": True, "v": [{"text": "boom"}]})
        assert _rpc(manifest, "ui.console_errors", {"clear": True})["result"] == [{"text": "boom"}]
        window.reply = json.dumps({"ok": True, "v": "<b>x</b>"})
        assert _rpc(manifest, "ui.dom", {"selector": "b"})["result"] == "<b>x</b>"
    finally:
        stop_dev_services(services)


def test_a_hung_page_answers_timeout_over_the_bridge(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _enter_sandbox(monkeypatch, tmp_path)
    services = start_dev_services(_Api(tmp_path), window_getter=lambda: _Window(hang=True))
    assert services is not None
    try:
        manifest = json.loads(services.manifest_path.read_text(encoding="utf-8"))
        reply = _rpc(manifest, "ui.eval", {"expression": "1", "timeout": 0.3})
        assert reply["error"]["code"] == "TIMEOUT"
    finally:
        stop_dev_services(services)


def test_services_do_not_start_if_the_database_or_home_are_outside_the_sandbox(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    _enter_sandbox(monkeypatch, tmp_path)
    monkeypatch.setenv(devmode.DB_ENV, str(tmp_path.parent / "base_real.db"))
    with caplog.at_level(logging.WARNING):
        assert start_dev_services(_Api(tmp_path)) is None
    assert any("fuera del sandbox" in r.getMessage() for r in caplog.records)
    assert not (tmp_path / "dev_manifest.json").exists() and not (tmp_path / "dev_token").exists()
    _enter_sandbox(monkeypatch, tmp_path)
    monkeypatch.setenv(devmode.HOME_ENV, str(Path.home() / ".mcp2p"))
    assert start_dev_services(_Api(tmp_path)) is None


def test_services_do_not_start_in_an_unmarked_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _enter_sandbox(monkeypatch, tmp_path)
    (tmp_path / devmode.SANDBOX_MARKER).unlink()
    assert start_dev_services(_Api(tmp_path)) is None
