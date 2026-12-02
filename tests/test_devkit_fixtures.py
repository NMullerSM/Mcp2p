"""Terminales de fixture del devkit: emulan TUIs reales, incluido el caso que colgo la ventana (pantalla alterna con todas las
filas encadenadas)."""

from __future__ import annotations

import fcntl
import json
import os
import pty
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path
from typing import Tuple

import pytest

FIXTURES = Path(__file__).resolve().parents[1] / "tools" / "devkit" / "fixtures"
ALT_ON = b"\x1b[?1049h"


def _set_size(fd: int, cols: int, rows: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def run_fixture(name: str, *, cols: int = 55, rows: int = 11, seconds: float = 1.2, resize_to: Tuple[int, int] | None = None) -> bytes:
    master, slave = pty.openpty()
    _set_size(slave, cols, rows)
    proc = subprocess.Popen([sys.executable, str(FIXTURES / name)], stdin=slave, stdout=slave, stderr=slave,
                            start_new_session=True, close_fds=True)
    os.close(slave)
    out = b""
    resized = False
    end = time.time() + seconds
    try:
        while time.time() < end:
            if resize_to and not resized and time.time() > end - seconds * 0.6:
                _set_size(master, *resize_to)
                proc.send_signal(signal.SIGWINCH)
                resized = True
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                out += chunk
    finally:
        proc.kill()
        proc.wait()
        os.close(master)
    return out


@pytest.mark.parametrize("name", ["tui_wrapped_altscreen.py", "tui_mouse_modes.py", "tui_spinner.py"])
def test_fixtures_are_executable_scripts_with_a_shebang(name: str) -> None:
    path = FIXTURES / name
    assert path.exists() and os.access(path, os.X_OK)
    assert path.read_text(encoding="utf-8").startswith("#!/usr/bin/env python3")


def test_wrapped_altscreen_overfills_the_screen_by_three_rows_plus_one_cell() -> None:
    out = run_fixture("tui_wrapped_altscreen.py", cols=55, rows=11)
    assert ALT_ON in out
    after = out.split(ALT_ON, 1)[1]
    assert after.count(b"x") == 55 * (11 + 3) + 1  # 3 filas de mas: robusto ante un xterm con una linea interna extra


def test_wrapped_altscreen_refills_after_a_resize() -> None:
    out = run_fixture("tui_wrapped_altscreen.py", cols=55, rows=11, resize_to=(40, 8), seconds=1.6)
    assert b"\x1b[2J" in out
    after_clear = out.rsplit(b"\x1b[2J", 1)[1]
    assert after_clear.count(b"x") == 40 * (8 + 3) + 1


def test_mouse_modes_fixture_requests_every_tracking_mode() -> None:
    out = run_fixture("tui_mouse_modes.py")
    for mode in (b"1000", b"1002", b"1003", b"1006", b"1004", b"2004"):
        assert b"\x1b[?" + mode + b"h" in out, mode
    assert b"\x1b[?2026h" in out and b"\x1b[?2026l" in out


def test_spinner_repaints_a_row_and_toggles_the_cursor_quickly() -> None:
    out = run_fixture("tui_spinner.py", seconds=1.2)
    assert out.count(b"\x1b[?25l") >= 5 and out.count(b"\x1b[?25h") >= 5
    assert b"\x1b[3;1H" in out


@pytest.mark.skipif(shutil.which("node") is None or not (Path(__file__).resolve().parents[1] / "frontend" / "node_modules" / "@xterm" / "xterm").exists(),
                    reason="sin node o sin xterm instalado")
def test_with_the_real_xterm_every_row_of_the_alt_screen_is_wrapped(tmp_path: Path) -> None:
    raw = tmp_path / "salida.bin"
    raw.write_bytes(run_fixture("tui_wrapped_altscreen.py", cols=55, rows=11))
    frontend = Path(__file__).resolve().parents[1] / "frontend"
    script = f"""
const {{ JSDOM }} = require('jsdom');
const dom = new JSDOM('<!doctype html><body></body>');
globalThis.window = dom.window; globalThis.document = dom.window.document; globalThis.self = dom.window;
Object.defineProperty(globalThis, 'navigator', {{ value: dom.window.navigator, configurable: true }});
const {{ Terminal }} = require('@xterm/xterm');
const term = new Terminal({{ cols: 55, rows: 11, allowProposedApi: true }});
const data = require('fs').readFileSync({json.dumps(str(raw))}, 'latin1');
term.write(data, () => {{
  const b = term.buffer.active;
  const wrapped = Array.from({{ length: b.length }}, (_, i) => (b.getLine(i).isWrapped ? 1 : 0)).join('');
  console.log(JSON.stringify({{ type: b.type, length: b.length, wrapped }}));
  process.exit(0);
}});
"""
    result = subprocess.run(["node", "-e", script], cwd=frontend, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr[-500:]
    info = json.loads(result.stdout.strip().splitlines()[-1])
    assert info["type"] == "alternate"
    assert info["wrapped"] == "1" * info["length"]


@pytest.mark.skipif(shutil.which("node") is None or not (Path(__file__).resolve().parents[1] / "frontend" / "node_modules" / "@xterm" / "xterm").exists(),
                    reason="sin node o sin xterm instalado")
def test_after_the_page_resizes_the_terminal_every_row_is_still_wrapped(tmp_path: Path) -> None:
    """Caso real que dejo escapar la primera version: el panel nace a 100x28, la ventana lo ajusta a 117x27 y la fixture
    vuelve a pintar. Con «filas*columnas+1» la fila superior quedaba sin encadenar y el bucle nunca arrancaba."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("fx", FIXTURES / "tui_wrapped_altscreen.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(FIXTURES))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(FIXTURES))
    first = "\x1b[?1049h\x1b[H" + module.fill_text(100, 28)
    second = "\x1b[2J\x1b[H" + module.fill_text(117, 27)
    frontend = Path(__file__).resolve().parents[1] / "frontend"
    script = f"""
const {{ JSDOM }} = require('jsdom');
const dom = new JSDOM('<!doctype html><body></body>');
globalThis.window = dom.window; globalThis.document = dom.window.document; globalThis.self = dom.window;
Object.defineProperty(globalThis, 'navigator', {{ value: dom.window.navigator, configurable: true }});
const {{ Terminal }} = require('@xterm/xterm');
const term = new Terminal({{ cols: 100, rows: 28, allowProposedApi: true }});
const w = (s) => new Promise((r) => term.write(s, r));
(async () => {{
  await w({json.dumps(first)});
  term.resize(117, 27);
  await w({json.dumps(second)});
  const b = term.buffer.active;
  console.log(JSON.stringify({{ type: b.type, length: b.length, wrapped: Array.from({{ length: b.length }}, (_, i) => (b.getLine(i).isWrapped ? 1 : 0)).join('') }}));
  process.exit(0);
}})();
"""
    result = subprocess.run(["node", "-e", script], cwd=frontend, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr[-500:]
    info = json.loads(result.stdout.strip().splitlines()[-1])
    assert info["type"] == "alternate"
    assert info["wrapped"] == "1" * info["length"], info
