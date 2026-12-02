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
