"""Las pruebas de integracion del devkit abren una ventana real: solo se ejecutan con `pytest -m devkit`."""

from __future__ import annotations

import pytest


def pytest_collection_modifyitems(config: pytest.Config, items: list) -> None:
    if "devkit" in (config.getoption("-m") or ""):
        return
    skip = pytest.mark.skip(reason="integracion del devkit: ejecutar con `pytest -m devkit`")
    for item in items:
        if "devkit" in item.keywords:
            item.add_marker(skip)
