"""Adaptador UI del guardián de la ventana (v2.0.2): instantánea a demanda y rastro de la página tras una recarga.

Todo es de solo lectura sobre el estado de la aplicación y escribe únicamente en `<datos de usuario>/diagnostics/`.
El rastro que manda la página es dato no confiable: se limita en número y tamaño y nunca decide una ruta.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.app.ui_adapters import _BaseUIAdapter
from src.runtime.page_beacons import PAGE_BEACONS

logger = logging.getLogger("mcp2p.app.ui_adapters.guardian")

_TRAIL_MAX_EVENTS = 200
_TRAIL_MAX_TEXT = 300
_TRAIL_MAX_FIELDS = 12
_REPORT_PREFIXES = ("webview_runaway_", "webview_prealert_")
_TRAIL_MAX_AGE_S = 300.0


def _fail(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    return {"success": False, "code": code, "message": message, **extra}


def _clean_trail(trail: Any) -> List[Dict[str, Any]]:
    if not isinstance(trail, list):
        return []
    out: List[Dict[str, Any]] = []
    for event in trail[-_TRAIL_MAX_EVENTS:]:
        if not isinstance(event, dict):
            continue
        row: Dict[str, Any] = {}
        for key, value in list(event.items())[:_TRAIL_MAX_FIELDS]:
            if value is None or isinstance(value, (bool, int, float)):
                row[str(key)[:40]] = value
            else:
                row[str(key)[:40]] = str(value)[:_TRAIL_MAX_TEXT]
        out.append(row)
    return out


class GuardianUIAdapter(_BaseUIAdapter):
    @staticmethod
    def diagnostics_dir() -> Path:
        from src.runtime.paths import get_user_data_dir

        return Path(get_user_data_dir()) / "diagnostics"

    def panes_snapshot(self) -> List[Dict[str, Any]]:
        """Estado de recursos de cada terminal viva (lo usa el guardián al disparar un informe)."""
        connector = self._bridge.extensions_ui._get_terminal_connector()
        for target in (connector, getattr(connector, "primary", None)):
            provider = getattr(target, "resource_snapshot", None)
            if callable(provider):
                return list(provider())
        return []

    def guardian_capture_snapshot(self, page_diag: Any = None) -> Dict[str, Any]:
        """Guarda ahora una instantánea completa (útil para conocer el consumo normal). No dispara ninguna acción."""
        try:
            from src.app.guard_snapshot import build_snapshot
            from src.app.webview_guard import RPC_STATS, WebProcessProbe, write_report

            probe = WebProcessProbe()
            rss = probe.rss_mb()
            snapshot = build_snapshot(
                web_pid=probe.pid,
                panes_provider=self.panes_snapshot,
                rpc_by_key=lambda: RPC_STATS.by_key(30.0),
                baseline=None,
            )
            report: Dict[str, Any] = {
                "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "kind": "snapshot",
                "rss_mb": round(rss, 1),
                "rpc_top_30s": RPC_STATS.top(30.0),
                "snapshot": snapshot,
                "page": page_diag if isinstance(page_diag, dict) else None,
            }
            path = write_report(report, self.diagnostics_dir(), prefix="webview_snapshot")
            if path is None:
                return _fail("WRITE_FAILED", "No se pudo guardar la instantánea.")
            return {"success": True, "code": "OK", "path": str(path), "rss_mb": report["rss_mb"]}
        except Exception as exc:
            logger.warning("guardian_capture_snapshot falló: %s", exc)
            return _fail("INTERNAL_ERROR", str(exc))

    def guardian_beacon(self, events: Any = None, heap_mb: Any = None) -> Dict[str, Any]:
        """Baliza de la página: lo que hizo hace un instante, para verlo en el informe aunque la página se cuelgue."""
        try:
            return {"success": True, "code": "OK", "stored": PAGE_BEACONS.add(events, heap_mb)}
        except Exception as exc:
            logger.warning("guardian_beacon falló: %s", exc)
            return _fail("INTERNAL_ERROR", str(exc))

    def guardian_attach_page_trail(self, trail: Any = None) -> Dict[str, Any]:
        """Tras una recarga del guardián, la página manda lo último que anotó antes de desbordarse; se guarda junto al informe."""
        try:
            events = _clean_trail(trail)
            if not events:
                return {"success": True, "code": "OK", "attached": False}
            directory = self.diagnostics_dir()
            now = time.time()
            reports = [
                p
                for prefix in _REPORT_PREFIXES
                for p in directory.glob(f"{prefix}*.json")
                if not p.name.endswith(".page_trail.json")
            ]
            recent = [p for p in reports if now - p.stat().st_mtime <= _TRAIL_MAX_AGE_S]
            if not recent:
                return {"success": True, "code": "OK", "attached": False}
            newest = max(recent, key=lambda p: p.stat().st_mtime)
            target = newest.with_name(newest.stem + ".page_trail.json")
            if target.exists():
                return {"success": True, "code": "OK", "attached": False}
            target.write_text(json.dumps({"report": newest.name, "trail": events}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            return {"success": True, "code": "OK", "attached": True, "path": str(target)}
        except Exception as exc:
            logger.warning("guardian_attach_page_trail falló: %s", exc)
            return _fail("INTERNAL_ERROR", str(exc))
