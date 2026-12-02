"""Informe «que falla y de que lado»: junta errores de la consola de la pagina, del registro del backend y del guardian."""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

_MAX_TEXT = 500
_MAX_LISTED = 50
# Nivel ERROR/CRITICAL como palabra suelta (formato `rich`, `logging` o `ERROR:modulo:`), o el inicio de un Traceback.
_BACKEND_FAILURE = re.compile(
    r"(^|\s|\])(ERROR|CRITICAL)(\s|:|$)|^Traceback \(most recent call last\)|^devkit: \S+ fallo: "
)
# Ruido del sistema (GStreamer, GTK, GDK) que llega por stderr y NO es un fallo de MCP2P: `** (proceso:pid): CRITICAL **: ...`.
_SYSTEM_NOISE = re.compile(r"^\*\* \(|^\([^)]*\): (Gtk|Gdk|GLib|GStreamer)|^(Gtk|Gdk|GLib)-(WARNING|CRITICAL|ERROR)|gst-plugin-scanner")


def _clip(text: Any) -> str:
    value = str(text)
    return value if len(value) <= _MAX_TEXT else value[:_MAX_TEXT] + "…"


def _grouped(texts: Iterable[str], extra: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    counts: Dict[str, int] = {}
    for text in texts:
        counts[text] = counts.get(text, 0) + 1
    rows = []
    for text, count in counts.items():
        row: Dict[str, Any] = {"text": text, "count": count}
        if extra and text in extra:
            row.update(extra[text])
        rows.append(row)
    return rows


def build_report(
    console_errors: Optional[List[Any]], log_lines: Optional[List[Any]], guardian_reports: Optional[List[Any]]
) -> Dict[str, Any]:
    texts: List[str] = []
    detail: Dict[str, Dict[str, Any]] = {}
    for error in console_errors or []:
        if isinstance(error, dict) and error.get("text"):
            text = _clip(error["text"])
            texts.append(text)
            detail.setdefault(text, {k: error[k] for k in ("source", "url", "line") if error.get(k) is not None})
    frontend = _grouped(texts, detail)

    backend_texts = [_clip(line) for line in (log_lines or []) if isinstance(line, str) and _BACKEND_FAILURE.search(line) and not _SYSTEM_NOISE.search(line)]
    backend = _grouped(backend_texts)

    guardian = [r for r in (guardian_reports or []) if isinstance(r, dict)]

    sides = [name for name, items in (("frontend", frontend), ("backend", backend), ("guardian", guardian)) if items]
    verdict = "limpio" if not sides else sides[0] if len(sides) == 1 else "mixto"

    parts: List[str] = []
    if frontend:
        parts.append(f"frontend: {sum(e['count'] for e in frontend)} error(es) de consola")
    if backend:
        parts.append(f"backend: {sum(e['count'] for e in backend)} linea(s) de error en el registro")
    if guardian:
        detail_txt = ", ".join(f"{g.get('kind', 'informe')} {g.get('rss_mb', '')}".strip() for g in guardian[:3])
        parts.append(f"guardian: {len(guardian)} informe(s) ({detail_txt} MB)" if any("rss_mb" in g for g in guardian)
                     else f"guardian: {len(guardian)} informe(s) ({detail_txt})")
    summary = "Sin fallos detectados." if not parts else "Fallos detectados — " + "; ".join(parts) + "."

    return {
        "verdict": verdict,
        "summary": summary,
        "frontend": frontend[:_MAX_LISTED],
        "frontend_total": sum(e["count"] for e in frontend),
        "backend": backend[:_MAX_LISTED],
        "backend_total": sum(e["count"] for e in backend),
        "guardian": guardian[:_MAX_LISTED],
    }
