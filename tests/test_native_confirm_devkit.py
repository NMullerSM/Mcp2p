"""Decision B del devkit: respuesta automatica a dialogos nativos SOLO en sandbox con modo pruebas, y siempre auditada."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, List

import pytest

from src.app.devkit.audit import AuditLog
from src.app.native_confirm import CONFIRMATION_DECLINED, NativeConfirmationService
from src.runtime import devmode


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (devmode.DEV_MODE_ENV, devmode.SANDBOX_ENV, devmode.AUTO_CONFIRM_ENV, devmode.DB_ENV, devmode.HOME_ENV, devmode.DATA_DIR_ENV,
                 "MCP2P_TEST_AUTO_CONFIRM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)


def _sandbox_env(monkeypatch: pytest.MonkeyPatch, root: Path, *, db: Path | None = None) -> None:
    devmode.mark_sandbox(root)
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    monkeypatch.setenv(devmode.SANDBOX_ENV, str(root))
    monkeypatch.setenv(devmode.AUTO_CONFIRM_ENV, "1")
    monkeypatch.setenv(devmode.HOME_ENV, str(root / "mcp2p"))
    monkeypatch.setenv(devmode.DATA_DIR_ENV, str(root / "data"))
    monkeypatch.setenv(devmode.DB_ENV, str(db if db is not None else root / "data" / "mcp2p_local.db"))


def _service(asked: List[str], answer: bool = False) -> NativeConfirmationService:
    def dialog(title: str, message: str) -> bool:
        asked.append(title)
        return answer

    return NativeConfirmationService(lambda: None, dialog=dialog)


def test_in_a_sandbox_the_dialog_is_answered_and_audited(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _sandbox_env(monkeypatch, tmp_path)
    asked: List[str] = []
    with devmode.bridge_call_scope():
        assert _service(asked).confirm("Fijar ruta del CLI", "Ruta: /tmp/fixture.py") is None
    assert asked == []  # no se mostro ningun dialogo
    rows = AuditLog(tmp_path.resolve() / "devkit_audit.jsonl").read()
    assert [r["event"] for r in rows] == ["native_confirm.auto"]
    assert rows[0]["title"] == "Fijar ruta del CLI"
    assert "fixture.py" in rows[0]["message"]


def test_a_database_outside_the_sandbox_keeps_the_real_dialog(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "sb"
    root.mkdir()
    _sandbox_env(monkeypatch, root, db=tmp_path / "real.db")
    asked: List[str] = []
    result = _service(asked, answer=False).confirm("Instalar", "x")
    assert asked == ["Instalar"]
    assert result and result["code"] == CONFIRMATION_DECLINED


def test_without_dev_mode_the_real_dialog_is_asked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _sandbox_env(monkeypatch, tmp_path)
    monkeypatch.delenv(devmode.DEV_MODE_ENV)
    asked: List[str] = []
    assert _service(asked, answer=True).confirm("Instalar", "x") is None
    assert asked == ["Instalar"]
    assert not (tmp_path / "devkit_audit.jsonl").exists()


def test_a_frozen_binary_keeps_the_real_dialog(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _sandbox_env(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    asked: List[str] = []
    _service(asked, answer=False).confirm("Instalar", "x")
    assert asked == ["Instalar"]


def test_without_its_own_switch_the_real_dialog_is_asked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _sandbox_env(monkeypatch, tmp_path)
    monkeypatch.delenv(devmode.AUTO_CONFIRM_ENV)
    asked: List[str] = []
    _service(asked).confirm("Instalar", "x")
    assert asked == ["Instalar"]


def test_if_the_audit_cannot_be_written_nothing_is_auto_confirmed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _sandbox_env(monkeypatch, tmp_path)
    (tmp_path / "devkit_audit.jsonl").mkdir()  # el archivo de auditoria no se puede abrir
    asked: List[str] = []
    with devmode.bridge_call_scope():
        result: Any = _service(asked, answer=False).confirm("Instalar", "x")
    assert asked == ["Instalar"]
    assert result and result["code"] == CONFIRMATION_DECLINED


def test_a_real_home_keeps_the_real_dialog_even_if_the_database_is_in_the_sandbox(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _sandbox_env(monkeypatch, tmp_path)
    monkeypatch.setenv(devmode.HOME_ENV, str(Path.home() / ".mcp2p"))
    asked: List[str] = []
    _service(asked, answer=False).confirm("Instalar", "x")
    assert asked == ["Instalar"]


def test_a_confirmation_triggered_outside_a_bridge_call_keeps_the_real_dialog(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Lo que dispare la PAGINA (no el puente autenticado) nunca se auto-confirma, aunque este todo el sandbox en regla."""
    _sandbox_env(monkeypatch, tmp_path)
    asked: List[str] = []
    result = _service(asked, answer=False).confirm("Instalar", "x")
    assert asked == ["Instalar"]
    assert result and result["code"] == CONFIRMATION_DECLINED
    assert not (tmp_path / "devkit_audit.jsonl").exists()
