"""UI del modo de pruebas por el puente autenticado (`window.evaluate_js` de pywebview), sin puerto de inspector."""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, List, Optional

import pytest

from src.app.devkit.ui_bridge import UiBridge, UiError, UiTimeout


class FakeWindow:
    def __init__(self, reply: Any = None, *, raises: Optional[Exception] = None, delay: float = 0.0) -> None:
        self.scripts: List[str] = []
        self.reply = reply
        self.raises = raises
        self.delay = delay
        self.release = threading.Event()

    def evaluate_js(self, script: str) -> Any:
        self.scripts.append(script)
        if self.delay:
            self.release.wait(self.delay)
        if self.raises is not None:
            raise self.raises
        return self.reply


def bridge(window: Any) -> UiBridge:
    return UiBridge(lambda: window)


def ok(value: Any) -> str:
    return json.dumps({"ok": True, "v": value})


def test_evaluate_returns_the_value_of_the_page() -> None:
    assert bridge(FakeWindow(ok(2))).evaluate("1+1") == 2
    assert bridge(FakeWindow(ok({"a": [1, 2]}))).evaluate("x") == {"a": [1, 2]}


def test_an_undefined_result_is_none() -> None:
    assert bridge(FakeWindow(json.dumps({"ok": True}))).evaluate("void 0") is None


def test_the_expression_is_embedded_as_a_json_string_literal_so_it_cannot_break_out() -> None:
    window = FakeWindow(ok(1))
    nasty = "'); alert(1); //\n\"</script>"
    bridge(window).evaluate(nasty)
    assert json.dumps(nasty) in window.scripts[0]


def test_a_page_error_becomes_a_ui_error_with_its_message() -> None:
    reply = json.dumps({"ok": False, "error": "ReferenceError: Can't find variable: nopeVar"})
    with pytest.raises(UiError, match="nopeVar") as info:
        bridge(FakeWindow(reply)).evaluate("nopeVar.x")
    assert info.value.code == "UI_ERROR"


def test_an_exception_of_evaluate_js_becomes_a_ui_error() -> None:
    with pytest.raises(UiError, match="boom"):
        bridge(FakeWindow(raises=RuntimeError("boom"))).evaluate("1")


def test_an_empty_or_non_json_reply_is_a_ui_error() -> None:
    for reply in (None, "", "no es json", 42):
        with pytest.raises(UiError):
            bridge(FakeWindow(reply)).evaluate("1")


def test_without_a_window_it_says_so() -> None:
    with pytest.raises(UiError, match="ventana"):
        UiBridge(lambda: None).evaluate("1")


def test_a_hung_page_times_out_and_the_bridge_stays_usable() -> None:
    window = FakeWindow(ok(1), delay=3.0)
    started = time.time()
    with pytest.raises(UiTimeout) as info:
        bridge(window).evaluate("hang", timeout=0.3)
    assert info.value.code == "TIMEOUT"
    assert time.time() - started < 2.0
    window.release.set()  # la llamada colgada termina; el puente no se ha roto
    window.delay = 0.0
    assert bridge(window).evaluate("1+1") == 1


def test_the_timeout_is_clamped() -> None:
    window = FakeWindow(ok(1))
    ui = bridge(window)
    assert ui.evaluate("1", timeout=-5) == 1  # no se bloquea con un tiempo negativo
    assert ui.evaluate("1", timeout=10_000) == 1


def test_dom_returns_the_outer_html_or_an_empty_string() -> None:
    window = FakeWindow(ok('<div id="x">hola</div>'))
    assert bridge(window).dom("#x") == '<div id="x">hola</div>'
    assert json.dumps("#x") in window.scripts[0] or "#x" in window.scripts[0]
    assert bridge(FakeWindow(ok(None))).dom("#nada") == ""


def test_console_errors_reads_and_optionally_clears_the_page_buffer() -> None:
    rows = [{"text": "boom", "source": "javascript"}]
    window = FakeWindow(ok(rows))
    ui = bridge(window)
    assert ui.console_errors() == rows
    assert "length=0" not in window.scripts[0].replace(" ", "")
    assert ui.console_errors(clear=True) == rows
    assert "length=0" in window.scripts[1].replace(" ", "")
    assert bridge(FakeWindow(ok(None))).console_errors() == []
