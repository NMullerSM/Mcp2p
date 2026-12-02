"""MCP2P_HOME / MCP2P_DATA_DIR redirigen identidad, llavero y datos SOLO en modo pruebas."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from src.runtime import devmode


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        devmode.DEV_MODE_ENV, devmode.HOME_ENV, devmode.DATA_DIR_ENV, devmode.SANDBOX_ENV,
        devmode.AUTO_CONFIRM_ENV, devmode.DB_ENV, "MCP2P_OPERATOR_SOCKET",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)


def _dev_env(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    monkeypatch.setenv(devmode.HOME_ENV, str(root / "home"))
    monkeypatch.setenv(devmode.DATA_DIR_ENV, str(root / "data"))


class _ExplodingKeyring:
    """Falla si alguien toca el llavero del sistema."""

    priority = 5

    def get_password(self, *_a: Any, **_k: Any) -> Any:
        raise AssertionError("se toco el llavero real")

    def set_password(self, *_a: Any, **_k: Any) -> Any:
        raise AssertionError("se toco el llavero real")


def test_device_key_store_uses_the_sandbox_home_and_never_the_system_keyring(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from src.adapters.identity.ed25519_identity import DeviceKeyStore

    _dev_env(monkeypatch, tmp_path)
    store = DeviceKeyStore("dispositivo-prueba", keyring_backend=_ExplodingKeyring())
    assert store.base_dir == tmp_path / "home"
    store.load_or_create()
    assert store.file_path.exists() and tmp_path in store.file_path.parents


def test_device_key_store_keeps_the_keyring_and_real_home_without_the_mode() -> None:
    from src.adapters.identity.ed25519_identity import DeviceKeyStore

    store = DeviceKeyStore("dispositivo-normal")
    assert store.base_dir == Path.home() / ".mcp2p"
    assert store._use_keyring is True


def test_node_identity_key_path_follows_mcp2p_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from src.p2p.crypto import NodeCryptoManager

    _dev_env(monkeypatch, tmp_path)
    assert NodeCryptoManager().key_path == tmp_path / "home" / "node_identity.key"


def test_node_identity_key_path_is_unchanged_without_the_mode() -> None:
    from src.p2p.crypto import NodeCryptoManager

    assert NodeCryptoManager().key_path == Path.home() / ".mcp2p" / "node_identity.key"


def test_fast_cli_identity_paths_follow_mcp2p_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from src.app.fast_cli import _default_identity_key_paths

    _dev_env(monkeypatch, tmp_path)
    paths = _default_identity_key_paths()
    assert all(str(tmp_path / "home") in p for p in paths)
    monkeypatch.delenv(devmode.DEV_MODE_ENV)
    assert all(str(Path.home() / ".mcp2p") in p for p in _default_identity_key_paths())


def test_operator_run_dir_follows_mcp2p_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from src.mcp.operator_endpoint import run_dir

    _dev_env(monkeypatch, tmp_path)
    assert run_dir() == tmp_path / "home" / "run"
    monkeypatch.delenv(devmode.DEV_MODE_ENV)
    assert run_dir() == Path.home() / ".mcp2p" / "run"


def test_portability_default_identity_dir_follows_mcp2p_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from src.core.services.project_portability_service import ProjectPortabilityService

    _dev_env(monkeypatch, tmp_path)
    target = ProjectPortabilityService._plan_identity(["secrets/node_identity.key"], True, None, True, [])
    assert target == tmp_path / "home"
    monkeypatch.delenv(devmode.DEV_MODE_ENV)
    target = ProjectPortabilityService._plan_identity(["secrets/node_identity.key"], True, None, True, [])
    assert target == Path.home() / ".mcp2p"


def test_user_data_dir_follows_mcp2p_data_dir_only_in_the_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from src.runtime.paths import get_bundle_dir, get_user_data_dir

    normal = get_user_data_dir()
    assert normal == get_bundle_dir()
    _dev_env(monkeypatch, tmp_path)
    assert get_user_data_dir() == str(tmp_path / "data")
    assert (tmp_path / "data").is_dir()
    monkeypatch.delenv(devmode.DEV_MODE_ENV)
    assert get_user_data_dir() == normal
