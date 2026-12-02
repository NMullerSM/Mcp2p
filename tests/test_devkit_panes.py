"""Cliente del puente y controlador de paneles del devkit."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterator, List

import pytest

from src.app.devkit.audit import AuditLog
from src.app.devkit.bridge_server import DevBridgeServer
from tools.devkit.bridge_client import BridgeClient, BridgeError
from tools.devkit.panes import FIXTURES_DIR, PaneDriver, PaneError, strip_ansi

TOKEN = "k" * 64


class Api:
    def get_status(self) -> Dict[str, Any]:
        return {"ok": True}

    def save_github_pat(self, v: str) -> None:  # prohibido por la lista blanca
        raise AssertionError("no debe ejecutarse")


@pytest.fixture
def manifest(tmp_path: Path) -> Iterator[Dict[str, Any]]:
    server = DevBridgeServer(Api(), TOKEN, AuditLog(tmp_path / "audit.jsonl"))
    port = server.start()
    token_file = tmp_path / "dev_token"
    token_file.write_text(TOKEN + "\n", encoding="utf-8")
    yield {"bridge_port": port, "token_file": str(token_file)}
    server.stop()


# -- BridgeClient -----------------------------------------------------------------------------------------------

def test_bridge_client_calls_an_allowed_method(manifest: Dict[str, Any]) -> None:
    assert BridgeClient(manifest).call("get_status") == {"ok": True}


def test_bridge_client_raises_with_the_server_error_code(manifest: Dict[str, Any]) -> None:
    with pytest.raises(BridgeError) as info:
        BridgeClient(manifest).call("save_github_pat", "x")
    assert info.value.code == "FORBIDDEN"


def test_bridge_client_with_a_wrong_token_is_unauthorized(manifest: Dict[str, Any], tmp_path: Path) -> None:
    bad = tmp_path / "otro_token"
    bad.write_text("malo\n", encoding="utf-8")
    with pytest.raises(BridgeError) as info:
        BridgeClient({**manifest, "token_file": str(bad)}).call("get_status")
    assert info.value.code == "UNAUTHORIZED"


def test_bridge_client_reports_a_dead_port_clearly(tmp_path: Path) -> None:
    token_file = tmp_path / "t"
    token_file.write_text("x\n", encoding="utf-8")
    with pytest.raises(BridgeError) as info:
        BridgeClient({"bridge_port": 9, "token_file": str(token_file)}).call("get_status")
    assert info.value.code == "UNREACHABLE"


# -- PaneDriver con dobles --------------------------------------------------------------------------------------

class FakeBridge:
    def __init__(self, *, sessions: List[Dict[str, Any]] | None = None, spawn_ok: bool = True) -> None:
        self.calls: List[tuple] = []
        self.sessions = sessions or []
        self.spawn_ok = spawn_ok

    def call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        self.calls.append((name, args, kwargs))
        if name == "list_projects":
            return {"success": True, "projects": [{"project_uuid": "proj_1", "name": "Semilla"}]}
        if name == "pty_get_matrix_status":
            return {"sessions": self.sessions}
        if name == "pty_spawn_pane":
            return {"success": self.spawn_ok, "pane_id": args[0], "code": "OK" if self.spawn_ok else "PTY_SPAWN_FAILED",
                    "message": "no se pudo"}
        if name == "pty_write_input":
            return {"success": True}
        if name == "pty_poll_output":
            return {"text": "\x1b[1mhola\x1b[0m mundo", "next_seq": 5}
        return {}


class FakeUi:
    """La pestaña de terminales solo existe tras pulsar «Abrir Espacio»; el panel aparece tras `pane_ready_after` consultas."""

    def __init__(self, *, pane_ready_after: int = 1, workspace_open: bool = False, button_ready_after: int = 1) -> None:
        self.expressions: List[str] = []
        self.pane_polls = 0
        self.pane_ready_after = pane_ready_after
        self.workspace_open = workspace_open
        self.button_attempts = 0
        self.button_ready_after = button_ready_after  # intentos hasta que el menu de proyectos termina de cargar

    def evaluate(self, expression: str, timeout: Any = None) -> Any:
        self.expressions.append(expression)
        if "terminal-pane-" in expression and ".xterm" in expression:
            self.pane_polls += 1
            return self.pane_polls >= self.pane_ready_after
        if "Abrir Espacio" in expression:
            self.button_attempts += 1
            if self.button_attempts < self.button_ready_after:
                return False  # el boton aun no existe
            self.workspace_open = True
            return True
        if ".click" in expression:
            return True
        if "tab-terminals" in expression:
            return self.workspace_open
        return True


def driver(bridge: FakeBridge, ui: FakeUi) -> PaneDriver:
    return PaneDriver(bridge, ui, poll_interval=0.01)  # type: ignore[arg-type]


def test_open_fixture_spawns_a_custom_shell_with_the_fixture_command_and_refreshes_the_view() -> None:
    bridge, ui = FakeBridge(), FakeUi()
    pane_id = driver(bridge, ui).open_fixture("tui_spinner", cols=90, rows=20, timeout=2.0)
    assert pane_id == "pane_1"
    spawn = [c for c in bridge.calls if c[0] == "pty_spawn_pane"]
    assert len(spawn) == 1
    args = spawn[0][1]
    assert args[:3] == ("pane_1", "custom_shell", "peer")
    assert args[3] == f"python3 {FIXTURES_DIR / 'tui_spinner.py'}"
    assert args[4:6] == (90, 20) and args[-1] == "proj_1"
    joined = " ".join(ui.expressions)
    assert "Abrir Espacio" in joined and "tab-kanban" in joined and "tab-terminals" in joined
    kanban = next(i for i, e in enumerate(ui.expressions) if "tab-kanban" in e and ".click" in e)
    after = [e for e in ui.expressions[kanban + 1:] if "tab-terminals" in e and ".click" in e]
    assert after, "debe volver a la pestaña de terminales para forzar el refresco"


def test_open_fixture_picks_the_first_free_pane() -> None:
    bridge = FakeBridge(sessions=[{"pane_id": "pane_1", "alive": True}, {"pane_id": "pane_2", "alive": False}])
    assert driver(bridge, FakeUi()).open_fixture("tui_spinner", timeout=2.0) == "pane_2"


def test_open_fixture_fails_when_there_is_no_free_pane() -> None:
    bridge = FakeBridge(sessions=[{"pane_id": f"pane_{i}", "alive": True} for i in range(1, 9)])
    with pytest.raises(PaneError, match="libre"):
        driver(bridge, FakeUi()).open_fixture("tui_spinner", timeout=1.0)


def test_open_fixture_rejects_an_unknown_fixture_without_calling_the_bridge() -> None:
    bridge = FakeBridge()
    with pytest.raises(ValueError):
        driver(bridge, FakeUi()).open_fixture("no_existe")
    assert bridge.calls == []
    with pytest.raises(ValueError):
        driver(bridge, FakeUi()).open_fixture("../../etc/passwd")


def test_open_fixture_reports_a_failed_spawn() -> None:
    with pytest.raises(PaneError, match="PTY_SPAWN_FAILED"):
        driver(FakeBridge(spawn_ok=False), FakeUi()).open_fixture("tui_spinner", timeout=1.0)


def test_open_fixture_times_out_if_the_page_never_shows_the_pane() -> None:
    with pytest.raises(PaneError, match="no aparecio"):
        driver(FakeBridge(), FakeUi(pane_ready_after=10_000)).open_fixture("tui_spinner", timeout=0.3)


def test_send_writes_through_the_bridge_and_read_strips_ansi_and_truncates() -> None:
    bridge = FakeBridge()
    d = driver(bridge, FakeUi())
    d.send("pane_1", "ls\r")
    assert ("pty_write_input", ("pane_1", "ls\r"), {}) in bridge.calls
    assert d.read("pane_1") == "hola mundo"
    assert d.read("pane_1", max_chars=5) == "mundo"
    assert d.read("pane_1", strip=False) == "\x1b[1mhola\x1b[0m mundo"


def test_strip_ansi_removes_csi_osc_and_charset_sequences() -> None:
    raw = "\x1b[?1049h\x1b[2;1H\x1b[38;2;1;2;3mtexto\x1b[0m\x1b]0;titulo\x07\x1b(B fin"
    assert strip_ansi(raw) == "texto fin"


def test_ensure_terminals_view_retries_the_open_button_until_the_hub_has_loaded() -> None:
    ui = FakeUi(button_ready_after=4)
    driver(FakeBridge(), ui).ensure_terminals_view(timeout=2.0)
    assert ui.button_attempts == 4 and ui.workspace_open is True


def test_ensure_terminals_view_gives_up_if_the_button_never_appears() -> None:
    with pytest.raises(PaneError, match="terminales"):
        driver(FakeBridge(), FakeUi(button_ready_after=10_000)).ensure_terminals_view(timeout=0.3)
