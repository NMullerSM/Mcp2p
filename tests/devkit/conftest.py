"""Las pruebas de integracion del devkit abren una ventana real: solo se ejecutan con `pytest -m devkit`."""

from __future__ import annotations

import os

import pytest


def pytest_collection_modifyitems(config: pytest.Config, items: list) -> None:
    if "devkit" in (config.getoption("-m") or ""):
        return
    skip = pytest.mark.skip(reason="integracion del devkit: ejecutar con `pytest -m devkit`")
    for item in items:
        if "devkit" in item.keywords:
            item.add_marker(skip)


def has_display() -> bool:
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        import gi  # noqa: F401
    except ImportError:
        return False
    return True
