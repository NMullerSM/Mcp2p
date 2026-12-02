"""Cliente de UI del devkit: maneja la pagina por el puente autenticado (sin inspector)."""

from __future__ import annotations

import time
from typing import Any, Dict, List

import pytest

from tools.devkit.bridge_client import BridgeError
from tools.devkit.ui_client import BridgeUiClient, UiError, UiTimeout


class FakeBridge:
    def __init__(self) -> None:
        self.calls: List[tuple] = []
        self.replies: Dict[str, Any] = {}
        self.fail: Dict[str, BridgeError] = {}
        self.after3 = 0

    def rpc(self, method: str, **params: Any) -> Any:
        self.calls.append((method, params))
        if method in self.fail:
            raise self.fail[method]
        if params.get("expression") == "after3":
            self.after3 += 1
            return self.after3 >= 3
        return self.replies.get(method)


def test_evaluate_forwards_the_expression_and_returns_the_value() -> None:
    bridge = FakeBridge()
    bridge.replies["ui.eval"] = 2
    assert BridgeUiClient(bridge).evaluate("1+1") == 2
    assert bridge.calls[0] == ("ui.eval", {"expression": "1+1", "timeout": 5.0})


def test_evaluate_uses_the_per_call_timeout_and_clamps_it_below_the_http_limit() -> None:
    bridge = FakeBridge()
    ui = BridgeUiClient(bridge, timeout=5.0)
    ui.evaluate("x", timeout=2.5)
    ui.evaluate("x", timeout=999)
    assert bridge.calls[0][1]["timeout"] == 2.5
    assert bridge.calls[1][1]["timeout"] <= 25.0


def test_a_timeout_error_becomes_ui_timeout_and_a_ui_error_becomes_ui_error() -> None:
    bridge = FakeBridge()
    bridge.fail["ui.eval"] = BridgeError("TIMEOUT", "La pagina no respondio en 5 s")
    with pytest.raises(UiTimeout, match="no respondio"):
        BridgeUiClient(bridge).evaluate("hang")
    bridge.fail["ui.eval"] = BridgeError("UI_ERROR", "ReferenceError: nope")
    with pytest.raises(UiError, match="nope") as info:
        BridgeUiClient(bridge).evaluate("nope")
    assert not isinstance(info.value, UiTimeout)
    bridge.fail["ui.eval"] = BridgeError("FORBIDDEN", "no")
    with pytest.raises(UiError, match="FORBIDDEN"):
        BridgeUiClient(bridge).evaluate("x")


def test_dom_and_console_errors_use_their_own_bridge_methods() -> None:
    bridge = FakeBridge()
    bridge.replies["ui.dom"] = "<p>x</p>"
    bridge.replies["ui.console_errors"] = [{"text": "boom"}]
    ui = BridgeUiClient(bridge)
    assert ui.dom("p") == "<p>x</p>"
    assert ui.console_errors() == [{"text": "boom"}]
    assert ui.console_errors(clear=True) == [{"text": "boom"}]
    assert bridge.calls[-1] == ("ui.console_errors", {"clear": True})
    bridge.replies["ui.dom"] = None
    bridge.replies["ui.console_errors"] = None
    assert ui.dom("nada") == "" and ui.console_errors() == []


def test_wait_for_polls_until_truthy_and_swallows_page_errors_while_loading() -> None:
    bridge = FakeBridge()
    assert BridgeUiClient(bridge).wait_for("after3", timeout=3.0, interval=0.01) is True
    erroring = FakeBridge()
    erroring.fail["ui.eval"] = BridgeError("UI_ERROR", "aun no hay ventana")
    started = time.time()
    assert BridgeUiClient(erroring).wait_for("x", timeout=0.3, interval=0.05) is False
    assert time.time() - started < 1.5


def test_connect_and_close_are_harmless() -> None:
    ui = BridgeUiClient(FakeBridge())
    ui.connect()
    ui.close()
