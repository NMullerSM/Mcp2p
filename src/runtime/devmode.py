"""Modo de pruebas (devkit): activacion estricta y rutas aisladas.

Todo es inerte salvo con `MCP2P_DEV_MODE=1`, y un binario empaquetado (`sys.frozen`) lo ignora por completo, incluidas
`MCP2P_HOME` y `MCP2P_DATA_DIR`: una variable olvidada en el entorno no puede redirigir la identidad ni los datos de una
instalacion real.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional, Union

DEV_MODE_ENV = "MCP2P_DEV_MODE"
HOME_ENV = "MCP2P_HOME"
DATA_DIR_ENV = "MCP2P_DATA_DIR"
SANDBOX_ENV = "MCP2P_SANDBOX_DIR"
AUTO_CONFIRM_ENV = "MCP2P_DEV_AUTO_CONFIRM"
DB_ENV = "MCP2P_DB_PATH"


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


def sandbox_dir() -> Optional[Path]:
    raw = _env_path(SANDBOX_ENV) if is_dev_mode() else None
    return Path(raw).resolve() if raw else None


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


def p2p_enabled() -> bool:
    """En modo pruebas la red LAN/P2P y la señalizacion quedan apagadas."""
    return not is_dev_mode()


def dev_auto_confirm_enabled() -> bool:
    """Respuesta automatica a los dialogos nativos: solo en modo pruebas, con su propio interruptor y con la base de datos
    DENTRO del sandbox (nunca sobre datos reales)."""
    if not is_dev_mode() or os.environ.get(AUTO_CONFIRM_ENV) != "1":
        return False
    return inside_sandbox(_env_path(DB_ENV))
