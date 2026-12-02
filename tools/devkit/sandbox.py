"""Sandbox aislado para una instancia de pruebas de MCP2P: carpeta propia, puertos propios y entorno sin credenciales."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import socket
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Mapping, Optional

from src.runtime.devmode import mark_sandbox

_SECRET_NAME = re.compile(
    r"(TOKEN|SECRET|PASSWORD|PASSPHRASE|API_KEY|APIKEY|CREDENTIAL|^GH_|^GITHUB_"
    r"|^SSH_|^GPG_|^GNUPG|^KRB5|^GIT_ASKPASS|^GIT_SSH|^AWS_|^AZURE_|^GOOGLE_APPLICATION)",  # agentes SSH/GPG y nubes: un panel no los usa
    re.IGNORECASE,
)
_RESERVED_PORTS: set = set()
_PORT_LOCK = threading.Lock()


@dataclass(frozen=True)
class Sandbox:
    root: Path
    env: Dict[str, str]
    ports: Dict[str, int]


def free_port() -> int:
    """Puerto libre de loopback, sin repetir ninguno ya reservado en este proceso."""
    with _PORT_LOCK:
        for _ in range(50):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            if port >= 1024 and port not in _RESERVED_PORTS:
                _RESERVED_PORTS.add(port)
                return port
    raise RuntimeError("No se encontro un puerto libre")


def _private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    return path


def create_sandbox(base: Path = Path("/tmp")) -> Sandbox:
    """`<base>/mcp2p-dev-<8 hex>` (ruta corta: el socket Unix del operador admite ~100 bytes) con home/, data/ y run/."""
    root = _private_dir(Path(base) / f"mcp2p-dev-{secrets.token_hex(4)}").resolve()
    mark_sandbox(root)  # sin este marcador la app no lo acepta como sandbox (ver src/runtime/devmode.py)
    home, data, run = (_private_dir(root / name) for name in ("home", "data", "run"))
    ports = {"mcp": free_port(), "lan": free_port()}

    env = {k: v for k, v in os.environ.items() if not k.startswith("MCP2P_") and not _SECRET_NAME.search(k)}
    env.update({
        "MCP2P_DEV_MODE": "1",
        "MCP2P_SANDBOX_DIR": str(root),
        "MCP2P_HOME": str(root / "mcp2p"),
        "MCP2P_DATA_DIR": str(data),
        "MCP2P_DB_PATH": str(data / "mcp2p_local.db"),
        "MCP2P_OPERATOR_SOCKET": str(run / "operator.sock"),
        "MCP2P_MEASUREMENTS_FILE": str(data / "cli_measurements.json"),
        "MCP2P_DEV_AUTO_CONFIRM": "1",
        "MCP2P_MCP_HOST": "127.0.0.1",
        "MCP2P_MCP_PORT": str(ports["mcp"]),
        "MCP2P_LAN_BIND_HOST": "127.0.0.1",
        "MCP2P_LAN_PORT": str(ports["lan"]),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "PYTHONUNBUFFERED": "1",
        # Red de seguridad: si una regresion vuelve a desbordar la ventana, el guardian la mata a 1,5 GB (no a los 4 GB habituales).
        "MCP2P_WEBVIEW_HARD_LIMIT_MB": "1536",
    })
    return Sandbox(root=root, env=env, ports=ports)


# -- huella del estado real (criterio de aceptacion 1: el sandbox no toca nada real) ------------------------------------

def _sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha_tree(root: Path) -> str:
    digest = hashlib.sha256()
    count = 0
    for path in sorted(p for p in root.rglob("*") if p.is_file() and "run" not in p.relative_to(root).parts):
        digest.update(str(path.relative_to(root)).encode("utf-8"))
        digest.update(_sha_file(path).encode("ascii"))
        count += 1
    return digest.hexdigest() if count else "absent"


def default_real_paths() -> Dict[str, Path]:
    repo = Path(__file__).resolve().parents[2]
    gemini = Path.home() / ".gemini" / "config"
    return {
        "db": repo / "mcp2p_local.db",
        "identity": Path.home() / ".mcp2p",
        "gemini_mcp_config": gemini / "mcp_config.json",
        "gemini_hooks": gemini / "hooks.json",
    }


def fingerprint_real_state(paths: Optional[Mapping[str, Path]] = None) -> Dict[str, str]:
    """sha256 de cada archivo (o del arbol, sin sockets en `run/`); `absent` si no existe."""
    out: Dict[str, str] = {}
    for name, path in (paths if paths is not None else default_real_paths()).items():
        path = Path(path)
        if path.is_dir():
            out[name] = _sha_tree(path)
        elif path.is_file():
            out[name] = _sha_file(path)
        else:
            out[name] = "absent"
    return out
