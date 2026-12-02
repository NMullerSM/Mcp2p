#!/usr/bin/env python3
"""Fixture de una TUI con todos los modos de entrada que piden Claude y OpenCode: raton (1000/1002/1003/1006), foco (1004),
pegado (2004) y salida sincronizada (2026, que xterm 5.5 no implementa)."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tui import emit, run  # noqa: E402


def start() -> None:
    emit("\x1b[?1049h\x1b[H\x1b[?25l")
    for mode in (1000, 1002, 1003, 1006, 1004, 2004):
        emit(f"\x1b[?{mode}h")
    emit("\x1b[?2026hmodos de entrada activos\x1b[?2026l")


def tick() -> None:
    emit("\x1b[?2026h\x1b[2;1Hlatido\x1b[?2026l")


if __name__ == "__main__":
    run(start, on_tick=tick, tick_s=0.25)
