"""Modo de pruebas (devkit): activacion estricta y rutas aisladas.

Todo es inerte salvo con `MCP2P_DEV_MODE=1`, y un binario empaquetado (`sys.frozen`) lo ignora por completo, incluidas
`MCP2P_HOME` y `MCP2P_DATA_DIR`: una variable olvidada en el entorno no puede redirigir la identidad ni los datos de una
instalacion real.
"""

from __future__ import annotations

import contextlib
import os
import stat
import sys
import threading
from pathlib import Path
from typing import Iterator, Optional, Union

DEV_MODE_ENV = "MCP2P_DEV_MODE"
HOME_ENV = "MCP2P_HOME"
DATA_DIR_ENV = "MCP2P_DATA_DIR"
SANDBOX_ENV = "MCP2P_SANDBOX_DIR"
AUTO_CONFIRM_ENV = "MCP2P_DEV_AUTO_CONFIRM"
DB_ENV = "MCP2P_DB_PATH"
SANDBOX_MARKER = ".mcp2p-sandbox"


def is_dev_mode() -> bool:
    """Solo `MCP2P_DEV_MODE=1` exacto y fuera de un binario empaquetado."""
    if getattr(sys, "frozen", False):
        return False
    return os.environ.get(DEV_MODE_ENV) == "1"


def _env_path(name: str) -> Optional[str]:
    value = os.environ.get(name, "").strip()
    return value or None


def home_overridden() -> bool:
    return is_dev_mode() and _env_path(HOME_ENV) is not None


def mcp2p_home() -> Path:
    """Carpeta de identidad y canal del operador: `MCP2P_HOME` en modo pruebas, `~/.mcp2p` si no."""
    override = _env_path(HOME_ENV) if is_dev_mode() else None
    return Path(override) if override else Path.home() / ".mcp2p"


def data_dir_override() -> Optional[str]:
    return _env_path(DATA_DIR_ENV) if is_dev_mode() else None


def mark_sandbox(root: Union[str, "os.PathLike[str]"]) -> None:
    """Convierte `root` en un sandbox reconocible: directorio privado (0700) con un archivo marcador."""
    path = Path(root)
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    marker = path / SANDBOX_MARKER
    fd = os.open(str(marker), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("mcp2p-devkit-sandbox\n")


def _is_valid_sandbox(root: Path) -> bool:
    """Un sandbox de verdad: lleva el marcador (archivo normal, no un enlace), es del usuario y nadie mas puede entrar."""
    try:
        info = os.stat(root)
        marker = os.lstat(root / SANDBOX_MARKER)
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode) or not stat.S_ISREG(marker.st_mode):
        return False
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        return False
    return (info.st_mode & 0o077) == 0


def sandbox_dir() -> Optional[Path]:
    """Carpeta del sandbox solo si `MCP2P_SANDBOX_DIR` apunta a un sandbox VALIDO (marcador, dueño y modo 0700): una variable
    exportada a mano hacia `$HOME` u otra carpeta cualquiera no basta."""
    raw = _env_path(SANDBOX_ENV) if is_dev_mode() else None
    if not raw:
        return None
    root = Path(raw).resolve()
    return root if _is_valid_sandbox(root) else None


def inside_sandbox(path: Union[str, "os.PathLike[str]", None]) -> bool:
    """True si `path`, ya resuelto (sin `..` ni enlaces que escapen), cae dentro del sandbox."""
    root = sandbox_dir()
    if root is None or path is None or str(path) == "":
        return False
    try:
        resolved = Path(path).resolve()
    except (OSError, RuntimeError):
        return False
    return resolved == root or root in resolved.parents


def sandbox_isolated() -> bool:
    """Sandbox valido Y base de datos, `MCP2P_HOME` y carpeta de datos EXPLICITAMENTE dentro de el: nada real al alcance."""
    if sandbox_dir() is None:
        return False
    db, home, data = _env_path(DB_ENV), _env_path(HOME_ENV), data_dir_override()
    return all(inside_sandbox(path) for path in (db, home, data))


def p2p_enabled() -> bool:
    """En modo pruebas la red LAN/P2P y la señalizacion quedan apagadas."""
    return not is_dev_mode()


_BRIDGE_CALL = threading.local()


@contextlib.contextmanager
def bridge_call_scope() -> Iterator[None]:
    """Marca el HILO actual como «dentro de una llamada del puente de desarrollo» (la unica que puede auto-confirmar)."""
    depth = getattr(_BRIDGE_CALL, "depth", 0)
    _BRIDGE_CALL.depth = depth + 1
    try:
        yield
    finally:
        _BRIDGE_CALL.depth = depth


def in_bridge_call() -> bool:
    return getattr(_BRIDGE_CALL, "depth", 0) > 0


def dev_auto_confirm_enabled() -> bool:
    """Respuesta automatica a los dialogos nativos: solo en modo pruebas, con su propio interruptor, con el sandbox entero
    aislado y SOLO dentro de una llamada del puente autenticado (lo que dispare la pagina conserva el dialogo real)."""
    if not is_dev_mode() or os.environ.get(AUTO_CONFIRM_ENV) != "1" or not in_bridge_call():
        return False
    return sandbox_isolated()
