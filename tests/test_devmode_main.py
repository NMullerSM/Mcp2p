"""Arranque en modo pruebas: sin red LAN/P2P, sin señalizacion y con la bandera `dev_mode=1` en la URL de la ventana."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

from src.app import main as app_main
from src.runtime import devmode


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (devmode.DEV_MODE_ENV, devmode.HOME_ENV, devmode.DATA_DIR_ENV, devmode.SANDBOX_ENV,
                 devmode.AUTO_CONFIRM_ENV, "MCP2P_TERM_MOUSE", "MCP2P_TERM_LINKS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)


class _FakeNetwork:
    def __init__(self) -> None:
        self.calls: List[Tuple[Any, ...]] = []

    def start_listening(self, node: str, on_envelope: Any, handlers: Dict[str, Any] | None = None) -> None:
        self.calls.append((node, on_envelope, handlers))


def _fake_api() -> Any:
    return SimpleNamespace(_handle_peer_envelope=lambda e: None, _handle_transport_message=lambda m: None)


def test_p2p_listening_starts_normally_without_the_mode() -> None:
    net, api = _FakeNetwork(), _fake_api()
    assert app_main._start_p2p_if_enabled(net, "nodo-1", api) is True
    assert len(net.calls) == 1
    node, on_env, handlers = net.calls[0]
    assert node == "nodo-1" and on_env == api._handle_peer_envelope
    assert handlers == {"direct": api._handle_transport_message}


def test_p2p_listening_is_skipped_in_dev_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    net = _FakeNetwork()
    assert app_main._start_p2p_if_enabled(net, "nodo-1", _fake_api()) is False
    assert net.calls == []


def test_p2p_listening_starts_in_a_frozen_binary_even_with_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    net = _FakeNetwork()
    assert app_main._start_p2p_if_enabled(net, "nodo-1", _fake_api()) is True
    assert len(net.calls) == 1


def _capture_peer_network(monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    captured: Dict[str, Any] = {}

    def fake_create(**kwargs: Any) -> str:
        captured.update(kwargs)
        return "red"

    from src.core.factory import ApplicationFactory

    monkeypatch.setattr(ApplicationFactory, "create_peer_network", staticmethod(fake_create))
    return captured


def _api_with_signaling() -> Any:
    return SimpleNamespace(crypto="crypto", get_signaling_server_url=lambda: "wss://senalizacion.example/ws")


def test_signaling_url_is_passed_through_without_the_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _capture_peer_network(monkeypatch)
    app_main._build_peer_network(_api_with_signaling(), object(), "nodo-1")
    assert captured["signaling_url"] == "wss://senalizacion.example/ws"


def test_signaling_url_is_empty_in_dev_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    captured = _capture_peer_network(monkeypatch)
    app_main._build_peer_network(_api_with_signaling(), object(), "nodo-1")
    assert captured["signaling_url"] == ""


def test_ui_target_gets_the_dev_mode_flag_only_in_dev_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    base = app_main.get_ui_target()
    assert "?" not in base
    monkeypatch.setenv(devmode.DEV_MODE_ENV, "1")
    assert app_main.get_ui_target() == base + "?dev_mode=1"
    monkeypatch.setenv("MCP2P_TERM_LINKS", "off")
    assert app_main.get_ui_target() == base + "?term_links=off&dev_mode=1"
