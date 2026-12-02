#!/usr/bin/env python3
"""Fixture de una TUI que repinta una fila cada ~60 ms y alterna el cursor (como el indicador de trabajo de Claude)."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tui import emit, run  # noqa: E402

_FRAMES = "|/-\\"
_count = [0]


def start() -> None:
    emit("\x1b[?1049h\x1b[H")
    emit("trabajando...")


def tick() -> None:
    _count[0] += 1
    emit(f"\x1b[?25l\x1b[3;1H{_FRAMES[_count[0] % len(_FRAMES)]} paso {_count[0]}\x1b[?25h")


if __name__ == "__main__":
    run(start, on_tick=tick, tick_s=0.06)
