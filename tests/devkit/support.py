"""Ayudantes compartidos de las pruebas de integracion del devkit."""

from __future__ import annotations

import os


def has_display() -> bool:
    """Hay pantalla y GObject (`gi`) para abrir la ventana real."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        import gi  # noqa: F401
    except ImportError:
        return False
    return True
