"""Ayudantes comunes de los terminales de fixture (solo libreria estandar)."""

from __future__ import annotations

import os
import select
import shutil
import signal
import sys
from typing import Callable, Optional, Tuple

_resized = False


def size() -> Tuple[int, int]:
    """(columnas, filas) del terminal, leidas del propio terminal (TIOCGWINSZ) como hace una TUI real y SIN fiarse de
    `COLUMNS`/`LINES`; 80x24 si no hay terminal."""
    for stream in (sys.stdout, sys.stdin, sys.stderr):
        try:
            info = os.get_terminal_size(stream.fileno())
            if info.columns > 0 and info.lines > 0:
                return info.columns, info.lines
        except (OSError, ValueError):
            continue
    columns, lines = shutil.get_terminal_size((80, 24))
    return columns, lines


def emit(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def _on_winch(_signum: int, _frame: object) -> None:
    global _resized
    _resized = True


def run(on_start: Callable[[], None], *, on_resize: Optional[Callable[[], None]] = None,
        on_tick: Optional[Callable[[], None]] = None, tick_s: float = 0.2) -> None:
    """Llama a `on_start`, luego `on_resize` en cada SIGWINCH y `on_tick` cada `tick_s`, hasta EOF en la entrada."""
    global _resized
    signal.signal(signal.SIGWINCH, _on_winch)
    on_start()
    stdin_fd = sys.stdin.fileno()
    while True:
        if _resized:
            _resized = False
            if on_resize is not None:
                on_resize()
        try:
            ready, _, _ = select.select([stdin_fd], [], [], tick_s)
        except InterruptedError:
            continue
        if ready:
            try:
                if not os.read(stdin_fd, 4096):
                    return
            except OSError:
                return
        if on_tick is not None:
            on_tick()
