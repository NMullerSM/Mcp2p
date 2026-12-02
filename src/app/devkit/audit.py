"""Registro de auditoria del modo de pruebas: una linea JSON por llamada, segura entre hilos, sin secretos."""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.runtime.devmode import is_dev_mode, sandbox_dir

_MAX_TEXT = 500
_SECRET_FIELD = re.compile(r"(token|secret|password)", re.IGNORECASE)
_AUDIT_FILE = "devkit_audit.jsonl"


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= _MAX_TEXT else value[:_MAX_TEXT] + "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value[:50]]
    if isinstance(value, dict):
        return {str(k): ("***" if _SECRET_FIELD.search(str(k)) else _clean(v)) for k, v in list(value.items())[:50]}
    return _clean(str(value))


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def record(self, event: str, **fields: Any) -> None:
        row: Dict[str, Any] = {"ts": time.time(), "event": str(event)}
        for key, value in fields.items():
            row[key] = "***" if _SECRET_FIELD.search(key) else _clean(value)
        line = json.dumps(row, ensure_ascii=False, default=str)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")

    def read(self, limit: int = 200) -> List[Dict[str, Any]]:
        try:
            with self._lock:
                lines = self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        rows: List[Dict[str, Any]] = []
        for line in lines[-max(1, int(limit)):]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows


def default_audit() -> Optional[AuditLog]:
    """`<sandbox>/devkit_audit.jsonl` solo en modo pruebas y con sandbox; si no, `None`."""
    root = sandbox_dir() if is_dev_mode() else None
    return AuditLog(root / _AUDIT_FILE) if root is not None else None
