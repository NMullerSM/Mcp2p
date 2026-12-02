"""Ayudantes del modo de pruebas (devkit): activacion estricta, aislamiento y nunca en un binario empaquetado."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from src.runtime import devmode


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        devmode.DEV_MODE_ENV,
        devmode.HOME_ENV,
        devmode.DATA_DIR_ENV,
        devmode.SANDBOX_ENV,
        devmode.AUTO_CONFIRM_ENV,
        devmode.DB_ENV,
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)


def _full_env(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    devmode.mark_sandbox(root)
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    monkeypatch.setenv(devmode.HOME_ENV, str(root / "home"))
    monkeypatch.setenv(devmode.DATA_DIR_ENV, str(root / "data"))
    monkeypatch.setenv(devmode.SANDBOX_ENV, str(root))
    monkeypatch.setenv(devmode.AUTO_CONFIRM_ENV, "1")
    monkeypatch.setenv(devmode.DB_ENV, str(root / "data" / "mcp2p_local.db"))


def test_without_the_variable_everything_is_off_and_defaults_stay() -> None:
    assert devmode.is_dev_mode() is False
    assert devmode.home_overridden() is False
    assert devmode.mcp2p_home() == Path.home() / ".mcp2p"
    assert devmode.data_dir_override() is None
    assert devmode.sandbox_dir() is None
    assert devmode.p2p_enabled() is True
    assert devmode.dev_auto_confirm_enabled() is False


@pytest.mark.parametrize("value", ["", "0", "true", "yes", "2", " 1"])
def test_only_the_exact_value_one_activates_the_mode(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(devmode.DEV_MODE_ENV, value)
    assert devmode.is_dev_mode() is False


def test_full_sandbox_environment_activates_every_helper(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _full_env(monkeypatch, tmp_path)
    assert devmode.is_dev_mode() is True
    assert devmode.home_overridden() is True
    assert devmode.mcp2p_home() == tmp_path / "home"
    assert devmode.data_dir_override() == str(tmp_path / "data")
    assert devmode.sandbox_dir() == tmp_path.resolve()
    assert devmode.p2p_enabled() is False
    assert devmode.dev_auto_confirm_enabled() is False  # fuera de una llamada del puente no se auto-confirma nada
    with devmode.bridge_call_scope():
        assert devmode.dev_auto_confirm_enabled() is True


def test_a_frozen_binary_ignores_everything_including_home_and_data_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _full_env(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert devmode.is_dev_mode() is False
    assert devmode.home_overridden() is False
    assert devmode.mcp2p_home() == Path.home() / ".mcp2p"
    assert devmode.data_dir_override() is None
    assert devmode.sandbox_dir() is None
    assert devmode.p2p_enabled() is True
    assert devmode.dev_auto_confirm_enabled() is False


def test_home_and_data_dir_are_ignored_without_the_mode_even_if_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(devmode.HOME_ENV, str(tmp_path / "home"))
    monkeypatch.setenv(devmode.DATA_DIR_ENV, str(tmp_path / "data"))
    assert devmode.mcp2p_home() == Path.home() / ".mcp2p"
    assert devmode.data_dir_override() is None


def test_inside_sandbox_rejects_parent_traversal_and_outside_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "sb"
    root.mkdir()
    _full_env(monkeypatch, root)
    assert devmode.inside_sandbox(root / "data" / "x.db") is True
    assert devmode.inside_sandbox(root) is True
    assert devmode.inside_sandbox(root / ".." / "otro" / "x.db") is False
    assert devmode.inside_sandbox(tmp_path / "otro.db") is False
    assert devmode.inside_sandbox("") is False
    assert devmode.inside_sandbox(None) is False


def test_inside_sandbox_rejects_a_symlink_that_escapes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "sb"
    root.mkdir()
    outside = tmp_path / "real"
    outside.mkdir()
    (root / "enlace").symlink_to(outside, target_is_directory=True)
    _full_env(monkeypatch, root)
    assert devmode.inside_sandbox(root / "enlace" / "x.db") is False


def test_inside_sandbox_is_false_without_a_sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    assert devmode.sandbox_dir() is None
    assert devmode.inside_sandbox(tmp_path / "x") is False


def test_auto_confirm_needs_the_database_inside_the_sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "sb"
    root.mkdir()
    _full_env(monkeypatch, root)
    monkeypatch.setenv(devmode.DB_ENV, str(tmp_path / "real.db"))
    assert devmode.dev_auto_confirm_enabled() is False


def test_auto_confirm_needs_its_own_switch_and_a_database_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _full_env(monkeypatch, tmp_path)
    monkeypatch.setenv(devmode.AUTO_CONFIRM_ENV, "0")
    assert devmode.dev_auto_confirm_enabled() is False
    monkeypatch.setenv(devmode.AUTO_CONFIRM_ENV, "1")
    monkeypatch.delenv(devmode.DB_ENV)
    assert devmode.dev_auto_confirm_enabled() is False


# -- el sandbox no se valida solo por la variable (revision final) ---------------------------------------------------------

def _env_without_marker(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    monkeypatch.setenv(devmode.SANDBOX_ENV, str(root))
    monkeypatch.setenv(devmode.AUTO_CONFIRM_ENV, "1")
    monkeypatch.setenv(devmode.DB_ENV, str(root / "data" / "mcp2p_local.db"))


def test_a_directory_without_the_marker_is_not_a_sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _env_without_marker(monkeypatch, tmp_path)
    assert devmode.sandbox_dir() is None
    assert devmode.inside_sandbox(tmp_path / "data" / "x.db") is False
    assert devmode.dev_auto_confirm_enabled() is False


def test_the_home_directory_is_never_a_sandbox_even_if_someone_exports_it(monkeypatch: pytest.MonkeyPatch) -> None:
    _env_without_marker(monkeypatch, Path.home())
    assert devmode.sandbox_dir() is None
    assert devmode.dev_auto_confirm_enabled() is False


@pytest.mark.parametrize("mode", [0o770, 0o755, 0o707, 0o777])
def test_a_marked_directory_open_to_group_or_others_is_not_a_sandbox(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: int
) -> None:
    _full_env(monkeypatch, tmp_path)
    assert devmode.sandbox_dir() == tmp_path.resolve()
    tmp_path.chmod(mode)
    try:
        assert devmode.sandbox_dir() is None
        assert devmode.dev_auto_confirm_enabled() is False
    finally:
        tmp_path.chmod(0o700)


def test_a_marker_that_is_a_symlink_or_a_directory_does_not_count(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _env_without_marker(monkeypatch, tmp_path)
    real = tmp_path / "otro"
    real.write_text("x", encoding="utf-8")
    (tmp_path / devmode.SANDBOX_MARKER).symlink_to(real)
    assert devmode.sandbox_dir() is None
    (tmp_path / devmode.SANDBOX_MARKER).unlink()
    (tmp_path / devmode.SANDBOX_MARKER).mkdir()
    assert devmode.sandbox_dir() is None


def test_a_sandbox_owned_by_someone_else_does_not_count(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _full_env(monkeypatch, tmp_path)
    monkeypatch.setattr(os, "getuid", lambda: os.stat(tmp_path).st_uid + 1)
    assert devmode.sandbox_dir() is None


def test_mark_sandbox_makes_the_directory_private_and_writes_the_marker(tmp_path: Path) -> None:
    root = tmp_path / "caja"
    root.mkdir(mode=0o755)
    devmode.mark_sandbox(root)
    assert (root / devmode.SANDBOX_MARKER).is_file()
    assert (root.stat().st_mode & 0o777) == 0o700


def test_sandbox_isolated_needs_database_home_and_data_dir_inside_the_sandbox(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _full_env(monkeypatch, tmp_path)
    assert devmode.sandbox_isolated() is True
    monkeypatch.setenv(devmode.DB_ENV, str(tmp_path.parent / "real.db"))
    assert devmode.sandbox_isolated() is False
    monkeypatch.setenv(devmode.DB_ENV, str(tmp_path / "data" / "x.db"))
    monkeypatch.setenv(devmode.HOME_ENV, str(Path.home() / ".mcp2p"))
    assert devmode.sandbox_isolated() is False
    monkeypatch.setenv(devmode.HOME_ENV, str(tmp_path / "home"))
    monkeypatch.delenv(devmode.DATA_DIR_ENV)
    assert devmode.sandbox_isolated() is False
    monkeypatch.delenv(devmode.DB_ENV)
    monkeypatch.setenv(devmode.DATA_DIR_ENV, str(tmp_path / "data"))
    assert devmode.sandbox_isolated() is False  # sin ruta de base de datos explicita no hay garantia


def test_auto_confirm_needs_the_whole_sandbox_isolated_not_just_the_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _full_env(monkeypatch, tmp_path)
    with devmode.bridge_call_scope():
        assert devmode.dev_auto_confirm_enabled() is True
        monkeypatch.setenv(devmode.HOME_ENV, str(Path.home() / ".mcp2p"))
        assert devmode.dev_auto_confirm_enabled() is False


def test_auto_confirm_only_holds_inside_a_bridge_call_on_that_same_thread(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import threading

    _full_env(monkeypatch, tmp_path)
    seen: dict = {}
    assert devmode.in_bridge_call() is False
    with devmode.bridge_call_scope():
        assert devmode.in_bridge_call() is True
        with devmode.bridge_call_scope():  # anidado: al salir del interior sigue dentro del exterior
            pass
        assert devmode.in_bridge_call() is True
        t = threading.Thread(target=lambda: seen.update(other=devmode.in_bridge_call(), confirm=devmode.dev_auto_confirm_enabled()))
        t.start()
        t.join()
    assert seen == {"other": False, "confirm": False}  # otro hilo (p. ej. la pagina) no hereda el permiso
    assert devmode.in_bridge_call() is False


def test_the_scope_is_released_even_if_the_call_raises() -> None:
    with pytest.raises(RuntimeError):
        with devmode.bridge_call_scope():
            raise RuntimeError("falla la llamada")
    assert devmode.in_bridge_call() is False
