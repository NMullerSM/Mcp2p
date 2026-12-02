"""Servicios de desarrollo que arrancan con la app en modo pruebas: puente HTTP en loopback, token y manifiesto."""

from __future__ import annotations

import json
import logging
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.app.devkit.audit import default_audit
from src.app.devkit.bridge_server import DevBridgeServer
from src.app.devkit.ui_bridge import UiBridge
from src.runtime.devmode import is_dev_mode, sandbox_dir, sandbox_isolated

logger = logging.getLogger("mcp2p.devkit.services")

_LOG_FILE = "app.log"
_TOKEN_FILE = "dev_token"
_MANIFEST_FILE = "dev_manifest.json"
_LOG_TAIL_BYTES = 256 * 1024
_MAX_REPORTS = 20


@dataclass
class DevServices:
    server: DevBridgeServer
    manifest_path: Path


def _write_private(path: Path, text: str) -> None:
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def _tail_log(path: Path, lines: int) -> List[str]:
    from src.runtime.redaction import redact_text

    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - _LOG_TAIL_BYTES))
            raw = handle.read().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return []
    return [redact_text(line) for line in raw.splitlines()[-max(1, int(lines)):]]


def _guardian_reports(diagnostics_dir: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        files = sorted(diagnostics_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return out
    for path in files[:_MAX_REPORTS]:
        row: Dict[str, Any] = {"file": path.name}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for key in ("kind", "rss_mb", "reason", "at", "action"):
                if key in data:
                    row[key] = data[key]
        except (OSError, ValueError):
            row["error"] = "ilegible"
        out.append(row)
    return out


def _default_window() -> Any:
    import webview

    return webview.windows[0] if webview.windows else None


def start_dev_services(api: Any, window_getter: Optional[Callable[[], Any]] = None) -> Optional[DevServices]:
    """`None` salvo en modo pruebas con sandbox (nunca en un binario empaquetado)."""
    root = sandbox_dir()
    audit = default_audit()
    if not is_dev_mode() or root is None or audit is None:
        return None
    if not sandbox_isolated():
        logger.warning(
            "Puente de desarrollo NO iniciado: la base de datos, MCP2P_HOME o la carpeta de datos estan fuera del sandbox %s", root
        )
        return None
    root.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(32)
    token_file = root / _TOKEN_FILE
    _write_private(token_file, token + "\n")

    server = DevBridgeServer(api, token, audit)
    guardian_ui = getattr(api, "guardian_ui", None)

    def state_snapshot() -> Dict[str, Any]:
        from src.runtime.breadcrumbs import BREADCRUMBS
        from src.runtime.page_beacons import PAGE_BEACONS

        panes = guardian_ui.panes_snapshot() if guardian_ui is not None else []
        return {"panes": panes, "breadcrumbs": BREADCRUMBS.recent(100), "page_beacons": PAGE_BEACONS.recent(100)}

    def logs_tail(lines: int = 200) -> List[str]:
        return _tail_log(root / _LOG_FILE, lines)

    def guardian_reports() -> List[Dict[str, Any]]:
        if guardian_ui is None:
            return []
        return _guardian_reports(Path(guardian_ui.diagnostics_dir()))

    ui = UiBridge(window_getter or _default_window)
    server.extra_methods.update({
        "state.snapshot": state_snapshot,
        "logs.tail": logs_tail,
        "guardian.reports": guardian_reports,
        "ui.eval": lambda expression, timeout=5.0: ui.evaluate(expression, timeout=timeout),
        "ui.dom": lambda selector: ui.dom(selector),
        "ui.console_errors": lambda clear=False: ui.console_errors(clear=bool(clear)),
    })
    port = server.start()
    manifest = {
        "pid": os.getpid(),
        "bridge_port": port,
        "token_file": str(token_file),
        "audit_file": str(audit.path),
        "log_file": str(root / _LOG_FILE),
        "sandbox": str(root),
    }
    manifest_path = root / _MANIFEST_FILE
    _write_private(manifest_path, json.dumps(manifest, indent=2) + "\n")
    return DevServices(server=server, manifest_path=manifest_path)


def stop_dev_services(services: Optional[DevServices]) -> None:
    if services is not None:
        services.server.stop()
