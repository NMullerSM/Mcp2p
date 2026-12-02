"""Sandbox aislado e instancia del devkit."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.devkit.instance import kill_sandbox_processes, wait_for_page
from tools.devkit.sandbox import Sandbox, create_sandbox, fingerprint_real_state, free_port

MAX_SUN_PATH = 100  # mismo limite que src/mcp/operator_endpoint.py


@pytest.fixture
def sandbox() -> Any:
    sb = create_sandbox()
    yield sb
    shutil.rmtree(sb.root, ignore_errors=True)


def test_layout_name_and_permissions(sandbox: Sandbox) -> None:
    assert re.fullmatch(r"mcp2p-dev-[0-9a-f]{8}", sandbox.root.name)
    for sub in ("", "home", "data", "run"):
        path = sandbox.root / sub if sub else sandbox.root
        assert path.is_dir()
        assert stat.S_IMODE(path.stat().st_mode) == 0o700


def test_every_path_in_the_environment_points_inside_the_sandbox(sandbox: Sandbox) -> None:
    root = str(sandbox.root)
    for key in ("MCP2P_HOME", "MCP2P_DATA_DIR", "MCP2P_SANDBOX_DIR", "MCP2P_DB_PATH", "MCP2P_OPERATOR_SOCKET",
                "MCP2P_MEASUREMENTS_FILE", "HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        assert sandbox.env[key].startswith(root), key
    assert sandbox.env["HOME"] != str(Path.home())
    assert sandbox.env["MCP2P_DEV_MODE"] == "1"
    assert sandbox.env["MCP2P_DEV_AUTO_CONFIRM"] == "1"
    assert sandbox.env["MCP2P_DB_PATH"].startswith(sandbox.env["MCP2P_DATA_DIR"])


def test_ports_are_distinct_unprivileged_and_match_the_environment(sandbox: Sandbox) -> None:
    ports = sandbox.ports
    assert set(ports) == {"mcp", "lan"}
    assert len(set(ports.values())) == 2 and all(p >= 1024 for p in ports.values())
    assert sandbox.env["MCP2P_MCP_PORT"] == str(ports["mcp"])
    assert sandbox.env["MCP2P_LAN_PORT"] == str(ports["lan"])
    assert sandbox.env["MCP2P_LAN_BIND_HOST"] == "127.0.0.1"


def test_the_sandbox_never_opens_the_unauthenticated_webkit_inspector(sandbox: Sandbox) -> None:
    """El inspector acepta WebSockets de cualquier Origin y se salta token, lista blanca y auditoria: no se activa nunca."""
    assert not [k for k in sandbox.env if "INSPECTOR" in k.upper()]


def test_the_operator_socket_fits_the_unix_path_limit(sandbox: Sandbox) -> None:
    assert len(sandbox.env["MCP2P_OPERATOR_SOCKET"].encode("utf-8")) <= MAX_SUN_PATH


def test_two_sandboxes_never_share_root_ports_or_socket() -> None:
    boxes = [create_sandbox() for _ in range(4)]
    try:
        assert len({b.root for b in boxes}) == 4
        assert len({b.env["MCP2P_OPERATOR_SOCKET"] for b in boxes}) == 4
        all_ports = [p for b in boxes for p in b.ports.values()]
        assert len(all_ports) == len(set(all_ports)) == 8
    finally:
        for b in boxes:
            shutil.rmtree(b.root, ignore_errors=True)


def test_credentials_of_the_parent_environment_are_not_inherited(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GITHUB_TOKEN", "GH_TOKEN", "OPENAI_API_KEY", "MCP2P_SESSION_TOKEN", "AWS_SECRET_ACCESS_KEY", "MY_PASSWORD"):
        monkeypatch.setenv(name, "valor-secreto")
    monkeypatch.setenv("MCP2P_NODE_UUID", "nodo-real")
    sb = create_sandbox()
    try:
        for name in ("GITHUB_TOKEN", "GH_TOKEN", "OPENAI_API_KEY", "MCP2P_SESSION_TOKEN", "AWS_SECRET_ACCESS_KEY",
                     "MY_PASSWORD", "MCP2P_NODE_UUID"):
            assert name not in sb.env
        assert "PATH" in sb.env
    finally:
        shutil.rmtree(sb.root, ignore_errors=True)


def test_free_port_returns_a_bindable_unprivileged_port() -> None:
    assert free_port() >= 1024


def test_fingerprint_marks_missing_files_and_changes_with_content(tmp_path: Path) -> None:
    db = tmp_path / "mcp2p_local.db"
    ident = tmp_path / "mcp2p"
    paths = {"db": db, "identity": ident, "mcp_config": tmp_path / "mcp_config.json"}
    first = fingerprint_real_state(paths)
    assert first == {"db": "absent", "identity": "absent", "mcp_config": "absent"}
    db.write_bytes(b"uno")
    ident.mkdir()
    (ident / "node_identity.key").write_bytes(b"clave")
    (ident / "run").mkdir()
    (ident / "run" / "operator.sock").write_bytes(b"ignorado")
    second = fingerprint_real_state(paths)
    assert second["db"] != "absent" and second["identity"] != "absent" and second["mcp_config"] == "absent"
    (ident / "run" / "operator.sock").write_bytes(b"otro")  # los sockets no cuentan
    assert fingerprint_real_state(paths) == second
    db.write_bytes(b"dos")
    assert fingerprint_real_state(paths)["db"] != second["db"]
    (ident / "node_identity.key").write_bytes(b"otra")
    assert fingerprint_real_state(paths)["identity"] != second["identity"]


def _sleeper(env_extra: Dict[str, str]) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        env={**os.environ, **env_extra}, start_new_session=True,
    )


def test_kill_sandbox_processes_kills_only_those_of_that_sandbox(tmp_path: Path) -> None:
    mine = _sleeper({"MCP2P_SANDBOX_DIR": str(tmp_path)})
    other = _sleeper({"MCP2P_SANDBOX_DIR": str(tmp_path / "otro")})
    unrelated = _sleeper({})
    try:
        killed = kill_sandbox_processes(tmp_path)
        assert mine.pid in killed
        deadline = time.time() + 5
        while mine.poll() is None and time.time() < deadline:
            time.sleep(0.05)
        assert mine.poll() is not None
        assert other.poll() is None and unrelated.poll() is None
    finally:
        for proc in (mine, other, unrelated):
            proc.kill()
            proc.wait()


def _manifest_with_ui(tmp_path: Path, answers: list):
    """Puente real con un metodo `ui.eval` que va devolviendo `answers` (la ultima se repite)."""
    from src.app.devkit.audit import AuditLog
    from src.app.devkit.bridge_server import DevBridgeServer

    server = DevBridgeServer(object(), "t" * 64, AuditLog(tmp_path / "a.jsonl"))
    calls = {"n": 0}

    def ui_eval(expression: str, timeout: float = 5.0) -> Any:
        value = answers[min(calls["n"], len(answers) - 1)]
        calls["n"] += 1
        if isinstance(value, Exception):
            raise value
        return value

    server.extra_methods["ui.eval"] = ui_eval
    port = server.start()
    token_file = tmp_path / "dev_token"
    token_file.write_text("t" * 64 + "\n", encoding="utf-8")
    return server, {"bridge_port": port, "token_file": str(token_file)}, calls


def test_wait_for_page_is_true_once_the_page_reports_ready(tmp_path: Path) -> None:
    class NotYet(Exception):
        code = "UI_ERROR"

    server, manifest, calls = _manifest_with_ui(tmp_path, [NotYet("sin ventana"), False, True])
    try:
        assert wait_for_page(manifest, timeout=5.0, interval=0.01) is True
        assert calls["n"] == 3
    finally:
        server.stop()


def test_wait_for_page_is_false_when_the_page_never_loads(tmp_path: Path) -> None:
    server, manifest, _ = _manifest_with_ui(tmp_path, [False])
    try:
        assert wait_for_page(manifest, timeout=0.4, interval=0.05) is False
    finally:
        server.stop()


def test_wait_for_page_is_false_when_the_bridge_is_down() -> None:
    assert wait_for_page({"bridge_port": 9, "token_file": "/no/existe"}, timeout=0.3, interval=0.05) is False


def test_the_sandbox_caps_the_window_memory_below_the_default_hard_limit(sandbox: Sandbox) -> None:
    from src.app.webview_guard import DEFAULT_HARD_LIMIT_MB, hard_limit_from_env

    assert hard_limit_from_env(sandbox.env) == 1536.0 < DEFAULT_HARD_LIMIT_MB


def test_create_sandbox_marks_the_directory_so_the_app_accepts_it(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.runtime import devmode

    assert (sandbox.root / devmode.SANDBOX_MARKER).is_file()
    for key in ("MCP2P_DEV_MODE", "MCP2P_SANDBOX_DIR", "MCP2P_HOME", "MCP2P_DATA_DIR", "MCP2P_DB_PATH", "MCP2P_DEV_AUTO_CONFIRM"):
        monkeypatch.setenv(key, sandbox.env[key])
    assert devmode.sandbox_dir() == sandbox.root
    assert devmode.sandbox_isolated() is True
    assert devmode.dev_auto_confirm_enabled() is False  # solo dentro de una llamada del puente
    with devmode.bridge_call_scope():
        assert devmode.dev_auto_confirm_enabled() is True


def test_agent_sockets_and_cloud_credentials_are_not_inherited(monkeypatch: pytest.MonkeyPatch) -> None:
    secrets_ = {"SSH_AUTH_SOCK": "/run/user/1000/ssh-agent.sock", "GPG_AGENT_INFO": "x", "GNUPGHOME": "/home/u/.gnupg",
                "KRB5CCNAME": "FILE:/tmp/krb5cc", "GIT_ASKPASS": "/usr/bin/askpass", "GIT_SSH_COMMAND": "ssh -i k",
                "AWS_ACCESS_KEY_ID": "AKIA", "GOOGLE_APPLICATION_CREDENTIALS": "/k.json", "AZURE_CLIENT_ID": "x"}
    for name, value in secrets_.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    sb = create_sandbox()
    try:
        assert [n for n in secrets_ if n in sb.env] == []
        assert sb.env.get("WAYLAND_DISPLAY") == "wayland-1" and sb.env.get("XDG_RUNTIME_DIR") == "/run/user/1000"
    finally:
        shutil.rmtree(sb.root, ignore_errors=True)
