"""Regresion del cuelgue de la ventana (2026-12-02): pasar el raton por una pantalla alterna con TODAS las filas encadenadas
dejaba a `createUrlLinkProvider` en un bucle sin fin (la memoria de la ventana subia a GB y la pagina dejaba de responder).

Esta prueba DEBE FALLAR si se revierte la cota de `terminalLinks.js` (`row < total && rows < MAX_ROWS`) y pasar con ella.
"""

from __future__ import annotations

import shutil
import time

import psutil
import pytest

from tests.devkit.support import has_display
from tools.devkit.bridge_client import BridgeClient
from tools.devkit.inspector import InspectorClient, InspectorTimeout
from tools.devkit.instance import start_instance
from tools.devkit.panes import PaneDriver

pytestmark = [pytest.mark.devkit, pytest.mark.skipif(not has_display(), reason="sin pantalla o sin gi")]

MAX_WINDOW_MB = 500


def _hover_batch(pane_id: str, offset: int, count: int = 20) -> str:
    return (
        "(function(){var el=document.querySelector('[data-testid=\"terminal-pane-" + pane_id + "\"] .xterm-screen');"
        "if(!el)return 'sin-elemento';var r=el.getBoundingClientRect();"
        f"for(var i=0;i<{count};i++){{var n=i+{offset};"
        "var x=r.left+4+((n*37)%Math.max(8,r.width-8)),y=r.top+2+((n*13)%Math.max(8,r.height-4));"
        "el.dispatchEvent(new MouseEvent('mousemove',{clientX:x,clientY:y,bubbles:true,composed:true}));}"
        "return 'ok'})()"
    )


def _window_rss_mb(instance_pid: int) -> float:
    best = 0.0
    for child in psutil.Process(instance_pid).children(recursive=True):
        try:
            if "WebKitWebProcess" in child.name():
                best = max(best, child.memory_info().rss / 2**20)
        except psutil.Error:
            continue
    return best


def test_hovering_a_fully_wrapped_alt_screen_does_not_freeze_the_window() -> None:
    instance = start_instance()
    ui = InspectorClient("127.0.0.1", instance.sandbox.ports["inspector"], timeout=15.0)
    try:
        ui.connect()
        assert ui.wait_for("document.readyState === 'complete' && document.title.length > 0", timeout=30.0)
        driver = PaneDriver(BridgeClient(instance.manifest), ui)
        pane_id = driver.open_fixture("tui_wrapped_altscreen")
        # La fixture ya pinto la pantalla alterna llena de «x» en el xterm de la pagina.
        assert ui.wait_for(
            f"document.querySelector('[data-testid=\"terminal-pane-{pane_id}\"] .xterm-rows').innerText.indexOf('xxxxxxxx') >= 0",
            timeout=15.0,
        ), "la fixture no llego a pintar la pantalla alterna"

        try:
            for batch in range(10):  # 200 movimientos sinteticos sobre filas distintas
                assert ui.evaluate(_hover_batch(pane_id, batch * 20), timeout=4.0) == "ok"
                time.sleep(0.1)
            assert ui.evaluate("1+1", timeout=3.0) == 2
        except InspectorTimeout:
            pytest.fail("La pagina dejo de responder al pasar el raton por la pantalla alterna (regresion del cuelgue)")

        assert _window_rss_mb(instance.process.pid) < MAX_WINDOW_MB
    finally:
        ui.close()
        instance.stop()
        shutil.rmtree(instance.sandbox.root, ignore_errors=True)
