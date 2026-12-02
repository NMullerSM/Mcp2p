#!/usr/bin/env python3
"""Fixture del cuelgue de la ventana: pantalla alterna con TODAS las filas encadenadas (isWrapped).

Escribe `columnas * filas + 1` caracteres desde la esquina: la ultima celda desborda, hace scroll y deja cada fila de la
pantalla alterna marcada como continuacion de la anterior. Era el caso que dejaba el proveedor de enlaces en un bucle sin fin.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tui import emit, run, size  # noqa: E402


def fill() -> None:
    columns, rows = size()
    emit("x" * (columns * rows + 1))


def start() -> None:
    emit("\x1b[?1049h\x1b[H")
    fill()


def resize() -> None:
    emit("\x1b[2J\x1b[H")
    fill()


if __name__ == "__main__":
    run(start, on_resize=resize)
