#!/usr/bin/env python3
"""Fixture del cuelgue de la ventana: pantalla alterna con TODAS las filas encadenadas (isWrapped).

Escribe `columnas * (filas + 3) + 1` caracteres desde la esquina: desborda y hace scroll varias veces y deja cada fila de la
pantalla alterna marcada como continuacion de la anterior. Era el caso que dejaba el proveedor de enlaces en un bucle sin fin.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tui import emit, run, size  # noqa: E402


EXTRA_ROWS = 3  # de mas: tras redimensionar, el xterm de la pagina puede tener una linea interna mas que filas visibles


def fill_text(columns: int, rows: int) -> str:
    """`columnas * (filas + 3) + 1` caracteres: desbordan varias veces la pantalla, asi TODAS las filas (la superior incluida)
    quedan como continuacion de la anterior (`isWrapped`)."""
    return "x" * (columns * (rows + EXTRA_ROWS) + 1)


def fill() -> None:
    columns, rows = size()
    emit(fill_text(columns, rows))


def start() -> None:
    emit("\x1b[?1049h\x1b[H")
    fill()


def resize() -> None:
    emit("\x1b[2J\x1b[H")
    fill()


if __name__ == "__main__":
    run(start, on_resize=resize)
