"""Integracion: una instancia real aislada arranca, responde y se para sin dejar nada ni tocar el estado real."""

from __future__ import annotations

import shutil
import stat
from pathlib import Path

import psutil
import pytest

from tests.devkit.conftest import has_display
from tools.devkit.inspector import InspectorClient
from tools.devkit.instance import kill_sandbox_processes, start_instance
from tools.devkit.sandbox import default_real_paths, fingerprint_real_state

pytestmark = [
    pytest.mark.devkit,
    pytest.mark.skipif(not has_display(), reason="sin pantalla o sin gi"),
]


def _another_real_app_is_running() -> bool:
    for proc in psutil.process_iter(["cmdline"]):
        cmd = " ".join(proc.info.get("cmdline") or [])
        if "src/app/main.py" in cmd and "mcp2p-dev-" not in cmd and "--db-path" not in cmd:
            return True
    return False


def test_an_isolated_instance_starts_answers_and_stops_clean() -> None:
    paths = default_real_paths()
    if _another_real_app_is_running():
        paths = {k: v for k, v in paths.items() if k != "db"}  # la app real escribe su base de datos mientras tanto
    before = fingerprint_real_state(paths)

    instance = start_instance()
    root = instance.sandbox.root
    try:
        manifest = instance.manifest
        assert manifest["sandbox"] == str(root)
        assert Path(manifest["token_file"]).parent == root
        assert stat.S_IMODE(Path(manifest["token_file"]).stat().st_mode) == 0o600
        assert (root / "data" / "mcp2p_local.db").exists()  # la base de datos vive dentro del sandbox
        assert (root / "app.log").stat().st_size > 0
        assert instance.alive()
    finally:
        instance.stop()

    assert not instance.alive()
    assert kill_sandbox_processes(root) == []  # no queda ningun proceso con el entorno del sandbox
    assert fingerprint_real_state(paths) == before
    shutil.rmtree(root, ignore_errors=True)


def test_the_page_is_reachable_and_shows_the_dev_mode_banner() -> None:
    instance = start_instance()
    client = InspectorClient("127.0.0.1", instance.sandbox.ports["inspector"], timeout=10.0)
    try:
        client.connect()
        assert client.evaluate("document.title") == "MCP²P"
        assert "dev_mode=1" in client.evaluate("window.location.search")
        deadline = __import__("time").time() + 15
        banner = ""
        while not banner and __import__("time").time() < deadline:
            banner = client.dom('[role="status"]')
            __import__("time").sleep(0.3)
        assert "MODO DE PRUEBAS" in banner
        assert client.console_errors() == [] or all("canvas" not in (e.get("text") or "") for e in client.console_errors())
    finally:
        client.close()
        instance.stop()
        shutil.rmtree(instance.sandbox.root, ignore_errors=True)
